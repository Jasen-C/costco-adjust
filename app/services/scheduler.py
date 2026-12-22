"""Background scheduler loop for promo sync, matching, retention, and alerts."""

from __future__ import annotations

import asyncio
import logging
import threading

from app.config import Settings
from app.db import get_conn
from app.repositories import get_prefs
from app.services.matcher import recompute_adjustments
from app.services.notifications import dispatch_pending_alerts, notify_sync_degraded, push_summary_webhook
from app.services.retention import cleanup_expired_files, cleanup_orphaned_uploads
from app.services.update_check import check_for_updates
from app.sources.registry import run_all_sources

logger = logging.getLogger(__name__)
_SYNC_LOCK = threading.Lock()


def run_sync_cycle(settings: Settings) -> dict:
    """Run one complete sync -> match -> retention -> alert cycle (single-flight)."""
    if not _SYNC_LOCK.acquire(blocking=False):
        return {
            "sources": [],
            "matcher": {"created": 0, "updated": 0, "expired": 0},
            "files_cleaned": 0,
            "alerts": {"new_items": 0, "expiring_items": 0, "bundles_sent": 0},
            "busy": True,
        }
    try:
        today = settings.today()
        now_iso = settings.now_iso()
        with get_conn(settings.db_path) as conn:
            prefs = get_prefs(conn, settings)
            prev_health = {
                r["source_name"]: r["status"]
                for r in conn.execute("SELECT source_name, status FROM source_health").fetchall()
            }
            source_stats = run_all_sources(conn, settings, prefs, today, now_iso)
            for st in source_stats:
                if st.get("status") == "degraded" and prev_health.get(st["source"]) != "degraded":
                    notify_sync_degraded(conn, settings, st["source"], st.get("message", ""))
            match_stats = recompute_adjustments(
                conn, today, float(prefs["min_savings_amount"]), now_iso
            )
            cleaned = cleanup_expired_files(conn, settings.uploads_dir, today)
            cleaned += cleanup_orphaned_uploads(conn, settings.uploads_dir, max_age_hours=24)
            alert_stats = dispatch_pending_alerts(conn, settings, today)
            update_status = check_for_updates(conn, settings, force=False)
            push_summary_webhook(conn, settings)
        return {
            "sources": source_stats,
            "matcher": match_stats,
            "files_cleaned": cleaned,
            "alerts": alert_stats,
            "update": update_status,
        }
    finally:
        _SYNC_LOCK.release()


async def scheduler_loop(settings: Settings, stop_event: asyncio.Event) -> None:
    """Periodically execute run_sync_cycle until stop_event is set."""
    if settings.sync_interval_minutes <= 0:
        logger.info("Background scheduler disabled (SYNC_INTERVAL_MINUTES=0).")
        return

    interval = max(60, settings.sync_interval_minutes * 60)
    # Short initial delay so startup stays instant
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=15)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        try:
            await asyncio.to_thread(run_sync_cycle, settings)
        except Exception:
            logger.exception("Scheduled sync cycle failed.")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except asyncio.TimeoutError:
            pass
