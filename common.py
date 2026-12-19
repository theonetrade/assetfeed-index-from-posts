#!/usr/bin/env python3
"""Shared constants and helpers for the Strategy C example.

Strategy C uses AssetFeed labeled posts (stance -1/0/+1 per post x coin mention):
  - keep content types news, opinion, signal, anomaly, education (Data/Spam excluded);
  - keep only posts whose promo label is "none";
  - daily index I(coin, day) = mean stance of its pairs published that UTC day and ingested by the next midnight,
    counting only days with at least MIN_POSTS pairs;
  - z = (I - mu) / sigma, mu/sigma (ddof=1) over the previous Z_WINDOW counted days strictly before the day,
    defined once at least Z_MIN_DAYS counted days exist;
  - every REBALANCE_DAYS calendar days rank coins by z: top TOP_FRACTION long, bottom BOTTOM_FRACTION short,
    equal weights within each leg, one unit of capital per leg.
"""
from __future__ import annotations

import re

import pandas as pd

MIN_POSTS = 10
Z_WINDOW = 30
Z_MIN_DAYS = 20
TOP_FRACTION = 0.20
BOTTOM_FRACTION = 0.20
REBALANCE_DAYS = 5
FEE_BPS = 10.0
MIN_COINS = 8
ALLOWED_CT = ("news", "opinion", "signal", "anomaly", "education")
PROMO_KEEP = "none"
DAY = pd.Timedelta(days=1)


def load_headlines(path):
    """Read the adapter's headlines parquet and apply the Strategy C filters."""
    heads = pd.read_parquet(path)
    missing = {"published_at", "ingested_at", "coins", "score"} - set(heads.columns)
    if missing:
        raise SystemExit(f"headlines file lacks columns: {sorted(missing)}")
    heads = heads.copy()
    heads["published_at"] = pd.to_datetime(heads["published_at"], utc=True)
    heads["ingested_at"] = pd.to_datetime(heads["ingested_at"], utc=True)
    if "headline" not in heads.columns:
        heads["headline"] = ""
    if "promo" in heads.columns:
        heads = heads[heads["promo"].astype(str).str.lower() == PROMO_KEEP]
    if "ct" in heads.columns:
        heads = heads[heads["ct"].astype(str).str.lower().isin(ALLOWED_CT)]
    return heads


def load_prices(path):
    """Read hourly closes (ts, symbol, close) and return (ts x ticker pivot, {ticker: symbol})."""
    prices = pd.read_parquet(path)
    missing = {"ts", "symbol", "close"} - set(prices.columns)
    if missing:
        raise SystemExit(f"prices file lacks columns: {sorted(missing)}")
    prices = prices.copy()
    prices["ts"] = pd.to_datetime(prices["ts"], utc=True)
    px = prices.pivot(index="ts", columns="symbol", values="close").sort_index()
    return px, {ticker(s): s for s in px.columns}


def ticker(symbol):
    """BTCUSDT -> BTC: the coin tag the headlines use."""
    return re.sub(r"-?(USDT|USDC|USD|BUSD)$", "", symbol, flags=re.I).upper()


def headline_coin_pairs(heads, universe=None):
    """One row per post x coin mention; only coins with a price series are kept."""
    pairs = heads.explode("coins").rename(columns={"coins": "coin"})
    pairs["coin"] = pairs["coin"].astype(str).str.upper()
    pairs["day"] = pairs["published_at"].dt.floor("D")
    if universe is not None:
        pairs = pairs[pairs["coin"].isin(universe)].copy()
    return pairs


def daily_index_table(pairs, as_of):
    """coin -> {day -> (n, I)} over the pairs ingested by as_of, days with at least MIN_POSTS pairs."""
    p = pairs[pairs["ingested_at"] <= as_of]
    grouped = p.groupby(["coin", "day"])["score"].agg(["count", "mean"])
    out = {}
    for (coin, day), row in grouped.iterrows():
        if row["count"] >= MIN_POSTS:
            out.setdefault(coin, {})[day] = (int(row["count"]), float(row["mean"]))
    return out


def zscore_for_day(index_of_coin, day):
    """z of day against the coin's previous Z_WINDOW counted days strictly before the day."""
    if day not in index_of_coin:
        return None, f"the day itself does not count (fewer than {MIN_POSTS} pairs)"
    history = sorted(d for d in index_of_coin if d < day)[-Z_WINDOW:]
    if len(history) < Z_MIN_DAYS:
        return None, f"only {len(history)} counted days before the day, {Z_MIN_DAYS} needed"
    values = pd.Series([index_of_coin[d][1] for d in history])
    mu, sigma = float(values.mean()), float(values.std(ddof=1))
    if not sigma > 0:
        return None, "sigma is zero"
    n, index = index_of_coin[day]
    return {
        "index": index, "n": n, "mu": mu, "sigma": sigma, "z": (index - mu) / sigma,
        "history_days": len(history),
        "history": [{"day": d.date().isoformat(), "index": index_of_coin[d][1], "n": index_of_coin[d][0]} for d in history],
    }, None
