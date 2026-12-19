#!/usr/bin/env python3
"""The Strategy C cross-section at one formation (midnight UTC at the end of --day).

Ranks coins by z descending (ties by name); top ceil(n * 0.20) are long and bottom floor(n * 0.20) are short, with
no sign filter, once at least MIN_COINS coins have a z and a price at the formation. Weights are equal within each
leg (one unit of capital per leg in backtest.py).

usage: python3 signals.py --headlines headlines_assetfeed.parquet --prices prices_1h.parquet --day 2026-12-15
"""
from __future__ import annotations

import argparse
import json
import math
import sys

import pandas as pd

from common import (BOTTOM_FRACTION, DAY, MIN_COINS, TOP_FRACTION, daily_index_table, headline_coin_pairs,
                    load_headlines, load_prices, zscore_for_day)


def signals(pairs, px, universe, day):
    formation = day + DAY
    index_by_coin = daily_index_table(pairs, as_of=formation)
    cross = {}
    for coin, symbol in universe.items():
        result = zscore_for_day(index_by_coin.get(coin, {}), day)
        if result is None:
            continue
        r, _why = result
        has_price = formation in px.index and symbol in px.columns and not pd.isna(px.at[formation, symbol])
        if r is not None and has_price:
            cross[coin] = r
    ranked = sorted(cross.items(), key=lambda kv: (-kv[1]["z"], kv[0]))
    n = len(ranked)
    is_sorted = n >= MIN_COINS
    top_size = math.ceil(n * TOP_FRACTION) if is_sorted else 0
    bottom_size = math.floor(n * BOTTOM_FRACTION) if is_sorted else 0
    rows = []
    for rank, (coin, r) in enumerate(ranked, start=1):
        side = "long" if rank <= top_size else "short" if rank > n - bottom_size else "none"
        rows.append({"rank": rank, "coin": coin, "side": side, **r, "price_at_formation": float(px.at[formation, universe[coin]])})
    return {
        "index_day": day.date().isoformat(), "formation_utc": formation.isoformat(),
        "rule": "rank by z descending, ties by name; top ceil(n*0.20) long, bottom floor(n*0.20) short, no sign filter",
        "coins_with_z": n, "sorted": is_sorted, "top_size": top_size, "bottom_size": bottom_size,
        "long": [r["coin"] for r in rows if r["side"] == "long"],
        "short": [r["coin"] for r in rows if r["side"] == "short"],
        "cross_section": rows,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--prices", required=True)
    ap.add_argument("--day", default="2026-12-15", help="UTC day of the index; the formation is the next midnight")
    args = ap.parse_args()
    px, universe = load_prices(args.prices)
    pairs = headline_coin_pairs(load_headlines(args.headlines), universe)
    day = pd.Timestamp(args.day, tz="UTC").floor("D")
    print(json.dumps(signals(pairs, px, universe, day), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
