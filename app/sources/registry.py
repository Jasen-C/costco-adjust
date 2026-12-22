"""Source registry orchestrating enabled PriceSource adapters."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from app.config import Settings
from app.repositories import list_warehouses, update_source_health, upsert_price_observation
from app.sources.costco_insider import CouponFeedSource
from app.sources.warehouse_probe import WarehouseProbeSource


def run_all_sources(
    conn: sqlite3.Connection,
    settings: Settings,
    prefs: dict[str, Any],
    today: date,
    now_iso: str,
) -> list[dict[str, Any]]:
    warehouses = list_warehouses(conn)
    wh_codes = [w["code"] for w in warehouses]

    sources = [
        CouponFeedSource(
            feed_urls=settings.feed_url_list,
            enabled=bool(prefs.get("enable_coupon_feed_sync", True)),
        ),
        WarehouseProbeSource(warehouse_codes=wh_codes),
    ]

    summary: list[dict[str, Any]] = []
    for src in sources:
        if isinstance(src, CouponFeedSource):
            result = src.fetch_and_store(conn, today, now_iso)
            saved = conn.execute(
                "SELECT COUNT(*) FROM price_observations WHERE source IN ('coupon_book', 'hot_buys')"
            ).fetchone()[0]
        else:
            result = src.fetch(today)
            saved = 0
            for deal in result.deals:
                try:
                    upsert_price_observation(conn, deal, now_iso)
                    saved += 1
                except ValueError:
                    continue

        update_source_health(
            conn,
            source_name=result.source_name,
            status=result.status,
            message=result.message,
            items_found=saved,
            now_iso=now_iso,
            is_ok=(result.status == "ok"),
        )
        summary.append(
            {
                "source": result.source_name,
                "status": result.status,
                "items_saved": saved,
                "message": result.message,
            }
        )

    # Refresh manual_deals count for visibility
    manual_count = conn.execute(
        "SELECT COUNT(*) FROM price_observations WHERE source IN ('manual', 'coupon_book', 'hot_buys', 'import')"
    ).fetchone()[0]
    update_source_health(
        conn,
        source_name="manual_deals",
        status="ok",
        message="Ready for CSV, JSON, or pasted deals",
        items_found=manual_count,
        now_iso=now_iso,
        is_ok=True,
    )
    return summary
