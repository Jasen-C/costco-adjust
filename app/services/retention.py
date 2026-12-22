"""Safe raw receipt file retention cleanup."""

from __future__ import annotations

import sqlite3
import time
from datetime import date
from pathlib import Path


def safe_resolve_upload(uploads_dir: Path, filename: str) -> Path | None:
    """Resolve an uploaded filename strictly inside uploads_dir."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    root = uploads_dir.resolve()
    target = (root / filename).resolve()
    try:
        if not target.is_relative_to(root):
            return None
    except ValueError:
        return None
    return target


def remove_uploaded_file(uploads_dir: Path, filename: str) -> bool:
    target = safe_resolve_upload(uploads_dir, filename)
    if target is None or not target.exists() or not target.is_file():
        return False
    target.unlink(missing_ok=True)
    return True


def cleanup_expired_files(
    conn: sqlite3.Connection,
    uploads_dir: Path,
    today: date,
) -> int:
    """Delete raw uploaded files past raw_file_expires_at."""
    rows = conn.execute(
        """
        SELECT id, stored_filename FROM receipts
        WHERE stored_filename != ''
          AND raw_file_expires_at IS NOT NULL
          AND raw_file_expires_at <= ?
        """,
        (today.isoformat(),),
    ).fetchall()

    removed = 0
    for row in rows:
        remove_uploaded_file(uploads_dir, row["stored_filename"])
        conn.execute(
            "UPDATE receipts SET stored_filename = '', raw_file_expires_at = NULL WHERE id = ?",
            (row["id"],),
        )
        removed += 1
    return removed


def cleanup_orphaned_uploads(
    conn: sqlite3.Connection,
    uploads_dir: Path,
    max_age_hours: int = 24,
) -> int:
    """Delete unreferenced preview uploads older than max_age_hours."""
    if not uploads_dir.exists():
        return 0
    referenced = {
        row["stored_filename"]
        for row in conn.execute("SELECT stored_filename FROM receipts WHERE stored_filename != ''").fetchall()
    }
    cutoff = time.time() - (max_age_hours * 3600)
    removed = 0
    for entry in uploads_dir.iterdir():
        if not entry.is_file() or entry.name == ".gitkeep" or entry.name in referenced:
            continue
        try:
            if entry.stat().st_mtime <= cutoff:
                entry.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed
