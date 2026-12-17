"""中身が変わったページを Bing などの検索エンジンに知らせる（IndexNow という仕組み）。

毎朝 build.py のあとに動く。
  1. site/ に「合言葉ファイル」(<KEY>.txt) を置く（検索エンジンが本物のサイトか確かめるため）
  2. 各ページの中身を前回と比べ、変わったページだけを IndexNow に送る
  3. 前回の状態は data/indexnow_hashes.json に保存する（daily.yml が data/ ごと保存）

IndexNow に参加している検索エンジン（Bing など）で共有される。ChatGPT の検索は Bing の情報を使う。
送信に失敗してもサイトの公開は止めない（エラーは表示だけ）。
"""
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

# 合言葉（公開しても問題ない値。サイト上に置いて「このサイトの持ち主です」と示すためのもの）
KEY = "83d61a78b8e17001cdf6400d9f1b5903"
ENDPOINT = "https://api.indexnow.org/indexnow"

ROOT = Path(__file__).parent
SITE = ROOT / "site"
STATE = ROOT / "data" / "indexnow_hashes.json"
SITE_URL = os.environ.get("SITE_URL", "").rstrip("/")

# 毎日自然に変わる部分（更新時刻・「あと◯日」）は比べるときに無視する
VOLATILE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}更新|あと\d+日")


def page_hash(path):
    text = path.read_text(encoding="utf-8")
    return hashlib.sha1(VOLATILE.sub("", text).encode("utf-8")).hexdigest()


def url_for(rel):
    rel = rel.as_posix()
    if rel == "index.html":
        return SITE_URL + "/"
    return SITE_URL + "/" + rel


def main():
    if not SITE_URL or not SITE.exists():
        print("SITE_URL がないため、検索エンジンへの通知はしません")
        return
    (SITE / f"{KEY}.txt").write_text(KEY, encoding="utf-8")

    old = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    new, changed = {}, []
    for p in sorted(SITE.rglob("*.html")):
        rel = p.relative_to(SITE)
        h = page_hash(p)
        new[rel.as_posix()] = h
        if old.get(rel.as_posix()) != h:
            changed.append(url_for(rel))
    STATE.write_text(json.dumps(new, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")

    if not changed:
        print("中身が変わったページはありません")
        return
    body = {
        "host": urlparse(SITE_URL).netloc,
        "key": KEY,
        "keyLocation": f"{SITE_URL}/{KEY}.txt",
        "urlList": changed[:10000],
    }
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"検索エンジンに {len(changed)} ページの更新を知らせました（応答 {r.status}）")
    except urllib.error.HTTPError as e:
        print(f"⚠ 検索エンジンへの通知に失敗（応答 {e.code}）。次回また送ります", file=sys.stderr)
        STATE.write_text(json.dumps(old, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    except Exception as e:  # ネットワークの問題など
        print(f"⚠ 検索エンジンへの通知に失敗（{e}）。次回また送ります", file=sys.stderr)
        STATE.write_text(json.dumps(old, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
