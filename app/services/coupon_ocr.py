"""Automated local OCR extraction for Costco Coupon Book & Hot Buys page scans.

Uses Tesseract TSV bounding boxes + upscaled green-channel preprocessing so red
"SAVE $10*" badges and small "Item 1234567" labels read accurately with zero
external APIs. Caches every scanned page in SQLite (`coupon_pages`) so each
monthly coupon book is downloaded and OCR'd only once.
"""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

_USER_AGENT = "CostcoAdjust/0.2 (self-hosted personal price-adjustment tracker)"

# Handles "Dec. 21, 2026 - Jan. 18, 2027" (with periods/dashes)
_FOOTER_RANGE_RE = re.compile(
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})"
    r"\s*(?:-|–|—|to|through)\s*"
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})",
    re.IGNORECASE,
)

_ITEM_NUM_RE = re.compile(r"\b(\d{6,7})\b")
_SAVE_AMOUNT_RE = re.compile(r"^\$?(\d{1,4}(?:\.\d{2})?)[*?]?\s*$")
_WP_SIZE_SUFFIX_RE = re.compile(r"-\d+x\d+(?=\.(?:jpe?g|png|webp)$)", re.IGNORECASE)

# Generic words ignored when matching multi-size coupon boxes ("Item numbers vary")
STOPWORDS = {
    "about", "additional", "after", "available", "business", "center", "centers",
    "choose", "clean", "complete", "costco", "costcoinsider", "count", "cream",
    "daily", "deals", "delivery", "extra", "fresh", "great", "including", "instant",
    "item", "items", "kirkland", "limit", "location", "locations", "member", "more",
    "natural", "numbers", "online", "organic", "other", "pack", "package", "plus",
    "price", "prices", "pricing", "product", "regular", "replacement", "save",
    "savings", "selection", "signature", "size", "sizes", "store", "total", "ultra",
    "valid", "varies", "vary", "value", "warehouse", "while", "with", "your",
    "fruit", "water", "milk", "coffee", "paper", "towels", "wipes", "snack",
    "protein", "powder", "shake", "shakes", "drink", "drinks", "vitamin", "vitamins",
    "series", "super", "white", "black", "green", "smart", "style", "classic",
    "original", "minis", "large", "small", "medium", "jumbo", "multi", "flavor",
    "flavored", "blend", "brand", "foods", "goods", "home", "care", "body", "skin",
    "baby", "kids", "mens", "womens", "youth", "adult", "active", "power", "fresh",
    "light", "heavy", "soft", "strong", "clean", "advanced", "professional",
    "assorted", "variety", "colors", "color", "cotton", "stretch", "women", "men",
}


@dataclass
class OcrWord:
    text: str
    left: int
    top: int
    width: int
    height: int

    @property
    def cx(self) -> int:
        return self.left + self.width // 2

    @property
    def cy(self) -> int:
        return self.top + self.height // 2


@dataclass
class ExtractedCouponCard:
    discount_amount: float
    title: str
    item_numbers: list[str]
    variable_items: bool
    keywords: list[str]
    promo_start: str
    promo_end: str
    page_url: str
    quantity_limit: int | None = None


def _parse_abbrev_date(raw: str) -> str | None:
    cleaned = raw.strip().replace(".", "").replace(",", "")
    cleaned = re.sub(r"\bSept\b", "Sep", cleaned, flags=re.IGNORECASE)
    for fmt in ("%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def extract_coupon_date_range(text: str, fallback_start: str, fallback_end: str) -> tuple[str, str]:
    m = _FOOTER_RANGE_RE.search(text)
    if m:
        s = _parse_abbrev_date(m.group(1))
        e = _parse_abbrev_date(m.group(2))
        if s and e:
            return s, e
    return fallback_start, fallback_end


def discover_coupon_page_images(post_html: str, post_url: str) -> list[str]:
    """Extract unique full-resolution coupon-book scan URLs from a post page."""
    soup = BeautifulSoup(post_html, "html.parser")
    slug_hint = post_url.rstrip("/").split("/")[-1].lower()
    # Build keyword tokens like ["january", "2027"] or ["december", "7th", "2026"]
    tokens = [t for t in slug_hint.split("-") if t not in {"costco", "coupon", "book", "coupons", "the", "a"}]

    urls: list[str] = []
    for img in soup.find_all("img"):
        src = (img.get("src") or img.get("data-src") or "").strip()
        if not src or "/wp-content/uploads/" not in src:
            continue
        if not re.search(r"\.(?:jpe?g|png|webp)$", src, re.IGNORECASE):
            continue
        fname_l = src.split("/")[-1].lower()
        # Require at least 2 slug tokens (e.g., "january" and "2027") so site logos/ads are excluded
        if tokens and sum(1 for tok in tokens if tok in fname_l) < min(2, len(tokens)):
            continue
        if any(skip in fname_l for skip in ("logo", "banner", "avatar", "icon")):
            continue
        full_url = _WP_SIZE_SUFFIX_RE.sub("", src)
        if full_url not in urls:
            urls.append(full_url)
    return urls


def _ocr_image_to_words(image_bytes: bytes) -> tuple[list[OcrWord], str, int, int]:
    """Preprocess via upscaled green channel (makes red SAVE badges crisp) and run Tesseract TSV."""
    if not shutil.which("tesseract"):
        return [], "", 0, 0

    with Image.open(BytesIO(image_bytes)) as raw_img:
        rgb = raw_img.convert("RGB")
        _, green, _ = rgb.split()
        upscaled = ImageOps.autocontrast(green).resize(
            (rgb.width * 2, rgb.height * 2), Image.Resampling.LANCZOS
        )
        width, height = upscaled.size
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            upscaled.save(tf.name)
            tmp_path = Path(tf.name)

    try:
        proc = subprocess.run(
            ["tesseract", str(tmp_path), "stdout", "--psm", "11", "tsv"],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if proc.returncode != 0:
            return [], "", width, height
    finally:
        tmp_path.unlink(missing_ok=True)

    words: list[OcrWord] = []
    lines_out: list[str] = []
    for row in proc.stdout.splitlines()[1:]:
        parts = row.split("\t")
        if len(parts) < 12:
            continue
        text = parts[11].strip()
        if not text:
            continue
        try:
            conf = float(parts[10])
            left, top, w, h = int(parts[6]), int(parts[7]), int(parts[8]), int(parts[9])
        except ValueError:
            continue
        if conf < 20:
            continue
        words.append(OcrWord(text=text, left=left, top=top, width=w, height=h))
        lines_out.append(text)
    return words, " ".join(lines_out), width, height


def _extract_amount(token: str) -> float | None:
    cleaned = token.strip().lstrip("Ss").rstrip("*?.,;:)")
    if cleaned.startswith("$"):
        cleaned = cleaned[1:]
    # Normalize common OCR misread of $10 -> 10 when paired immediately after SAVE
    m = _SAVE_AMOUNT_RE.match(cleaned)
    if not m:
        return None
    val = float(m.group(1))
    if 0.50 <= val <= 2500.0:
        return round(val, 2)
    return None


def extract_brand_keywords(text: str) -> list[str]:
    """Extract distinctive brand/product keywords for variable-SKU coupon cards."""
    cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", text.lower())
    seen: list[str] = []
    for tok in cleaned.split():
        if len(tok) < 5 or tok.isdigit() or tok in STOPWORDS:
            continue
        if tok not in seen:
            seen.append(tok)
    return seen[:6]


def parse_coupon_page_cards(
    words: list[OcrWord],
    full_text: str,
    width: int,
    height: int,
    page_url: str,
    fallback_start: str,
    fallback_end: str,
) -> list[ExtractedCouponCard]:
    """Spatially group each `SAVE $XX` badge with its product title and item numbers."""
    if not words or width <= 0 or height <= 0:
        return []

    promo_start, promo_end = extract_coupon_date_range(full_text, fallback_start, fallback_end)

    # Locate every "SAVE <amount>" badge on the page
    badges: list[tuple[int, int, float]] = []
    for i, w in enumerate(words):
        if w.text.upper().rstrip(":") != "SAVE":
            continue
        # Look at next 1-3 words close horizontally to the right of SAVE
        best_amt: float | None = None
        for nxt in words[i + 1 : i + 4]:
            if abs(nxt.cy - w.cy) > max(40, int(height * 0.03)):
                continue
            if nxt.left < w.left - 10 or nxt.left - (w.left + w.width) > int(width * 0.14):
                continue
            if nxt.text.startswith("$") or re.match(r"^[S$]?\d", nxt.text):
                amt = _extract_amount(nxt.text)
                if amt is not None:
                    best_amt = amt
                    break
        if best_amt is not None:
            badges.append((w.left, w.top, best_amt))

    if not badges:
        return []

    cards: list[ExtractedCouponCard] = []
    col_width = max(int(width * 0.34), 300)
    card_height = max(int(height * 0.28), 320)

    for bx, by, amt in badges:
        # Collect words inside the box right below & slightly beside this SAVE badge
        box_right = bx + col_width
        box_bottom = by + card_height

        # Clamp bottom/right if another badge sits cleanly below/beside this one
        for ox, oy, _ in badges:
            if (ox, oy) == (bx, by):
                continue
            if abs(ox - bx) < int(width * 0.16) and by + 40 < oy < box_bottom:
                box_bottom = oy - 10
            if abs(oy - by) < int(height * 0.08) and bx + 40 < ox < box_right:
                box_right = ox - 10

        zone = [
            w
            for w in words
            if (bx - 30) <= w.left <= box_right and (by + 20) <= w.top <= box_bottom
        ]
        if not zone:
            continue
        zone.sort(key=lambda w: (w.top // 28, w.left))
        zone_text = " ".join(w.text for w in zone)

        # Clean title: take readable words prior to "Item" / "LIMIT" / "Warehouse"
        cutoff = re.split(r"\b(?:Item|Items|LIMIT|Warehouse|Sizes|Selection)\b", zone_text, maxsplit=1, flags=re.I)[0]
        title = re.sub(r"\s+", " ", cutoff).strip(" -*.,:|®™")
        title = re.sub(r"^(?:SAVE|Online|\+Online|Business|Center|\+Business)\s+", "", title, flags=re.I).strip()
        if len(title) > 90:
            title = title[:90].rsplit(" ", 1)[0]

        # Extract 6-7 digit item numbers strictly attached to "Item ..." inside this card
        item_nums: list[str] = []
        for m in re.finditer(r"\bItem(?:s|\s*#)?\s*:?\s*([\d,\s/]{6,40})", zone_text, re.IGNORECASE):
            for num in _ITEM_NUM_RE.findall(m.group(1)):
                if num not in item_nums:
                    item_nums.append(num)
        variable_items = bool(re.search(r"item\s+numbers?\s+vary", zone_text, re.IGNORECASE))
        keywords = extract_brand_keywords(title or zone_text)
        qty_limit: int | None = None
        lm = re.search(r"\bLIMIT\s+(\d{1,2})\b", zone_text, re.IGNORECASE)
        if lm:
            val = int(lm.group(1))
            if 1 <= val <= 50:
                qty_limit = val

        if not item_nums and not variable_items and not keywords:
            continue

        cards.append(
            ExtractedCouponCard(
                discount_amount=amt,
                title=title or (f"Item {item_nums[0]}" if item_nums else "Coupon Book Deal"),
                item_numbers=item_nums,
                variable_items=variable_items or not item_nums,
                keywords=keywords,
                promo_start=promo_start,
                promo_end=promo_end,
                page_url=page_url,
                quantity_limit=qty_limit,
            )
        )

    return cards


def scan_coupon_book_post(
    conn: sqlite3.Connection,
    post_url: str,
    post_title: str,
    source: str,
    fallback_start: str,
    fallback_end: str,
    today: date,
    now_iso: str,
    max_pages_per_post: int = 24,
) -> tuple[list[ExtractedCouponCard], int, int]:
    """Download and OCR any uncached pages of a Coupon Book post.

    Returns (extracted_cards, newly_scanned_pages, cached_pages_skipped).
    """
    if not shutil.which("tesseract"):
        return [], 0, 0

    try:
        resp = httpx.get(post_url, headers={"User-Agent": _USER_AGENT}, timeout=15, follow_redirects=True)
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("Coupon post fetch failed for %s: %s", post_url, exc)
        return [], 0, 0

    page_urls = discover_coupon_page_images(resp.text, post_url)[:max_pages_per_post]
    if not page_urls:
        return [], 0, 0

    cached_rows = {
        r["page_url"]
        for r in conn.execute("SELECT page_url FROM coupon_pages WHERE post_url = ?", (post_url,)).fetchall()
    }

    cards_out: list[ExtractedCouponCard] = []
    newly_scanned = 0
    skipped = 0

    for idx, page_url in enumerate(page_urls):
        if page_url in cached_rows:
            skipped += 1
            continue
        try:
            ri = httpx.get(page_url, headers={"User-Agent": _USER_AGENT}, timeout=20, follow_redirects=True)
            if ri.status_code != 200 or not ri.content:
                continue
            words, full_text, w, h = _ocr_image_to_words(ri.content)
            p_start, p_end = extract_coupon_date_range(full_text, fallback_start, fallback_end)
            page_cards = parse_coupon_page_cards(
                words, full_text, w, h, page_url, p_start, p_end
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO coupon_pages (
                    post_url, post_title, page_url, promo_start, promo_end,
                    source, ocr_text, deals_extracted, scanned_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    post_url,
                    post_title[:200],
                    page_url,
                    p_start,
                    p_end,
                    source,
                    full_text[:20000],
                    len(page_cards),
                    now_iso,
                ),
            )
            conn.commit()
            cards_out.extend(page_cards)
            newly_scanned += 1
            if idx + 1 < len(page_urls):
                time.sleep(0.2)
        except Exception as exc:
            logger.warning("Coupon page OCR failed for %s: %s", page_url, exc)
            continue

    return cards_out, newly_scanned, skipped
