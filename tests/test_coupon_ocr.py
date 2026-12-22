"""Tests for automated Coupon Book OCR spatial parser, brand fallback, and orphan cleanup."""

import os
import time
from datetime import date
from pathlib import Path

from app.config import Settings
from app.db import get_conn, init_db
from app.models import ReceiptCreateRequest, ReceiptItemInput
from app.repositories import create_receipt, list_adjustments, upsert_keyword_observation
from app.services.coupon_ocr import OcrWord, extract_coupon_date_range, parse_coupon_page_cards
from app.services.matcher import recompute_adjustments
from app.services.retention import cleanup_orphaned_uploads


def test_extract_coupon_date_range_with_periods():
    start, end = extract_coupon_date_range(
        "Savings valid Dec. 21, 2026 - Jan. 18, 2027 Costcolnsider.com",
        "2026-01-01",
        "2026-01-28",
    )
    assert start == "2026-12-21"
    assert end == "2027-01-18"


def test_spatial_card_extraction_exact_and_variable_items():
    words = [
        # Left column card: Huggies (variable item numbers)
        OcrWord("SAVE", 40, 40, 80, 35),
        OcrWord("$10", 130, 40, 70, 35),
        OcrWord("Huggies", 40, 100, 120, 30),
        OcrWord("Plus", 170, 100, 70, 30),
        OcrWord("Diapers", 40, 140, 120, 30),
        OcrWord("Item", 40, 190, 60, 24),
        OcrWord("numbers", 110, 190, 90, 24),
        OcrWord("vary.", 210, 190, 60, 24),
        # Middle column card: RICO Baby Wipes (exact item number 1692255)
        OcrWord("SAVE", 600, 40, 80, 35),
        OcrWord("$4", 690, 40, 50, 35),
        OcrWord("RICO", 600, 100, 80, 30),
        OcrWord("Baby", 690, 100, 80, 30),
        OcrWord("Wipes", 780, 100, 90, 30),
        OcrWord("Item", 600, 150, 60, 24),
        OcrWord("1692255", 670, 150, 110, 24),
    ]
    cards = parse_coupon_page_cards(
        words,
        "Savings valid Dec. 21, 2026 - Jan. 18, 2027",
        width=1800,
        height=2400,
        page_url="https://example.com/page-5.jpg",
        fallback_start="2026-12-21",
        fallback_end="2027-01-18",
    )
    assert len(cards) == 2

    huggies = next(c for c in cards if c.discount_amount == 10.0)
    assert huggies.variable_items is True
    assert huggies.item_numbers == []
    assert "huggies" in huggies.keywords

    rico = next(c for c in cards if c.discount_amount == 4.0)
    assert rico.item_numbers == ["1692255"]
    assert rico.variable_items is False


def test_keyword_brand_fallback_matches_huggies_without_noise(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", sync_interval_minutes=0)
    init_db(cfg)
    today = date(2026, 12, 21)
    now = "2026-12-21T14:00:00-07:00"

    with get_conn(cfg.db_path) as conn:
        create_receipt(
            conn,
            ReceiptCreateRequest(
                purchase_date="2026-11-25",
                warehouse_id=1,
                items=[
                    ReceiptItemInput(item_number="782796", clean_name="Kswtr40Pk", qty=3, unit_price_paid=3.99),
                    ReceiptItemInput(item_number="2084516", clean_name="Fruit Tray", qty=1, unit_price_paid=24.99),
                    ReceiptItemInput(item_number="1648210", clean_name="Huggies Sz5", qty=1, unit_price_paid=49.99),
                ],
            ),
            window_days=30,
            retention_days=45,
            today=today,
            now_iso=now,
        )
        upsert_keyword_observation(
            conn,
            item_name="Huggies Plus Diapers",
            keywords=["huggies", "diapers"],
            discount_amount=10.00,
            promo_start="2026-12-21",
            promo_end="2027-01-18",
            source="coupon_book",
            source_url="https://example.com/page-5.jpg",
            notes="Auto-extracted",
            now_iso=now,
        )
        recompute_adjustments(conn, today, 0.01, now)
        eligible = list_adjustments(conn, ["eligible"], today)
        assert len(eligible) == 1
        assert eligible[0]["item_number"] == "1648210"
        assert eligible[0]["total_savings"] == 10.00
        assert eligible[0]["match_type"] == "keyword"


def test_orphan_upload_cleanup(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", sync_interval_minutes=0)
    init_db(cfg)
    orphan = cfg.uploads_dir / "abandoned.jpg"
    orphan.write_bytes(b"old")
    old_ts = time.time() - (48 * 3600)
    os.utime(orphan, (old_ts, old_ts))

    fresh = cfg.uploads_dir / "fresh_preview.jpg"
    fresh.write_bytes(b"new")

    with get_conn(cfg.db_path) as conn:
        removed = cleanup_orphaned_uploads(conn, cfg.uploads_dir, max_age_hours=24)
        assert removed == 1
        assert not orphan.exists()
        assert fresh.exists()
