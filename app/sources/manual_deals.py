"""Parse pasted Coupon Book / Hot Buys text or CSV rows into DealCreateRequest items."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta

from app.models import DealCreateRequest, normalize_item_number

# Matches header date ranges like "December 21, 2026 - January 18, 2027" or "12/21/2026 - 01/18/2027"
_RANGE_NUM_RE = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})\s*(?:-|–|—|to|through)\s*(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
_RANGE_WORD_RE = re.compile(
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})\s*(?:-|–|—|to|through)\s*((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)

# Line examples:
#   1234567 Huggies Plus Diapers - $10.00 off
#   #1234567 Huggies Plus Diapers $39.99
#   1234567, Huggies Plus Diapers, 10 off
_DEAL_OFF_RE = re.compile(
    r"^\s*#?(?P<item>\d{5,8})\b[\s,:\-–|]+(?P<name>[^$\n]*?)\s*(?:[-–:|,]|\s)+\$?(?P<amt>\d{1,5}(?:\.\d{1,2})?)\s*OFF\b",
    re.IGNORECASE,
)
_DEAL_PRICE_RE = re.compile(
    r"^\s*#?(?P<item>\d{5,8})\b[\s,:\-–|]+(?P<name>[^$\n]*?)\s*(?:[-–:|,]|\s)+\$(?P<price>\d{1,5}\.\d{2})\b",
    re.IGNORECASE,
)


def _parse_any_date(raw: str) -> str | None:
    s = raw.strip().replace(",", "")
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def detect_date_range(text: str, today: date) -> tuple[str, str]:
    m = _RANGE_NUM_RE.search(text)
    if m:
        s, e = _parse_any_date(m.group(1)), _parse_any_date(m.group(2))
        if s and e:
            return s, e
    mw = _RANGE_WORD_RE.search(text)
    if mw:
        s, e = _parse_any_date(mw.group(1)), _parse_any_date(mw.group(2))
        if s and e:
            return s, e
    return today.isoformat(), (today + timedelta(days=28)).isoformat()


def parse_deals_text(
    text: str,
    today: date,
    source: str = "coupon_book",
    promo_start: str | None = None,
    promo_end: str | None = None,
    warehouse_code: str | None = None,
) -> tuple[list[DealCreateRequest], list[str]]:
    """Parse structured deals from CSV or free-form pasted coupon-book lines."""
    detected_start, detected_end = detect_date_range(text, today)
    start_dt = promo_start or detected_start
    end_dt = promo_end or detected_end

    deals: list[DealCreateRequest] = []
    warnings: list[str] = []

    stripped = text.strip()
    if not stripped:
        return deals, ["No deal text provided."]

    # Try CSV mode if header row contains item_number
    first_line = stripped.splitlines()[0].lower()
    if "item_number" in first_line and "," in first_line:
        reader = csv.DictReader(io.StringIO(stripped))
        for idx, row in enumerate(reader, start=2):
            item_num = normalize_item_number(row.get("item_number", ""))
            if len(item_num) < 4:
                warnings.append(f"Row {idx}: skipped invalid item_number.")
                continue
            raw_off = (row.get("discount_amount") or "").strip().lstrip("$")
            raw_price = (row.get("promo_price") or "").strip().lstrip("$")
            if raw_off:
                promo_type = "amount_off"
                disc_val = float(raw_off)
                price_val = None
            elif raw_price:
                promo_type = "fixed_price"
                disc_val = None
                price_val = float(raw_price)
            else:
                warnings.append(f"Row {idx}: missing discount_amount or promo_price.")
                continue
            deals.append(
                DealCreateRequest(
                    item_number=item_num,
                    item_name=(row.get("item_name") or "").strip(),
                    warehouse_code=(row.get("warehouse_code") or warehouse_code or None),
                    source=(row.get("source") or source).strip(),
                    promo_type=promo_type,
                    promo_price=price_val,
                    discount_amount=disc_val,
                    promo_start=(row.get("promo_start") or start_dt).strip(),
                    promo_end=(row.get("promo_end") or end_dt).strip() or None,
                    notes=(row.get("notes") or "").strip(),
                )
            )
        return deals, warnings

    for line in stripped.splitlines():
        line_clean = line.strip()
        if not line_clean or line_clean.startswith("# ") or line_clean.startswith("//"):
            continue

        mo = _DEAL_OFF_RE.match(line_clean)
        if mo:
            amt = float(mo.group("amt"))
            if amt > 0:
                deals.append(
                    DealCreateRequest(
                        item_number=mo.group("item"),
                        item_name=mo.group("name").strip(" -–:|,"),
                        warehouse_code=warehouse_code,
                        source=source,
                        promo_type="amount_off",
                        discount_amount=round(amt, 2),
                        promo_start=start_dt,
                        promo_end=end_dt,
                    )
                )
            continue

        mp = _DEAL_PRICE_RE.match(line_clean)
        if mp:
            price = float(mp.group("price"))
            deals.append(
                DealCreateRequest(
                    item_number=mp.group("item"),
                    item_name=mp.group("name").strip(" -–:|,"),
                    warehouse_code=warehouse_code,
                    source=source,
                    promo_type="fixed_price",
                    promo_price=round(price, 2),
                    promo_start=start_dt,
                    promo_end=end_dt,
                )
            )

    if not deals:
        warnings.append(
            "No deals recognized. Try one per line like: '1234567 Huggies Plus Diapers - $10 off' or '1234567 Huggies Plus Diapers - $39.99'."
        )
    return deals, warnings
