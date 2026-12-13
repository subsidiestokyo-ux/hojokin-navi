#!/usr/bin/env python3
"""集めた補助金と要約から、静的なWebサイト（site/）を作る。標準ライブラリだけで動く。

作るページ:
  site/index.html        … 締切が近い順の一覧（目的で絞り込み可）
  site/s/<id>.html       … 補助金1件ごとの解説ページ
  site/p/<slug>.html     … 目的別ページ（例：設備・機器に使える補助金）
  site/w/<slug>.html     … 区ごとのページ
  site/k/<slug>-<id>.html … 区独自の制度1件ごとの解説ページ
  site/a/<slug>.html     … 解説記事（articles.json と articles/<slug>.html から作る）
  site/search.html       … さがす（キーワード・区・目的・やりたいことで絞り込み。ページ内で動く）
  site/d/<slug>.html     … やりたいこと別ページ（例：店を改装したい）
  site/w/<区>-<目的>.html … 区×目的のページ（区独自の制度が2件以上ある組み合わせだけ）
  site/sitemap.xml       … 環境変数 SITE_URL があるときだけ
"""
import hashlib
import json
import os
import re
import shutil
import unicodedata
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SITE = ROOT / "site"
SITE_NAME = "わかりやすい補助金ナビ"
SITE_TAGLINE = "東京都の飲食店向け"
LINE_URL = "https://lin.ee/vPcjVOe"  # LINE公式アカウントの友だち追加URL
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")
# Google Search Console の所有者確認用（HTMLタグの content の値）。GitHubの Variables で設定する
GSC_VERIFY = os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip()
# Googleアナリティクス（GA4）の測定ID（G-から始まる）。GitHubの Variables の GA_MEASUREMENT_ID で設定する
GA_ID = os.environ.get("GA_MEASUREMENT_ID", "").strip()
JST = timezone(timedelta(hours=9))
# お問い合わせ用の Googleフォームの URL（空のあいだは「準備中」と表示）
CONTACT_FORM_URL = "https://docs.google.com/forms/d/e/1FAIpQLSeExyeq25TMIGOKENc1XDZ0eOXqMV6EQyEkLT9HA15m7Brq_Q/viewform"
# 運営者情報などのページ（本文は info/<slug>.html に手で書く）
INFO_PAGES = [
    ("about", "運営者情報", "わかりやすい補助金ナビの運営者と、補助金情報の集め方・まとめ方について。"),
    ("privacy", "プライバシーポリシー・免責事項", "わかりやすい補助金ナビのプライバシーポリシー（アクセス解析・広告・お問い合わせの情報の取り扱い）と免責事項。"),
    ("contact", "お問い合わせ", "わかりやすい補助金ナビへのお問い合わせ（ご意見・情報のまちがいのご指摘・広告掲載のご相談）。"),
]

PURPOSE_SLUGS = {
    "設備・機器": "setsubi",
    "省エネ・脱炭素": "shoene",
    "IT・キャッシュレス・DX": "it",
    "人材・採用・育成": "jinzai",
    "働き方・賃上げ": "hatarakikata",
    "開業・事業承継": "kaigyo",
    "販路・観光・インバウンド": "hanro",
    "その他": "other",
}
# AI要約が無いときに、jGrantsの「利用目的」から目的を推定する
FALLBACK_MAP = [
    ("設備整備", "設備・機器"), ("IT導入", "IT・キャッシュレス・DX"), ("エコ", "省エネ・脱炭素"),
    ("人材育成", "人材・採用・育成"), ("雇用・職場", "働き方・賃上げ"), ("引き継", "開業・事業承継"),
    ("新たな事業", "開業・事業承継"), ("販路", "販路・観光・インバウンド"),
]
FIT_RANK = {"高い": 0, "ふつう": 1, "不明": 2, "低い": 3}


def yen(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "募集要項で確認"
    if n <= 0:
        return "募集要項で確認"
    if n >= 100_000_000 and n % 10_000_000 == 0:
        return f"{n / 100_000_000:g}億円"
    if n >= 10_000 and n % 10_000 == 0:
        return f"{n // 10_000:,}万円"
    return f"{n:,}円"


def days_left(end, today):
    if not end:
        return None
    d = datetime.strptime(end[:10], "%Y-%m-%d").date()
    return (d - today).days


def deadline_badge(end, today):
    n = days_left(end, today)
    if n is None:
        return '<span class="badge">締切：要確認</span>'
    cls = "badge urgent" if n <= 14 else "badge"
    label = "本日締切" if n == 0 else f"あと{n}日"
    return f'<span class="{cls}">{label}</span>'


def fmt_date(s):
    if not s:
        return "募集要項で確認"
    d = datetime.strptime(s, "%Y-%m-%d %H:%M")
    return f"{d.year}年{d.month}月{d.day}日 {d:%H:%M}"


def merge(rec):
    p = DATA / "summaries" / f"{rec['id']}.json"
    s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    if s:
        rec["ai"] = True
        rec.update({k: s[k] for k in (
            "headline", "who", "amount", "uses", "restaurant_examples",
            "cautions", "restaurant_fit", "tokyo_eligible", "purposes")})
    else:
        rec["ai"] = False
        rec["headline"] = rec["catch"] or rec["title"]
        rec["who"] = "、".join(x for x in (rec["area"], rec["employees"]) if x)
        rec["amount"] = f"上限 {yen(rec['max_limit'])}" + (f"（補助率 {rec['rate']}）" if rec["rate"] else "")
        rec["uses"], rec["restaurant_examples"], rec["cautions"] = [], [], []
        rec["restaurant_fit"], rec["tokyo_eligible"] = "不明", "不明"
        rec["purposes"] = sorted({p for key, p in FALLBACK_MAP if key in rec["use_purpose"]}) or ["その他"]
    return rec


# ---------------- HTML部品 ----------------

def ld_json(obj):
    return '<script type="application/ld+json">' + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/") + "</script>"


def page(title, body, desc, depth=0, canonical="", crumbs=None):
    """crumbs: [(名前, "/w/xx.html"), ...] … トップより下の階層。Googleにパンくずを伝える"""
    up = "../" * depth
    canon = ""
    if SITE_URL:
        url = SITE_URL + canonical
        canon = f'''<link rel="canonical" href="{escape(url)}">
<meta property="og:type" content="{'website' if depth == 0 else 'article'}">
<meta property="og:site_name" content="{escape(SITE_NAME)}">
<meta property="og:title" content="{escape(title)}">
<meta property="og:description" content="{escape(desc)}">
<meta property="og:url" content="{escape(url)}">
<meta property="og:image" content="{escape(SITE_URL)}/og.png">
<meta property="og:locale" content="ja_JP">
<meta name="twitter:card" content="summary_large_image">'''
        if depth == 0:
            canon += "\n" + ld_json({"@context": "https://schema.org", "@type": "WebSite",
                                     "name": SITE_NAME, "url": SITE_URL + "/"})
        if crumbs:
            chain = [(SITE_NAME, "/index.html")] + crumbs
            canon += "\n" + ld_json({"@context": "https://schema.org", "@type": "BreadcrumbList",
                                     "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n,
                                                          "item": SITE_URL + u} for i, (n, u) in enumerate(chain)]})
    if GSC_VERIFY and depth == 0:
        canon += f'\n<meta name="google-site-verification" content="{escape(GSC_VERIFY)}">'
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<meta name="description" content="{escape(desc)}">
{canon}
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Zen+Maru+Gothic:wght@400;500;700;900&family=Klee+One:wght@600&family=Jost:wght@400;500;600&display=swap">
<link rel="stylesheet" href="{up}style.css">{ga_tag()}
</head>
<body>
<header class="site-header"><div class="inner">
  <a class="logo" href="{up}index.html" aria-label="{escape(SITE_NAME)}">{LOGO_MARK}<span class="logo-text"><span class="logo-main">{LOGO_WORD}</span><span class="tagline">Tokyo · for restaurants</span></span></a>
  <nav class="gnav" aria-label="メニュー">
    <a href="{up}search.html"><span class="en">Search</span>さがす</a>
    <a href="{up}index.html#wards"><span class="en">Wards</span>区から</a>
    <a href="{up}index.html#articles"><span class="en">Column</span>記事</a>
  </nav>
  <a class="cta" href="{LINE_URL}" target="_blank" rel="noopener" data-line="header">LINEで受け取る</a>
</div></header>
<main>
{body}
</main>
<div class="ribbon" aria-hidden="true"><div>{RIBBON}{RIBBON}</div></div>
<footer class="site-footer"><div class="inner">
  <div class="footer-brand"><p class="logo-main">{LOGO_MARK}<span class="word">{LOGO_WORD}</span></p>
  <p class="en">Subsidy guide for Tokyo restaurants</p>
  <p class="footer-note">お店の「やりたい」を、<br>補助金で。</p>{STAMP}</div>
  <div class="footer-text">
  <p>情報の出典：<a href="https://www.jgrants-portal.go.jp/" rel="noopener">jGrants（デジタル庁）</a>。要約はAIで作成しています。
  申請できるかどうか・最新の条件は、必ず公式の募集要項で確認してください。当サイトは情報提供のみを行い、申請の代行は行いません。</p>
  {'<p>当サイトはアクセス状況を把握するため Googleアナリティクス（Cookieを使用）を利用しています。個人を特定する情報は集めていません。</p>' if GA_ID else ''}
  <p class="footer-links"><a href="{up}info/about.html">運営者情報</a>／<a href="{up}info/privacy.html">プライバシーポリシー・免責事項</a>／<a href="{up}info/contact.html">お問い合わせ</a></p>
  <p>© {datetime.now(JST).year} {escape(SITE_NAME)}</p>
  </div>
</div></footer>
<a class="line-tab" href="{LINE_URL}" target="_blank" rel="noopener" data-line="side">LINEで受け取る</a>
<a class="line-sticky" href="{LINE_URL}" target="_blank" rel="noopener" data-line="sticky">
  <span>締切前の補助金をLINEでお知らせ（無料）</span><b>友だち追加</b></a>
<script>
document.querySelectorAll('a[data-line]').forEach(a => a.addEventListener('click', () => {{
  if (window.gtag) gtag('event', 'line_click', {{ position: a.dataset.line }});
}}));
</script>
</body>
</html>
"""


def big_amount(yen_):
    """上限金額を「600万円」のように大きな数字で見せる（ミラサポ風）。わからないときは出さない"""
    if not yen_:
        return ""
    if yen_ >= 10 ** 8:
        num, unit = f"{yen_ / 10 ** 8:.1f}".rstrip("0").rstrip("."), "億円"
    elif yen_ >= 10 ** 4:
        num, unit = f"{yen_ / 10 ** 4:,.1f}".rstrip("0").rstrip("."), "万円"
    else:
        num, unit = f"{yen_:,}", "円"
    return f'<p class="maxamt"><small>上限</small><b>{num}</b><span>{unit}</span></p>'


def nat_yen(r):
    m = str(r.get("max_limit") or "")
    return int(m) if m.isdigit() and int(m) > 0 else amount_yen(r["amount"])


def card(r, today, up=""):
    chips = "".join(f'<span class="chip">{escape(p)}</span>' for p in r["purposes"])
    fit = f'<span class="fit fit-{FIT_RANK.get(r["restaurant_fit"], 2)}">飲食店との相性：{escape(r["restaurant_fit"])}</span>' \
        if r["restaurant_fit"] != "不明" else ""
    data_p = " ".join(PURPOSE_SLUGS.get(p, "other") for p in r["purposes"])
    return f"""<article class="card" data-p="{data_p}">
  <div class="card-top">{deadline_badge(r['end'], today)}{fit}</div>
  <h3><a href="{up}s/{escape(r['id'])}.html">{escape(r['title'])}</a></h3>
  <p class="headline">{escape(r['headline'])}</p>
  {big_amount(nat_yen(r))}
  <dl class="facts">
    <div><dt>金額</dt><dd>{escape(r['amount'])}</dd></div>
    <div><dt>締切</dt><dd>{escape(fmt_date(r['end']))}</dd></div>
  </dl>
  <div class="chips">{chips}</div>
</article>"""


# ロゴ：花形の中に「¥」のマーク＋「補助金」にマーカーを引いた文字
LOGO_MARK = """<svg class="logo-mark" viewBox="0 0 40 40" aria-hidden="true">
  <path d="M20 2.5a5 5 0 0 1 7.6 3.1 5 5 0 0 1 6.8 6.8 5 5 0 0 1 3.1 7.6 5 5 0 0 1-3.1 7.6 5 5 0 0 1-6.8 6.8 5 5 0 0 1-7.6 3.1 5 5 0 0 1-7.6-3.1 5 5 0 0 1-6.8-6.8A5 5 0 0 1 2.5 20a5 5 0 0 1 3.1-7.6 5 5 0 0 1 6.8-6.8A5 5 0 0 1 20 2.5z" fill="#cfe0cb" stroke="#2b2840" stroke-width="2"/>
  <circle cx="20" cy="20" r="9" fill="#f4e08e" stroke="#2b2840" stroke-width="2"/>
  <text x="20" y="24.5" text-anchor="middle" font-family="Jost, sans-serif" font-size="12" font-weight="600" fill="#2b2840">¥</text>
</svg>"""
LOGO_WORD = 'わかりやすい<em>補助金</em>ナビ<span class="logo-star" aria-hidden="true">✦</span>'

RIBBON = "".join(f"<span>{t}</span>" for t in (
    "東京都の飲食店のための補助金ガイド", "Updated every morning", "国・東京都・23区の制度をまとめて",
    "LINEで毎週お知らせ", "Free for restaurant owners"))

HERO_PHOTO = '<img class="hero-photo" src="hero_shop.jpg" alt="パステルカラーのかわいいお店の外観" width="1024" height="1024">'
HERO_ART = """<svg class="hero-art-svg" viewBox="0 0 320 320" role="img" aria-label="レトロでかわいいお店のイラスト">
  <!-- 空と電線 -->
  <path d="M0 62 Q160 92 320 54" fill="none" stroke="#2b2840" stroke-width="1.2" opacity=".35"/>
  <path d="M0 74 Q160 100 320 66" fill="none" stroke="#2b2840" stroke-width="1.2" opacity=".25"/>
  <!-- 歩道 -->
  <rect x="0" y="276" width="320" height="44" fill="#f3e6d3"/>
  <path d="M0 276h320" stroke="#e2d2ba" stroke-width="3"/>
  <!-- 建物 -->
  <rect x="58" y="104" width="204" height="172" fill="#8fd0c8"/>
  <rect x="58" y="104" width="204" height="172" fill="url(#wallShade)"/>
  <rect x="226" y="104" width="36" height="172" fill="#7cc2ba"/>
  <!-- 屋根のふち（白い飾り） -->
  <rect x="50" y="88" width="220" height="18" rx="3" fill="#fffaf3"/>
  <g fill="#e8ddd0">
    <rect x="58" y="100" width="8" height="5"/><rect x="74" y="100" width="8" height="5"/><rect x="90" y="100" width="8" height="5"/>
    <rect x="106" y="100" width="8" height="5"/><rect x="122" y="100" width="8" height="5"/><rect x="138" y="100" width="8" height="5"/>
    <rect x="154" y="100" width="8" height="5"/><rect x="170" y="100" width="8" height="5"/><rect x="186" y="100" width="8" height="5"/>
    <rect x="202" y="100" width="8" height="5"/><rect x="218" y="100" width="8" height="5"/><rect x="234" y="100" width="8" height="5"/>
    <rect x="250" y="100" width="8" height="5"/>
  </g>
  <rect x="50" y="88" width="220" height="5" fill="#ffffff"/>
  <!-- 屋上の室外機 -->
  <rect x="212" y="70" width="36" height="18" rx="2" fill="#f1ece4"/>
  <circle cx="224" cy="79" r="5" fill="none" stroke="#c9bfb2" stroke-width="2"/>
  <path d="M236 74v10M241 74v10" stroke="#c9bfb2" stroke-width="2"/>
  <!-- 看板 -->
  <rect x="112" y="118" width="96" height="28" rx="6" fill="#ef8f8a"/>
  <rect x="116" y="122" width="88" height="20" rx="4" fill="none" stroke="#fffaf3" stroke-width="1.6"/>
  <text x="160" y="137" text-anchor="middle" font-family="Klee One, serif" font-size="14" font-weight="600" fill="#fffaf3" letter-spacing="2">ごはん屋</text>
  <!-- 壁の飾り：だんご（左）・おにぎり（右） -->
  <g transform="translate(80 110) rotate(-12)">
    <path d="M10 2v58" stroke="#c99a5b" stroke-width="3" stroke-linecap="round"/>
    <circle cx="10" cy="14" r="9" fill="#f6b8c3"/>
    <circle cx="10" cy="30" r="9" fill="#fffaf3"/>
    <circle cx="10" cy="46" r="9" fill="#a8cf98"/>
    <circle cx="7" cy="11" r="2.5" fill="#fff" opacity=".7"/>
  </g>
  <g transform="translate(226 112)">
    <path d="M14 2c8 0 16 14 16 22 0 6-6 8-16 8S-2 30-2 24C-2 16 6 2 14 2z" fill="#fffaf3"/>
    <rect x="5" y="20" width="18" height="12" rx="2" fill="#3c4a3f"/>
    <circle cx="9" cy="15" r="1.4" fill="#2b2840"/><circle cx="19" cy="15" r="1.4" fill="#2b2840"/>
    <path d="M12 18q2 2 4 0" stroke="#2b2840" stroke-width="1.4" fill="none"/>
  </g>
  <!-- 日よけ（しま模様・ふちが波） -->
  <path d="M50 154h220l-10 26H60z" fill="#fffaf3"/>
  <path d="M50 154h24l-2.5 26H60zM98 154h24l-1 26h-21.5zM146 154h24l0 26h-23zM194 154h24l1 26h-22zM242 154h24l-6 26h-17z" fill="#ef6f6a"/>
  <path d="M60 180a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 12 0a6 6 0 0 0 8 0z" fill="#fffaf3"/>
  <path d="M50 154h220" stroke="#d65a56" stroke-width="2"/>
  <!-- 吊りかごの植物 -->
  <g>
    <path d="M66 182v12M62 194h8" stroke="#8a6a48" stroke-width="1.5"/>
    <path d="M58 194h16l-3 9h-10z" fill="#c98a5e"/>
    <path d="M58 194c-4 6-2 12 2 14M74 194c4 6 2 12-2 14M66 196c0 8 0 12-1 16" stroke="#6da36a" stroke-width="3" fill="none" stroke-linecap="round"/>
  </g>
  <g>
    <path d="M254 182v12M250 194h8" stroke="#8a6a48" stroke-width="1.5"/>
    <path d="M246 194h16l-3 9h-10z" fill="#c98a5e"/>
    <path d="M246 194c-4 6-2 12 2 14M262 194c4 6 2 12-2 14M254 196c0 8 0 12-1 16" stroke="#6da36a" stroke-width="3" fill="none" stroke-linecap="round"/>
  </g>
  <!-- ショーウィンドウ -->
  <rect x="76" y="190" width="98" height="74" rx="3" fill="#fffaf3"/>
  <rect x="80" y="194" width="90" height="66" fill="#cfe7ee"/>
  <path d="M84 214h82M84 232h82" stroke="#fffaf3" stroke-width="3"/>
  <g>
    <circle cx="94" cy="208" r="5" fill="#f6b8c3"/><circle cx="108" cy="208" r="5" fill="#f4e08e"/>
    <rect x="122" y="203" width="14" height="9" rx="2" fill="#ef8f8a"/><circle cx="150" cy="207" r="6" fill="#fffaf3"/>
    <rect x="88" y="222" width="18" height="8" rx="2" fill="#a8cf98"/><rect x="112" y="222" width="18" height="8" rx="2" fill="#f4e08e"/>
    <path d="M140 230c0-10 22-10 22 0z" fill="#fffaf3"/>
  </g>
  <rect x="80" y="240" width="90" height="20" fill="#f3d9b8"/>
  <path d="M80 240h90" stroke="#d9b98f" stroke-width="2"/>
  <path d="M86 196l30 30M100 196l24 24" stroke="#fff" stroke-width="3" opacity=".55"/>
  <!-- 扉（2枚） -->
  <rect x="186" y="186" width="58" height="90" rx="3" fill="#5fb3ab"/>
  <rect x="192" y="194" width="21" height="44" rx="2" fill="#cfe7ee"/>
  <rect x="217" y="194" width="21" height="44" rx="2" fill="#cfe7ee"/>
  <path d="M215 186v90" stroke="#4a9a92" stroke-width="2"/>
  <circle cx="210" cy="252" r="2.5" fill="#f4e08e"/><circle cx="220" cy="252" r="2.5" fill="#f4e08e"/>
  <rect x="197" y="206" width="36" height="14" rx="7" fill="#fffaf3"/>
  <text x="215" y="216" text-anchor="middle" font-family="Jost, sans-serif" font-size="8" font-weight="600" fill="#2b2840" letter-spacing="1.5">OPEN</text>
  <!-- 店の前：丸いすとテーブル -->
  <g>
    <rect x="94" y="270" width="26" height="5" rx="2" fill="#fffaf3"/>
    <path d="M98 275l-3 16M116 275l3 16M107 275v16" stroke="#e8ddd0" stroke-width="3"/>
    <ellipse cx="140" cy="276" rx="14" ry="4" fill="#fffaf3"/>
    <path d="M140 276v16M132 292h16" stroke="#e8ddd0" stroke-width="3"/>
    <rect x="136" y="266" width="8" height="9" rx="2" fill="#ef8f8a"/>
  </g>
  <!-- 植木鉢 -->
  <g>
    <path d="M250 276h24l-3 18h-18z" fill="#c98a5e"/>
    <path d="M262 276c-2-14 8-26 16-24-2 10-8 18-16 24zM262 276c-6-10-16-14-22-10 4 6 12 10 22 10zM262 276c0-14-2-24-8-28-2 8 2 18 8 28z" fill="#6da36a"/>
    <path d="M44 280h20l-2 14H46z" fill="#ef8f8a"/>
    <circle cx="54" cy="272" r="10" fill="#8fbf86"/><circle cx="50" cy="268" r="3" fill="#f6b8c3"/><circle cx="58" cy="274" r="3" fill="#f4e08e"/>
  </g>
  <!-- キラキラ -->
  <path fill="#ffffff" d="M286 120l3 8 8 3-8 3-3 8-3-8-8-3 8-3z"/>
  <path fill="#ffffff" d="M30 136l2 6 6 2-6 2-2 6-2-6-6-2 6-2z"/>
  <defs>
    <linearGradient id="wallShade" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#000" stop-opacity=".06"/><stop offset=".25" stop-color="#000" stop-opacity="0"/>
    </linearGradient>
  </defs>
</svg>"""

STAMP = """<svg class="stamp" viewBox="0 0 120 120" aria-hidden="true">
  <defs><path id="stamp-c" d="M60 60m-44 0a44 44 0 1 1 88 0a44 44 0 1 1 -88 0"/></defs>
  <circle cx="60" cy="60" r="58" fill="#fffaf3" stroke="#2b2840" stroke-width="2"/>
  <text font-family="Jost, sans-serif" font-size="11" font-weight="500" letter-spacing="3.2" fill="#2b2840">
    <textPath href="#stamp-c">UPDATED EVERY MORNING · FREE · </textPath></text>
  <text x="60" y="56" text-anchor="middle" font-family="Jost, sans-serif" font-size="11" fill="#2b2840" letter-spacing="1">DAILY</text>
  <text x="60" y="74" text-anchor="middle" font-family="Zen Maru Gothic, sans-serif" font-size="14" font-weight="700" fill="#2b2840">毎朝更新</text>
</svg>"""


def eyebrow(en, ja, id_=""):
    """英字の小さなラベル＋日本語の見出し"""
    i = f' id="{id_}"' if id_ else ""
    return f'<h2 class="section-title"{i}><span class="en">{en}</span>{ja}</h2>'


def ga_tag():
    if not GA_ID:
        return ""
    gid = escape(GA_ID)
    return f"""
<script async src="https://www.googletagmanager.com/gtag/js?id={gid}"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}gtag('js',new Date());gtag('config','{gid}');</script>"""


def line_box():
    return f"""<section class="line-box" id="line">
  <div class="lb-art" aria-hidden="true"><svg viewBox="0 0 160 170" fill="none" stroke="#2b2840" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"><rect x="38" y="14" width="84" height="146" rx="16" fill="#fffaf3"/><rect x="46" y="30" width="68" height="114" rx="6" fill="#fff"/><path d="M70 21h20"/><rect x="52" y="40" width="46" height="18" rx="9" fill="#cfe0cb"/><path d="M60 49h28" stroke-width="2"/><rect x="62" y="66" width="46" height="18" rx="9" fill="#fbe3e6"/><path d="M70 75h22" stroke-width="2"/><rect x="52" y="92" width="52" height="30" rx="10" fill="#f4e08e"/><text x="78" y="104" text-anchor="middle" font-family="Zen Maru Gothic, sans-serif" font-size="9" font-weight="900" fill="#2b2840" stroke="none">新着 3件</text><text x="78" y="116" text-anchor="middle" font-family="Zen Maru Gothic, sans-serif" font-size="8" font-weight="700" fill="#2b2840" stroke="none">⏰ 締切まもなく</text><circle cx="122" cy="22" r="16" fill="#e2634f"/><path d="M116 27h12M118 27v-6a4 4 0 0 1 8 0v6M121 30h2" stroke="#fff" stroke-width="2.2"/><path fill="#f4e08e" d="M20 52l3 8 8 3-8 3-3 8-3-8-8-3 8-3z"/><path fill="#fbd8c3" d="M140 96l2.2 5.8 5.8 2.2-5.8 2.2-2.2 5.8-2.2-5.8-5.8-2.2 5.8-2.2z"/><circle cx="24" cy="118" r="4" fill="#cfe0cb"/><circle cx="146" cy="60" r="3" fill="#fbe3e6"/></svg></div>
  <span class="lb-stamp" aria-hidden="true"><b>FREE</b>無料</span>
  <div class="lb-body">
  <h2>補助金の「見逃し」を、LINEで防ぎませんか？（無料）</h2>
  <ul class="line-merits">
    <li>毎週月曜の朝に、飲食店向けの<b>新着の補助金だけ</b>をお届け</li>
    <li>締切まで2週間を切った制度には<b>⏰マーク</b>でお知らせ</li>
    <li>新着がない週は送りません。解除もいつでもできます</li>
  </ul>
  <p><a class="line-button" href="{LINE_URL}" target="_blank" rel="noopener" data-line="box">LINEで友だち追加する</a></p>
  </div>
</section>"""


def line_inline(pos):
    """カード一覧の途中に入れる、小さめのLINE案内"""
    return f"""<aside class="line-inline">
  <p><b>新着と締切を、毎週LINEでお知らせ</b>（無料・いつでも解除OK）</p>
  <a class="line-button" href="{LINE_URL}" target="_blank" rel="noopener" data-line="{pos}">友だち追加</a>
</aside>"""


def with_line(cards, pos, after=6):
    """カードの並び（HTMLのリスト）の after 件目のうしろに LINE 案内を挟む"""
    if len(cards) <= after:
        return "".join(cards)
    return "".join(cards[:after]) + line_inline(pos) + "".join(cards[after:])


def li(items):
    return "<ul>" + "".join(f"<li>{escape(x)}</li>" for x in items) + "</ul>"


def detail_page(r, today, main_items=()):
    sections = []
    if r["uses"]:
        sections.append(f"<h2>何に使える？</h2>{li(r['uses'])}")
    if r["restaurant_examples"]:
        sections.append(f"<h2>飲食店ならこう使える</h2>{li(r['restaurant_examples'])}")
    if r["cautions"]:
        sections.append(f"<h2>申請前に確認したいこと</h2>{li(r['cautions'])}")
    attach = li(r["attachments"]) if r["attachments"] else "<p>公式ページで確認してください。</p>"
    chips = "".join(
        f'<a class="chip" href="../p/{PURPOSE_SLUGS.get(p, "other")}.html">{escape(p)}</a>' for p in r["purposes"])
    ai_note = '<p class="note">この要約はAIで作成しています。正確な内容は公式の募集要項で確認してください。</p>' \
        if r["ai"] else ""
    rel = related_national(r["purposes"], main_items, today, exclude=r)
    related = ""
    if rel:
        p0 = r["purposes"][0] if r["purposes"] else "その他"
        related = f"""<section class="related"><h2 class="section-title">あわせて見たい制度</h2>
<div class="cards">{''.join(card(o, today, up="../") for o in rel)}</div>
<p><a href="../p/{PURPOSE_SLUGS.get(p0, 'other')}.html">› {escape(p0)}に使える制度をすべて見る</a>　<a href="../search.html">› 区やキーワードでさがす</a></p></section>"""
    body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › {escape(r['title'][:30])}</nav>
<article class="detail">
  <div class="card-top">{deadline_badge(r['end'], today)}</div>
  <h1>{escape(r['title'])}</h1>
  <p class="lead">{escape(r['headline'])}</p>
  <div class="chips">{chips}</div>
  <dl class="table">
    <div><dt>いくら</dt><dd>{escape(r['amount'])}</dd></div>
    <div><dt>誰が使える</dt><dd>{escape(r['who'] or '募集要項で確認')}</dd></div>
    <div><dt>受付開始</dt><dd>{escape(fmt_date(r['start']))}</dd></div>
    <div><dt>締切</dt><dd>{escape(fmt_date(r['end']))}</dd></div>
    <div><dt>対象地域</dt><dd>{escape(r['area'])}</dd></div>
    <div><dt>従業員数</dt><dd>{escape(r['employees'] or '募集要項で確認')}</dd></div>
  </dl>
  {line_inline("detail")}
  {''.join(sections)}
  {ai_note}
  <p><a class="button" href="{escape(r['url'])}" rel="noopener">公式ページ（jGrants）で詳しく見る</a></p>
  <section class="expert">
    <h2>申請を専門家に相談したい方へ</h2>
    <p>補助金の申請に詳しい行政書士・中小企業診断士をご紹介する窓口を準備中です。</p>
  </section>
  <h2>公式の資料</h2>
  {attach}
  <details><summary>公募情報の原文を読む</summary><div class="raw">{escape(r['detail_text']).replace(chr(10), '<br>')}</div></details>
</article>
{related}
{line_box()}"""
    desc = f"{r['headline']}｜{r['amount']}｜締切 {fmt_date(r['end'])}"
    return page(f"{r['title']}｜{SITE_NAME}", body, desc, depth=1, canonical=f"/s/{r['id']}.html",
                crumbs=[(r["title"], f"/s/{r['id']}.html")])


# ---------------- 区ごとのページ ----------------

def load_wards():
    """data/wards（集めた本文）と data/ward_summaries（AI要約）を合わせて、区ごとの制度リストにする"""
    wards = []
    order = [w["slug"] for w in json.loads((ROOT / "wards.json").read_text(encoding="utf-8"))]
    files = sorted((DATA / "wards").glob("*.json"),
                   key=lambda f: order.index(f.stem) if f.stem in order else len(order))
    for p in files:  # wards.json の並び順（千代田区→江戸川区）で並べる
        w = json.loads(p.read_text(encoding="utf-8"))
        sp = DATA / "ward_summaries" / p.name
        sm = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {"items": {}, "pages": {}}
        programs = []
        for it in w["items"]:
            s = sm["items"].get(it["url"], {}).get("summary")
            if s:
                if s["is_business_subsidy"]:
                    programs.append(dict(s, url=it["url"], ai=True))
            else:
                programs.append({
                    "name": it["title"], "url": it["url"], "ai": False, "headline": "", "amount": "",
                    "status": "受付終了" if it["closed"] else "要確認", "deadline": "", "restaurant_fit": "不明",
                    "purposes": [],
                })
        for pg in w.get("pages", []):
            progs = sm["pages"].get(pg["url"], {}).get("programs")
            if progs:
                programs += [dict(s, url=pg["url"], ai=True) for s in progs if s["is_business_subsidy"]]
            else:  # AI要約がまだ無い一覧ページは、公式一覧へのリンクとして出す
                programs.append({
                    "name": f"{w['name']}の助成金一覧（公式ページ）", "url": pg["url"], "ai": False,
                    "headline": "1つのページに複数の制度が載っています。公式ページで確認してください。",
                    "amount": "", "status": "要確認", "deadline": "", "restaurant_fit": "不明", "purposes": [],
                })
        for x in programs:  # AI要約がある制度には解説ページを作る（URLと名前から決まるので毎日同じ）
            if x["ai"]:
                x["page"] = f"{w['slug']}-" + hashlib.sha1((x["url"] + "|" + x["name"]).encode()).hexdigest()[:8]
        programs.sort(key=lambda x: FIT_RANK.get(x["restaurant_fit"], 2))
        w["programs"] = programs
        wards.append(w)
    return wards


def ward_card(x, up="../"):
    st = x["status"]
    cls = "badge" if st in ("受付中", "通年・随時") else "badge muted"
    fit = f'<span class="fit fit-{FIT_RANK.get(x["restaurant_fit"], 2)}">飲食店との相性：{escape(x["restaurant_fit"])}</span>' \
        if x["restaurant_fit"] != "不明" else ""
    facts = ""
    if x["amount"]:
        facts += f"<div><dt>金額</dt><dd>{escape(x['amount'])}</dd></div>"
    if x["deadline"]:
        facts += f"<div><dt>締切</dt><dd>{escape(x['deadline'])}</dd></div>"
    chips = "".join(f'<span class="chip">{escape(p)}</span>' for p in x["purposes"])
    head = f'<p class="headline">{escape(x["headline"])}</p>' if x["headline"] else ""
    link = f'<a href="{up}k/{x["page"]}.html">{escape(x["name"])}</a>' if x.get("page") \
        else f'<a href="{escape(x["url"])}" rel="noopener">{escape(x["name"])}</a>'
    return f"""<article class="card">
  <div class="card-top"><span class="{cls}">{escape(st)}</span>{fit}</div>
  <h3>{link}</h3>
  {head}
  {big_amount(amount_yen(x.get("amount") or ""))}
  <dl class="facts">{facts}</dl>
  <div class="chips">{chips}</div>
</article>"""


def ward_page(w, main_items, today, updated, combos=None):
    open_p = [x for x in w["programs"] if x["status"] != "受付終了"]
    closed_p = [x for x in w["programs"] if x["status"] == "受付終了"]
    closed = ""
    if closed_p:
        closed = f"""<details class="low"><summary>受付終了（次回の募集の参考に）{len(closed_p)}件</summary>
<div class="cards">{''.join(ward_card(x) for x in closed_p)}</div></details>"""
    own = with_line([ward_card(x) for x in open_p], "ward", after=4) or "<p>現在、確認できる区独自の制度はありません。</p>"
    srcs = "".join(f'<li><a href="{escape(u)}" rel="noopener">{escape(u)}</a></li>' for u in w["sources"])
    wp = [(p, s) for p, s in PURPOSE_SLUGS.items() if combos and (w["slug"], s) in combos]
    wp_nav = ('<nav class="chiplinks" aria-label="目的で絞る"><span>目的で絞る：</span>' + "".join(
        f'<a href="{w["slug"]}-{s}.html">{escape(p)}（{len(combos[(w["slug"], s)])}件）</a>' for p, s in wp) + "</nav>") if wp else ""
    note = "区独自の制度の要約はAIで作成しています。" if any(x["ai"] for x in w["programs"]) else ""
    body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › {escape(w['name'])}</nav>
<section class="hero"><h1><span>{escape(w['name'])}の飲食店が使える</span><span>補助金・助成金</span></h1>
<p>{escape(w['name'])}独自の制度と、国・東京都の制度をまとめています（{escape(updated)}更新）。</p></section>
{wp_nav}
<h2 class="section-title">{escape(w['name'])}独自の制度</h2>
<div class="cards">{own}</div>
{closed}
<h2 class="section-title">国・東京都の制度（{escape(w['name'])}の事業者も使えます）</h2>
<div class="cards">{with_line([card(r, today, up="../") for r in main_items], "ward")}</div>
<section class="sources"><h2>{escape(w['name'])}の情報元</h2><ul>{srcs}</ul>
<p class="note">{note}最新の受付状況・条件は、必ず各公式ページで確認してください。</p></section>
{line_box()}"""
    names = "、".join(x["name"] for x in open_p if x["ai"])[:70]
    desc = f"{w['name']}の飲食店が使える補助金・助成金。区独自の制度 {len(open_p)}件" + \
        (f"（{names} など）" if names else "") + f"と、国・東京都の募集中の制度 {len(main_items)}件をまとめています。"
    return page(
        f"{w['name']}の飲食店が使える補助金・助成金（{today:%Y年%-m月}）｜{SITE_NAME}", body, desc,
        depth=1, canonical=f"/w/{w['slug']}.html", crumbs=[(w["name"], f"/w/{w['slug']}.html")])


def ward_program_page(w, x, updated, main_items=(), today=None, combos=None):
    """区独自の制度1件の解説ページ（site/k/）"""
    st = x["status"]
    cls = "badge" if st in ("受付中", "通年・随時") else "badge muted"
    sections = []
    if x.get("uses"):
        sections.append(f"<h2>何に使える？</h2>{li(x['uses'])}")
    if x.get("restaurant_examples"):
        sections.append(f"<h2>飲食店ならこう使える</h2>{li(x['restaurant_examples'])}")
    if x.get("cautions"):
        sections.append(f"<h2>申請前に確認したいこと</h2>{li(x['cautions'])}")
    closed_note = f'<p class="note">現在は受付を終了しています。毎年度募集される制度もあるので、次回の参考にしてください。</p>' \
        if st == "受付終了" else ""
    chips = "".join(f'<span class="chip">{escape(p)}</span>' for p in x.get("purposes", []))
    others = [o for o in w["programs"] if o is not x and o["status"] != "受付終了" and o.get("page")][:6]
    other_html = ""
    if others:
        other_html = f"<h2 class=\"section-title\">{escape(w['name'])}のほかの制度</h2><div class=\"cards\">" + \
            "".join(ward_card(o) for o in others) + "</div>"
    nat = related_national(x.get("purposes", []), main_items, today, n=3) if today else []
    nat_html = ""
    if nat:
        nat_html = "<h2 class=\"section-title\">あわせて使える国・東京都の制度</h2><div class=\"cards\">" + \
            "".join(card(r, today, up="../") for r in nat) + "</div>"
    combo_links = "".join(
        f'　<a href="../w/{w["slug"]}-{PURPOSE_SLUGS[p]}.html">› {escape(w["name"])}で{escape(p)}に使える制度</a>'
        for p in x.get("purposes", []) if combos and (w["slug"], PURPOSE_SLUGS.get(p)) in combos)
    body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › <a href="../w/{escape(w['slug'])}.html">{escape(w['name'])}</a> › {escape(x['name'][:30])}</nav>
<article class="detail">
  <div class="card-top"><span class="{cls}">{escape(st)}</span></div>
  <h1>{escape(x['name'])}</h1>
  <p class="lead">{escape(x['headline'])}</p>
  <div class="chips">{chips}</div>
  <dl class="table">
    <div><dt>いくら</dt><dd>{escape(x.get('amount') or '募集要項で確認')}</dd></div>
    <div><dt>誰が使える</dt><dd>{escape(x.get('who') or '募集要項で確認')}</dd></div>
    <div><dt>受付状況</dt><dd>{escape(st)}</dd></div>
    <div><dt>締切</dt><dd>{escape(x.get('deadline') or '募集要項で確認')}</dd></div>
    <div><dt>実施</dt><dd>{escape(w['name'])}</dd></div>
  </dl>
  {closed_note}
  {line_inline("ward_detail")}
  {''.join(sections)}
  <p class="note">この要約はAIで作成しています（{escape(updated)}時点）。正確な内容は{escape(w['name'])}の公式ページで確認してください。</p>
  <p><a class="button" href="{escape(x['url'])}" rel="noopener">{escape(w['name'])}の公式ページで詳しく見る</a></p>
</article>
{other_html}
{nat_html}
<p><a href="../w/{escape(w['slug'])}.html">› {escape(w['name'])}の飲食店が使える補助金・助成金をすべて見る</a>{combo_links}</p>
{line_box()}"""
    desc = f"{w['name']}の「{x['name']}」を飲食店向けにわかりやすく解説。{x['headline']}（{st}）"
    if len(desc) > 120:
        desc = desc[:119] + "…"
    ward_tag = "" if w["name"] in x["name"] else f"（{w['name']}）"
    return page(f"{x['name']}{ward_tag}｜飲食店向けにわかりやすく｜{SITE_NAME}", body, desc, depth=1,
                canonical=f"/k/{x['page']}.html",
                crumbs=[(w["name"], f"/w/{w['slug']}.html"), (x["name"], f"/k/{x['page']}.html")])


PICK_COLORS = ["pink", "sage", "lav", "peach", "butter", "sky"]


def pickup_slides(articles, recs, do_counts, today):
    """トップの「ピックアップ」に並べるカード（記事・締切間近・やりたいこと特集）"""
    slides = []
    for a in sorted(articles, key=lambda a: a.get("updated") or a["date"], reverse=True):
        d = date.fromisoformat(a.get("updated") or a["date"])
        slides.append({"kind": "Column", "tag": "特集記事", "title": a["title"], "text": a["desc"],
                       "url": f'a/{a["slug"]}.html', "meta": f"{d:%Y.%m.%d}", "new": (today - d).days <= 14})
    soon = [r for r in recs if r["de"] and r["st"] != "受付終了" and r["f"] < 3
            and 0 <= (date.fromisoformat(r["de"]) - today).days <= 30]
    if soon:
        slides.append({"kind": "Deadline", "tag": "締切間近", "title": f"30日以内に締切の補助金 {len(soon)}件",
                       "text": "申請に間に合うか、まずはここからチェック。締切が近い順に並べています。",
                       "url": "search.html?sort=deadline", "meta": f"{today:%Y.%m.%d} 時点", "new": False})
    for slug, label, phrase, _, _ in sorted(DO_LIST, key=lambda d: -do_counts.get(d[0], 0))[:4]:
        slides.append({"kind": "Feature", "tag": "目的別特集", "title": f"{phrase}お店へ。使える補助金 {do_counts.get(slug, 0)}件",
                       "text": "国・東京都・23区の制度から、飲食店に合うものを集めました。",
                       "url": f"d/{slug}.html", "meta": label, "new": False})
    return slides


def pickup_section(slides):
    """特集・新着：検索上位のサイトのような、縦に並ぶ記事リスト"""
    if not slides:
        return ""
    jp = {"Column": "記事", "Deadline": "締切", "Feature": "特集"}
    rows = "".join(
        f'<li><a class="pk-row" href="{escape(x["url"])}">'
        f'<span class="pk-thumb pk-{PICK_COLORS[i % len(PICK_COLORS)]}"><small>{escape(x["kind"])}</small><b>{jp.get(x["kind"], "")}</b></span>'
        f'<span class="pk-body"><span class="pk-labels"><span class="pk-tag">{escape(x["tag"])}</span>'
        + ('<span class="pk-new">NEW</span>' if x["new"] else "")
        + f'</span><span class="pk-title">{escape(x["title"])}</span>'
        f'<span class="pk-meta">{escape(x["meta"])}</span></span></a></li>'
        for i, x in enumerate(slides))
    news = [x for x in slides if x["kind"] in ("Column", "Deadline")]
    ticker = "".join(f'<a href="{escape(x["url"])}"><b>{"NEW" if x["new"] else escape(x["tag"])}</b>{escape(x["title"])}</a>'
                     for x in news)
    return f"""<section class="pickup">
  <div class="pk-headrow">{eyebrow("Pick up", "特集・新着")}<span class="pk-deco" aria-hidden="true"><svg viewBox="0 0 90 60" fill="none" stroke="#2b2840" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"><rect x="22" y="12" width="44" height="38" rx="4" fill="#fffaf3" transform="rotate(6 44 31)"/><g transform="rotate(6 44 31)"><rect x="28" y="18" width="14" height="11" rx="2" fill="#fbd8c3"/><path d="M46 19h14M46 24h14M46 29h10M28 35h32M28 40h26"/></g><circle cx="66" cy="14" r="9" fill="#e2634f" stroke-width="2"/><text x="66" y="17.5" text-anchor="middle" font-family="Jost, sans-serif" font-size="8.5" font-weight="600" fill="#fff" stroke="none">NEW</text><path d="M12 18l1.8 4.6 4.6 1.8-4.6 1.8L12 30.8l-1.8-4.6-4.6-1.8 4.6-1.8z" fill="#f4e08e"/><path d="M80 40l1.2 3 3 1.2-3 1.2-1.2 3-1.2-3-3-1.2 3-1.2z" fill="#cfe0cb"/><circle cx="16" cy="46" r="2.5" fill="#dcdaf5"/></svg></span></div>
  <div class="pk-ticker" aria-label="新着"><span class="pk-ticker-label">NEWS</span><div class="pk-ticker-in"><div>{ticker}{ticker}</div></div></div>
  <ul class="pk-list">{rows}</ul>
  <a class="pk-more" href="index.html#articles">記事をもっと見る →</a>
</section>
<script>
// 画面に入ったら、ふわっと出す
(() => {{
  const els = document.querySelectorAll('.band, .pickup, .section-title, .card');
  if (!('IntersectionObserver' in window) || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const io = new IntersectionObserver(es => es.forEach(e => {{ if (e.isIntersecting) {{ e.target.classList.add('in'); io.unobserve(e.target); }} }}), {{rootMargin: '0px 0px -8% 0px'}});
  els.forEach(el => {{ el.classList.add('reveal'); io.observe(el); }});
}})();
</script>"""


def load_articles():
    f = ROOT / "articles.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def article_page(a):
    """解説記事。本文は articles/<slug>.html（HTMLの断片）を手で書く"""
    body_html = (ROOT / "articles" / f"{a['slug']}.html").read_text(encoding="utf-8")
    body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › 記事</nav>
<article class="detail article">
  <p class="note">公開 {escape(a['date'])}／最終確認 {escape(a['updated'])}</p>
  <h1>{escape(a['h1'])}</h1>
  {body_html}
</article>
{line_box()}"""
    return page(f"{a['title']}｜{SITE_NAME}", body, a["desc"], depth=1, canonical=f"/a/{a['slug']}.html",
                crumbs=[(a["h1"], f"/a/{a['slug']}.html")])


def info_page(slug, name, desc):
    """運営者情報・プライバシーポリシー・お問い合わせ（site/info/）"""
    body_html = (ROOT / "info" / f"{slug}.html").read_text(encoding="utf-8")
    if CONTACT_FORM_URL:
        button = (f'<p><a class="button" href="{escape(CONTACT_FORM_URL)}" target="_blank" rel="noopener">'
                  'お問い合わせフォームを開く</a></p>')
    else:
        button = '<p class="note">お問い合わせフォームは準備中です。</p>'
    body_html = body_html.replace("{CONTACT_BUTTON}", button)
    body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › {escape(name)}</nav>
<article class="detail article">
  <h1>{escape(name)}</h1>
  {body_html}
</article>"""
    return page(f"{name}｜{SITE_NAME}", body, desc, depth=1, canonical=f"/info/{slug}.html",
                crumbs=[(name, f"/info/{slug}.html")])


# ---------------- さがす機能・やりたいこと・区×目的 ----------------

# やりたいこと（飲食店の言葉で探す入口）。(slug, ボタンの文言, ページ見出しの言い方, 拾う言葉, 目的)
# 拾う言葉か目的のどちらかに当てはまれば、その「やりたいこと」の制度として並べる
DO_LIST = [
    ("chubo", "厨房機器・設備を新しくしたい", "厨房機器や設備を新しくしたい",
     ["厨房", "冷蔵", "冷凍", "製氷", "食洗", "調理", "機械装置", "省人化", "省力化", "生産性向上設備", "設備更新"], []),
    ("kaiso", "お店を改装・修繕したい", "お店を改装・修繕したい",
     ["改装", "改修", "内装", "リフォーム", "修繕", "トイレ", "バリアフリー", "外装", "看板", "喫煙"], []),
    ("cashless", "キャッシュレス・券売機・レジを入れたい", "キャッシュレス決済・券売機・レジを入れたい",
     ["キャッシュレス", "レジ", "券売機", "決済", "POS", "モバイルオーダー", "セルフオーダー", "タブレット"], []),
    ("it", "ITで仕事を楽にしたい", "ITやデジタルで仕事を楽にしたい",
     ["デジタル", "DX", "ソフトウェア", "クラウド", "予約システム", "ホームページ"], ["IT・キャッシュレス・DX"]),
    ("shoene", "光熱費を下げたい（省エネ）", "省エネで光熱費を下げたい",
     ["LED", "空調", "エアコン", "省エネ", "断熱", "太陽光", "高効率"], ["省エネ・脱炭素"]),
    ("saiyo", "人を雇いたい・育てたい", "人を雇いたい・育てたい", ["採用", "求人", "研修", "人材育成"], ["人材・採用・育成"]),
    ("chinage", "賃上げ・働きやすい職場にしたい", "賃上げや働きやすい職場づくりをしたい",
     ["賃上げ", "賃金", "福利厚生", "休暇", "テレワーク"], ["働き方・賃上げ"]),
    ("kaigyo", "開業したい・お店を継ぎたい", "開業したい・お店を継ぎたい",
     ["創業", "開業", "起業", "事業承継", "後継", "空き店舗"], ["開業・事業承継"]),
    ("shukyaku", "集客・外国人のお客様を増やしたい", "集客を増やしたい・外国人のお客様を呼びたい",
     ["インバウンド", "多言語", "外国人", "集客", "販路", "展示会", "商談", "広告", "動画"], ["販路・観光・インバウンド"]),
    ("shikin", "資金繰り・借入れの負担を軽くしたい", "資金繰りや借入れの負担を軽くしたい",
     ["融資", "利子", "利息", "保証料", "資金繰り", "借入"], []),
]
DO_BY_SLUG = {d[0]: d for d in DO_LIST}


def nk(s):
    """検索用に文字をそろえる（全角英数→半角、大文字→小文字）"""
    return unicodedata.normalize("NFKC", s or "").lower()


def match_text(x):
    """制度の「何に使えるか」がわかる文字をまとめる（注意書きは入れない。関係ない言葉で引っかかるため）"""
    parts = [x.get("title") or x.get("name") or "", x.get("headline") or ""] + list(x.get("uses") or [])
    return nk(" ".join(parts))


def has_kw(t, k):
    """英字の言葉（LED・POS など）は、単語の一部（例：process の pos）に当たらないようにする"""
    k = nk(k)
    if k.isascii():
        return re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", t) is not None
    return k in t


def do_slugs(x):
    t = match_text(x)
    ps = set(x.get("purposes") or [])
    out = []
    for slug, _, _, kws, purposes in DO_LIST:
        if ps & set(purposes) or any(has_kw(t, k) for k in kws):
            out.append(slug)
    return out


def amount_yen(s):
    """「上限50万円」などの文から、金額（円）を1つ取り出す。並べ替え用なので目安"""
    s = nk(s).replace(",", "")
    pat = r"([0-9]+(?:\.[0-9]+)?)\s*(億|万|千)?円"
    i = s.find("上限")
    if any(k in s for k in ("融資", "利子", "利息", "保証料")):
        return 0  # 利子補給などは「融資の限度額」しか書いていないことが多いので、金額順の対象外にする
    m = re.search(pat, s[i:]) if i >= 0 else None
    m = m or re.search(pat, s)
    if not m:
        return 0
    unit = {"億": 10 ** 8, "万": 10 ** 4, "千": 10 ** 3}.get(m.group(2), 1)
    return int(float(m.group(1)) * unit)


def deadline_date(s, today):
    """区の制度の締切の文から、今日以降でいちばん遅い日付を取り出す（ISO形式）。無ければ空"""
    s = nk(s)
    found = []
    for m in re.finditer(r"(令和|r)?\s*(\d{1,4})年\s*(?:\(\d{4}年\))?\s*(\d{1,2})月\s*(\d{1,2})日", s):
        y = int(m.group(2))
        if m.group(1) or y < 100:
            y += 2018
        try:
            found.append(date(y, int(m.group(3)), int(m.group(4))))
        except ValueError:
            pass
    found = [d for d in found if d >= today]
    return max(found).isoformat() if found else ""


def search_records(items, wards, today):
    """さがすページ用に、国・都の制度と区の制度を同じ形にそろえる"""
    recs = []
    for r in items:
        end = (r.get("end") or "")[:10]
        start = (r.get("start") or "")[:10]
        st = "受付終了" if end and end < today.isoformat() else (
            "受付前" if start and start > today.isoformat() else "受付中")
        recs.append({
            "t": r["title"], "u": f"s/{r['id']}.html", "h": r["headline"], "a": r["amount"],
            "am": nat_yen(r),
            "d": fmt_date(r["end"]), "de": end if st != "受付終了" else "", "st": st, "w": "", "wn": "国・東京都",
            "p": [PURPOSE_SLUGS.get(p, "other") for p in r["purposes"]],
            "f": FIT_RANK.get(r["restaurant_fit"], 2), "fit": r["restaurant_fit"],
            "dd": do_slugs(r), "x": nk(" ".join(list(r["uses"]) + list(r["restaurant_examples"]))),
        })
    for w in wards:
        for x in w["programs"]:
            recs.append({
                "t": x["name"], "u": f"k/{x['page']}.html" if x.get("page") else x["url"], "h": x["headline"],
                "a": x["amount"], "am": amount_yen(x["amount"]), "d": x["deadline"],
                "de": deadline_date(x["deadline"], today) if x["status"] != "受付終了" else "",
                "st": x["status"], "w": w["slug"], "wn": w["name"],
                "p": [PURPOSE_SLUGS.get(p, "other") for p in x["purposes"]],
                "f": FIT_RANK.get(x["restaurant_fit"], 2), "fit": x["restaurant_fit"],
                "dd": do_slugs(x), "x": nk(" ".join(list(x.get("uses") or []) + list(x.get("restaurant_examples") or []))),
            })
    return recs


def search_form(wards, up="", q="", compact=False):
    """トップページなどに置く検索の入口（送ると さがすページ が開く）"""
    opts = '<option value="">すべての地域</option><option value="national">国・東京都の制度</option>' + "".join(
        f'<option value="{escape(w["slug"])}">{escape(w["name"])}</option>' for w in wards)
    return f"""<form class="searchbar{' compact' if compact else ''}" action="{up}search.html" method="get" role="search">
  <input type="search" name="q" value="{escape(q)}" placeholder="例：冷蔵庫、券売機、トイレ、採用" aria-label="キーワード">
  <select name="w" aria-label="地域">{opts}</select>
  <button type="submit">さがす</button>
</form>"""


DO_ICONS = {
    'chubo': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="2.5" width="12" height="19" rx="2" fill="#fff"/><path d="M6 9.5h12M9 5.5v2M9 12.5v3"/></svg>',
    'kaiso': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 11l9-7 9 7" /><path d="M5.5 9.5V20h13V9.5" fill="#fff"/><path d="M10 20v-5h4v5"/></svg>',
    'cashless': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="5.5" width="19" height="13" rx="2.5" fill="#fff"/><path d="M2.5 10h19M6 15h4"/></svg>',
    'it': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="4.5" width="16" height="11" rx="1.5" fill="#fff"/><path d="M2 19.5h20M9 8.5l-2 2 2 2M15 8.5l2 2-2 2"/></svg>',
    'shoene': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 17.5h6M10 20.5h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2v1.6h5v-1.6c0-.8.4-1.5 1-2A6 6 0 0 0 12 3z" fill="#fff"/></svg>',
    'saiyo': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="9" cy="8" r="3.5" fill="#fff"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6"/><path d="M18 8v6M15 11h6"/></svg>',
    'chinage': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 20h18"/><rect x="4.5" y="13" width="3.5" height="7" fill="#fff"/><rect x="10.25" y="9" width="3.5" height="11" fill="#fff"/><rect x="16" y="5" width="3.5" height="15" fill="#fff"/></svg>',
    'kaigyo': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 9.5l1.5-5h15l1.5 5" /><path d="M3 9.5a3 3 0 0 0 6 0a3 3 0 0 0 6 0a3 3 0 0 0 6 0" fill="#fff"/><path d="M4.5 12.5V20h15v-7.5M10 20v-4.5h4V20"/></svg>',
    'shukyaku': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 10v4h3l6 4V6L6 10H3z" fill="#fff"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a7.5 7.5 0 0 1 0 11"/></svg>',
    'shikin': '<svg viewBox="0 0 24 24" fill="none" stroke="#2b2840" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><ellipse cx="12" cy="6.5" rx="7" ry="3" fill="#fff"/><path d="M5 6.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/><path d="M5 11.5v5c0 1.7 3.1 3 7 3s7-1.3 7-3v-5"/></svg>',
}


def do_tiles(counts, up=""):
    return '<div class="do-tiles">' + "".join(
        f'<a href="{up}d/{slug}.html"><i class="do-ic">{DO_ICONS.get(slug, "")}</i><span>{escape(label)}</span>'
        f'<small><b>{counts.get(slug, 0)}</b>件の制度</small></a>'
        for slug, label, _, _, _ in DO_LIST) + "</div>"


SEARCH_JS = r"""
const DATA = JSON.parse(document.getElementById('sdata').textContent);
const $ = s => document.querySelector(s);
const nk = s => (s || '').normalize('NFKC').toLowerCase();
const esc = s => String(s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const PN = JSON.parse($('#pnames').textContent);
const form = $('#sform');
const params = new URLSearchParams(location.search);
['q','w','p','do','sort'].forEach(k => { if (params.get(k)) form.elements[k].value = params.get(k); });
form.elements.closed.checked = params.get('closed') === '1';
form.elements.low.checked = params.get('low') === '1';
const today = new Date(); today.setHours(0,0,0,0);
function badge(r) {
  if (r.st === '受付終了') return '<span class="badge muted">受付終了</span>';
  if (r.de) {
    const left = Math.round((new Date(r.de) - today) / 864e5);
    if (left <= 14) return `<span class="badge urgent">締切まであと${left}日</span>`;
  }
  return `<span class="badge">${esc(r.st === '不明' ? '受付状況は要確認' : r.st)}</span>`;
}
function bigAmount(y) {
  if (!y) return '';
  const f = (v) => (Math.round(v * 10) / 10).toLocaleString();
  const [num, unit] = y >= 1e8 ? [f(y / 1e8), '億円'] : y >= 1e4 ? [f(y / 1e4), '万円'] : [y.toLocaleString(), '円'];
  return `<p class="maxamt"><small>上限</small><b>${num}</b><span>${unit}</span></p>`;
}
function cardHtml(r) {
  const ext = /^https?:/.test(r.u);
  const fit = r.fit && r.fit !== '不明' ? `<span class="fit fit-${r.f}">飲食店との相性：${esc(r.fit)}</span>` : '';
  const chips = r.p.map(p => `<span class="chip">${esc(PN[p] || '')}</span>`).join('');
  const amount = r.a ? `<div><dt>金額</dt><dd>${esc(r.a.length > 60 ? r.a.slice(0, 60) + '…' : r.a)}</dd></div>` : '';
  const dl = r.d ? `<div><dt>締切</dt><dd>${esc(r.d.length > 40 ? r.d.slice(0, 40) + '…' : r.d)}</dd></div>` : '';
  return `<article class="card"><div class="card-top"><span class="area">${esc(r.wn)}</span>${badge(r)}${fit}</div>
<h3><a href="${esc(r.u)}"${ext ? ' rel="noopener"' : ''}>${esc(r.t)}</a></h3>
${r.h ? `<p class="headline">${esc(r.h)}</p>` : ''}${bigAmount(r.am)}<dl class="facts">${amount}${dl}</dl><div class="chips">${chips}</div></article>`;
}
function run() {
  const f = form.elements;
  const terms = nk(f.q.value).split(/\s+/).filter(Boolean);
  const w = f.w.value, p = f.p.value, d = f.do.value, sort = f.sort.value, closed = f.closed.checked, low = f.low.checked;
  let rs = DATA.filter(r =>
    (closed || r.st !== '受付終了') && (low || r.f < 3) &&
    (!w || (w === 'national' ? r.w === '' : (r.w === w || r.w === ''))) &&
    (!p || r.p.includes(p)) && (!d || r.dd.includes(d)) &&
    terms.every(t => nk(r.t + ' ' + r.h + ' ' + r.a).includes(t) || r.x.includes(t)));
  const dkey = r => r.de || '9999';
  if (sort === 'deadline') rs.sort((a, b) => dkey(a).localeCompare(dkey(b)) || a.f - b.f);
  else if (sort === 'amount') rs.sort((a, b) => b.am - a.am || a.f - b.f);
  else rs.sort((a, b) => a.f - b.f || dkey(a).localeCompare(dkey(b)));
  $('#count').textContent = rs.length;
  $('#results').innerHTML = rs.map(cardHtml).join('') ||
    '<p class="empty">条件に合う制度が見つかりませんでした。言葉を短くするか、条件を減らしてみてください。</p>';
  const qs = new URLSearchParams();
  ['q','w','p','do','sort'].forEach(k => { if (f[k].value) qs.set(k, f[k].value); });
  if (closed) qs.set('closed', '1');
  if (low) qs.set('low', '1');
  history.replaceState(null, '', qs.toString() ? '?' + qs : location.pathname);
}
form.addEventListener('input', run);
form.addEventListener('submit', e => { e.preventDefault(); run(); if (window.gtag) gtag('event', 'search', { search_term: form.elements.q.value }); });
$('#sreset').addEventListener('click', () => { form.reset(); run(); });
run();
"""


def search_page(recs, wards, today, updated):
    wopts = '<option value="">すべての地域</option><option value="national">国・東京都の制度だけ</option>' + "".join(
        f'<option value="{escape(w["slug"])}">{escape(w["name"])}（＋国・東京都）</option>' for w in wards)
    popts = '<option value="">すべての目的</option>' + "".join(
        f'<option value="{s}">{escape(p)}</option>' for p, s in PURPOSE_SLUGS.items())
    dopts = '<option value="">指定しない</option>' + "".join(
        f'<option value="{slug}">{escape(label)}</option>' for slug, label, _, _, _ in DO_LIST)
    data = json.dumps(recs, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    pnames = json.dumps({s: p for p, s in PURPOSE_SLUGS.items()}, ensure_ascii=False)
    body = f"""<nav class="crumb"><a href="index.html">トップ</a> › 補助金をさがす</nav>
<section class="hero small"><h1>補助金・助成金をさがす</h1>
<p>国・東京都・23区の制度 {len(recs)}件から、言葉や区、やりたいことで絞り込めます（{escape(updated)}更新）。</p></section>
<form id="sform" class="search-panel" role="search">
  <div class="row"><input type="search" name="q" placeholder="例：冷蔵庫、券売機、トイレ、採用" aria-label="キーワード">
  <button type="submit">さがす</button></div>
  <div class="grid">
    <label>地域<select name="w">{wopts}</select></label>
    <label>やりたいこと<select name="do">{dopts}</select></label>
    <label>目的<select name="p">{popts}</select></label>
    <label>並び順<select name="sort"><option value="">おすすめ順（飲食店との相性）</option>
      <option value="deadline">締切が近い順</option><option value="amount">金額が大きい順</option></select></label>
  </div>
  <div class="row2"><div class="checks"><label class="check"><input type="checkbox" name="closed"> 受付が終わった制度も表示</label>
  <label class="check"><input type="checkbox" name="low"> 飲食店との相性が低い制度も表示</label></div>
  <button type="button" id="sreset" class="link">条件をクリア</button></div>
</form>
<p class="result-count">条件に合う制度が <b id="count">0</b><span>件</span> 見つかりました</p>
<div class="cards" id="results"><noscript><p>この機能を使うには JavaScript を有効にしてください。</p></noscript></div>
<p class="note">金額・締切は要約から読み取った目安です。区の制度で地域を選ぶと、その区の制度と、国・東京都の制度をあわせて表示します。正確な条件は必ず公式ページで確認してください。</p>
{line_box()}
<script type="application/json" id="sdata">{data}</script>
<script type="application/json" id="pnames">{pnames}</script>
<script>{SEARCH_JS}</script>"""
    return page(f"補助金・助成金をさがす（東京都の飲食店向け）｜{SITE_NAME}", body,
                "東京都の飲食店が使える補助金・助成金を、キーワード・区・目的・やりたいことで検索できます。国・東京都・23区の制度をまとめて探せます。",
                canonical="/search.html", crumbs=[("補助金をさがす", "/search.html")])


def area_card(x, w, up="../"):
    """区の制度のカード（どの区の制度か、ラベルをつける）"""
    return ward_card(x, up=up).replace('<div class="card-top">',
                                       f'<div class="card-top"><span class="area">{escape(w["name"])}</span>', 1)


def do_page(d, main_items, wards, today, updated):
    slug, label, phrase, _, _ = d
    nat = [r for r in main_items if slug in do_slugs(r)]
    nat.sort(key=lambda r: (FIT_RANK.get(r["restaurant_fit"], 2), r.get("end") or "9999"))
    own = [(w, x) for w in wards for x in w["programs"]
           if x["status"] != "受付終了" and x.get("page") and slug in do_slugs(x)]
    own.sort(key=lambda wx: FIT_RANK.get(wx[1]["restaurant_fit"], 2))
    nat_html = with_line([card(r, today, up="../") for r in nat], "do") or "<p>現在、募集中の制度はありません。</p>"
    own_html = "".join(area_card(x, w) for w, x in own) or "<p>現在、確認できる区の制度はありません。</p>"
    others = "".join(f'<a href="{s}.html">{escape(l)}</a>' for s, l, _, _, _ in DO_LIST if s != slug)
    body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › {escape(label)}</nav>
<section class="hero small"><h1>{escape(phrase)}ときに使える補助金・助成金</h1>
<p>東京都の飲食店向けに、国・東京都の制度 {len(nat)}件と、23区の制度 {len(own)}件をまとめました（{escape(updated)}更新）。</p></section>
<p class="to-search"><a href="../search.html?do={slug}">› 区やキーワードでさらに絞り込む</a></p>
<h2 class="section-title">国・東京都の制度</h2>
<div class="cards">{nat_html}</div>
<h2 class="section-title">23区の制度（お店のある区のものが使えます）</h2>
<div class="cards">{own_html}</div>
<p class="note">「何に使えるか」の説明から自動で選んでいます。対象になるかどうかは、必ず各公式ページで確認してください。</p>
<nav class="chiplinks" aria-label="ほかのやりたいこと"><span>ほかのやりたいこと：</span>{others}</nav>
{line_box()}"""
    return page(f"【東京都の飲食店】{phrase}ときに使える補助金・助成金（{today:%Y年%-m月}）｜{SITE_NAME}", body,
                f"東京都の飲食店が{phrase}ときに使える補助金・助成金。国・東京都の制度{len(nat)}件と23区の制度{len(own)}件を、飲食店向けにわかりやすくまとめています。",
                depth=1, canonical=f"/d/{slug}.html", crumbs=[(label, f"/d/{slug}.html")])


def ward_purpose_combos(wards):
    """区独自の受付中の制度が2件以上ある「区×目的」の組み合わせ"""
    combos = {}
    for w in wards:
        for purpose, pslug in PURPOSE_SLUGS.items():
            if pslug == "other":  # 「その他に使える補助金」はページとして意味が伝わらないので作らない
                continue
            xs = [x for x in w["programs"] if x["status"] != "受付終了" and x.get("page") and purpose in x["purposes"]]
            if len(xs) >= 2:
                combos[(w["slug"], pslug)] = xs
    return combos


def ward_purpose_page(w, purpose, pslug, xs, main_items, today, updated):
    nat = [r for r in main_items if purpose in r["purposes"]]
    nat.sort(key=lambda r: (FIT_RANK.get(r["restaurant_fit"], 2), r.get("end") or "9999"))
    body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › <a href="{w['slug']}.html">{escape(w['name'])}</a> › {escape(purpose)}</nav>
<section class="hero small"><h1>{escape(w['name'])}の飲食店が{escape(purpose)}に使える補助金・助成金</h1>
<p>{escape(w['name'])}独自の制度 {len(xs)}件と、国・東京都の制度 {len(nat)}件（{escape(updated)}更新）。</p></section>
<h2 class="section-title">{escape(w['name'])}独自の制度</h2>
<div class="cards">{''.join(ward_card(x) for x in xs)}</div>
<h2 class="section-title">国・東京都の制度（{escape(w['name'])}のお店も使えます）</h2>
<div class="cards">{with_line([card(r, today, up="../") for r in nat], "ward") or "<p>現在、募集中の制度はありません。</p>"}</div>
<p><a href="{w['slug']}.html">› {escape(w['name'])}の補助金・助成金をすべて見る</a>　<a href="../p/{pslug}.html">› ほかの区も含めて{escape(purpose)}の制度を見る</a></p>
{line_box()}"""
    names = "、".join(x["name"] for x in xs)[:60]
    return page(f"{w['name']}の飲食店が{purpose}に使える補助金・助成金（{today:%Y年%-m月}）｜{SITE_NAME}", body,
                f"{w['name']}の飲食店が{purpose}に使える補助金・助成金。{names} など区独自の制度{len(xs)}件と、国・東京都の制度をまとめています。",
                depth=1, canonical=f"/w/{w['slug']}-{pslug}.html",
                crumbs=[(w["name"], f"/w/{w['slug']}.html"), (purpose, f"/w/{w['slug']}-{pslug}.html")])


def related_national(purposes, main_items, today, exclude=None, n=4):
    """同じ目的の国・東京都の制度（関連する制度の欄に使う）"""
    rs = [r for r in main_items if r is not exclude and set(r["purposes"]) & set(purposes)]
    rs.sort(key=lambda r: (FIT_RANK.get(r["restaurant_fit"], 2), r.get("end") or "9999"))
    return rs[:n]


def main():
    src = json.loads((DATA / "subsidies.json").read_text(encoding="utf-8"))
    today = datetime.now(JST).date()
    items = [merge(r) for r in src["items"]]
    items = [r for r in items if r["tokyo_eligible"] != "対象外"]
    main_items = [r for r in items if r["restaurant_fit"] != "低い"]
    low_items = [r for r in items if r["restaurant_fit"] == "低い"]

    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "s").mkdir(parents=True)
    (SITE / "p").mkdir()
    (SITE / "w").mkdir()
    (SITE / "k").mkdir()
    (SITE / "a").mkdir()
    (SITE / "d").mkdir()
    articles = load_articles()
    (SITE / "info").mkdir(parents=True, exist_ok=True)
    for slug, name, desc in INFO_PAGES:
        (SITE / "info" / f"{slug}.html").write_text(info_page(slug, name, desc), encoding="utf-8")
    for a in articles:
        (SITE / "a" / f"{a['slug']}.html").write_text(article_page(a), encoding="utf-8")
    art_nav = ""
    if articles:
        art_nav = '<section class="articles">' + eyebrow("Column", "お役立ち記事", "articles") + '<ul>' + "".join(
            f'<li><a href="a/{escape(a["slug"])}.html">{escape(a["h1"])}</a></li>' for a in articles) + "</ul></section>"
    shutil.copy(ROOT / "style.css", SITE / "style.css")
    shutil.copy(ROOT / "brand" / "og_image.png", SITE / "og.png")
    hero_img = ROOT / "brand" / "hero_shop.jpg"   # お店の絵（Canvaで作成）。あれば絵の代わりに使う
    if hero_img.exists():
        shutil.copy(hero_img, SITE / "hero_shop.jpg")
    wards = load_wards()
    combos = ward_purpose_combos(wards)
    for w in wards:
        (SITE / "w" / f"{w['slug']}.html").write_text(
            ward_page(w, main_items, today, src["updated_at"], combos), encoding="utf-8")
        for x in w["programs"]:
            if x.get("page"):
                (SITE / "k" / f"{x['page']}.html").write_text(
                    ward_program_page(w, x, src["updated_at"], main_items, today, combos), encoding="utf-8")
    # 区×目的のページ
    for purpose, pslug in PURPOSE_SLUGS.items():
        for w in wards:
            if (w["slug"], pslug) in combos:
                (SITE / "w" / f"{w['slug']}-{pslug}.html").write_text(ward_purpose_page(
                    w, purpose, pslug, combos[(w["slug"], pslug)], main_items, today, src["updated_at"]),
                    encoding="utf-8")
    # やりたいこと別のページと、さがすページ
    recs = search_records(items, wards, today)
    do_counts = {}
    for d in DO_LIST:
        (SITE / "d" / f"{d[0]}.html").write_text(do_page(d, main_items, wards, today, src["updated_at"]),
                                                  encoding="utf-8")
        do_counts[d[0]] = sum(1 for r in recs if d[0] in r["dd"] and r["st"] != "受付終了" and r["f"] < 3)
    (SITE / "search.html").write_text(search_page(recs, wards, today, src["updated_at"]), encoding="utf-8")
    n_open = sum(1 for r in recs if r["st"] != "受付終了")
    ward_nav = ""
    if wards:
        ward_nav = '<nav class="wards" aria-label="区で探す">' + "".join(
            f'<a href="w/{escape(w["slug"])}.html">{escape(w["name"])}</a>' for w in wards) + "</nav>"

    # 一覧ページ
    filters = '<button class="filter on" data-f="all">すべて</button>' + "".join(
        f'<button class="filter" data-f="{s}">{escape(p)}</button>' for p, s in PURPOSE_SLUGS.items())
    low = ""
    if low_items:
        low = f"""<details class="low"><summary>飲食店との相性が低い補助金（{len(low_items)}件）</summary>
<div class="cards">{''.join(card(r, today) for r in low_items)}</div></details>"""
    body = f"""<section class="hero top">
  <div class="hero-art"><div class="scallop">{HERO_PHOTO if (ROOT / "brand" / "hero_shop.jpg").exists() else HERO_ART}</div>{STAMP}</div>
  <div class="hero-text">
    <p class="hand">お店の「やりたい」を、補助金で。</p>
    <h1><span>東京都の飲食店が使える</span><span>補助金・助成金</span></h1>
    <p>国・東京都・23区の制度を毎朝更新。「うちの店で何に使えるか」がわかるように、飲食店向けにまとめています。</p>
    <p class="stat"><span>受付中・確認中の制度</span><b>{n_open}</b><span>件</span></p>
    <p class="updated">最終更新：{escape(src['updated_at'])}</p>
  </div>
  <div class="hero-search">{search_form(wards)}</div>
</section>
<div class="ribbon" aria-hidden="true"><div>{RIBBON}{RIBBON}</div></div>
<div class="top-layout">
<aside class="top-side">{pickup_section(pickup_slides(articles, recs, do_counts, today))}</aside>
<div class="top-main">
<section class="band band-lav">{eyebrow("Find by goal", "やりたいことから探す")}
{do_tiles(do_counts)}</section>
<section class="band band-pink">{eyebrow("Find by ward", "お店のある区から探す", "wards")}
{ward_nav}</section>
{art_nav}
{eyebrow("Open now", "募集中の国・東京都の制度")}
<div class="filters" role="group" aria-label="目的で絞り込む">{filters}</div>
<div class="cards" id="list">{with_line([card(r, today) for r in main_items], "list")}</div>
{low}
</div>
</div>
{line_box()}
<script>
document.querySelectorAll('.filter').forEach(b => b.addEventListener('click', () => {{
  document.querySelectorAll('.filter').forEach(x => x.classList.toggle('on', x === b));
  const f = b.dataset.f;
  document.querySelectorAll('#list .card').forEach(c => {{
    c.hidden = f !== 'all' && !c.dataset.p.split(' ').includes(f);
  }});
}}));
</script>"""
    (SITE / "index.html").write_text(page(
        f"【東京都の飲食店向け】補助金・助成金一覧（{today:%Y年%-m月}更新）｜{SITE_NAME}", body,
        "東京都の飲食店が使える、募集中の補助金・助成金を締切が近い順にまとめています。毎日自動更新。",
        canonical="/index.html"), encoding="utf-8")

    # 補助金ごとのページ
    for r in items:
        (SITE / "s" / f"{r['id']}.html").write_text(detail_page(r, today, main_items), encoding="utf-8")

    # 目的別ページ
    for purpose, slug in PURPOSE_SLUGS.items():
        rs = [r for r in main_items if purpose in r["purposes"]]
        rs.sort(key=lambda r: (FIT_RANK.get(r["restaurant_fit"], 2), r.get("end") or "9999"))
        lst = with_line([card(r, today, up="../") for r in rs], "purpose") or "<p>現在、募集中のものはありません。</p>"
        ws = [w for w in wards if (w["slug"], slug) in combos]
        wnav = ('<nav class="chiplinks" aria-label="区で絞る"><span>区の制度も見る：</span>' + "".join(
            f'<a href="../w/{w["slug"]}-{slug}.html">{escape(w["name"])}（{len(combos[(w["slug"], slug)])}件）</a>'
            for w in ws) + "</nav>") if ws else ""
        body = f"""<nav class="crumb"><a href="../index.html">トップ</a> › {escape(purpose)}</nav>
<section class="hero"><h1><span>{escape(purpose)}に使える</span><span>補助金・助成金</span></h1>
<p>東京都の飲食店向け／募集中 {len(rs)}件（{escape(src['updated_at'])}更新）</p></section>
{wnav}
<div class="cards">{lst}</div>
{line_box()}"""
        (SITE / "p" / f"{slug}.html").write_text(page(
            f"【東京都の飲食店向け】{purpose}に使える補助金・助成金（{today:%Y年%-m月}）｜{SITE_NAME}", body,
            f"東京都の飲食店が{purpose}に使える、募集中の補助金・助成金の一覧です。", depth=1,
            canonical=f"/p/{slug}.html", crumbs=[(purpose, f"/p/{slug}.html")]), encoding="utf-8")

    if SITE_URL:
        urls = ["/index.html", "/search.html"] + [f"/a/{a['slug']}.html" for a in articles] + \
               [f"/d/{d[0]}.html" for d in DO_LIST] + \
               [f"/w/{w}-{p}.html" for (w, p) in combos] + \
               [f"/p/{s}.html" for s in PURPOSE_SLUGS.values()] + \
               [f"/w/{w['slug']}.html" for w in wards] + \
               [f"/k/{x['page']}.html" for w in wards for x in w["programs"] if x.get("page")] + \
               [f"/s/{r['id']}.html" for r in items] + \
               [f"/info/{slug}.html" for slug, _, _ in INFO_PAGES]
        xml = "".join(f"<url><loc>{escape(SITE_URL + u)}</loc></url>" for u in urls)
        (SITE / "sitemap.xml").write_text(
            f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{xml}</urlset>',
            encoding="utf-8")

    n_ai = sum(r["ai"] for r in items)
    for w in wards:
        print(f"  {w['name']}: 区独自の制度 {len(w['programs'])}件（AI要約あり {sum(x['ai'] for x in w['programs'])}件）")
    print(f"サイトを作りました: 補助金ページ {len(items)}件（AI要約あり {n_ai}件）、目的別ページ {len(PURPOSE_SLUGS)}件、"
          f"やりたいこと別 {len(DO_LIST)}件、区×目的 {len(combos)}件、さがす（{len(recs)}件） → site/")


if __name__ == "__main__":
    main()
