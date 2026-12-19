#!/usr/bin/env python3
"""The Strategy C daily index I of one coin on one UTC day.

Reads headlines parquet (from fetch_posts.py), takes pairs about the coin published on the day and already ingested
by the formation (midnight UTC at the end of the day), requires at least MIN_POSTS pairs, and prints the count, mean
stance I and the most positive/negative headlines (headline is empty because AssetFeed does not return post text).

usage: python3 daily_index.py --headlines headlines_assetfeed.parquet --coin BTC --day 2026-12-15
"""
from __future__ import annotations

import argparse
import json
import sys

import pandas as pd

from common import DAY, MIN_POSTS, headline_coin_pairs, load_headlines


def daily_index(pairs, coin, day):
    formation = day + DAY
    on_day = pairs[(pairs["coin"] == coin) & (pairs["day"] == day)]
    counted = on_day[on_day["ingested_at"] <= formation]
    by_score = counted.sort_values("score", ascending=False)
    return {
        "coin": coin, "day": day.date().isoformat(), "formation_utc": formation.isoformat(),
        "pairs_published": len(on_day), "pairs_ingested_by_formation": len(counted),
        "index": float(counted["score"].mean()) if len(counted) else None, "day_counts": len(counted) >= MIN_POSTS,
        "most_positive": [{"score": float(r.score), "headline": str(r.headline)[:120]} for r in by_score.head(3).itertuples()],
        "most_negative": [{"score": float(r.score), "headline": str(r.headline)[:120]} for r in by_score.tail(2).itertuples()],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--day", default="2026-12-15", help="UTC day of the index; the formation is the next midnight")
    args = ap.parse_args()
    pairs = headline_coin_pairs(load_headlines(args.headlines))
    day = pd.Timestamp(args.day, tz="UTC").floor("D")
    print(json.dumps(daily_index(pairs, args.coin.upper(), day), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
