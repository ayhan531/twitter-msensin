import random
import re
import time
import xml.etree.ElementTree as ET
from typing import List, Optional

import requests

GOOGLE_TRENDS_TR_RSS = "https://trends.google.com/trending/rss?geo=TR"
FINANCE_TREND_RSS = "https://news.google.com/rss/search?q=borsa+OR+alt%C4%B1n+OR+dolar+OR+ekonomi+OR+faiz&hl=tr&gl=TR&ceid=TR:tr"

_TREND_CACHE = {"ts": 0.0, "tags": []}
_CACHE_TTL = 1800

KEYWORD_TAGS = {
    "altın": "#altın",
    "dolar": "#dolar",
    "faiz": "#faiz",
    "tcmb": "#tcmb",
    "enflasyon": "#enflasyon",
    "bist": "#BIST100",
    "borsa": "#borsa",
    "bitcoin": "#BTC",
    "btc": "#BTC",
    "kripto": "#kripto",
    "thyao": "#THYAO",
    "asels": "#ASELS",
    "gümüş": "#gümüş",
    "asgari": "#asgariücret",
    "vergi": "#vergi",
    "petrol": "#petrol",
    "fed": "#FED",
}


def fetch_live_trending_tags(limit: int = 10) -> List[str]:
    now = time.time()
    if _TREND_CACHE["tags"] and (now - _TREND_CACHE["ts"]) < _CACHE_TTL:
        return _TREND_CACHE["tags"][:limit]

    tags: List[str] = []
    seen = set()

    def _add(tag: str) -> None:
        k = tag.lower()
        if tag.startswith("#") and len(tag) >= 3 and k not in seen:
            seen.add(k)
            tags.append(tag)

    for url in (FINANCE_TREND_RSS, GOOGLE_TRENDS_TR_RSS):
        try:
            r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.text)
            for item in root.findall(".//item/title")[:14]:
                title = (item.text or "").strip()
                low = title.lower()
                matched = False
                for kw, tg in KEYWORD_TAGS.items():
                    if kw in low:
                        _add(tg)
                        matched = True
                if not matched and "trends" in url:
                    clean = re.sub(r"[^0-9a-zA-ZçğıöşüÇĞİÖŞÜ\s]", "", low).split()
                    cand = "".join(clean[:2])
                    if 3 <= len(cand) <= 18 and not any(b in cand for b in ("ölüm", "cinayet", "kaza", "intihar")):
                        _add(f"#{cand}")
        except Exception:
            continue

    if not tags:
        tags = ["#BIST100", "#borsa", "#altın", "#enflasyon", "#ekonomi"]

    _TREND_CACHE["ts"] = now
    _TREND_CACHE["tags"] = tags
    return tags[:limit]


def enrich_tweet_with_trends(text: str, topic_hint: str = "", limit: int = 276) -> str:
    """Appends 2-3 fresh live gündem/keşfet/borsa hashtags cleanly within X character limit."""
    body = re.sub(r"\s+", " ", (text or "").strip())
    if not body:
        return body

    existing = set(re.findall(r"#\w+", body.lower()))
    live = fetch_live_trending_tags(limit=8)

    pool: List[str] = []
    # Mix 1 live/discovery tag + core borsa + live trend
    pool.append(random.choice(["#gündem", "#fyp", "#ekonomi"]))
    low_all = f"{topic_hint} {body}".lower()
    for kw, tg in KEYWORD_TAGS.items():
        if kw in low_all and tg not in pool:
            pool.append(tg)
    pool.append("#borsa")
    for tg in live[:3]:
        if tg not in pool:
            pool.append(tg)

    out = body
    added = 0
    for tg in pool:
        if tg.lower() in existing:
            continue
        cand = f"{out} {tg}"
        if len(cand) <= limit:
            out = cand
            existing.add(tg.lower())
            added += 1
        if added >= 2:
            break

    if len(out) > limit:
        out = out[: limit - 1].rsplit(" ", 1)[0] + "…"
    return out
