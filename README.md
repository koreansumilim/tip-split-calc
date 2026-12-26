# SplitNote — Tip & Bill Split Calculator (`tip-split-calc`)

- **Live**: https://koreansumilim.github.io/tip-split-calc/
- **Repo**: `koreansumilim/tip-split-calc` (GitHub Pages · main / root)
- **Built**: 2026-12-27 (English, desktop + mobile)

## Features

- **Bill amount (before tax)**, **Tax rate (%)**, **Tip %** presets (10 / 15 / 18 / 20 / 25 %) + custom percent
- **Tip on Pre-tax vs Post-tax** toggle (US tipping custom)
- **Split between 1–30 people** (stepper + number input, clamped)
- **Rounding**: None · Round each share up to the next whole dollar ($1) · Nearest $0.50 — shows the collected total and the difference vs the exact bill
- **Itemized split**: add people, add each person's items (name + amount); tax and tip are shared **in proportion to each person's subtotal**; add/remove person and item; each person's share card
- **Currency**: USD `$`, CAD `CA$`, GBP `£`, EUR `€`, AUD `A$`
- **Copy summary** for group chats (Quick split and Itemized split), Toast confirmation
- **localStorage autosave** — key `splitnote.v1.state`; everything stays in the browser
- Fonts: system fonts only (no CDN), single-file inline CSS/JS + shared `a2hs.js`

## Design

Lavender · peach · cream pastel "receipt note" look (`--lav #7b5cd6`, `--peach #ee8763`, `--butter #e9b949`, `--mint #3fa98f` on cream `#fbf6ef`) — receipt-style dashed ticket cards with side notches, tabbed Quick / Itemized panels, dark-mode overrides. Distinct from the other 43 web tools.

## Monetization / links

- **No coupon/Coupang banners.** No affiliate links.
- **Own product card**: `ShopWidget Pack ($12)` → https://standby76.gumroad.com/l/shop-widgets-pack (`target="_blank" rel="noopener"`).
- **GoatCounter**: `koreansumilim` private stats — standard tag once, right before `</body>`.
- **a2hs**: `a2hs.js` (byte-identical to `projects/shared/a2hs.js`), `manifest.webmanifest`, `icons/` (192 · 512 · apple-touch), `<div class="a2hs-slot" data-a2hs data-a2hs-lang="en"></div>`, `previews/og.png` (1200×630).
- **SEO**: title/description/canonical/OG/Twitter (`summary_large_image`), JSON-LD `WebApplication` + `FAQPage` (8 Q&A), `robots.txt`, `sitemap.xml` (lastmod 2026-12-27), `google-site-verification`.

## Files

- `index.html`, `favicon.svg`, `icons/`, `manifest.webmanifest`, `a2hs.js`, `previews/og.png`, `robots.txt`, `sitemap.xml`, `.nojekyll`
- `tests/verify_app.py` — local verification (`python3 tests/verify_app.py`)

## Disclaimer

For estimates only. Tipping customs, service charges and tax rules vary by country, city and restaurant — check your receipt.
