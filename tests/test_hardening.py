"""Tests for v0.3.0 hardening features inspired by GitHub ecosystem review."""

from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import get_conn, init_db
from app.main import create_app
from app.models import DealCreateRequest, ReceiptCreateRequest, ReceiptItemInput
from app.repositories import (
    create_receipt,
    get_dashboard_summary,
    list_adjustments,
    upsert_price_observation,
)
from app.services.coupon_ocr import OcrWord, parse_coupon_page_cards
from app.services.matcher import recompute_adjustments
from app.services.parser import parse_json_receipt, parse_receipt_text
from app.services.scheduler import run_sync_cycle

WAREHOUSES = [
    {"id": 1, "code": "1001", "name": "Main Street", "address": "1000 Main St", "is_primary": 1},
]


def test_ocr_digit_repair_tpd_label_and_qty_guard():
    text = """
    COSTCO WHOLESALE #1001
    12/01/2026
    164821l  HUGGIES SZ 5     49.99 2
    TPD/HUGGIES               5.00-
    3 @ 4.00
    1234567  WEIRD ITEM      10.00 N
    """
    parsed = parse_receipt_text(text, WAREHOUSES, fallback_date=date(2026, 12, 21))
    assert len(parsed["items"]) == 2
    assert parsed["items"][0]["item_number"] == "1648211"
    assert parsed["items"][0]["instant_savings_applied"] == 5.00
    # 10.00 / 3 = 3.3333 -> invalid multiplier rejected, falls back safely to qty 1
    assert parsed["items"][1]["qty"] == 1.0
    assert parsed["items"][1]["unit_price_paid"] == 10.00


def test_costco_graphql_receipts_with_counts_and_french_desc_modifier():
    payload = """
    {
      "data": {
        "receiptsWithCounts": {
          "receipts": [
            {
              "warehouseNumber": "1001",
              "transactionDateTime": "2026-12-05T13:15:00",
              "transactionBarcode": "2100010000000999",
              "subTotal": 79.98,
              "itemArray": [
                {"itemNumber": "1648210", "itemDescription01": "HUGGIES PLUS", "unit": 2, "amount": 99.98},
                {"itemNumber": "345678", "frenchItemDescription1": "/1648210", "unit": -1, "amount": -20.00}
              ]
            }
          ]
        }
      }
    }
    """
    parsed = parse_json_receipt(payload, WAREHOUSES, fallback_date=date(2026, 12, 21))
    assert parsed["receipt_number"] == "2100010000000999"
    assert parsed["purchase_date"] == "2026-12-05"
    assert parsed["warehouse_id"] == 1
    assert len(parsed["items"]) == 1
    assert parsed["items"][0]["qty"] == 2.0
    assert parsed["items"][0]["unit_price_paid"] == 49.99
    assert parsed["items"][0]["instant_savings_applied"] == 10.00


def test_quantity_limit_decimal_math_and_partial_prefix_match(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", sync_interval_minutes=0)
    init_db(cfg)
    today = date(2026, 12, 21)
    now = "2026-12-21T19:00:00-07:00"

    with get_conn(cfg.db_path) as conn:
        create_receipt(
            conn,
            ReceiptCreateRequest(
                purchase_date="2026-12-10",
                warehouse_id=1,
                items=[
                    # Bought 5 boxes, promo has LIMIT 3 -> refund capped at $30 (not $50)
                    ReceiptItemInput(item_number="1648210", clean_name="Huggies Sz 5", qty=5, unit_price_paid=49.99),
                    # Variant item # sharing 5-digit prefix 16482 with 1648210
                    ReceiptItemInput(item_number="1648299", clean_name="Diaper Variant", qty=1, unit_price_paid=49.99, instant_savings_applied=2.00),
                ],
            ),
            window_days=30,
            retention_days=45,
            today=today,
            now_iso=now,
        )
        upsert_price_observation(
            conn,
            DealCreateRequest(
                item_number="1648210",
                promo_type="amount_off",
                discount_amount=10.00,
                quantity_limit=3,
                promo_start="2026-12-21",
                promo_end="2027-01-18",
            ),
            now,
        )
        recompute_adjustments(conn, today, 0.01, now)
        eligible = {i["item_number"]: i for i in list_adjustments(conn, ["eligible"], today)}

        assert eligible["1648210"]["match_type"] == "exact"
        assert eligible["1648210"]["total_savings"] == 30.00
        assert eligible["1648210"]["quantity_limit"] == 3

        assert eligible["1648299"]["match_type"] == "partial_item"
        assert eligible["1648299"]["total_savings"] == 8.00  # 10 - 2 already applied

        summary = get_dashboard_summary(conn, today, 5)
        assert summary["checkout_instant_savings"] == 2.00


def test_duplicate_receipt_detection_and_override(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", sync_interval_minutes=0, enable_coupon_feed_sync=False)
    with TestClient(create_app(cfg)) as client:
        receipt_body = {
            "receipt_number": "21000100000002611250001",
            "purchase_date": "2026-12-10",
            "warehouse_id": 1,
            "channel": "warehouse",
            "source": "upload_image",
            "file_sha256": "a" * 64,
            "items": [{"item_number": "1648210", "clean_name": "Huggies", "qty": 1, "unit_price_paid": 49.99}],
        }
        assert client.post("/api/receipts", json=receipt_body).status_code == 200

        dup = client.post("/api/receipts", json=receipt_body)
        assert dup.status_code == 409
        assert "Possible duplicate" in dup.json()["detail"]

        override = dict(receipt_body, allow_duplicate=True)
        assert client.post("/api/receipts", json=override).status_code == 200


def test_coupon_ocr_extracts_quantity_limit():
    words = [
        OcrWord("SAVE", 40, 40, 80, 35),
        OcrWord("$4", 130, 40, 50, 35),
        OcrWord("Colgate", 40, 100, 110, 28),
        OcrWord("Toothbrush", 160, 100, 150, 28),
        OcrWord("Item", 40, 150, 60, 24),
        OcrWord("1689295", 110, 150, 100, 24),
        OcrWord("LIMIT", 220, 150, 70, 24),
        OcrWord("5", 300, 150, 20, 24),
    ]
    cards = parse_coupon_page_cards(
        words,
        "Savings valid Dec. 21, 2026 - Jan. 18, 2027",
        width=1800,
        height=2400,
        page_url="https://example.com/p5.jpg",
        fallback_start="2026-12-21",
        fallback_end="2027-01-18",
    )
    assert len(cards) == 1
    assert cards[0].item_numbers == ["1689295"]
    assert cards[0].quantity_limit == 5


def test_sync_degraded_transition_alerts_once(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", sync_interval_minutes=0, enable_coupon_feed_sync=True)
    init_db(cfg)
    degraded = [{"source": "coupon_feed", "status": "degraded", "items_saved": 0, "message": "HTTP 503"}]
    with patch("app.services.scheduler.run_all_sources", return_value=degraded), patch(
        "app.services.scheduler.notify_sync_degraded"
    ) as mock_alert:
        # Simulate update of source_health inside run_all_sources
        with get_conn(cfg.db_path) as conn:
            conn.execute("UPDATE source_health SET status = 'ok' WHERE source_name = 'coupon_feed'")
        run_sync_cycle(cfg)
        assert mock_alert.call_count == 1

        # Second cycle while already degraded should NOT spam again
        with get_conn(cfg.db_path) as conn:
            conn.execute("UPDATE source_health SET status = 'degraded' WHERE source_name = 'coupon_feed'")
        run_sync_cycle(cfg)
        assert mock_alert.call_count == 1
