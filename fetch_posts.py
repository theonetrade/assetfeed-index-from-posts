#!/usr/bin/env python3
"""Fetch AssetFeed labeled posts and build headlines_assetfeed.parquet for the Strategy C example.

Uses GET /api/v2/get_labeled_posts with your API key. The API never returns post text or images: each row has
published_at, ingested_at (the later of the post's ingestion time and its labelling time), coins=[ticker],
score=stance (-1/0/+1), source, headline="" and the post labels (ct, promo, direction, event_type, role).

Strategy C filters apply here and again when the offline scripts load the parquet:
  - content types: news, opinion, signal, anomaly, education (also requested from the API via `ct` so Data/Spam are not returned/billed);
  - promo = none (the API has no promo filter, so other promo labels are dropped after receiving the page).
"""
from __future__ import annotations

import argparse
import getpass
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

from common import ALLOWED_CT, PROMO_KEEP

DEFAULT_BASE = "https://api.assetfeed.com/api/v2"
DEFAULT_LIMIT = 100
QUOTES = re.compile(r"-?(USDT|USDC|USD|BUSD)$", re.I)


def api_get(base_url: str, api_key: str, params: dict, timeout: int = 60) -> dict:
    url = f"{base_url.rstrip('/')}/get_labeled_posts?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(
        url,
        headers={"X-Api-Token": api_key, "Authorization": f"Bearer {api_key}", "Accept": "application/json", "User-Agent": "assetfeed-strategy-c-example/1.0"},
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = json.load(response)
            break
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")
            if error.code in (429, 502, 503, 504) and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"AssetFeed API error HTTP {error.code}: {detail[:500]}") from error
        except urllib.error.URLError as error:
            if attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"AssetFeed API connection error: {error}") from error
    if not body.get("success"):
        raise RuntimeError(f"AssetFeed API error: {json.dumps(body)[:500]}")
    return body["data"]


def ticker_of(mention: dict) -> str | None:
    symbol = (mention.get("symbol") or "").strip()
    if not symbol:
        binance = (mention.get("binance_symbol") or "").strip()
        symbol = QUOTES.sub("", binance) if binance else ""
    symbol = symbol.upper()
    return symbol or None


def iso_max(*values: str | None) -> str | None:
    parsed = [pd.to_datetime(value, utc=True) for value in values if value]
    return max(parsed).isoformat() if parsed else None


def fetch_pages(base_url: str, api_key: str, entities: list[str], days: int, ct: str, limit: int, max_posts: int) -> tuple[list[dict], int]:
    posts, seen, returned = [], set(), 0
    for entity in entities or [None]:
        cursor = None
        while True:
            params = {"days": days, "limit": limit, "ct": ct}
            if entity:
                params["entity"] = entity
            if cursor:
                params["cursor"] = cursor
            data = api_get(base_url, api_key, params)
            page = [p for p in data.get("posts", []) if (p.get("labels") or {}).get("promo", PROMO_KEEP).lower() == PROMO_KEEP]
            returned += len(data.get("posts", []))
            for post in page:
                if post["id"] not in seen:
                    seen.add(post["id"])
                    posts.append(post)
            if max_posts and returned >= max_posts:
                print(f"warning: stopped at --max-posts={max_posts} (returned {returned} posts)", file=sys.stderr)
                return posts, returned
            cursor = data.get("next_cursor")
            if not cursor:
                break
            print(f"  {entity or 'all'}: returned {returned} posts ...", file=sys.stderr)
    return posts, returned


def shape(posts: list[dict], targets: set[str]) -> pd.DataFrame:
    rows = []
    for post in posts:
        labels = post.get("labels") or {}
        source = (post.get("source") or {}).get("name")
        effective_ingested = iso_max(post.get("ingested_at"), post.get("labeled_at"))
        if effective_ingested is None:
            continue
        seen_tickers: set[str] = set()
        for index, mention in enumerate(post.get("mentions") or []):
            stance = mention.get("stance")
            if stance is None:
                continue
            ticker = ticker_of(mention)
            if ticker is None or (targets and ticker not in targets) or ticker in seen_tickers:
                continue
            seen_tickers.add(ticker)
            rows.append({
                "id": f"{post['id']}-{index}", "published_at": post.get("published_at"), "ingested_at": effective_ingested,
                "source": source, "headline": "", "coins": [ticker], "n_coins": 1, "news_type": "", "score": float(stance),
                "ct": labels.get("ct"), "promo": labels.get("promo"), "direction": labels.get("direction"),
                "event_type": labels.get("event_type"), "role": mention.get("role"), "entity_id": mention.get("entity_id"),
                "post_ingested_at": post.get("ingested_at"), "labeled_at": post.get("labeled_at"),
            })

    frame = pd.DataFrame(rows, columns=[
        "id", "published_at", "ingested_at", "source", "headline", "coins", "n_coins", "news_type", "score",
        "ct", "promo", "direction", "event_type", "role", "entity_id", "post_ingested_at", "labeled_at",
    ])
    for column in ("published_at", "ingested_at", "post_ingested_at", "labeled_at"):
        if len(frame):
            frame[column] = pd.to_datetime(frame[column], utc=True)
    return frame


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--entities", default="", help="comma-separated tickers of your universe, e.g. BTC,ETH,SOL (empty = all entities)")
    parser.add_argument("--days", type=int, default=30, help="1..365, up to the plan window (Ultra 90)")
    parser.add_argument("--ct", default=",".join(ALLOWED_CT), help="comma-separated content types requested from the API")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="posts per page, 1..100")
    parser.add_argument("--max-posts", type=int, default=0, help="stop after this many returned posts (0 = no guard)")
    parser.add_argument("--out", default="headlines_assetfeed.parquet")
    parser.add_argument("--base-url", default=DEFAULT_BASE)
    parser.add_argument("--api-key", default=os.environ.get("ASSETFEED_API_KEY", ""), help="default: ASSETFEED_API_KEY env var, else prompt")
    args = parser.parse_args()

    if not 1 <= args.limit <= 100:
        parser.error("--limit must be 1..100")
    if not 1 <= args.days <= 365:
        parser.error("--days must be 1..365")
    api_key = args.api_key or (getpass.getpass("AssetFeed API key: ") if sys.stdin.isatty() else "")
    if not api_key:
        parser.error("no API key: set ASSETFEED_API_KEY or pass --api-key")

    entities = [item.strip().upper() for item in args.entities.split(",") if item.strip()]
    targets = set(entities)
    print(f"fetching get_labeled_posts days={args.days} ct={args.ct} entities={','.join(entities) or 'all'} ...", file=sys.stderr)
    posts, returned = fetch_pages(args.base_url, api_key, entities, args.days, args.ct.strip(), args.limit, args.max_posts)
    frame = shape(posts, targets)
    frame.to_parquet(args.out, index=False)

    summary = {
        "out": args.out, "returned_posts_billed": returned, "kept_posts": len(posts), "rows": int(len(frame)),
        "entities_requested": len(entities), "entities_with_rows": int(frame["coins"].map(lambda c: c[0]).nunique()) if len(frame) else 0,
        "credits_estimate": int(math.ceil(returned / 5)) if returned else 0, "days": args.days,
        "ct": [x.strip() for x in args.ct.split(",") if x.strip()], "promo": PROMO_KEEP,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
