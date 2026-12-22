# Costco Adjust

A **free, local-first, self-hosted Costco 30-day price adjustment tracker** — built so you never miss a refund and never have to hand over your Costco login, pay monthly fees, or rely on fragile cloud services.

> **New here?** Read the living **[User Guide & Instruction Manual](docs/USER_GUIDE.md)** (also rendered right inside the app at **`/guide`**).

> **AI Transparency Notice:** This project was built with AI assistance (**Google Gemini**) because I'm not a professional coder myself. Everything runs locally on your own machine with zero telemetry, zero hidden accounts, and zero credentials stored. The full source code, tests (`pytest`), and documentation are open for anyone to audit, improve, or submit pull requests to!

---

## Why I Built This

I kept discovering Costco items I'd bought at full price were suddenly on sale within 30 days — like diapers, paper towels, and pantry staples — and missing out on easy price adjustments. I wanted something simple to help track receipts and alert me automatically:

- **Free forever** — no subscriptions, no paid scraping APIs, no cloud bills.
- **Local & private** — your receipts stay on your own computer/server, never uploaded to a third-party app.
- **Zero Costco password required** — no sketchy account logins or broken browser automation.
- **Easy for non-coders** — install once, bookmark on your phone, and check off refunds right at the returns desk.

---

## Screenshots *(100% synthetic demo data)*

![Adjustments Checklist (Desktop)](docs/screenshots/adjustments.png)

| Mobile PWA Checklist | Receipts Upload & Review | Deals & Source Health |
| :---: | :---: | :---: |
| ![Mobile Checklist](docs/screenshots/mobile.png) | ![Receipts View](docs/screenshots/receipts.png) | ![Deals View](docs/screenshots/deals.png) |

---

## How Is This Different From Other Costco Trackers?

| Feature | **Costco Adjust** | Paid / Cloud Tracking Apps | AWS / LLM API Scripts | Direct `costco.com` Scrapers |
| --- | --- | --- | --- | --- |
| **Cost** | **$0 / Free forever (MIT)** | Monthly fee / freemium | Cloud + AI token bills | Often needs paid proxies |
| **Privacy & Login** | **100% local SQLite**, no Costco login | Cloud servers / account required | Uploads receipts to cloud APIs | Often requires cookies/auth |
| **US Coupon Book Deals** | **Auto-scans official page scans locally** (free Tesseract OCR, cached once per book) | Varies | Often Canada-only or paid Vision API | Frequently breaks on bot blocks |
| **Multi-size items (*"Item numbers vary"*)** | **Matches exact #, 5-digit variant prefix, & brand keywords** (with scan link to verify) | Often exact SKU only | Varies | Usually misses them |
| **30-day lot tracking & `LIMIT N`** | **Yes** — tracks each receipt line separately, enforces `LIMIT N`, handles `TPD` checkout savings | Basic | Often collapses to `MIN(price)` | Price alerts only |
| **Phone-friendly check-off UI** | **Yes** — installable mobile PWA + lifetime savings history + CSV export | Mobile app | Email/CLI only | Discord/CLI only |
| **Home Assistant / `ntfy` alerts** | **Yes** — built-in generic webhooks & silent live dashboard updates | No | Email only | Usually Discord only |

---

## Features at a Glance

- **Automatic US Coupon Book & Weekly Deal Sync:** Downloads active full-resolution coupon-book scans once, runs **2× upscaled green-channel Tesseract OCR** (makes red `SAVE $10*` badges crisp), extracts `Item #` + `$ off` + `LIMIT N`, and caches every page in SQLite (`coupon_pages`) so future syncs take ~2 seconds.
- **Smart 3-tier matching:** **Exact item #** → **5-digit variant prefix** (`partial_item`) → **Brand keyword** for *"Item numbers vary."* ads (like Huggies & Pampers), each with a clear verification badge and direct **View Coupon Scan ↗** link.
- **Duplicate-proof receipt ingestion:** Screenshot/photo OCR, PDF text extraction (`pypdf` + `pdftotext`), Paste Text, Manual Entry, and Costco.com GraphQL JSON (`data.receiptsWithCounts.receipts` / legacy `data.receipts`, including `frenchItemDescription1` discounts). Automatically repairs common OCR digit typos (`OoBbIlSsGg → 0088115599`), merges `TPD/` checkout discounts, checks the printed **Subtotal**, and detects duplicate uploads via SHA-256 / barcode / date+warehouse+subtotal.
- **Storage-friendly privacy:** Configurable raw receipt file retention (`0` = delete after save, `45` = keep through 30-day window + 15-day buffer, `-1` = keep forever) plus automatic 24-hour cleanup of abandoned preview uploads.
- **Live `/guide` & Drift Tests:** The instruction manual ([docs/USER_GUIDE.md](docs/USER_GUIDE.md)) renders right inside the app at `/guide`, and `pytest` checks that it stays in sync with routes, settings, and version.
- **Optional extras (zero lock-in):** Home Assistant integration guide ([docs/home-assistant.md](docs/home-assistant.md)), `ntfy` push alerts, optional Vision AI API fallback, and optional HTTP Basic / API Key authentication (`APP_PASSWORD` / `API_KEY`).

---

## Quick Start: Download, Setup & Use

### Option 1: Docker Compose *(Recommended — OCR included automatically)*

```bash
git clone https://github.com/rmcf1/costco-adjust.git
cd costco-adjust
cp .env.example .env
docker compose up -d --build
```

Open **`http://localhost:8088`** (or `http://<your-server-ip>:8088` from your phone).

### Option 2: Local Python with `uv` *(No Docker required)*

```bash
git clone https://github.com/rmcf1/costco-adjust.git
cd costco-adjust

# Ubuntu / Debian OCR dependency (needed for screenshot & coupon-book OCR)
sudo apt update && sudo apt install -y tesseract-ocr tesseract-ocr-eng

uv venv .venv
uv pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8088
```

### First-Time Use (2 Minutes)

1. Open **`Settings`** → rename `#1001 My Home Warehouse` to your local Costco (and add any secondary warehouse you visit).
2. *(Optional)* In **`Settings`**, configure **`ntfy`** or a **Home Assistant webhook** and tap **Send Test Alert**.
3. Open **`Receipts`** → upload an uncropped Costco app screenshot/PDF (or paste text) → review the parsed items → tap **Save Receipt & Check Deals**.
4. Tap **`↻ Sync`** (or let the 6-hour scheduler run automatically) to scan the active Coupon Book and match items.
5. Add the web page to your phone's **Home Screen** so it opens like an app at the returns desk!

---

## Security & Privacy Defaults

- **No Costco password stored** anywhere in the app or database.
- **All data stays local** in `data/costco_adjust.db` and `data/uploads/` (both excluded by `.gitignore`).
- Optional **HTTP Basic Auth (`APP_PASSWORD`)** and **Bearer / `X-API-Key` (`API_KEY`)** — enable before exposing outside your home LAN or VPN/Tailscale.
- Strict upload allowlist (`.png`, `.jpg`, `.jpeg`, `.webp`, `.pdf`, `.txt`, `.json`), 15 MB limit, Pillow image verification, randomized UUID filenames, path-traversal protection, strict CSP (no inline scripts/handlers), parameterized SQL queries, and CSV formula-injection neutralization.

---

## Testing & Contributing

```bash
.venv/bin/pytest -v
```

GitHub Actions automatically runs `pytest -v` (including living-guide sync checks) on every push and PR.

Found a bug or want to improve parsing for your warehouse receipts? Please open an **Issue** (redact any personal info!) or submit a **Pull Request** — see [AGENTS.md](AGENTS.md) for the living-guide checklist.

### Known Honest Limitations & Roadmap

- **Tier 2 local warehouse `.97` clearance pricing:** Costco has no official public warehouse API, so Tier-1 focuses on reliable Coupon Book & Hot Buys scanning. Every card includes a one-tap **Copy Item #** chip to double-check live warehouse stock/price in the Costco app.
- [ ] Optional 1-click Costco.com browser extension feeding `POST /api/receipts/import`.
- [ ] Optional Tier-2 Same-Day *discount delta* check (comparing promo dollar-off instead of marked-up base prices).
- [ ] Staples Watchlist (alert when favorite items go on sale even outside the 30-day window).

## License

[MIT](LICENSE) — provided **AS IS**, without warranty of any kind. *(Not affiliated with or endorsed by Costco Wholesale Corporation.)*
