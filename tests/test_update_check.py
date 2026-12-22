"""Tests for read-only GitHub update checker."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app import __version__
from app.config import Settings
from app.db import get_conn, init_db
from app.main import create_app
from app.repositories import save_prefs
from app.services.update_check import check_for_updates, get_cached_update_status, is_newer_version


def test_semver_comparison():
    assert is_newer_version("v0.3.4", "0.3.3") is True
    assert is_newer_version("0.10.0", "0.9.9") is True
    assert is_newer_version("v0.3.3", "0.3.3") is False
    assert is_newer_version("0.3.2", "0.3.3") is False


def test_update_check_detects_new_release_and_renders_banner(tmp_path: Path):
    cfg = Settings(
        data_dir=tmp_path / "data",
        sync_interval_minutes=0,
        enable_coupon_feed_sync=False,
    )
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "tag_name": "v9.9.9",
        "html_url": "https://github.com/rmcf1/costco-adjust/releases/tag/v9.9.9",
    }

    with TestClient(create_app(cfg)) as client:
        with patch("app.services.update_check.httpx.get", return_value=fake_resp) as mock_get:
            res = client.post("/api/update-check")
            assert res.status_code == 200
            data = res.json()
            assert data["update_available"] is True
            assert data["latest_version"] == "9.9.9"
            assert mock_get.call_count == 1

            # Second non-forced check uses 24h cache without network call
            with get_conn(cfg.db_path) as conn:
                cached = check_for_updates(conn, cfg, force=False)
                assert cached["update_available"] is True
            assert mock_get.call_count == 1

        settings_html = client.get("/settings").text
        assert "Update available: v9.9.9" in settings_html
        assert "Release Notes" in settings_html

        health = client.get("/api/health").json()
        assert health["version"] == __version__
        assert health["update_available"] is True


def test_update_check_respects_opt_out_and_handles_offline(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", sync_interval_minutes=0)
    init_db(cfg)

    with get_conn(cfg.db_path) as conn:
        save_prefs(conn, {"check_for_updates": False}, cfg.now_iso())
        with patch("app.services.update_check.httpx.get") as mock_get:
            st = check_for_updates(conn, cfg, force=True)
            assert st["enabled"] is False
            assert st["update_available"] is False
            assert mock_get.call_count == 0

        save_prefs(conn, {"check_for_updates": True}, cfg.now_iso())
        with patch("app.services.update_check.httpx.get", side_effect=OSError("offline")):
            st = check_for_updates(conn, cfg, force=True)
            assert st["update_available"] is False
            assert "Could not reach GitHub" in st["message"]
            assert get_cached_update_status(conn, cfg)["update_available"] is False
