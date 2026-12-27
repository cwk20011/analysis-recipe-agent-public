"""수집기: config/sources.yaml 의 소스에서 최근 N일 글을 받아 data/raw/posts.jsonl 에 추가한다.

- 이미 받은 글(같은 url)은 다시 받지 않는다. 그래서 매일 실행해도 새 글만 추가된다.
- robots.txt 를 확인해 막힌 주소는 받지 않는다.
- 요청 사이에 1초씩 쉰다.

사용:
    python src/collect.py                 # 기본 90일
    python src/collect.py --days 7        # 최근 7일
    python src/collect.py --only SOURCE_ID  # 한 소스만
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup
from visual_evidence import extract_visuals

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "config" / "sources.yaml"
RAW = ROOT / "data" / "raw" / "posts.jsonl"
RUNLOG = ROOT / "data" / "state" / "collect_runs.jsonl"
UA = "analysis-recipe-agent/0.1 (+research; personal study project)"
HEADERS = {"User-Agent": UA}
PAUSE = 1.0

_robots: dict[str, robotparser.RobotFileParser] = {}
_fetch_errors: list[str] = []
_page_visuals: dict[str, list] = {}


def allowed(url: str) -> bool:
    host = "{0.scheme}://{0.netloc}".format(urlparse(url))
    if host not in _robots:
        rp = robotparser.RobotFileParser()
        try:
            r = requests.get(host + "/robots.txt", headers=HEADERS, timeout=20)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except requests.RequestException:
            rp.parse([])
        _robots[host] = rp
    return _robots[host].can_fetch(UA, url)


def get(url: str) -> requests.Response | None:
    if not allowed(url):
        _fetch_errors.append('robots_blocked: '+url)
        print(f"  robots.txt 가 막음: {url}")
        return None
    time.sleep(PAUSE)
    r = requests.get(url, headers=HEADERS, timeout=30)
    if r.status_code != 200:
        _fetch_errors.append(f'HTTP {r.status_code}: '+url)
        print(f"  HTTP {r.status_code}: {url}")
        return None
    return r


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
        t.decompose()
    # 논문 HTML은 결과 표도 figure로 감싼다. 수치·머리글·캡션은 심사 근거다.
    for figure in soup.find_all("figure"):
        if figure.find("table") is None:
            figure.decompose()
    text = soup.get_text("\n")
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def page_body(url: str) -> str | None:
    r = get(url)
    if r is None:
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    node = soup.find("article") or soup.find("main") or soup.body
    _page_visuals[norm_url(url)] = extract_visuals(str(node),url) if node else []
    return html_to_text(str(node)) if node else None


def norm_url(u: str) -> str:
    u = u.split("?")[0].split("#")[0]
    return u.rstrip("/")


def post_id(url: str) -> str:
    return hashlib.sha1(norm_url(url).encode()).hexdigest()[:12]


def load_seen() -> set[str]:
    if not RAW.exists():
        return set()
    with RAW.open(encoding="utf-8") as f:
        return {json.loads(line)["url"] for line in f if line.strip()}


def from_feed(src: dict, since: datetime) -> list[dict]:
    r = get(src["feed_url"])
    if r is None:
        return []
    feed = feedparser.parse(r.content)
    if feed.get('bozo') and not feed.entries:
        _fetch_errors.append('invalid_feed: '+src['feed_url'])
    out = []
    for e in feed.entries:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        if not ts:
            continue
        pub = datetime(*ts[:6], tzinfo=timezone.utc)
        if pub < since:
            continue
        html = ""
        if e.get("content"):
            html = e.content[0].get("value", "")
        out.append({
            "url": norm_url(e.link),
            "title": e.get("title", "").strip(),
            "published": pub.date().isoformat(),
            "date_precision": "day",
            "html": html,
            "tags": [t.get("term") for t in e.get("tags", []) if t.get("term")],
        })
    return out


def from_listing(src: dict, since: datetime) -> list[dict]:
    cfg = src["listing"]
    pat = re.compile(cfg["link_pattern"])
    floor = (since.year, since.month)
    found: dict[str, dict] = {}
    for page in range(1, cfg.get("max_pages", 20) + 1):
        r = get(cfg["url_template"].format(page=page))
        if r is None:
            break
        hits = [(m.group(0), int(m.group(1)), int(m.group(2))) for m in pat.finditer(r.text)]
        if not hits:
            break
        new_on_page = 0
        for path, y, mth in hits:
            url = norm_url(urljoin(cfg["base_url"], path))
            if url in found:
                continue
            new_on_page += 1
            if (y, mth) >= floor:
                found[url] = {"url": url, "title": "", "published": f"{y:04d}-{mth:02d}-01",
                              "date_precision": "month", "html": "", "tags": []}
        oldest = min((y, mth) for _, y, mth in hits)
        if oldest < floor or new_on_page == 0:
            break
    return list(found.values())


def collect(days: int, only: str | None) -> None:
    if not SOURCES.is_file():
        raise SystemExit('수집할 소스를 config/sources.yaml에 설정하세요. 공개판에는 sources.example.yaml이 있습니다.')
    sources = yaml.safe_load(SOURCES.read_text(encoding="utf-8"))["sources"]
    if not sources:
        raise SystemExit('config/sources.yaml에 수집할 공개 피드를 하나 이상 추가하세요.')
    since = datetime.now(timezone.utc) - timedelta(days=days)
    seen = load_seen()
    RAW.parent.mkdir(parents=True, exist_ok=True)
    RUNLOG.parent.mkdir(parents=True, exist_ok=True)
    run = {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "days": days, "sources": {}}

    for src in sources:
        if only and src["id"] != only:
            continue
        print(f"[{src['id']}] {src['name']}")
        _fetch_errors.clear()
        items = {i["url"]: i for i in from_feed(src, since)}
        if src.get("backfill") and src.get("listing"):
            for i in from_listing(src, since):
                items.setdefault(i["url"], i)
        new = [i for u, i in items.items() if u not in seen]
        added = failed = 0
        with RAW.open("a", encoding="utf-8") as f:
            for i in sorted(new, key=lambda x: x["published"]):
                _page_visuals.pop(norm_url(i['url']),None)
                text = html_to_text(i["html"]) if src["body"] == "feed" and i["html"] else page_body(i["url"])
                if not text:
                    failed += 1
                    continue
                if not i["title"]:
                    i["title"] = text.splitlines()[0][:200]
                rec = {
                    "id": post_id(i["url"]),
                    "source": src["id"],
                    "url": i["url"],
                    "title": i["title"],
                    "published": i["published"],
                    "date_precision": i["date_precision"],
                    "tags": i["tags"],
                    "collected_at": run["run_at"],
                    "chars": len(text),
                    "text": text,
                    "visuals": (extract_visuals(i['html'],i['url']) if src['body']=='feed' and i['html']
                                else _page_visuals.get(norm_url(i['url']),[])),
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                seen.add(i["url"])
                added += 1
        run["sources"][src["id"]] = {"in_window": len(items), "new": len(new), "added": added, "failed": failed,
                                      "fetch_errors": list(_fetch_errors)}
        print(f"  기간 내 {len(items)}편, 새 글 {len(new)}편, 저장 {added}편, 본문 실패 {failed}편")

    run['status']='degraded' if any(s['failed'] or s['fetch_errors'] for s in run['sources'].values()) else 'ok'
    with RUNLOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(run, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--only")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    collect(a.days, a.only)
