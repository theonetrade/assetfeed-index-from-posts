#!/usr/bin/env python3
"""The Strategy C z-score of one coin on one UTC day.

Builds the coin's daily index for every day (mean stance, days with at least MIN_POSTS pairs, pairs ingested by the
formation), takes the previous Z_WINDOW counted days strictly before the day, and prints mu, sigma (ddof=1), z and
the whole window. z is defined once at least Z_MIN_DAYS counted days exist.

usage: python3 zscore.py --headlines headlines_assetfeed.parquet --coin BTC --day 2026-12-15
"""
from __future__ import annotations

import argparse
import json
import sys

import pandas as pd

from common import DAY, Z_MIN_DAYS, Z_WINDOW, headline_coin_pairs, load_headlines, zscore_for_day


def counted_days(pairs, coin, as_of):
    p = pairs[(pairs["coin"] == coin) & (pairs["ingested_at"] <= as_of)]
    grouped = p.groupby("day")["score"].agg(["count", "mean"])
    return {day: (int(r["count"]), float(r["mean"])) for day, r in grouped.iterrows() if r["count"] >= 10}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--coin", default="BTC")
    ap.add_argument("--day", default="2026-12-15", help="UTC day of the index; the formation is the next midnight")
    args = ap.parse_args()
    pairs = headline_coin_pairs(load_headlines(args.headlines))
    day = pd.Timestamp(args.day, tz="UTC").floor("D")
    coin = args.coin.upper()
    formation = day + DAY
    result, why = zscore_for_day(counted_days(pairs, coin, as_of=formation), day)
    output = {
        "coin": coin, "day": day.date().isoformat(), "formation_utc": formation.isoformat(),
        "rule": f"z = (index - mu) / sigma; mu and sigma (ddof=1) over the previous {Z_WINDOW} counted days "
                f"strictly before the day; defined once {Z_MIN_DAYS} counted days exist; at least 10 pairs per counted day",
    }
    output.update(result if result else {"z": None, "why": why})
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
