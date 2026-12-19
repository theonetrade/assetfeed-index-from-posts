#!/usr/bin/env python3
"""Strategy C backtest: periodic cross-sectional long/short book.

Uses the same rules as signals.py:
  - daily index I(coin, day) over pairs ingested by the formation (next midnight), at least MIN_POSTS=10 pairs;
  - z of the day against the previous Z_WINDOW=30 counted days strictly before the day, defined once Z_MIN_DAYS=20 exist;
  - every REBALANCE_DAYS=5 calendar days rank coins by z (ties by name): top ceil(n*0.20) long, bottom floor(n*0.20) short
    (at least MIN_COINS=8 coins with z and a price at the formation), equal weights within each leg, one unit per leg;
  - between rebalances the weights stay unchanged; positions with no price on both days contribute 0 return;
  - entries/exits at the 00:00 UTC close; one-day log returns; fee FEE_BPS=10 per side on turnover (sum of |weight change|).

Prints a JSON summary; --out writes the daily book to CSV. This is an example of the mechanics only, not a promise of
any result: outcomes depend on the data, period and fees.

usage: python3 backtest.py --headlines headlines_assetfeed.parquet --prices prices_1h.parquet [--fee-bps 10] [--out daily.csv]
"""
from __future__ import annotations

import argparse
import json
import math
import sys

import numpy as np
import pandas as pd

from common import (BOTTOM_FRACTION, DAY, FEE_BPS, MIN_COINS, MIN_POSTS, REBALANCE_DAYS, TOP_FRACTION, Z_MIN_DAYS,
                    Z_WINDOW, headline_coin_pairs, load_headlines, load_prices)


def z_cross_section(sums, counts, day_idx, coins):
    out = {}
    for j, coin in enumerate(coins):
        if counts[day_idx, j] < MIN_POSTS:
            continue
        history = np.flatnonzero(counts[:day_idx, j] >= MIN_POSTS)
        if len(history) < Z_MIN_DAYS:
            continue
        history = history[-Z_WINDOW:]
        values = sums[history, j] / counts[history, j]
        mu, sigma = float(values.mean()), float(values.std(ddof=1))
        if not sigma > 0:
            continue
        current = float(sums[day_idx, j] / counts[day_idx, j])
        out[coin] = {"z": float((current - mu) / sigma), "index": current, "n": int(counts[day_idx, j]), "mu": mu, "sigma": sigma}
    return out


def backtest(pairs, px, universe, fee_bps=FEE_BPS):
    coins = sorted(universe)
    coin_idx = {c: i for i, c in enumerate(coins)}
    symbols = [universe[c] for c in coins]
    px = px[[s for s in symbols if s in px.columns]]
    px = px.reindex(columns=symbols)

    start_day = min(pairs["day"].min(), px.index.min().floor("D"))
    end_day = max(pairs["day"].max(), px.index.max().floor("D"))
    days = pd.date_range(start_day, end_day, freq="D", tz="UTC")
    day_idx = {d: i for i, d in enumerate(days)}
    sums = np.zeros((len(days), len(coins)), dtype=float)
    counts = np.zeros((len(days), len(coins)), dtype=int)

    p = pairs.sort_values("ingested_at")
    p_day = p["day"].map(day_idx).to_numpy(dtype=int)
    p_coin = p["coin"].map(coin_idx).to_numpy(dtype=int)
    p_score = p["score"].to_numpy(dtype=float)
    p_ingested_ns = p["ingested_at"].astype("int64").to_numpy()
    pointer = 0

    formations = pd.date_range(pairs["day"].min() + DAY, px.index.max().floor("D"), freq="D", tz="UTC")
    weights_prev = np.zeros(len(coins), dtype=float)
    last_rebalance = None
    rows = []
    rebalances = 0

    for e in formations:
        if e not in px.index:
            continue
        e_next = e + DAY
        if e_next not in px.index:
            continue
        # include every pair available by this formation (point-in-time)
        while pointer < len(p) and p_ingested_ns[pointer] <= e.value:
            di, ci = p_day[pointer], p_coin[pointer]
            sums[di, ci] += p_score[pointer]
            counts[di, ci] += 1
            pointer += 1

        d = e - DAY
        k = day_idx.get(d)
        if k is None:
            continue
        z = z_cross_section(sums, counts, k, coins)
        price_e = px.loc[e]
        price_next = px.loc[e_next]
        eligible = [c for c, r in z.items() if not pd.isna(price_e.get(universe[c])) and not pd.isna(price_next.get(universe[c]))]
        eligible.sort(key=lambda c: (-z[c]["z"], c))

        due = last_rebalance is None or (e - last_rebalance).days >= REBALANCE_DAYS
        if due:
            if len(eligible) >= MIN_COINS:
                n = len(eligible)
                top_size = math.ceil(n * TOP_FRACTION)
                bottom_size = math.floor(n * BOTTOM_FRACTION)
                top = eligible[:top_size]
                bottom = eligible[n - bottom_size:] if bottom_size else []
                w = np.zeros(len(coins), dtype=float)
                if top:
                    w[[coin_idx[c] for c in top]] = 1.0 / len(top)
                if bottom:
                    w[[coin_idx[c] for c in bottom]] = -1.0 / len(bottom)
                last_rebalance = e
                rebalances += 1
                weights = w
            else:
                if last_rebalance is None and weights_prev.sum() == 0:
                    continue
                weights = weights_prev
        else:
            weights = weights_prev

        rr = np.zeros(len(coins), dtype=float)
        for j, symbol in enumerate(symbols):
            if weights[j] != 0 and not pd.isna(price_e.get(symbol)) and not pd.isna(price_next.get(symbol)):
                rr[j] = math.log(float(price_next[symbol]) / float(price_e[symbol]))
        gross = float(np.dot(weights, rr)) * 1e4
        turnover = float(np.abs(weights - weights_prev).sum())
        net = gross - turnover * fee_bps
        if np.any(weights != 0):
            rows.append({
                "date": e.isoformat(), "long_count": int((weights > 0).sum()), "short_count": int((weights < 0).sum()),
                "gross_bps": gross, "turnover": turnover, "net_bps": net,
                "long": [c for c in coins if weights[coin_idx[c]] > 0], "short": [c for c in coins if weights[coin_idx[c]] < 0],
            })
        weights_prev = weights

    daily = pd.DataFrame(rows)
    if daily.empty:
        return {"formations": 0, "rebalances": 0, "active_days": 0, "fee_bps_per_side": fee_bps}, daily
    gross_mean = float(daily["gross_bps"].mean())
    turnover_mean = float(daily["turnover"].mean())
    net_mean = float(daily["net_bps"].mean())
    summary = {
        "formations": len(daily),
        "rebalances": rebalances,
        "first_formation": daily["date"].iloc[0],
        "last_formation": daily["date"].iloc[-1],
        "active_days": int(len(daily)),
        "coins_long_mean": round(float(daily["long_count"].mean()), 1),
        "coins_short_mean": round(float(daily["short_count"].mean()), 1),
        "book_gross_bps_per_day": round(gross_mean, 2),
        "turnover_per_day": round(turnover_mean, 2),
        "break_even_fee_bps": round(gross_mean / turnover_mean, 2) if turnover_mean > 0 else None,
        "book_net_bps_per_day": round(net_mean, 2),
        "book_cumulative_net_pct": round(float(daily["net_bps"].sum()) / 100, 2),
        "fee_bps_per_side": fee_bps,
    }
    return summary, daily


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--headlines", required=True)
    ap.add_argument("--prices", required=True)
    ap.add_argument("--fee-bps", type=float, default=FEE_BPS, help="fee per side on turnover")
    ap.add_argument("--out", help="write daily book rows to this CSV")
    args = ap.parse_args()

    px, universe = load_prices(args.prices)
    pairs = headline_coin_pairs(load_headlines(args.headlines), universe)
    summary, daily = backtest(pairs, px, universe, fee_bps=args.fee_bps)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.out:
        daily.to_csv(args.out, index=False)
        print(f"daily book written to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
