#!/usr/bin/env python3
"""集めた補助金と要約から、静的なWebサイト（site/）を作る。標準ライブラリだけで動く。

作るページ:
  site/index.html        … 締切が近い順の一覧（目的で絞り込み可）
  site/s/<id>.html       … 補助金1件ごとの解説ページ
  site/p/<slug>.html     … 目的別ページ（例：設備・機器に使える補助金）
  site/w/<slug>.html     … 区ごとのページ
  site/k/<slug>-<id>.html … 区独自の制度1件ごとの解説ページ
  site/a/<slug>.html     … 解説記事（articles.json と articles/<slug>.html から作る）
  site/sitemap.xml       … 環境変数 SITE_URL があるときだけ
"""
import hashlib
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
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
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=M+PLUS+Rounded+1c:wght@500;700;800&display=swap">
<link rel="stylesheet" href="{up}style.css">{ga_tag()}
</head>
<body>
<header class="site-header">
  <a class="logo" href="{up}index.html">{escape(SITE_NAME)}<span class="tagline">{escape(SITE_TAGLINE)}</span></a>
  <a class="cta" href="{LINE_URL}" target="_blank" rel="noopener" data-line="header">LINEで受け取る</a>
</header>
<main>
{body}
</main>
<footer class="site-footer">
  <p>情報の出典：<a href="https://www.jgrants-portal.go.jp/" rel="noopener">jGrants（デジタル庁）</a>。要約はAIで作成しています。
  申請できるかどうか・最新の条件は、必ず公式の募集要項で確認してください。当サイトは情報提供のみを行い、申請の代行は行いません。</p>
  {'<p>当サイトはアクセス状況を把握するため Googleアナリティクス（Cookieを使用）を利用しています。個人を特定する情報は集めていません。</p>' if GA_ID else ''}
  <p class="footer-links"><a href="{up}info/about.html">運営者情報</a>／<a href="{up}info/privacy.html">プライバシーポリシー・免責事項</a>／<a href="{up}info/contact.html">お問い合わせ</a></p>
  <p>© {datetime.now(JST).year} {escape(SITE_NAME)}</p>
</footer>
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


def card(r, today, up=""):
    chips = "".join(f'<span class="chip">{escape(p)}</span>' for p in r["purposes"])
    fit = f'<span class="fit fit-{FIT_RANK.get(r["restaurant_fit"], 2)}">飲食店との相性：{escape(r["restaurant_fit"])}</span>' \
        if r["restaurant_fit"] != "不明" else ""
    data_p = " ".join(PURPOSE_SLUGS.get(p, "other") for p in r["purposes"])
    return f"""<article class="card" data-p="{data_p}">
  <div class="card-top">{deadline_badge(r['end'], today)}{fit}</div>
  <h3><a href="{up}s/{escape(r['id'])}.html">{escape(r['title'])}</a></h3>
  <p class="headline">{escape(r['headline'])}</p>
  <dl class="facts">
    <div><dt>金額</dt><dd>{escape(r['amount'])}</dd></div>
    <div><dt>締切</dt><dd>{escape(fmt_date(r['end']))}</dd></div>
  </dl>
  <div class="chips">{chips}</div>
</article>"""


def ga_tag():
    if not GA_ID:
        return ""
    gid = escape(GA_ID)
    return f"""
<script async src="https://www.googletagmanager.com/gtag/js?id={gid}"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}gtag('js',new Date());gtag('config','{gid}');</script>"""


def line_box():
    return f"""<section class="line-box" id="line">
  <h2>補助金の「見逃し」を、LINEで防ぎませんか？（無料）</h2>
  <ul class="line-merits">
    <li>毎週月曜の朝に、飲食店向けの<b>新着の補助金だけ</b>をお届け</li>
    <li>締切まで2週間を切った制度には<b>⏰マーク</b>でお知らせ</li>
    <li>新着がない週は送りません。解除もいつでもできます</li>
  </ul>
  <p><a class="line-button" href="{LINE_URL}" target="_blank" rel="noopener" data-line="box">LINEで友だち追加する</a></p>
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


def detail_page(r, today):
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
    body = f"""<nav class="crumb"><a href="../index.html">一覧</a> › {escape(r['title'][:30])}</nav>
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
  <dl class="facts">{facts}</dl>
  <div class="chips">{chips}</div>
</article>"""


def ward_page(w, main_items, today, updated):
    open_p = [x for x in w["programs"] if x["status"] != "受付終了"]
    closed_p = [x for x in w["programs"] if x["status"] == "受付終了"]
    closed = ""
    if closed_p:
        closed = f"""<details class="low"><summary>受付終了（次回の募集の参考に）{len(closed_p)}件</summary>
<div class="cards">{''.join(ward_card(x) for x in closed_p)}</div></details>"""
    own = with_line([ward_card(x) for x in open_p], "ward", after=4) or "<p>現在、確認できる区独自の制度はありません。</p>"
    srcs = "".join(f'<li><a href="{escape(u)}" rel="noopener">{escape(u)}</a></li>' for u in w["sources"])
    note = "区独自の制度の要約はAIで作成しています。" if any(x["ai"] for x in w["programs"]) else ""
    body = f"""<nav class="crumb"><a href="../index.html">一覧</a> › {escape(w['name'])}</nav>
<section class="hero"><h1><span>{escape(w['name'])}の飲食店が使える</span><span>補助金・助成金</span></h1>
<p>{escape(w['name'])}独自の制度と、国・東京都の制度をまとめています（{escape(updated)}更新）。</p></section>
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


def ward_program_page(w, x, updated):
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
        other_html = f"<h2>{escape(w['name'])}のほかの制度</h2><div class=\"cards\">" + \
            "".join(ward_card(o) for o in others) + "</div>"
    body = f"""<nav class="crumb"><a href="../index.html">一覧</a> › <a href="../w/{escape(w['slug'])}.html">{escape(w['name'])}</a> › {escape(x['name'][:30])}</nav>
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
<p><a href="../w/{escape(w['slug'])}.html">› {escape(w['name'])}の飲食店が使える補助金・助成金をすべて見る</a></p>
{line_box()}"""
    desc = f"{w['name']}の「{x['name']}」を飲食店向けにわかりやすく解説。{x['headline']}（{st}）"
    if len(desc) > 120:
        desc = desc[:119] + "…"
    ward_tag = "" if w["name"] in x["name"] else f"（{w['name']}）"
    return page(f"{x['name']}{ward_tag}｜飲食店向けにわかりやすく｜{SITE_NAME}", body, desc, depth=1,
                canonical=f"/k/{x['page']}.html",
                crumbs=[(w["name"], f"/w/{w['slug']}.html"), (x["name"], f"/k/{x['page']}.html")])


def load_articles():
    f = ROOT / "articles.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else []


def article_page(a):
    """解説記事。本文は articles/<slug>.html（HTMLの断片）を手で書く"""
    body_html = (ROOT / "articles" / f"{a['slug']}.html").read_text(encoding="utf-8")
    body = f"""<nav class="crumb"><a href="../index.html">一覧</a> › 記事</nav>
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
    body = f"""<nav class="crumb"><a href="../index.html">一覧</a> › {escape(name)}</nav>
<article class="detail article">
  <h1>{escape(name)}</h1>
  {body_html}
</article>"""
    return page(f"{name}｜{SITE_NAME}", body, desc, depth=1, canonical=f"/info/{slug}.html",
                crumbs=[(name, f"/info/{slug}.html")])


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
    articles = load_articles()
    (SITE / "info").mkdir(parents=True, exist_ok=True)
    for slug, name, desc in INFO_PAGES:
        (SITE / "info" / f"{slug}.html").write_text(info_page(slug, name, desc), encoding="utf-8")
    for a in articles:
        (SITE / "a" / f"{a['slug']}.html").write_text(article_page(a), encoding="utf-8")
    art_nav = ""
    if articles:
        art_nav = '<section class="articles"><h2 class="section-title">お役立ち記事</h2><ul>' + "".join(
            f'<li><a href="a/{escape(a["slug"])}.html">{escape(a["h1"])}</a></li>' for a in articles) + "</ul></section>"
    shutil.copy(ROOT / "style.css", SITE / "style.css")
    shutil.copy(ROOT / "brand" / "og_image.png", SITE / "og.png")
    wards = load_wards()
    for w in wards:
        (SITE / "w" / f"{w['slug']}.html").write_text(
            ward_page(w, main_items, today, src["updated_at"]), encoding="utf-8")
        for x in w["programs"]:
            if x.get("page"):
                (SITE / "k" / f"{x['page']}.html").write_text(
                    ward_program_page(w, x, src["updated_at"]), encoding="utf-8")
    ward_nav = ""
    if wards:
        ward_nav = '<nav class="wards" aria-label="区で探す"><span>区で探す：</span>' + "".join(
            f'<a href="w/{escape(w["slug"])}.html">{escape(w["name"])}</a>' for w in wards) + "</nav>"

    # 一覧ページ
    filters = '<button class="filter on" data-f="all">すべて</button>' + "".join(
        f'<button class="filter" data-f="{s}">{escape(p)}</button>' for p, s in PURPOSE_SLUGS.items())
    low = ""
    if low_items:
        low = f"""<details class="low"><summary>飲食店との相性が低い補助金（{len(low_items)}件）</summary>
<div class="cards">{''.join(card(r, today) for r in low_items)}</div></details>"""
    body = f"""<section class="hero">
  <h1><span>東京都の飲食店が使える</span><span>補助金・助成金</span></h1>
  <p>募集中の補助金を毎日更新。店主様向けに分かりやすくまとめています。
  <span class="updated">最終更新：{escape(src['updated_at'])}／掲載 {len(main_items)}件</span></p>
</section>
{ward_nav}
{art_nav}
<div class="filters" role="group" aria-label="目的で絞り込む">{filters}</div>
<div class="cards" id="list">{with_line([card(r, today) for r in main_items], "list")}</div>
{low}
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
        (SITE / "s" / f"{r['id']}.html").write_text(detail_page(r, today), encoding="utf-8")

    # 目的別ページ
    for purpose, slug in PURPOSE_SLUGS.items():
        rs = [r for r in main_items if purpose in r["purposes"]]
        rs.sort(key=lambda r: (FIT_RANK.get(r["restaurant_fit"], 2), r.get("end") or "9999"))
        lst = with_line([card(r, today, up="../") for r in rs], "purpose") or "<p>現在、募集中のものはありません。</p>"
        body = f"""<nav class="crumb"><a href="../index.html">一覧</a> › {escape(purpose)}</nav>
<section class="hero"><h1><span>{escape(purpose)}に使える</span><span>補助金・助成金</span></h1>
<p>東京都の飲食店向け／募集中 {len(rs)}件（{escape(src['updated_at'])}更新）</p></section>
<div class="cards">{lst}</div>
{line_box()}"""
        (SITE / "p" / f"{slug}.html").write_text(page(
            f"【東京都の飲食店向け】{purpose}に使える補助金・助成金（{today:%Y年%-m月}）｜{SITE_NAME}", body,
            f"東京都の飲食店が{purpose}に使える、募集中の補助金・助成金の一覧です。", depth=1,
            canonical=f"/p/{slug}.html", crumbs=[(purpose, f"/p/{slug}.html")]), encoding="utf-8")

    if SITE_URL:
        urls = ["/index.html"] + [f"/a/{a['slug']}.html" for a in articles] + \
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
    print(f"サイトを作りました: 補助金ページ {len(items)}件（AI要約あり {n_ai}件）、目的別ページ {len(PURPOSE_SLUGS)}件 → site/")


if __name__ == "__main__":
    main()
