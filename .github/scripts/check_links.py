#!/usr/bin/env python3
"""リンク切れチェック。

調べるリンク:
- HTML の href / src にある外部リンク（http/https）
- 一覧ページの JavaScript が組み立てる、市の原本PDFへのリンク（PDF_BASE + PDF_FILES）
- data.json の source（出典ページ）

市のサイトに負担をかけないよう、同じサイトへは間隔をあけて1件ずつ確かめる。
一時的な失敗（タイムアウト・5xx・429）は間をおいて数回やり直す。

使い方: python3 .github/scripts/check_links.py
"""
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urldefrag, urlsplit

ROOT = Path(__file__).resolve().parents[2]
OWN_HOSTS = {"cumulonimbus12.github.io"}  # このサイト自身（PR の段階ではまだ公開されていない）
SKIP_REL = {"preconnect", "dns-prefetch"}  # 接続の下準備用で、ページではないもの
TIMEOUT = 30
ATTEMPTS = 4
SAME_HOST_INTERVAL = 1.0  # 同じサイトへのアクセス間隔（秒）
USER_AGENT = "Mozilla/5.0 (compatible; seimu-katsudouhi-linkcheck; +https://github.com/cumulonimbus12/seimu-katsudouhi)"


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and SKIP_REL & set((a.get("rel") or "").lower().split()):
            return
        for name in ("href", "src"):
            v = a.get(name)
            if v and v.strip().lower().startswith(("http://", "https://")):
                self.links.append(v.strip())


PDF_BASE_RE = re.compile(r"const\s+PDF_BASE\s*=\s*'([^']+)'")
PDF_FILES_RE = re.compile(r"const\s+PDF_FILES\s*=\s*new\s+Map\(\s*Object\.entries\((\{[\s\S]*?\})\)\s*\)")


def collect() -> dict[str, set[str]]:
    """URL → それが書かれていたファイル"""
    found: dict[str, set[str]] = defaultdict(set)
    for path in sorted(ROOT.rglob("*.html")):
        if ".git" in path.parts or "node_modules" in path.parts:
            continue
        rel = str(path.relative_to(ROOT))
        text = path.read_text(encoding="utf-8")
        p = LinkParser()
        p.feed(text)
        for url in p.links:
            found[url].add(rel)
        base = PDF_BASE_RE.search(text)
        files = PDF_FILES_RE.search(text)
        if base and files:
            for name in json.loads(files.group(1)).values():
                found[base.group(1) + name].add(f"{rel}（原本PDF）")
        elif base or files:
            print(f"::warning file={rel}::PDF_BASE と PDF_FILES の片方しか見つからず、原本PDFのリンクを調べられませんでした")
    for path in sorted(ROOT.rglob("data.json")):
        if ".git" in path.parts:
            continue
        src = json.loads(path.read_text(encoding="utf-8")).get("source")
        if isinstance(src, str) and src.startswith(("http://", "https://")):
            found[src].add(str(path.relative_to(ROOT)))
    # #page=3 などの位置指定は外して、同じファイルは1回だけ調べる
    merged: dict[str, set[str]] = defaultdict(set)
    for url, where in found.items():
        url = urldefrag(url).url
        if urlsplit(url).hostname not in OWN_HOSTS:
            merged[url] |= where
    return merged


def fetch_status(url: str) -> int:
    """HEAD で確かめ、HEAD を受け付けないサイトには先頭1バイトだけの GET で確かめる"""
    for method, headers in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, **headers})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (400, 403, 404, 405, 501):
                continue  # HEAD を嫌うサイトがあるので GET でもう一度
            return e.code
    raise AssertionError("ここには来ない")


def check(url: str) -> tuple[bool, str]:
    last = ""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            status = fetch_status(url)
        except Exception as e:  # タイムアウト・接続エラーなど
            last = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
        else:
            if 200 <= status < 400:
                return True, str(status)
            last = f"HTTP {status}"
            if status not in (408, 425, 429) and status < 500:
                return False, last  # 404 などは、やり直しても変わらない
        if attempt < ATTEMPTS:
            time.sleep(5 * attempt)
    return False, f"{last}（{ATTEMPTS}回試して失敗）"


def main() -> int:
    links = collect()
    print(f"{len(links)} 件のリンクを確かめます")
    last_hit: dict[str, float] = {}
    broken = []
    for url in sorted(links):
        host = urlsplit(url).hostname or ""
        wait = SAME_HOST_INTERVAL - (time.monotonic() - last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        ok, detail = check(url)
        last_hit[host] = time.monotonic()
        print(f"{'OK' if ok else 'NG'}  {detail:>6}  {url}")
        if not ok:
            broken.append((url, detail))
    for url, detail in broken:
        where = "、".join(sorted(links[url]))
        print(f"::error::リンク切れ: {url}（{detail}）書かれている場所: {where}")
    print(f"結果: {len(links) - len(broken)} 件OK、{len(broken)} 件NG")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
