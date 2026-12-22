"""Read-only GitHub release checker (never downloads or executes code)."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from typing import Any

import httpx

from app import __version__
from app.config import Settings
from app.repositories import get_prefs

_CACHE_TTL_SECONDS = 24 * 3600
_USER_AGENT = f"CostcoAdjust/{__version__} (read-only update check)"


def parse_version_tuple(raw: str) -> tuple[int, ...]:
    """Convert tags like 'v0.3.3' or '0.10.1' into comparable integer tuples."""
    cleaned = raw.strip().lstrip("vV")
    nums = [int(n) for n in re.findall(r"\d+", cleaned)[:4]]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest: str, current: str = __version__) -> bool:
    lt = parse_version_tuple(latest)
    ct = parse_version_tuple(current)
    max_len = max(len(lt), len(ct))
    lt_pad = lt + (0,) * (max_len - len(lt))
    ct_pad = ct + (0,) * (max_len - len(ct))
    return lt_pad > ct_pad


def _load_cached(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = 'update_check_cache'"
    ).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row["value"])
        if isinstance(data, dict):
            return data
    except (json.JSONDecodeError, TypeError):
        return None
    return None


def _save_cached(conn: sqlite3.Connection, payload: dict[str, Any], now_iso: str) -> None:
    conn.execute(
        """
        INSERT INTO app_settings (key, value, updated_at)
        VALUES ('update_check_cache', ?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
        """,
        (json.dumps(payload), now_iso),
    )


def get_cached_update_status(conn: sqlite3.Connection, settings: Settings) -> dict[str, Any]:
    """Return cached update status without hitting the network during page loads."""
    prefs = get_prefs(conn, settings)
    base = {
        "enabled": bool(prefs.get("check_for_updates", True)),
        "current_version": __version__,
        "latest_version": __version__,
        "update_available": False,
        "release_url": f"https://github.com/{settings.github_repo}/releases",
        "checked_at": None,
        "message": "",
    }
    if not base["enabled"]:
        base["message"] = "Update checks disabled in Settings."
        return base

    cached = _load_cached(conn)
    if not cached:
        base["message"] = "Not checked yet."
        return base

    latest = str(cached.get("latest_version") or __version__)
    base.update(
        {
            "latest_version": latest,
            "update_available": is_newer_version(latest, __version__),
            "release_url": str(cached.get("release_url") or base["release_url"]),
            "checked_at": cached.get("checked_at"),
            "message": str(cached.get("message") or ""),
        }
    )
    return base


def check_for_updates(
    conn: sqlite3.Connection,
    settings: Settings,
    force: bool = False,
) -> dict[str, Any]:
    """Check GitHub Releases/tags (read-only, cached 24h) and persist status."""
    prefs = get_prefs(conn, settings)
    now_iso = settings.now_iso()
    if not prefs.get("check_for_updates", True):
        return get_cached_update_status(conn, settings)

    cached = _load_cached(conn)
    now_ts = int(time.time())
    if not force and cached and now_ts - int(cached.get("checked_ts") or 0) < _CACHE_TTL_SECONDS:
        return get_cached_update_status(conn, settings)

    repo = settings.github_repo.strip().strip("/")
    release_url = f"https://github.com/{repo}/releases"
    headers = {"User-Agent": _USER_AGENT, "Accept": "application/vnd.github+json"}

    latest = ""
    message = ""
    try:
        resp = httpx.get(
            f"https://api.github.com/repos/{repo}/releases/latest",
            headers=headers,
            timeout=8,
        )
        if resp.status_code == 200:
            data = resp.json()
            latest = str(data.get("tag_name") or "").strip().lstrip("vV")
            release_url = str(data.get("html_url") or release_url)
        elif resp.status_code == 404:
            # No published Release yet; fall back to newest git tag
            tresp = httpx.get(
                f"https://api.github.com/repos/{repo}/tags?per_page=10",
                headers=headers,
                timeout=8,
            )
            if tresp.status_code == 200:
                tags = tresp.json()
                if isinstance(tags, list) and tags:
                    best = max(
                        (str(t.get("name") or "") for t in tags if isinstance(t, dict)),
                        key=parse_version_tuple,
                    )
                    latest = best.strip().lstrip("vV")
                    release_url = f"https://github.com/{repo}/releases/tag/{best}"
        else:
            message = f"GitHub returned HTTP {resp.status_code}."
    except Exception as exc:
        message = f"Could not reach GitHub ({type(exc).__name__})."

    if not latest:
        result = {
            "latest_version": __version__,
            "release_url": release_url,
            "checked_at": now_iso,
            "checked_ts": now_ts,
            "message": message or "No release tags published yet.",
        }
        _save_cached(conn, result, now_iso)
        return get_cached_update_status(conn, settings)

    newer = is_newer_version(latest, __version__)
    msg = (
        f"Update available: v{latest} (you are on v{__version__})."
        if newer
        else f"Up to date (v{__version__})."
    )
    _save_cached(
        conn,
        {
            "latest_version": latest,
            "release_url": release_url,
            "checked_at": now_iso,
            "checked_ts": now_ts,
            "message": msg,
        },
        now_iso,
    )
    return get_cached_update_status(conn, settings)
