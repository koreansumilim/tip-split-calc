#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SplitNote — Tip & Bill Split Calculator (tip-split-calc) 로컬 검증

실행 (프로젝트 루트 기준):
    python3 tests/verify_app.py

검증 항목
  1) 정적 검사 — 메타(canonical·og:url·og:image·google-site-verification·robots) · GoatCounter 1회 ·
     placeholder 0건 · 외부 리소스 0건 · 자사 상품 카드(ShopWidget Pack $12) · 제휴/광고 0 ·
     JSON-LD(WebApplication + FAQPage 8문항) · a2hs 자산 · robots.txt · sitemap.xml
  2) 계산 정확성 — 파이썬 독립 레퍼런스 구현으로 quick split·itemized split 대조
  3) Playwright — 팁 프리셋/직접 입력 · pre/post-tax · rounding 3종 · people 1~30 · 통화 5종 ·
     itemized(사람별 항목·비율 배분·추가/삭제) · localStorage · 복사 ·
     반응형(1280·390·320) 가로 넘침 0 · 콘솔/페이지 오류 0 · 실패 요청 0 · 외부 요청 GoatCounter 외 0 ·
     스크린샷 tests/preview_desktop.png · tests/preview_mobile.png
"""
import functools
import io
import json
import os
import re
import socket
import threading
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPORT_PATH = os.path.join(HERE, "report.json")
URL = "https://koreansumilim.github.io/tip-split-calc/"
VERIFY_CODE = "mgAqCzNkf-Hafx-MFRhesnmiX5JUXHTx2pTtI01GIb0"
GC_SRC = "//gc.zgo.at/count.js"
GC_DATA = "https://koreansumilim.goatcounter.com/count"
STORAGE_KEY = "splitnote.v1.state"
SHOPWIDGET = "https://standby76.gumroad.com/l/shop-widgets-pack"

BUNDLED_LIBS = "/workspace/.local/chromium-deps/root/usr/lib/x86_64-linux-gnu"
if os.path.isdir(BUNDLED_LIBS):
    cur = os.environ.get("LD_LIBRARY_PATH", "")
    if BUNDLED_LIBS not in cur:
        os.environ["LD_LIBRARY_PATH"] = BUNDLED_LIBS + (":" + cur if cur else "")

from playwright.sync_api import sync_playwright  # noqa: E402

results = []
metrics = {}


def check(cid, name, cond, detail=""):
    ok = bool(cond)
    results.append({"id": cid, "name": name, "ok": ok, "detail": str(detail)[:500]})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} — {name}" + (f" :: {detail}" if detail else ""))
    return ok


# ============================================================================
# 파이썬 독립 레퍼런스 구현 — 페이지 JS 와 같은 정의를 독립적으로 다시 쓴 것
# ============================================================================
SYM = {"USD": "$", "CAD": "CA$", "GBP": "£", "EUR": "€", "AUD": "A$"}


def r2(n):
    # JS: Math.round((n + Number.EPSILON) * 100) / 100  (half-up)
    import math
    return math.floor((n + 2.220446049250313e-16) * 100 + 0.5) / 100


def money(n, cur="USD"):
    s = f"{abs(float(n)):,.2f}"
    return SYM[cur] + s


def apply_rounding(raw, mode):
    import math
    if mode == "up1":
        return math.ceil(raw - 1e-9)
    if mode == "half":
        return math.floor(raw * 2 + 0.5) / 2
    return r2(raw)


def ref_quick(bill=100.0, tax_rate=8.25, tip_pct=18.0, tip_on="pre", people=4, rounding="none"):
    tax = r2(bill * tax_rate / 100)
    base = r2(bill + tax) if tip_on == "post" else bill
    tip = r2(base * tip_pct / 100)
    total = r2(bill + tax + tip)
    raw = total / people
    per = apply_rounding(raw, rounding)
    collected = r2(per * people)
    return {"tax": tax, "tip": tip, "total": total, "raw": raw, "per": per,
            "collected": collected, "diff": r2(collected - total)}


def ref_item(people_items, tax_rate=8.25, tip_pct=18.0, tip_on="pre", rounding="none"):
    sub = r2(sum(sum(it[1] for it in p) for p in people_items))
    tax = r2(sub * tax_rate / 100)
    base = r2(sub + tax) if tip_on == "post" else sub
    tip = r2(base * tip_pct / 100)
    total = r2(sub + tax + tip)
    n = len(people_items)
    shares = []
    for p in people_items:
        ps = r2(sum(it[1] for it in p))
        share = ps / sub if sub > 0 else 1 / n
        p_tax = r2(tax * share)
        p_tip = r2(tip * share)
        raw = r2(ps + p_tax + p_tip)
        shares.append({"sub": ps, "tax": p_tax, "tip": p_tip, "raw": raw, "rounded": apply_rounding(raw, rounding)})
    collected = r2(sum(s["rounded"] for s in shares))
    return {"sub": sub, "tax": tax, "tip": tip, "total": total, "shares": shares,
            "collected": collected, "diff": r2(collected - total)}


# ============================================================================
# 로컬 HTTP 서버
# ============================================================================
class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_server():
    port = free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), functools.partial(QuietHandler, directory=ROOT))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{port}"


class Tracker:
    def __init__(self, base):
        self.base = base
        self.console_errors = []
        self.page_errors = []
        self.failed_requests = []
        self.external_requests = []
        self.gc_requests = []
        self.requests = []

    def attach(self, page, label=""):
        page.on("console", lambda m: self.console_errors.append(f"{label}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: self.page_errors.append(f"{label}: {e}"))
        page.on("requestfailed", lambda r: None if ("goatcounter" in r.url or "gc.zgo.at" in r.url)
                else self.failed_requests.append(f"{label}: {r.url}"))

        def on_req(r):
            url = r.url
            self.requests.append(url)
            if "goatcounter" in url or "gc.zgo.at" in url:
                self.gc_requests.append(f"{label}: {url}")
                return
            if not (url.startswith(self.base) or url.startswith("data:") or url.startswith("blob:")):
                self.external_requests.append(f"{label}: {url}")
        page.on("request", on_req)


def txt(pg, sel):
    return pg.inner_text(sel).replace("\n", "").replace(" ", "").strip()


def fill(pg, sel, val):
    pg.fill(sel, str(val))
    pg.wait_for_timeout(60)


def run():
    httpd, base = start_server()
    tracker = Tracker(base)
    try:
        # ================= 정적 검사 =================
        with io.open(os.path.join(ROOT, "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        with urllib.request.urlopen(base + "/index.html", timeout=10) as r:
            check("http_index", "로컬 index.html HTTP 200", r.status == 200 and len(html) > 30000, len(html))

        check("title", "title: Tip Calculator & Bill Split … SplitNote",
              "<title>Tip Calculator &amp; Bill Split — Tip on Pre-Tax or Post-Tax, Rounding | SplitNote</title>" in html)
        check("meta_desc_kw", "description·keywords에 핵심 키워드(tip calculator·bill split·pre-tax or post-tax·rounding)",
              all(k in html for k in ["tip calculator", "bill split calculator", "tip on pre-tax or post-tax",
                                      "itemized bill split", "SplitNote"]))
        check("canonical", "canonical = 배포 URL (1개)", html.count('rel="canonical"') == 1
              and f'<link rel="canonical" href="{URL}">' in html)
        check("og_url", "og:url · og:image(previews/og.png) = 배포 URL",
              f'<meta property="og:url" content="{URL}">' in html
              and f'<meta property="og:image" content="{URL}previews/og.png">' in html
              and 'name="twitter:card" content="summary_large_image"' in html)
        check("google_verify", "google-site-verification 메타 = GSC 실제 값",
              html.count('name="google-site-verification"') == 1 and f'content="{VERIFY_CODE}"' in html)
        check("robots_meta", "robots index,follow · lang=en", '<meta name="robots" content="index, follow">' in html
              and '<html lang="en">' in html)
        check("goatcounter_once", "GoatCounter 표준 태그 1회 (koreansumilim) · </body> 직전",
              html.count("data-goatcounter=") == 1
              and f'<script data-goatcounter="{GC_DATA}" async src="{GC_SRC}"></script>\n</body>' in html)
        check("no_placeholders", "placeholder 문구 0건 (TODO·광고 자리·XXXXXX)",
              all(x not in html for x in ["TODO", "광고 자리", "XXXXXX", "seoullocallab.goatcounter"]))
        html_no_gc = html.replace(f'<script data-goatcounter="{GC_DATA}" async src="{GC_SRC}"></script>', '')
        html_no_gc = html_no_gc.replace(f'<link rel="canonical" href="{URL}">', '')
        html_no_gc = html_no_gc.replace(f'<meta property="og:image" content="{URL}previews/og.png">', '')
        html_no_gc = html_no_gc.replace(f'<meta name="twitter:image" content="{URL}previews/og.png">', '')
        check("no_external_resources", "외부 CSS/JS/폰트/이미지 요청 0 (GoatCounter 예외)",
              not re.search(r'<(?:link|script|img)[^>]+(?:href|src)="(?:https?:)?//', html_no_gc)
              and "fonts.googleapis" not in html and "cdn." not in html)
        anchors = re.findall(r'<a [^>]*href="(http[^"]*)"', html)
        check("only_shopwidget_anchor", "외부 링크는 자사 상품 카드(ShopWidget Pack) 1개만", anchors == [SHOPWIDGET], anchors)
        check("shopwidget_card", "자사 상품 카드: ShopWidget Pack · $12 · target=_blank rel=noopener",
              'id="shopwidget-card"' in html and "ShopWidget Pack" in html and "$12" in html
              and f'href="{SHOPWIDGET}" target="_blank" rel="noopener"' in html)
        check("no_coupang_affiliate_ads", "쿠팡·제휴(EverBee/vidIQ)·AdSense 없음",
              all(k not in html.lower() for k in ["coupang", "everbee", "vidiq", "adsense", "googlesyndication"]))
        check("disclaimer", "면책 문구: For estimates only · 관행·세금은 지역마다 다름",
              "For estimates only." in html and "Tipping customs, service charges and tax rules vary" in html)
        check("privacy_note", "개인정보 안내: 브라우저에만 저장 · no account · nothing uploaded",
              "stay in this browser only" in html and "no account" in html)
        check("storage_key", "localStorage 키 splitnote.v1.state 사용",
              f"var KEY = '{STORAGE_KEY}';" in html and "localStorage.getItem(KEY)" in html)
        check("features_present", "핵심 기능 마크업: bill · tax-rate · tip chips(10/15/18/20/25) · custom · pre/post · 1–30 · rounding 3종 · currency 5종",
              all(k in html for k in ['id="bill"', 'id="tax-rate"', 'data-tip="10"', 'data-tip="15"', 'data-tip="18"',
                                      'data-tip="20"', 'data-tip="25"', 'data-tip="custom"', 'data-tipon="pre"',
                                      'data-tipon="post"', 'min="1" max="30"', 'value="up1"', 'value="half"',
                                      'value="USD"', 'value="CAD"', 'value="GBP"', 'value="EUR"', 'value="AUD"']))
        check("jsonld_webapp", "JSON-LD WebApplication (featureList 포함)",
              '"@type": "WebApplication"' in html and "Tip on pre-tax or post-tax toggle" in html)
        m = re.search(r'<script type="application/ld\+json" id="faqJsonLd">(.*?)</script>', html, re.S)
        faq = json.loads(m.group(1)) if m else {}
        qs = faq.get("mainEntity", [])
        check("jsonld_faq", "JSON-LD FAQPage 8문항(Question/Answer)",
              faq.get("@type") == "FAQPage" and len(qs) == 8
              and all(q.get("@type") == "Question" and q.get("acceptedAnswer", {}).get("@type") == "Answer" for q in qs),
              len(qs))
        check("a2hs_markup", "a2hs 슬롯(en) · a2hs.js 로드 · manifest/apple-touch-link",
              'class="a2hs-slot" data-a2hs data-a2hs-lang="en"' in html and '<script src="a2hs.js"></script>' in html
              and '<link rel="manifest" href="manifest.webmanifest">' in html
              and '<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">' in html)
        check("a2hs_shared_bytes", "a2hs.js = projects/shared/a2hs.js 와 바이트 동일",
              open(os.path.join(ROOT, "a2hs.js"), "rb").read() == open("/workspace/projects/shared/a2hs.js", "rb").read())
        check("assets_exist", "favicon.svg · icons 3종 · manifest · previews/og.png 존재",
              all(os.path.isfile(os.path.join(ROOT, p)) for p in
                  ["favicon.svg", "icons/icon-192.png", "icons/icon-512.png", "icons/apple-touch-icon.png",
                   "manifest.webmanifest", "previews/og.png"]))
        with urllib.request.urlopen(base + "/manifest.webmanifest", timeout=10) as r:
            mf = json.loads(r.read().decode())
        check("manifest", "manifest: SplitNote · en · standalone · icons 2종",
              "SplitNote" in mf["name"] and mf["display"] == "standalone" and len(mf["icons"]) == 2 and mf["lang"] == "en")

        with urllib.request.urlopen(base + "/robots.txt", timeout=10) as r:
            robots = r.read().decode()
        check("robots_txt", "robots.txt: Allow / + Sitemap URL",
              "User-agent: *" in robots and "Allow: /" in robots and f"Sitemap: {URL}sitemap.xml" in robots)
        sitemap = urllib.request.urlopen(base + "/sitemap.xml", timeout=10).read().decode()
        root = ET.fromstring(sitemap)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [u.find("sm:loc", ns).text for u in root.findall("sm:url", ns)]
        check("sitemap_xml", "sitemap.xml: URL 1개 = 배포 URL · lastmod 2026-12-27",
              locs == [URL] and "<lastmod>2026-12-27</lastmod>" in sitemap)
        check("nojekyll", ".nojekyll 존재", os.path.isfile(os.path.join(ROOT, ".nojekyll")))

        # 레퍼런스 sanity
        q = ref_quick()
        check("ref_quick_default", "레퍼런스 quick 기본(100·8.25%·팁18% pre·4명): 세금 8.25 · 팁 18 · 총 126.25 · 인당 31.56",
              q["tax"] == 8.25 and q["tip"] == 18 and q["total"] == 126.25 and q["per"] == 31.56 and q["diff"] == -0.01, q)
        check("ref_quick_post", "레퍼런스 post-tax: 팁 19.49 · 총 127.74 · 인당 31.94",
              ref_quick(tip_on="post")["tip"] == 19.49 and ref_quick(tip_on="post")["total"] == 127.74
              and ref_quick(tip_on="post")["per"] == 31.94)
        check("ref_quick_round", "레퍼런스 rounding: up1 → 32.00(수금 128.00) · half → 31.50(수금 126.00)",
              ref_quick(rounding="up1")["per"] == 32 and ref_quick(rounding="up1")["collected"] == 128
              and ref_quick(rounding="half")["per"] == 31.5 and ref_quick(rounding="half")["collected"] == 126)
        check("ref_quick_tips", "레퍼런스 팁 프리셋 10/15/20/25% 인당 29.56 / 30.81 / 32.06 / 33.31",
              ref_quick(tip_pct=10)["per"] == 29.56 and ref_quick(tip_pct=15)["per"] == 30.81
              and ref_quick(tip_pct=20)["per"] == 32.06 and ref_quick(tip_pct=25)["per"] == 33.31)
        check("ref_quick_people30", "레퍼런스 30명: 인당 4.21 · 수금 126.30 (+0.05)",
              ref_quick(people=30)["per"] == 4.21 and ref_quick(people=30)["collected"] == 126.3
              and ref_quick(people=30)["diff"] == 0.05)
        it = ref_item([[("Pasta", 24), ("Wine", 11)], [("Steak", 32)], [("Salad", 12)]])
        check("ref_item_default", "레퍼런스 itemized 기본(79): 세금 6.52 · 팁 14.22 · 총 99.74 · Alex 44.19/Sam 40.40/Jo 15.15",
              it["sub"] == 79 and it["tax"] == 6.52 and it["tip"] == 14.22 and it["total"] == 99.74
              and [s["rounded"] for s in it["shares"]] == [44.19, 40.40, 15.15] and it["collected"] == 99.74, it)

        with sync_playwright() as p:
            browser = p.chromium.launch()

            # ===================== Mobile 390 =====================
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="en-US",
                                      timezone_id="Asia/Seoul",
                                      permissions=["clipboard-read", "clipboard-write"])
            pg = ctx.new_page()
            tracker.attach(pg, "mobile")
            pg.goto(base + "/index.html", wait_until="networkidle")
            pg.wait_for_timeout(100)

            # 기본 quick
            check("run_default_per", "기본: 100·8.25%·18% pre·4명 → 인당 $31.56", txt(pg, "#quick-per") == "$31.56", txt(pg, "#quick-per"))
            lines = pg.inner_text("#quick-lines")
            check("run_default_lines", "내역: $100.00 · Tax 8.25% $8.25 · Tip 18% on pre-tax $18.00 · Total $126.25 · 4 people",
                  all(x in lines for x in ["$100.00", "$8.25", "$18.00", "$126.25", "4 people", "on pre-tax"]),
                  lines.replace("\n", " | ")[:200])
            check("run_default_note", "안내: Exact split $126.25 ÷ 4 = $31.56 each · Rounded shares −$0.01",
                  "Exact split" in pg.inner_text("#quick-round-note") and "$31.56" in pg.inner_text("#quick-round-note")
                  and "\u2212$0.01" in pg.inner_text("#quick-round-note"), pg.inner_text("#quick-round-note"))

            # 팁 프리셋
            for tp, exp in ((10, "$29.56"), (15, "$30.81"), (20, "$32.06"), (25, "$33.31")):
                pg.click(f'#tip-chips .chip[data-tip="{tp}"]'); pg.wait_for_timeout(40)
                check(f"run_tip_{tp}", f"팁 {tp}% → 인당 {exp}", txt(pg, "#quick-per") == exp, txt(pg, "#quick-per"))
            pg.click('#tip-chips .chip[data-tip="18"]'); pg.wait_for_timeout(40)

            # 직접 입력(커스텀)
            pg.click('#tip-chips .chip[data-tip="custom"]'); pg.wait_for_timeout(60)
            check("run_custom_visible", "Custom 선택 → 직접 입력 칸 노출", pg.locator("#tip-custom-wrap").is_visible())
            fill(pg, "#tip-custom", 22)
            check("run_custom_22", "커스텀 22% → 인당 $32.56", txt(pg, "#quick-per") == "$32.56", txt(pg, "#quick-per"))
            pg.click('#tip-chips .chip[data-tip="18"]'); pg.wait_for_timeout(40)
            check("run_custom_hidden", "18% 선택 → 직접 입력 칸 숨김", not pg.locator("#tip-custom-wrap").is_visible())

            # pre/post 토글
            pg.click('#tipon-seg button[data-tipon="post"]'); pg.wait_for_timeout(60)
            check("run_post_tax", "Post-tax → 팁 $19.49 · 총 $127.74 · 인당 $31.94",
                  txt(pg, "#quick-per") == "$31.94" and "$127.74" in pg.inner_text("#quick-lines")
                  and "on post-tax" in pg.inner_text("#quick-lines"), txt(pg, "#quick-per"))
            pg.click('#tipon-seg button[data-tipon="pre"]'); pg.wait_for_timeout(60)

            # rounding
            pg.select_option("#rounding", "up1"); pg.wait_for_timeout(60)
            check("run_round_up1", "Rounding up1 → 인당 $32.00 · 안내 $128.00 (+$1.75)",
                  txt(pg, "#quick-per") == "$32.00" and "$128.00" in pg.inner_text("#quick-round-note")
                  and "+$1.75" in pg.inner_text("#quick-round-note"), pg.inner_text("#quick-round-note"))
            pg.select_option("#rounding", "half"); pg.wait_for_timeout(60)
            check("run_round_half", "Rounding half → 인당 $31.50 · 안내 $126.00 (−$0.25)",
                  txt(pg, "#quick-per") == "$31.50" and "$126.00" in pg.inner_text("#quick-round-note")
                  and "\u2212$0.25" in pg.inner_text("#quick-round-note"), pg.inner_text("#quick-round-note"))
            pg.select_option("#rounding", "none"); pg.wait_for_timeout(60)
            check("run_round_none", "Rounding none → 인당 $31.56 복귀", txt(pg, "#quick-per") == "$31.56", txt(pg, "#quick-per"))

            # 사람 수 stepper · 경계
            pg.click("#people-plus"); pg.wait_for_timeout(60)
            check("run_people_plus", "5명 → 인당 $25.25", txt(pg, "#quick-per") == "$25.25", txt(pg, "#quick-per"))
            pg.click("#people-minus"); pg.wait_for_timeout(60)
            check("run_people_minus", "4명 복귀 → $31.56", txt(pg, "#quick-per") == "$31.56")
            fill(pg, "#people", 1)
            check("run_people_1", "1명 → 인당 $126.25", txt(pg, "#quick-per") == "$126.25", txt(pg, "#quick-per"))
            fill(pg, "#people", 30)
            check("run_people_30", "30명 → 인당 $4.21 · 안내 $126.30 (+$0.05)",
                  txt(pg, "#quick-per") == "$4.21" and "$126.30" in pg.inner_text("#quick-round-note")
                  and "+$0.05" in pg.inner_text("#quick-round-note"), pg.inner_text("#quick-round-note"))
            fill(pg, "#people", 99)
            check("run_people_clamp_hi", "99 입력 → 30명으로 제한 ($4.21)", txt(pg, "#quick-per") == "$4.21", txt(pg, "#quick-per"))
            fill(pg, "#people", 0)
            check("run_people_clamp_lo", "0 입력 → 1명으로 제한 ($126.25)", txt(pg, "#quick-per") == "$126.25", txt(pg, "#quick-per"))
            pg.locator("#people").blur(); pg.wait_for_timeout(60)
            check("run_people_blur_sync", "blur 후 입력칸이 1로 맞춰짐", pg.input_value("#people") == "1", pg.input_value("#people"))
            fill(pg, "#people", 4)

            # 통화 5종
            for cur, sym in (("CAD", "CA$"), ("GBP", "£"), ("EUR", "€"), ("AUD", "A$"), ("USD", "$")):
                pg.select_option("#currency", cur); pg.wait_for_timeout(60)
                okc = txt(pg, "#quick-per") == sym + "31.56" and txt(pg, "#bill-sym") == sym
                check(f"run_currency_{cur}", f"통화 {cur} → {sym}31.56 · {sym} 표시", okc, txt(pg, "#quick-per"))

            # 세율 0 · 금액 변경
            fill(pg, "#tax-rate", 0)
            check("run_tax_0", "세율 0% → 총 $118.00 · 인당 $29.50",
                  txt(pg, "#quick-per") == "$29.50" and "$118.00" in pg.inner_text("#quick-lines"), txt(pg, "#quick-per"))
            fill(pg, "#tax-rate", 8.25)
            fill(pg, "#bill", "250.50")
            q2 = ref_quick(bill=250.50)
            check("run_bill_250", f"금액 250.50 → 세금 $20.67 · 팁 $45.09 · 총 $316.26 · 인당 ${q2['per']:.2f}",
                  txt(pg, "#quick-per") == money(q2["per"]) and money(q2["total"]) in pg.inner_text("#quick-lines")
                  and "$20.67" in pg.inner_text("#quick-lines") and "$45.09" in pg.inner_text("#quick-lines"),
                  txt(pg, "#quick-per"))
            fill(pg, "#bill", "100")

            # 복사
            pg.click("#quick-copy"); pg.wait_for_timeout(150)
            clip = pg.evaluate("navigator.clipboard.readText()")
            check("run_copy_quick", "결과 복사: 클립보드에 Total: $126.25 · Split 4 ways: $31.56 each · #SplitNote",
                  "Total: $126.25" in clip and "$31.56 each" in clip and "#SplitNote" in clip, clip[:160])
            check("run_toast", "복사 후 토스트 표시", pg.locator("#toast.show").count() == 1)

            # 레이아웃·자산
            sw = pg.evaluate("document.documentElement.scrollWidth"); iw = pg.evaluate("window.innerWidth")
            check("run_mobile_hscroll", "모바일 390 가로 스크롤 0", sw <= iw, f"{sw}/{iw}")
            check("run_shopwidget_visible", "자사 상품 카드 노출 · href/target/rel",
                  pg.locator("#shopwidget-card").is_visible()
                  and pg.locator("#shopwidget-link").get_attribute("href") == SHOPWIDGET
                  and pg.locator("#shopwidget-link").get_attribute("target") == "_blank"
                  and pg.locator("#shopwidget-link").get_attribute("rel") == "noopener")
            check("run_a2hs_button", "a2hs 'Add to Home Screen' 버튼 노출 1개",
                  pg.locator(".a2hs-slot .a2hs-btn").count() == 1 and pg.locator(".a2hs-slot .a2hs-btn").is_visible()
                  and "Add to Home Screen" in pg.locator(".a2hs-slot .a2hs-btn").inner_text())
            check("run_footer", "푸터 면책·브라우저 저장 안내",
                  "For estimates only" in pg.inner_text("footer") and "stay in this browser only" in pg.inner_text("footer"))
            check("run_faq", "FAQ details 8문항 · 첫 항목 열림",
                  pg.locator("details").count() == 8 and pg.locator("details").first.get_attribute("open") is not None,
                  pg.locator("details").count())
            check("run_gc_script_dom", "GoatCounter 스크립트 DOM 1개 · window.goatcounter 초기화",
                  pg.locator(f'script[data-goatcounter="{GC_DATA}"]').count() == 1
                  and pg.evaluate("typeof window.goatcounter === 'object' && typeof window.goatcounter.count === 'function'"))
            pg.screenshot(path=os.path.join(HERE, "preview_mobile.png"), full_page=True)

            # ===================== Itemized split =====================
            pg.click("#tab-item"); pg.wait_for_timeout(80)
            check("run_tab_item", "Itemized 탭 → panel-item 표시 · panel-quick 숨김",
                  pg.locator("#panel-item").is_visible() and pg.locator("#panel-quick").is_hidden()
                  and pg.get_attribute("#tab-item", "aria-selected") == "true")
            check("run_item_people3", "기본 3명(Alex·Sam·Jo) 카드 렌더", pg.locator("#people-list .person").count() == 3)
            il = pg.inner_text("#item-lines")
            check("run_item_lines", "Itemized 합계: Items $79.00 · Tax $6.52 · Tip $14.22 · Total $99.74",
                  all(x in il for x in ["$79.00", "$6.52", "$14.22", "$99.74"]), il.replace("\n", " | ")[:200])
            shares = pg.eval_on_selector_all("#item-shares li", "els => els.map(e => e.innerText.replace(/\\s+/g, ' ').trim())")
            check("run_item_shares", "비율 배분: Alex $44.19 · Sam $40.40 · Jo $15.15",
                  len(shares) == 3 and "$44.19" in shares[0] and "$40.40" in shares[1] and "$15.15" in shares[2],
                  [s[:90] for s in shares])
            check("run_item_share_detail", "공유 내역에 비율·새금·팁 표시(Alex 44.3% of subtotal)",
                  "44.3%" in shares[0] and "tax $2.89" in shares[0] and "tip $6.30" in shares[0], shares[0][:160])

            # 항목 금액 변경: Sam 32 → 50
            pg.locator('.person[data-pi="1"] .i-amt').first.fill("50"); pg.wait_for_timeout(80)
            it2 = ref_item([[("Pasta", 24), ("Wine", 11)], [("Steak", 50)], [("Salad", 12)]])
            il2 = pg.inner_text("#item-lines")
            shares2 = pg.eval_on_selector_all("#item-shares li", "els => els.map(e => e.innerText.replace(/\\s+/g, ' ').trim())")
            check("run_item_edit", "Sam 항목 32→50: 소계 $97.00 · 세금 $8.00 · 팁 $17.46 · 총 $122.46",
                  all(x in il2 for x in ["$97.00", "$8.00", "$17.46", "$122.46"]), il2.replace("\n", " | ")[:200])
            check("run_item_edit_shares", f"수정 후 배분 = 레퍼런스: {it2['shares'][0]['rounded']:.2f} / {it2['shares'][1]['rounded']:.2f} / {it2['shares'][2]['rounded']:.2f}",
                  all(money(it2["shares"][i]["rounded"]) in shares2[i] for i in range(3))
                  and money(it2["total"]) in il2, [s[:60] for s in shares2])

            # rounding up1 in itemized
            pg.select_option("#rounding", "up1"); pg.wait_for_timeout(60)
            sh_up = pg.eval_on_selector_all("#item-shares li .amt", "els => els.map(e => e.innerText.trim())")
            it3 = ref_item([[("Pasta", 24), ("Wine", 11)], [("Steak", 50)], [("Salad", 12)]], rounding="up1")
            check("run_item_round_up1", f"Itemized rounding up1 → {it3['shares'][0]['rounded']:.0f} / {it3['shares'][1]['rounded']:.0f} / {it3['shares'][2]['rounded']:.0f} · 수금 ${it3['collected']:.2f}",
                  sh_up == [money(s["rounded"]) for s in it3["shares"]]
                  and money(it3["collected"]) in pg.inner_text("#item-round-note"), sh_up)
            pg.select_option("#rounding", "none"); pg.wait_for_timeout(60)

            # post-tax in itemized
            pg.click('#tipon-seg button[data-tipon="post"]'); pg.wait_for_timeout(60)
            it4 = ref_item([[("Pasta", 24), ("Wine", 11)], [("Steak", 50)], [("Salad", 12)]], tip_on="post")
            check("run_item_post", f"Itemized post-tax → 팁 {money(it4['tip'])} · 총 {money(it4['total'])}",
                  money(it4["tip"]) in pg.inner_text("#item-lines") and money(it4["total"]) in pg.inner_text("#item-lines"),
                  pg.inner_text("#item-lines").replace("\n", " | ")[:200])
            pg.click('#tipon-seg button[data-tipon="pre"]'); pg.wait_for_timeout(60)

            # 사람 추가·항목 추가·삭제
            pg.click("#add-person"); pg.wait_for_timeout(80)
            check("run_item_add_person", "사람 추가 → 4명 · 새 이름 Person 4",
                  pg.locator("#people-list .person").count() == 4
                  and pg.locator('.person[data-pi="3"] .p-name').input_value() == "Person 4",
                  pg.locator('.person[data-pi="3"] .p-name').input_value())
            pg.locator('.person[data-pi="3"] .i-amt').first.fill("10"); pg.wait_for_timeout(80)
            pg.locator('.person[data-pi="3"] .i-name').first.fill("Tea"); pg.wait_for_timeout(80)
            pg.locator('.person[data-pi="0"] .add-item').click(); pg.wait_for_timeout(80)
            check("run_item_add_item", "Alex 항목 추가 → 항목행 3개", pg.locator('.person[data-pi="0"] .i-row').count() == 3)
            pg.locator('.person[data-pi="0"] .i-row').nth(2).locator(".i-del").click(); pg.wait_for_timeout(80)
            check("run_item_del_item", "추가한 항목 삭제 → 항목행 2개", pg.locator('.person[data-pi="0"] .i-row').count() == 2)
            pg.locator('.person[data-pi="3"] .p-remove').click(); pg.wait_for_timeout(80)
            check("run_item_del_person", "Person 4 삭제 → 3명", pg.locator("#people-list .person").count() == 3)
            # 이름 변경
            pg.locator('.person[data-pi="0"] .p-name').fill("Alex K"); pg.wait_for_timeout(80)
            check("run_item_rename", "이름 변경 → 공유 목록에 Alex K", "Alex K" in pg.inner_text("#item-shares"))
            pg.locator('.person[data-pi="0"] .p-name').fill("Alex"); pg.wait_for_timeout(60)

            # 복사 (itemized)
            pg.click("#item-copy"); pg.wait_for_timeout(150)
            clip2 = pg.evaluate("navigator.clipboard.readText()")
            check("run_copy_item", "Itemized 복사: 'itemized split' · '- Alex: $44.19' · #SplitNote",
                  "itemized split" in clip2 and "- Alex: $44.19" in clip2 and "#SplitNote" in clip2, clip2[:160])

            # localStorage 저장/복원
            saved = pg.evaluate(f"JSON.parse(localStorage.getItem('{STORAGE_KEY}'))")
            check("run_storage_saved", "localStorage 저장: tab item · currency USD · bill 100 · tax 8.25 · tipOn pre · people 4 · itemPeople 3명",
                  saved and saved.get("tab") == "item" and saved.get("currency") == "USD"
                  and float(saved.get("bill")) == 100 and saved.get("tipOn") == "pre"
                  and int(saved.get("people")) == 4 and len(saved.get("itemPeople", [])) == 3, saved and list(saved.keys()))
            pg.reload(wait_until="networkidle"); pg.wait_for_timeout(120)
            check("run_storage_restore", "새로고침 후 복원: Itemized 탭 · Alex $44.19 유지",
                  pg.locator("#panel-item").is_visible() and "Alex" in pg.inner_text("#item-shares")
                  and "$44.19" in pg.inner_text("#item-shares")[pg.inner_text("#item-shares").find("Alex"):][:120],
                  pg.inner_text("#item-shares")[:120])

            # 320px 최소 폭 (itemized 탭 상태)
            pg.set_viewport_size({"width": 320, "height": 700}); pg.wait_for_timeout(120)
            sw320 = pg.evaluate("document.documentElement.scrollWidth"); iw320 = pg.evaluate("window.innerWidth")
            check("run_mobile320_hscroll", "모바일 320 가로 스크롤 0 (itemized)", sw320 <= iw320, f"{sw320}/{iw320}")
            pg.set_viewport_size({"width": 390, "height": 844}); pg.wait_for_timeout(80)
            pg.click("#tab-quick"); pg.wait_for_timeout(60)
            ctx.close()

            # ===================== Desktop 1280 =====================
            ctx2 = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US", timezone_id="Asia/Seoul")
            pg2 = ctx2.new_page()
            tracker.attach(pg2, "desktop")
            pg2.goto(base + "/index.html", wait_until="networkidle")
            pg2.wait_for_timeout(120)
            sw = pg2.evaluate("document.documentElement.scrollWidth"); iw = pg2.evaluate("window.innerWidth")
            check("run_desktop_hscroll", "데스크톱 1280 가로 스크롤 0", sw <= iw, f"{sw}/{iw}")
            wrap_w = pg2.evaluate("Math.round(document.querySelector('.wrap').getBoundingClientRect().width)")
            check("run_desktop_wrap", "데스크톱 본문 폭 920px 이내 중앙 정렬", wrap_w <= 920, wrap_w)
            cols = pg2.evaluate("getComputedStyle(document.querySelector('#panel-quick .two-col')).gridTemplateColumns.split(' ').length")
            check("run_desktop_twocol", "데스크톱 Quick split 2컬럼", cols == 2, cols)
            check("run_desktop_default", "데스크톱 기본값 $31.56", txt(pg2, "#quick-per") == "$31.56", txt(pg2, "#quick-per"))
            pg2.screenshot(path=os.path.join(HERE, "preview_desktop.png"), full_page=True)
            pg2.click("#tab-item"); pg2.wait_for_timeout(80)
            pg2.screenshot(path=os.path.join(HERE, "preview_desktop_itemized.png"), full_page=True)
            ctx2.close()

            # ===================== 네트워크 위생 =====================
            check("net_console", "콘솔 에러 0", len(tracker.console_errors) == 0, tracker.console_errors[:3])
            check("net_pageerror", "페이지 예외 0", len(tracker.page_errors) == 0, tracker.page_errors[:3])
            check("net_failed", "실패 요청 0 (GoatCounter 제외)", len(tracker.failed_requests) == 0, tracker.failed_requests[:3])
            check("net_external", "외부 요청 GoatCounter 외 0건", len(tracker.external_requests) == 0, tracker.external_requests[:5])
            gc_hosts = {r.split(": ", 1)[1].split("?")[0] for r in tracker.gc_requests}
            check("net_goatcounter", "GoatCounter 요청 실제 발생(count.js 또는 count beacon)",
                  any("gc.zgo.at/count.js" in u for u in gc_hosts) or any("goatcounter.com/count" in u for u in gc_hosts),
                  sorted(gc_hosts))
            metrics["requests_total"] = len(tracker.requests)
            metrics["goatcounter_requests"] = len(tracker.gc_requests)

            browser.close()
    finally:
        try:
            httpd.shutdown(); httpd.server_close()
        except Exception:
            pass

    passed = sum(1 for r in results if r["ok"])
    failed = [r for r in results if not r["ok"]]
    report = {"total": len(results), "passed": passed, "failed": len(failed), "results": results,
              "metrics": metrics,
              "generated_at": datetime.now(timezone(timedelta(hours=9))).isoformat()}
    with io.open(REPORT_PATH, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"\n== {passed}/{len(results)} passed ==")
    for f in failed:
        print("FAILED:", f["id"], f["name"], "::", f["detail"])
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(run())
