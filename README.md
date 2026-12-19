<p align="center">
  <img src="./assets/images/logo.png" height="115px" alt="assetfeed-index-from-posts-example" />
</p>

<p align="center">
  <strong>AssetFeed labels as a cross-sectional crypto signal</strong><br>
  A daily stance index per coin from labeled posts, its z-score and a long/short book rebalanced every five days.<br>
  Six files, one API key, your own prices.
</p>

## Why

AssetFeed reads crypto posts and returns labels, not text. For every coin a post mentions it gives a
stance in {−1, 0, +1}, and for the post itself a content type, a promo flag, the time it entered the
database and the time it was labeled. That is enough to build a signal without ever seeing a
headline. The mean stance of a coin's day says how the coin is being talked about; against the coin's
own recent history, it says how unusual today is. A book long the coins with unusually good posts and
short the coins with unusually bad posts collects whatever drift remains after publication, and the
move of the whole market cancels between the two legs.

This repository is the worked example of that mechanics, one script per step, under the rule the code
docstrings call Strategy C. It fetches the labels through the API, builds the index and the z, ranks
the coins and backtests the book. It ships no data and shows no result: posts are billed to your API
key and prices come from your provider, so every number depends on your period, universe and fees.

## What is inside

Six files. `common.py` holds the constants of the rule and the loaders; the other five are
command-line scripts that import it, print JSON to stdout and notes to stderr.

| File | What it does | Reads |
|---|---|---|
| `fetch_posts.py` | Calls `GET /api/v2/get_labeled_posts` for your coins, keeps the posts labeled `promo = none`, writes one row per post × coin pair to `headlines_assetfeed.parquet` | the API |
| `daily_index.py` | The index of one coin on one UTC day: how many pairs were published, how many were in the database by midnight, their mean stance | headlines |
| `zscore.py` | The z of that coin on that day: the window of the previous 30 counted days, μ, σ, z | headlines |
| `signals.py` | The cross-section of one midnight: every coin with a z and a price, the ranking, which go long and which go short | headlines, prices |
| `backtest.py` | Every midnight of the sample, a rebalance every five days, the book on 00:00 UTC closes; `--out` writes the daily book to a CSV | headlines, prices |
| `common.py` | The constants below, the parquet loaders, the index table and the z of one day | — |

## The rule

The unit of data is the pair post × coin: a post that mentions three coins is three pairs, each with
its own stance in {−1, 0, +1}. Only posts of type `news`, `opinion`, `signal`, `anomaly` and
`education` are used (Data and Spam are cut by the API's `ct` parameter), and only posts labeled
`promo = none`. The constants live in `common.py`:

| Constant | Value | Meaning |
|---|---|---|
| `ALLOWED_CT` | news, opinion, signal, anomaly, education | content types requested from the API and kept on load |
| `PROMO_KEEP` | none | the only promo label kept |
| `MIN_POSTS` | 10 | a coin's day counts when at least ten pairs about it were in the database by midnight UTC |
| `Z_WINDOW` | 30 | z uses the coin's previous 30 counted days, strictly before the day; observed days, not calendar days |
| `Z_MIN_DAYS` | 20 | z is defined once 20 such days exist |
| `MIN_COINS` | 8 | a midnight gives signals when at least eight coins have a z and a price |
| `TOP_FRACTION`, `BOTTOM_FRACTION` | 0.20 | the top ⌈0.2 n⌉ coins go long, the bottom ⌊0.2 n⌋ go short |
| `REBALANCE_DAYS` | 5 | the book is re-ranked every five calendar days and held unchanged in between |
| `FEE_BPS` | 10 | fee a side on every weight change |

1. **The index of the day.** `I` is the mean stance of the coin's pairs published on the UTC day. A
   pair counts only if it was in the database by the formation, midnight UTC at the end of the day,
   where `ingested_at` is the later of the post's ingestion time and its labeling time. The index is
   what was knowable at the time.
2. **The coin against itself.** `z = (I − μ) / σ`, with μ and σ (ddof = 1) over the window. BTC's
   posts are always warmer than a memecoin's, so raw indices are not comparable across coins; z says
   how unusual today is for this coin.
3. **Ranking instead of a threshold.** At midnight the coins are sorted by z descending, ties by
   name. The top 20% go long, the bottom 20% go short, with no filter on the sign of z. On a day when
   the whole market is in good news every z is high, and the relative place in the list removes that
   common background: on a bullish day the book shorts the least bullish coins.
4. **Long minus short removes the market.** Each leg holds one unit of capital with equal weights,
   so the book's return is the mean log return of the longs minus that of the shorts. A move of the
   whole market adds the same to both legs and cancels.
5. **Rebalance on a calendar.** The weights are set at the first midnight with at least eight
   eligible coins and re-ranked every five calendar days after that; between rebalances they stay
   put. A midnight that is due but has fewer than eight eligible coins keeps the previous weights.

Entries and exits are at the close printed at 00:00 UTC; returns are one-day log returns. Fees are
10 bps a side on the turnover of each day, `Σ |w_t − w_{t−1}|`.

## Quick start

Requires Python 3.10+.

```bash
pip install -r requirements.txt          # pandas and pyarrow
export ASSETFEED_API_KEY="your_key"      # or pass --api-key; the script prompts if neither is set
```

Fetch the labels of your universe. Always pass `--entities`: without it the script walks every
entity AssetFeed knows, which is a lot of posts and credits. The window depends on the plan, 90 days
on Ultra.

```bash
python3 fetch_posts.py --entities BTC,ETH,SOL,XRP,DOGE,ADA,AVAX,LINK,DOT,LTC --days 90 --out headlines_assetfeed.parquet
```

It prints a summary: posts returned and billed, posts kept after the promo filter, rows written,
entities with rows and an estimate of the credits spent.

The outputs below come from a synthetic parquet in the same schema; they show the shape of each
answer, not a result. `headline` is always empty because the API returns no text.

One coin, one day: the index and the pairs behind it.

```bash
python3 daily_index.py --headlines headlines_assetfeed.parquet --coin BTC --day 2026-11-15
```

```json
{"coin": "BTC", "day": "2026-11-15", "formation_utc": "2026-11-16T00:00:00+00:00",
 "pairs_published": 24, "pairs_ingested_by_formation": 23, "index": -0.565217, "day_counts": true,
 "most_positive": [{"score": 1.0, "headline": ""}, "..."], "most_negative": [{"score": -1.0, "headline": ""}, "..."]}
```

The z of that day against the coin's previous 30 counted days.

```bash
python3 zscore.py --headlines headlines_assetfeed.parquet --coin BTC --day 2026-11-15
```

```json
{"coin": "BTC", "day": "2026-11-15", "formation_utc": "2026-11-16T00:00:00+00:00",
 "index": -0.565217, "n": 23, "mu": 0.095424, "sigma": 0.226832, "z": -2.912465, "history_days": 30,
 "history": [{"day": "2026-10-15", "index": 0.448276, "n": 29}, "... to 2026-11-13"]}
```

The cross-section of the midnight that ends that day.

```bash
python3 signals.py --headlines headlines_assetfeed.parquet --prices prices_1h.parquet --day 2026-11-15
```

```json
{"index_day": "2026-11-15", "formation_utc": "2026-11-16T00:00:00+00:00",
 "coins_with_z": 10, "sorted": true, "top_size": 2, "bottom_size": 2,
 "long": ["ETH", "SOL"], "short": ["AVAX", "BTC"],
 "cross_section": [{"rank": 1, "coin": "ETH", "side": "long", "z": 1.296534, "index": 0.222222, "n": 18, "price_at_formation": 477.30}, "..."]}
```

The whole sample.

```bash
python3 backtest.py --headlines headlines_assetfeed.parquet --prices prices_1h.parquet --fee-bps 10 --out daily_book.csv
```

The first z needs 20 counted days of history, so the book starts trading on the 22nd day of posts at
the earliest: a 30-day window (Pro) leaves about nine traded days, a 90-day window (Ultra) about ten
weeks. Posts fetched today can be appended to an earlier parquet to extend the sample.

## Outputs

| File | Contents |
|---|---|
| stdout | The JSON summary of every script |
| `headlines_assetfeed.parquet` | From `fetch_posts.py`: one row per post × coin pair, the fields listed under *Bringing your own data* |
| `daily_book.csv` | With `--out`: one row per midnight with a book: date, size of each leg, gross and net return in bps, turnover, the coins long and short |

The summary of `backtest.py`:

| Field | Meaning |
|---|---|
| `formations`, `active_days` | midnights on which the book held positions |
| `rebalances` | midnights on which the weights were re-ranked |
| `first_formation`, `last_formation` | the first and the last midnight with a book |
| `coins_long_mean`, `coins_short_mean` | mean size of each leg |
| `book_gross_bps_per_day` | mean gross log return of the book a day, in bps |
| `turnover_per_day` | mean `Σ \|w_t − w_{t−1}\|` a day; the first day of a book is 2.0, one unit a leg |
| `break_even_fee_bps` | gross divided by turnover: the fee a side at which the book nets zero |
| `book_net_bps_per_day` | gross minus turnover × fee |
| `book_cumulative_net_pct` | the sum of the daily net returns over the sample, in percent |
| `fee_bps_per_side` | the fee used |

## API and credits

- Authorization is `X-Api-Token: <API_KEY>` or `Authorization: Bearer <API_KEY>`; the script sends both.
- `get_labeled_posts` takes `entity` (id, name or ticker), `days` (up to 30 on Pro, 90 on Ultra, 365
  on Enterprise), `ct`, `limit` (up to 100) and `cursor`, and returns `next_cursor` for the next page.
  The script walks the pages of each entity in turn and retries HTTP 429, 502, 503 and 504 with a
  backoff.
- Every post returned is billed, one credit per five posts; errors and empty pages are not. `ct` is
  filtered by the API and costs nothing. `promo` is not, so posts with another promo label are
  received, billed and then dropped. `--max-posts` stops the fetch after that many returned posts.
- The summary of `fetch_posts.py` has `returned_posts_billed`, `kept_posts`, `rows` and
  `credits_estimate`, so a run shows what it cost.

## Bringing your own data

AssetFeed does not supply prices. The scripts stop with `headlines file lacks columns` or
`prices file lacks columns` when a parquet file misses a field. These are the fields and their roles:

| Field | Role |
|---|---|
| `published_at` | the UTC day the pair belongs to |
| `ingested_at` | whether the pair was in the database by midnight; only such pairs count. `fetch_posts.py` sets it to the later of the post's `ingested_at` and `labeled_at` |
| `coins` | the coins the post is about, as a list; one pair per coin |
| `score` | the stance of the post for that coin, −1, 0 or +1 |
| `ct`, `promo` | optional; when present, the loaders keep only the allowed content types and `promo = none` |
| `headline` | optional; empty here, since the API returns no text |
| `direction`, `event_type`, `role`, `entity_id`, `source`, `post_ingested_at`, `labeled_at` | written by `fetch_posts.py` for your own analysis; the scripts do not use them |
| `ts`, `symbol`, `close` | hourly or daily closes from your provider or aggregator (Binance, Bybit, CoinMarketCap, CCData and the like), `ts` in UTC; the midnight takes the close at exactly 00:00 UTC, and `BTCUSDT` maps to the coin tag `BTC` (the suffix `USDT`, `USDC`, `USD` or `BUSD` is cut) |

A midnight absent from the price file is skipped, and the backtest also needs the next midnight to
compute the day's return. Scores computed from price, volume or volatility make z partly a z of past
returns, which carries no spread; the score must come from the post alone, as the AssetFeed stance does.

## Errors

| What you see | What it means |
|---|---|
| `no API key: set ASSETFEED_API_KEY or pass --api-key` | the key was given neither way and stdin is not a terminal, so there was no prompt |
| `AssetFeed API error HTTP <code>: ...` | the API refused the request; the first 500 characters of its answer are printed. 429, 502, 503 and 504 were retried three times first |
| `warning: stopped at --max-posts=N` | the guard fired; the parquet holds what was fetched so far |
| `headlines file lacks columns` / `prices file lacks columns` | a parquet misses one of the required fields above |
| `"z": null` with a `why` field in `zscore.py` | the coin has fewer than 20 counted days before the date, the day itself has fewer than 10 pairs, or σ is zero |
| `"sorted": false` in `signals.py` | fewer than 8 coins have a z and a price at that midnight; no signals |
| `"formations": 0` in `backtest.py` | no midnight ever had eight eligible coins, or the price file has no rows at 00:00 UTC |

## Layout

```
fetch_posts.py                 GET /api/v2/get_labeled_posts → headlines_assetfeed.parquet
common.py                      the constants of the rule, the loaders, the index table and the z of a day
daily_index.py                 the index of one coin on one UTC day
zscore.py                      its z against the previous 30 counted days
signals.py                     the long and short groups of one midnight
backtest.py                    every midnight of the sample, the book rebalanced every five days
requirements.txt               pandas and pyarrow
assets/images/logo.png
```

## Disclaimer

This is an example of the mechanics, not trading advice. The result on your data depends on the
period, the universe of coins, the fees and the quality of the labels. Past performance does not
predict future returns.
