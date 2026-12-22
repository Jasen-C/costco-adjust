"""End-to-end FastAPI tests (API flow, auth, upload validation, retention, CSV export)."""

from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import get_conn, init_db
from app.main import create_app
from app.services.retention import cleanup_expired_files


def _client(tmp_path: Path, **overrides) -> tuple[TestClient, Settings]:
    cfg = Settings(
        data_dir=tmp_path / "data",
        sync_interval_minutes=0,
        enable_coupon_feed_sync=False,
        **overrides,
    )
    app = create_app(cfg)
    return TestClient(app), cfg


def test_full_receipt_deal_checkoff_and_csv_flow(tmp_path: Path):
    client, cfg = _client(tmp_path)
    with client:
        # 1. Health & default placeholder warehouse
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        whs = client.get("/api/warehouses").json()["warehouses"]
        codes = [w["code"] for w in whs]
        assert "1001" in codes

        # 2. Parse text receipt (15 days ago so always inside 30-day window)
        bought = (cfg.today() - timedelta(days=15)).isoformat()
        sample_text = f"""COSTCO WHOLESALE #1001
{bought}
1648210  HUGGIES PLUS SZ 4   49.99 N
"""
        parsed = client.post("/api/receipts/parse-text", json={"text": sample_text}).json()
        assert len(parsed["items"]) == 1
        assert parsed["items"][0]["item_number"] == "1648210"

        # 3. Save receipt
        saved = client.post(
            "/api/receipts",
            json={
                "purchase_date": bought,
                "warehouse_id": parsed["warehouse_id"],
                "channel": "warehouse",
                "source": "paste_text",
                "items": parsed["items"],
            },
        )
        assert saved.status_code == 200

        # 4. Bulk import coupon book deal (auto-creates adjustment match!)
        imp = client.post(
            "/api/deals/import-text",
            json={
                "text": "1648210 Huggies Plus Diapers - $10.00 off",
                "source": "coupon_book",
                "promo_start": cfg.today().isoformat(),
                "promo_end": (cfg.today() + timedelta(days=20)).isoformat(),
            },
        ).json()
        assert imp["imported"] == 1
        assert imp["matcher"]["created"] == 1

        # 5. Summary & HTML pages render cleanly
        summary = client.get("/api/summary").json()
        assert summary["eligible_count"] == 1
        assert summary["eligible_total"] == 10.0

        for path in ("/", "/receipts", "/deals", "/history", "/settings"):
            resp = client.get(path)
            assert resp.status_code == 200, f"{path} failed"

        # 6. Check off as Adjusted
        adj_id = summary["top_items"][0]["id"]
        act = client.post(
            f"/api/adjustments/{adj_id}/action",
            json={"action": "adjusted", "actual_refund": 10.00},
        )
        assert act.status_code == 200
        assert client.get("/api/summary").json()["lifetime_saved"] == 10.0

        # 7. CSV export contains record
        csv_resp = client.get("/api/history/export.csv")
        assert csv_resp.status_code == 200
        assert "1648210" in csv_resp.text


def test_security_auth_and_upload_validation(tmp_path: Path):
    client, cfg = _client(tmp_path, api_key="secret-test-key", app_password="pw")
    with client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/summary").status_code == 401
        assert client.get("/api/summary", headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.get("/api/summary", headers={"X-API-Key": "secret-test-key"}).status_code == 200

        # Disallow executable upload extension
        bad = client.post(
            "/api/receipts/parse-upload",
            headers={"X-API-Key": "secret-test-key"},
            files={"file": ("evil.sh", b"#!/bin/sh", "text/plain")},
        )
        assert bad.status_code == 400

        # Reject fake PNG bytes
        fake_png = client.post(
            "/api/receipts/parse-upload",
            headers={"X-API-Key": "secret-test-key"},
            files={"file": ("fake.png", b"not-an-image", "image/png")},
        )
        assert fake_png.status_code == 400


def test_raw_file_retention_cleanup(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", sync_interval_minutes=0)
    init_db(cfg)
    f = cfg.uploads_dir / "old_receipt.txt"
    f.write_text("sample", encoding="utf-8")
    expired_date = (date.today() - timedelta(days=1)).isoformat()
    with get_conn(cfg.db_path) as conn:
        conn.execute(
            """
            INSERT INTO receipts (purchase_date, channel, source, stored_filename, raw_file_expires_at, created_at)
            VALUES (?, 'warehouse', 'upload_pdf', 'old_receipt.txt', ?, '2026-01-01T00:00:00')
            """,
            (date.today().isoformat(), expired_date),
        )
        cleaned = cleanup_expired_files(conn, cfg.uploads_dir, date.today())
        assert cleaned == 1
        assert not f.exists()
        row = conn.execute("SELECT stored_filename FROM receipts").fetchone()
        assert row["stored_filename"] == ""
