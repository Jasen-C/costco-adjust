"""Automated guard ensuring the living User Guide stays in sync with the app."""

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.config import Settings
from app.main import create_app

GUIDE_PATH = Path("docs/USER_GUIDE.md")


def test_living_guide_exists_and_matches_version():
    assert GUIDE_PATH.exists(), "docs/USER_GUIDE.md must exist."
    text = GUIDE_PATH.read_text(encoding="utf-8")
    assert f"`{__version__}`" in text, f"Update docs/USER_GUIDE.md version & Change Log for {__version__}."


def test_living_guide_documents_all_pages_and_key_settings():
    text = GUIDE_PATH.read_text(encoding="utf-8")
    for route in ("`/`", "`/receipts`", "`/deals`", "`/history`", "`/settings`", "`/guide`"):
        assert route in text, f"Route {route} is missing from docs/USER_GUIDE.md."

    for env_var in (
        "PORT",
        "DATA_DIR",
        "ADJUSTMENT_WINDOW_DAYS",
        "MIN_SAVINGS_AMOUNT",
        "EXPIRING_SOON_DAYS",
        "RAW_FILE_RETENTION_DAYS",
        "VISION_PROVIDER",
        "APP_PASSWORD",
        "API_KEY",
        "NTFY_URL",
        "WEBHOOK_URL",
        "SYNC_INTERVAL_MINUTES",
    ):
        assert env_var in text, f"Env setting {env_var} is missing from docs/USER_GUIDE.md."


def test_guide_page_renders_live_markdown(tmp_path: Path):
    cfg = Settings(
        data_dir=tmp_path / "data",
        sync_interval_minutes=0,
        enable_coupon_feed_sync=False,
    )
    with TestClient(create_app(cfg)) as client:
        resp = client.get("/guide")
        assert resp.status_code == 200
        assert "User Guide &amp; Instruction Manual" in resp.text
        assert "Everyday Workflow" in resp.text
