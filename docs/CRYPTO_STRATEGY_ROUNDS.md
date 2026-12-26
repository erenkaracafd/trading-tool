# Crypto strategy rounds

This document reports the rounds in which other versions of this project's crypto trading rules are tried against the stored price history. The rules that the application uses today did not pass this test ([the evidence report](CRYPTO_1H_REPLAY_EVIDENCE.md), result CHANGE). The maintainer's decision DEC-1 ([DEVELOPMENT_PLAN.md](../DEVELOPMENT_PLAN.md)) fixed the versions to try, and the limits that judge them, before any version was run. The project trades on paper only, and no real order was placed at any point. Round 1, the versions V1 to V4, and round 2, V5 and V6, are below. Both ended NOT KEEP, so under DEC-1 the strategy is retired and the rounds are over: no version is added after a result is known.

## Round 1: V1 to V4

### 1. Result

**Round 1 ended NOT KEEP: no version meets all KEEP limits of DEC-1 in both periods.** The best version is V4, the one on 4-hour candles with wider stops. It is the only one that meets all limits in 2021-2024, so it was the one tested on the later period, 2025-01-01 to 2026-11-30, and there it misses two of them: after costs its profit factor is 0.902 (at least 1.15 is needed) and its average R is -0.034 (at least +0.07). Before costs its profit factor there is 0.964, so in that period it lost money even without costs.

**What follows under DEC-1 is round 2 (M2-3 of the plan).** Round 2 comes when the best version misses KEEP but has a profit factor of at least 1.15 before costs in 2021-2024, and V4 has 1.426. Round 2 tries V4 with limit orders for the entry (V5), and V5 with 0.75% risk per trade instead of 0.5% (V6).

**The rules.** All versions trade the same eight cryptocurrencies against USDT (BTC, ETH, SOL, XRP, DOGE, ADA, AVAX, LINK). A long position is opened when a candle closes above the highest price of a number of candles before it (the breakout) and above its trend average, with the trend-strength reading ADX above 20, and only while Bitcoin trends up: its price and a faster average both above a slower one. Short positions are the mirror image. The trend average and the Bitcoin averages are exponential moving averages, the volume average of V3 is a simple one. The first stop lies a number of average candle ranges (ATR, over 14 candles) from the entry, kept between 0.5% and 8% of the price; from then on it follows the best price at a distance in ATR and only tightens. There is no take-profit. A trade risks 0.5% of the account, at most four positions are open at once, further limits cap the total open risk, the total value of the positions and the loss of one day, and an entry whose real risk would be less than 35% of the planned risk is skipped. The "present rules" are those of the application today; they are shown for comparison and are not part of the round.

| Rules | Candles | Breakout, candles | Trend average | Bitcoin averages | Extra entry conditions | First stop, ATR | Trailing stop, ATR | Latest entry after the close |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| present rules | 1 hour | 20 | 200 | 100 and 400 | none | 2.0 | 2.5 | 10 minutes |
| V1 | 4 hours | 20 | 50 | 25 and 100 | none | 2.0 | 2.5 | 15 minutes |
| V2 | 1 hour | 48 | 200 | 100 and 400 | none | 2.5 | 3.5 | 10 minutes |
| V3 | 1 hour | 20 | 200 | 100 and 400 | volume above 1.2 times its 20-candle average, and ATR at least 1.2% of the price | 2.0 | 2.5 | 10 minutes |
| V4 | 4 hours | 20 | 50 | 25 and 100 | none | 2.5 | 3.5 | 15 minutes |

**The test** is a replay: the application's own code makes every decision, candle by candle, from only the candles known at that moment, and every fill is charged 0.08% of its value. Every run starts on its own account of 1,000 dollars. DEC-1 judges two periods, 2021-01-01 to 2024-12-31 and 2025-01-01 to the last full month. Round 1 runs V1 to V4 on the first period only. Only the best of them runs on the later period, once, and only when it meets all limits of the first.

**The figures of 2021-01-01 to 2024-12-31**, after costs unless a column says otherwise:

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 400 (1h), 300 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V1 | 4h | 1029 (met) | 1.220 | 1.138 (missed) | +0.103 | +0.070 (missed) | 16.40% (met) | missed |
| V2 | 1h | 1855 (met) | 1.166 | 1.045 (missed) | +0.088 | +0.033 (missed) | 36.83% (missed) | missed |
| V3 | 1h | 1904 (met) | 0.958 | 0.863 (missed) | -0.012 | -0.059 (missed) | 61.43% (missed) | missed |
| V4 | 4h | 766 (met) | 1.426 | 1.353 (met) | +0.222 | +0.194 (met) | 12.52% (met) | met |
| present rules, not part of the round | 1h | 3027 (met) | 1.155 | 0.995 (missed) | +0.079 | +0.009 (missed) | 46.14% (missed) | missed |

V1's average R after costs is +0.06993: it shows as +0.070 and is below the limit of +0.07.

The row of the present rules comes from [the evidence report](CRYPTO_1H_REPLAY_EVIDENCE.md), which ran them on the same 1-hour candles.

**The best version in the later period**, 2025-01-01 to 2026-11-30:

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 200 (1h), 150 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V4, later period | 4h | 338 (met) | 0.964 | 0.902 (missed) | -0.000 | -0.034 (missed) | 16.87% (met) | missed |

Closed trades of the two periods together: 1104. KEEP needs at least 500: met.

What the figures mean:

- **Profit factor:** all gains added up, divided by all losses added up. Above 1 the run made money.
- **R:** the result of a trade divided by what it risked, which is its amount times the distance from the entry to the first stop. An average of +0.07 R means that a trade gains 7% of what it risked.
- **Maximum drawdown:** the largest fall of the account from its highest value so far, measured after each closed trade.
- **Closed trades:** positions still open at the end of a period are not counted.

The rules of DEC-1 for round 1. KEEP needs every limit of the table in both periods; in the later period it needs at least 200 closed trades on 1-hour candles and 150 on 4-hour candles, and at least 1,000 and 500 closed trades of both periods together. The best version is the one with the highest profit factor after costs among those that meet all limits of the first period; if none does, among those with enough trades there, and then the later period is not used. A best version that does not reach KEEP goes on to round 2 only when its profit factor before costs in the first period is at least 1.15; otherwise the strategy is retired.

### 2. How to repeat it

Start from a clone of this repository that has no `storage/history/` folder yet. Both downloads have to start on 2020-10-01: the fingerprints below cover every stored candle before the end of a period, and the indicators are calculated from all of them. The commands are for Windows PowerShell, in the repository's root, with Python 3.13. The candles are public Binance data, and no key is needed.

```powershell
git checkout dfb453c
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h
.venv\Scripts\python.exe -m trade_tool.market_data.history --from 2020-10-01 --timeframe 4h
.venv\Scripts\python.exe -m trade_tool.replay --round-1
```

`--round-1` reads the histories of both periods before it starts, runs V1 to V4 on 2021-2024 and then the best version once on the later period, if it meets all limits of the first. The later period ends with the last full month before the day of the run: the figures here come from December 2026, so it ends on 2026-11-30. From January 2027 on, the command's later period ends on a later month. To get the figures of this document, give the command the day of this run instead:

```powershell
.venv\Scripts\python.exe -c "from datetime import date; from trade_tool.replay.__main__ import main; raise SystemExit(main(['--round-1'], today=date(2026, 12, 26)))"
```

A run writes a Markdown and a JSON file to `storage/replay/`. Each of the two runs made here took about five minutes at full speed. Running the command twice on the same candles gave files that are equal byte for byte.

The run behind this document:

- Commit: `dfb453ca3b2da32da08d7eaa42603ebff9cdb181`
- Candle fingerprints (SHA-256), one for each run:

| Run | Candles | Period | Fingerprint |
| --- | --- | --- | --- |
| V1 | 4h | 2021-01-01 to 2024-12-31 | cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1 |
| V2 | 1h | 2021-01-01 to 2024-12-31 | 06ce3bea705f5f7e09227135229597c48eb5cdd734701f275b96c029f032bfdb |
| V3 | 1h | 2021-01-01 to 2024-12-31 | 06ce3bea705f5f7e09227135229597c48eb5cdd734701f275b96c029f032bfdb |
| V4 | 4h | 2021-01-01 to 2024-12-31 | cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1 |
| V4, later period | 4h | 2025-01-01 to 2026-11-30 | be53d021a53f62689f745a56c765d6d486a4b8a6197121b06983c19d4e7ebea0 |

### 3. What else the runs show

These figures are information only and have no effect on the result. All of them are after costs.

**How certain the averages are.** The standard error of the average R. About two standard errors on either side of the average make the usual 95% range.

| Run | Average R | Standard error |
| --- | --- | --- |
| V1 | +0.070 | 0.047 |
| V2 | +0.033 | 0.036 |
| V3 | -0.059 | 0.028 |
| V4 | +0.194 | 0.079 |
| V4, later period | -0.034 | 0.084 |

**The years**, by the year in which a trade closed. Each cell holds the closed trades, the profit factor and the average R.

| Year | V1 | V2 | V3 | V4 | V4, later period |
| --- | --- | --- | --- | --- | --- |
| 2021 | 291, 0.959, -0.014 | 523, 1.006, +0.011 | 722, 0.907, -0.043 | 213, 1.280, +0.194 | - |
| 2022 | 236, 1.052, +0.031 | 431, 0.867, -0.059 | 490, 0.668, -0.158 | 176, 1.134, +0.073 | - |
| 2023 | 249, 1.432, +0.211 | 441, 1.351, +0.177 | 302, 1.026, +0.021 | 191, 1.632, +0.348 | - |
| 2024 | 253, 1.124, +0.064 | 460, 0.989, +0.006 | 390, 0.915, -0.027 | 186, 1.306, +0.150 | - |
| 2025 | - | - | - | - | 180, 0.760, -0.113 |
| 2026 | - | - | - | - | 158, 1.060, +0.055 |

**Half and double cost.** The same trades at 0.04% and at 0.16% per fill. Each cell holds the profit factor, the average R and the maximum drawdown.

| The same trades at | half the cost | double the cost |
| --- | --- | --- |
| V1 | 1.178, +0.087, 14.56% | 1.063, +0.036, 20.72% |
| V2 | 1.103, +0.060, 26.41% | 0.940, -0.023, 57.97% |
| V3 | 0.909, -0.036, 48.79% | 0.779, -0.106, 88.19% |
| V4 | 1.389, +0.208, 11.75% | 1.285, +0.166, 14.18% |
| V4, later period | 0.932, -0.017, 15.00% | 0.845, -0.069, 21.34% |

**Funding.** The replay books no funding. An estimate of 0.025% per day of the value of every position, long or short, comes to:

| Run | Sum in dollars | Average R per trade |
| --- | --- | --- |
| V1 | 53.41 | +0.010 |
| V2 | 71.08 | +0.007 |
| V3 | 25.18 | +0.004 |
| V4 | 85.57 | +0.016 |
| V4, later period | 26.69 | +0.017 |

**Windows of 40 trades.** Two of the emergency limits that decision DEC-3 sets for the paper run are a drawdown above 22% and more than 20 losses in a row. Every run of 40 trades that closed one after another was held against them.

| Run | Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- | --- |
| V1 | 990 | 0 | 21 | 21 |
| V2 | 1816 | 0 | 20 | 20 |
| V3 | 1865 | 0 | 0 | 0 |
| V4 | 727 | 0 | 0 | 0 |
| V4, later period | 299 | 0 | 20 | 20 |

**First stops on their limits.** The first stop is kept between 0.5% and 8% of the price. The table counts the closed trades whose first stop lies on a limit; the plan expected the upper limit of 8% to apply more often on 4-hour candles (V1 and V4).

| Run | Candles | Closed trades | First stop at 0.5% | First stop at 8% |
| --- | --- | --- | --- | --- |
| V1 | 4h | 1029 | 0 (0.0%) | 231 (22.4%) |
| V2 | 1h | 1855 | 1 (0.1%) | 99 (5.3%) |
| V3 | 1h | 1904 | 0 (0.0%) | 87 (4.6%) |
| V4 | 4h | 766 | 0 (0.0%) | 282 (36.8%) |
| V4, later period | 4h | 338 | 0 (0.0%) | 38 (11.2%) |

### 4. Limits of the method

- The way of the price inside a candle is not known. A stop is compared with the high and the low of the candle, and the trailing stop moves only after a candle has closed.
- There is no slippage beyond the cost of 0.08% per fill.
- Funding is not booked; the figure in section 3 is only an estimate.
- The application is taken to run all the time: every candle is looked at, and every entry is made at the opening price of the next candle.
- The eight pairs are those of today's list. A list chosen at the start of the first period could have held other pairs.
- The limits of DEC-1 were set after an estimate for 2024 to 2026 was known.
- The maximum drawdown is measured after each closed trade, so the losses of positions that are still open are not in it.
- The candles are Binance's as they are. The one-hour history lacks 20 candles in 10 gaps between late 2020 and March 2023, the same for all eight pairs; the four-hour history lacks none.
- The versions were written after the results of 2024 to 2026 were known.
- The best of four versions looks better than it is, because it was picked for its result.

### 5. The full report

This is the Markdown file that the command wrote, with its headings moved three levels down. The JSON file of the same run also lists every trade; it is not part of the repository, and the commands of section 2 write it again.

#### Round 1 of the versions: NOT KEEP

Commit: dfb453ca3b2da32da08d7eaa42603ebff9cdb181

Result: NOT KEEP
Best version: V4
Next: ROUND 2

Reason: V4 has the highest profit factor after costs among the versions that meet all KEEP limits in the first period. In the later period it misses these limits: profit factor, average R.
What follows: round 2 (M2-3), because V4 has a profit factor of at least 1.15 before costs in the first period.

##### The versions on 2021-01-01 to 2024-12-31

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 400 (1h), 300 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V1 | 4h | 1029 (met) | 1.220 | 1.138 (missed) | +0.103 | +0.070 (missed) | 16.40% (met) | missed |
| V2 | 1h | 1855 (met) | 1.166 | 1.045 (missed) | +0.088 | +0.033 (missed) | 36.83% (missed) | missed |
| V3 | 1h | 1904 (met) | 0.958 | 0.863 (missed) | -0.012 | -0.059 (missed) | 61.43% (missed) | missed |
| V4 | 4h | 766 (met) | 1.426 | 1.353 (met) | +0.222 | +0.194 (met) | 12.52% (met) | met |

##### V4 on 2025-01-01 to 2026-11-30

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 200 (1h), 150 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V4 | 4h | 338 (met) | 0.964 | 0.902 (missed) | -0.000 | -0.034 (missed) | 16.87% (met) | missed |

Closed trades of the two periods together: 1104. KEEP needs at least 500: met.

##### Report of V1: 2021-01-01 to 2024-12-31

- Period: 2021-01-01 to 2024-12-31 (UTC days, both included)
- Candles: SHA-256 cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1
- Setting start: "2021-01-01T00:00:00+00:00"
- Setting end: "2025-01-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "4h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "4h", "breakout_lookback": 20, "trend_ema_period": 50, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 25, "regime_slow_ema": 100, "trailing_atr_multiplier": 2.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 15, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.0, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 1029 | at least 300 | met |
| Profit factor | 1.220 | 1.138 | at least 1.15 | missed |
| Average R | +0.103 | +0.070 | at least +0.07 | missed |
| Maximum drawdown | - | 16.40% | at most 25% | met |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.047 |
| Profit factor in R | 1.150 |
| Trades per month | 21.4 |
| Positions open at the end | 1 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 231 |
| Funding estimate, sum in dollars | 53.41 |
| Funding estimate, average R | +0.010 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 1290.14 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 1.178 | +0.087 | 14.56% |
| double the cost | 1.063 | +0.036 | 20.72% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 990 | 0 | 21 | 21 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021 | 291 | 0.959 | -0.014 |
| 2022 | 236 | 1.052 | +0.031 |
| 2023 | 249 | 1.432 | +0.211 |
| 2024 | 253 | 1.124 | +0.064 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021-Q1 | 78 | 0.954 | -0.019 |
| 2021-Q2 | 81 | 0.907 | -0.046 |
| 2021-Q3 | 65 | 1.479 | +0.208 |
| 2021-Q4 | 67 | 0.586 | -0.185 |
| 2022-Q1 | 68 | 0.871 | -0.057 |
| 2022-Q2 | 52 | 1.976 | +0.322 |
| 2022-Q3 | 57 | 0.425 | -0.250 |
| 2022-Q4 | 59 | 1.358 | +0.148 |
| 2023-Q1 | 59 | 1.097 | +0.064 |
| 2023-Q2 | 63 | 1.024 | +0.021 |
| 2023-Q3 | 53 | 1.441 | +0.227 |
| 2023-Q4 | 74 | 2.004 | +0.479 |
| 2024-Q1 | 75 | 0.586 | -0.198 |
| 2024-Q2 | 64 | 0.504 | -0.244 |
| 2024-Q3 | 58 | 1.479 | +0.222 |
| 2024-Q4 | 56 | 2.317 | +0.603 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 623 | 1.242 | +0.120 |
| SHORT | 406 | 0.963 | -0.006 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 117 | 1.798 | +0.323 |
| AVAX/USDT | 149 | 1.116 | +0.072 |
| BTC/USDT | 118 | 1.409 | +0.179 |
| DOGE/USDT | 110 | 1.104 | +0.065 |
| ETH/USDT | 138 | 1.079 | +0.038 |
| LINK/USDT | 136 | 0.761 | -0.134 |
| SOL/USDT | 155 | 1.040 | +0.034 |
| XRP/USDT | 106 | 1.067 | +0.028 |

##### Report of V2: 2021-01-01 to 2024-12-31

- Period: 2021-01-01 to 2024-12-31 (UTC days, both included)
- Candles: SHA-256 06ce3bea705f5f7e09227135229597c48eb5cdd734701f275b96c029f032bfdb
- Setting start: "2021-01-01T00:00:00+00:00"
- Setting end: "2025-01-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "1h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "1h", "breakout_lookback": 48, "trend_ema_period": 200, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 100, "regime_slow_ema": 400, "trailing_atr_multiplier": 3.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 10, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.5, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 1855 | at least 400 | met |
| Profit factor | 1.166 | 1.045 | at least 1.15 | missed |
| Average R | +0.088 | +0.033 | at least +0.07 | missed |
| Maximum drawdown | - | 36.83% | at most 25% | missed |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.036 |
| Profit factor in R | 1.066 |
| Trades per month | 38.6 |
| Positions open at the end | 0 |
| Entries skipped by the minimum risk (DEC-4) | 1 |
| First stops at the lower limit (0.5% of the price) | 1 |
| First stops at the upper limit (8% of the price) | 99 |
| Funding estimate, sum in dollars | 71.08 |
| Funding estimate, average R | +0.007 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 1217.16 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 1.103 | +0.060 | 26.41% |
| double the cost | 0.940 | -0.023 | 57.97% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 1816 | 0 | 20 | 20 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021 | 523 | 1.006 | +0.011 |
| 2022 | 431 | 0.867 | -0.059 |
| 2023 | 441 | 1.351 | +0.177 |
| 2024 | 460 | 0.989 | +0.006 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021-Q1 | 144 | 1.166 | +0.090 |
| 2021-Q2 | 122 | 0.993 | +0.003 |
| 2021-Q3 | 140 | 0.887 | -0.053 |
| 2021-Q4 | 117 | 0.972 | -0.003 |
| 2022-Q1 | 123 | 0.682 | -0.173 |
| 2022-Q2 | 97 | 1.441 | +0.219 |
| 2022-Q3 | 96 | 0.579 | -0.218 |
| 2022-Q4 | 115 | 0.906 | -0.040 |
| 2023-Q1 | 104 | 1.046 | +0.040 |
| 2023-Q2 | 102 | 1.114 | +0.075 |
| 2023-Q3 | 111 | 1.062 | +0.052 |
| 2023-Q4 | 124 | 2.042 | +0.488 |
| 2024-Q1 | 110 | 1.154 | +0.073 |
| 2024-Q2 | 112 | 0.482 | -0.299 |
| 2024-Q3 | 108 | 1.249 | +0.142 |
| 2024-Q4 | 130 | 1.146 | +0.099 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 1062 | 1.184 | +0.096 |
| SHORT | 793 | 0.860 | -0.053 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 211 | 1.499 | +0.236 |
| AVAX/USDT | 260 | 1.066 | +0.040 |
| BTC/USDT | 222 | 0.845 | -0.068 |
| DOGE/USDT | 204 | 1.031 | +0.022 |
| ETH/USDT | 251 | 1.150 | +0.079 |
| LINK/USDT | 251 | 0.839 | -0.059 |
| SOL/USDT | 267 | 1.170 | +0.093 |
| XRP/USDT | 189 | 0.830 | -0.100 |

##### Report of V3: 2021-01-01 to 2024-12-31

- Period: 2021-01-01 to 2024-12-31 (UTC days, both included)
- Candles: SHA-256 06ce3bea705f5f7e09227135229597c48eb5cdd734701f275b96c029f032bfdb
- Setting start: "2021-01-01T00:00:00+00:00"
- Setting end: "2025-01-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "1h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "1h", "breakout_lookback": 20, "trend_ema_period": 200, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 100, "regime_slow_ema": 400, "trailing_atr_multiplier": 2.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 10, "min_volume_ratio": 1.2, "min_atr_pct": 1.2}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.0, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 1904 | at least 400 | met |
| Profit factor | 0.958 | 0.863 | at least 1.15 | missed |
| Average R | -0.012 | -0.059 | at least +0.07 | missed |
| Maximum drawdown | - | 61.43% | at most 25% | missed |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.028 |
| Profit factor in R | 0.871 |
| Trades per month | 39.7 |
| Positions open at the end | 0 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 87 |
| Funding estimate, sum in dollars | 25.18 |
| Funding estimate, average R | +0.004 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 535.95 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 0.909 | -0.036 | 48.79% |
| double the cost | 0.779 | -0.106 | 88.19% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 1865 | 0 | 0 | 0 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021 | 722 | 0.907 | -0.043 |
| 2022 | 490 | 0.668 | -0.158 |
| 2023 | 302 | 1.026 | +0.021 |
| 2024 | 390 | 0.915 | -0.027 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021-Q1 | 194 | 1.139 | +0.066 |
| 2021-Q2 | 180 | 1.116 | +0.053 |
| 2021-Q3 | 189 | 0.791 | -0.097 |
| 2021-Q4 | 159 | 0.542 | -0.220 |
| 2022-Q1 | 138 | 0.808 | -0.080 |
| 2022-Q2 | 147 | 0.759 | -0.101 |
| 2022-Q3 | 118 | 0.497 | -0.243 |
| 2022-Q4 | 87 | 0.481 | -0.260 |
| 2023-Q1 | 100 | 0.805 | -0.094 |
| 2023-Q2 | 57 | 0.876 | -0.044 |
| 2023-Q3 | 32 | 0.986 | +0.011 |
| 2023-Q4 | 113 | 1.364 | +0.159 |
| 2024-Q1 | 100 | 0.443 | -0.287 |
| 2024-Q2 | 79 | 0.500 | -0.257 |
| 2024-Q3 | 93 | 1.181 | +0.083 |
| 2024-Q4 | 118 | 1.552 | +0.261 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 1056 | 1.049 | +0.026 |
| SHORT | 848 | 0.643 | -0.165 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 231 | 0.988 | +0.014 |
| AVAX/USDT | 316 | 0.944 | -0.031 |
| BTC/USDT | 87 | 0.331 | -0.367 |
| DOGE/USDT | 263 | 1.007 | -0.004 |
| ETH/USDT | 156 | 0.961 | -0.038 |
| LINK/USDT | 299 | 0.746 | -0.094 |
| SOL/USDT | 374 | 0.903 | -0.049 |
| XRP/USDT | 178 | 0.749 | -0.116 |

##### Report of V4: 2021-01-01 to 2024-12-31

- Period: 2021-01-01 to 2024-12-31 (UTC days, both included)
- Candles: SHA-256 cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1
- Setting start: "2021-01-01T00:00:00+00:00"
- Setting end: "2025-01-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "4h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "4h", "breakout_lookback": 20, "trend_ema_period": 50, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 25, "regime_slow_ema": 100, "trailing_atr_multiplier": 3.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 15, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.5, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 766 | at least 300 | met |
| Profit factor | 1.426 | 1.353 | at least 1.15 | met |
| Average R | +0.222 | +0.194 | at least +0.07 | met |
| Maximum drawdown | - | 12.52% | at most 25% | met |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.079 |
| Profit factor in R | 1.389 |
| Trades per month | 16.0 |
| Positions open at the end | 2 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 282 |
| Funding estimate, sum in dollars | 85.57 |
| Funding estimate, average R | +0.016 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 1748.56 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 1.389 | +0.208 | 11.75% |
| double the cost | 1.285 | +0.166 | 14.18% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 727 | 0 | 0 | 0 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021 | 213 | 1.280 | +0.194 |
| 2022 | 176 | 1.134 | +0.073 |
| 2023 | 191 | 1.632 | +0.348 |
| 2024 | 186 | 1.306 | +0.150 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021-Q1 | 59 | 1.477 | +0.355 |
| 2021-Q2 | 68 | 0.817 | -0.116 |
| 2021-Q3 | 39 | 3.127 | +0.967 |
| 2021-Q4 | 47 | 0.593 | -0.200 |
| 2022-Q1 | 38 | 1.356 | +0.171 |
| 2022-Q2 | 43 | 2.151 | +0.468 |
| 2022-Q3 | 44 | 0.554 | -0.182 |
| 2022-Q4 | 51 | 0.777 | -0.113 |
| 2023-Q1 | 44 | 1.670 | +0.467 |
| 2023-Q2 | 49 | 1.054 | +0.037 |
| 2023-Q3 | 47 | 1.000 | +0.013 |
| 2023-Q4 | 51 | 2.624 | +0.851 |
| 2024-Q1 | 53 | 0.873 | -0.053 |
| 2024-Q2 | 50 | 0.579 | -0.198 |
| 2024-Q3 | 41 | 1.839 | +0.304 |
| 2024-Q4 | 42 | 2.411 | +0.669 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 446 | 1.574 | +0.337 |
| SHORT | 320 | 0.986 | -0.006 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 92 | 1.468 | +0.199 |
| AVAX/USDT | 115 | 1.498 | +0.395 |
| BTC/USDT | 86 | 2.069 | +0.424 |
| DOGE/USDT | 82 | 0.880 | -0.035 |
| ETH/USDT | 90 | 1.752 | +0.338 |
| LINK/USDT | 103 | 0.852 | -0.083 |
| SOL/USDT | 115 | 1.501 | +0.264 |
| XRP/USDT | 83 | 1.028 | -0.015 |

##### Report of V4: 2025-01-01 to 2026-11-30

- Period: 2025-01-01 to 2026-11-30 (UTC days, both included)
- Candles: SHA-256 be53d021a53f62689f745a56c765d6d486a4b8a6197121b06983c19d4e7ebea0
- Setting start: "2025-01-01T00:00:00+00:00"
- Setting end: "2026-12-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "4h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "4h", "breakout_lookback": 20, "trend_ema_period": 50, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 25, "regime_slow_ema": 100, "trailing_atr_multiplier": 3.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 15, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.5, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 338 | at least 150 | met |
| Profit factor | 0.964 | 0.902 | at least 1.15 | missed |
| Average R | -0.000 | -0.034 | at least +0.07 | missed |
| Maximum drawdown | - | 16.87% | at most 25% | met |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.084 |
| Profit factor in R | 0.935 |
| Trades per month | 14.7 |
| Positions open at the end | 2 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 38 |
| Funding estimate, sum in dollars | 26.69 |
| Funding estimate, average R | +0.017 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 796.86 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 0.932 | -0.017 | 15.00% |
| double the cost | 0.845 | -0.069 | 21.34% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 299 | 0 | 20 | 20 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025 | 180 | 0.760 | -0.113 |
| 2026 | 158 | 1.060 | +0.055 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025-Q1 | 47 | 0.512 | -0.261 |
| 2025-Q2 | 44 | 0.868 | -0.060 |
| 2025-Q3 | 50 | 1.024 | +0.031 |
| 2025-Q4 | 39 | 0.571 | -0.178 |
| 2026-Q1 | 46 | 0.880 | -0.045 |
| 2026-Q2 | 38 | 1.421 | +0.225 |
| 2026-Q3 | 46 | 0.894 | -0.044 |
| 2026-Q4 | 28 | 1.264 | +0.150 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 163 | 0.836 | -0.078 |
| SHORT | 175 | 0.975 | +0.006 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 34 | 2.078 | +0.453 |
| AVAX/USDT | 38 | 0.741 | -0.109 |
| BTC/USDT | 49 | 0.841 | -0.081 |
| DOGE/USDT | 37 | 0.899 | -0.040 |
| ETH/USDT | 42 | 1.002 | +0.025 |
| LINK/USDT | 44 | 0.833 | -0.069 |
| SOL/USDT | 50 | 0.748 | -0.116 |
| XRP/USDT | 44 | 0.610 | -0.221 |

## Round 2: V5 and V6

### 1. Result

**Round 2 ended NOT KEEP: neither V5 nor V6 meets all KEEP limits of DEC-1 in both periods.** Both meet them all in 2021-2024, so both were run once on the later period, 2025-01-01 to 2026-11-30, and there both miss the same two: after costs the profit factor is 0.911 for V5 and 0.893 for V6 (at least 1.15 is needed), and the average R of both is -0.030 (at least +0.07). Before costs their profit factors there are 0.953 and 0.934, so in that period both lost money even without costs.

**What follows under DEC-1 is that the strategy is retired.** Neither round has a version that reaches KEEP, and DEC-1 adds no version after a result is known, so the rounds are over. Carrying this out in the application is a step of its own in the plan (M2-4).

The limit orders changed little. In 2021-2024 V5 reaches a profit factor of 1.316 where V4 of round 1, which entered at the market price, reaches 1.353; in the later period the figures are 0.911 and 0.902.

**The rules.** Round 2 takes V4, the best version of round 1, and changes how it enters. V4 opens a position at the opening price of the candle after the signal. V5 places a limit order at the closing price of the signal candle instead, which stands for 15 minutes. The order is filled only when the price trades beyond it within those minutes, judged by one-minute candles: below it for a long, above it for a short; a price that only touches it fills nothing. An order that is not filled makes no trade, and the signal is not tried again; until its step is over it keeps its place among the four positions, its money and its share of the risk. The entry of a filled order is charged 0.03% of its value and the exit 0.08% as before, and the first stop is measured from the limit. V6 is V5 with 0.75% risk per trade instead of 0.5%. Everything else is V4, as round 1 describes it. V6 is calculated for information: when both pass, V5 wins.

**The test** is the replay of round 1, and every run starts on its own account of 1,000 dollars. Round 2 runs V5 and V6 on 2021-2024, and each of them that meets all limits there runs once on the later period.

**The figures of 2021-01-01 to 2024-12-31**, after costs unless a column says otherwise:

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 300 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V5 | 4h | 758 (met) | 1.364 | 1.316 (met) | +0.200 | +0.180 (met) | 12.20% (met) | met |
| V6 | 4h | 758 (met) | 1.345 | 1.297 (met) | +0.200 | +0.180 (met) | 17.85% (met) | met |
| V4 of round 1, not part of the round | 4h | 766 (met) | 1.426 | 1.353 (met) | +0.222 | +0.194 (met) | 12.52% (met) | met |

The row of V4 comes from round 1, where V4 entered at the market price; it is here for comparison only.

**The later period**, 2025-01-01 to 2026-11-30, only for the versions that meet all limits of the first:

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 150 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V5, later period | 4h | 332 (met) | 0.953 | 0.911 (missed) | -0.007 | -0.030 (missed) | 16.28% (met) | missed |
| V6, later period | 4h | 332 (met) | 0.934 | 0.893 (missed) | -0.007 | -0.030 (missed) | 24.54% (met) | missed |
| V4 of round 1, later period, not part of the round | 4h | 338 (met) | 0.964 | 0.902 (missed) | -0.000 | -0.034 (missed) | 16.87% (met) | missed |

Closed trades of the two periods together: V5 1090 (met), V6 1090 (met). KEEP needs at least 500.

**Orders placed and filled.** Every limit order a run placed, and those among them that the price reached:

| Run | Period | Orders placed | Orders filled | Share filled |
| --- | --- | --- | --- | --- |
| V5 | 2021-01-01 to 2024-12-31 | 805 | 760 | 94.4% |
| V6 | 2021-01-01 to 2024-12-31 | 805 | 760 | 94.4% |
| V5, later period | 2025-01-01 to 2026-11-30 | 362 | 334 | 92.3% |
| V6, later period | 2025-01-01 to 2026-11-30 | 362 | 334 | 92.3% |

The figures mean what they mean in round 1.

### 2. How to repeat it

Start from a clone of this repository that has no `storage/history/` folder yet. The download of the 4-hour candles has to start on 2020-10-01: the fingerprints below cover every stored candle before the end of a period, and the indicators are calculated from all of them. The commands are for Windows PowerShell, in the repository's root, with Python 3.13. All candles are public Binance data, and no key is needed.

```powershell
git checkout e0502b3
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m trade_tool.market_data.history --from 2020-10-01 --timeframe 4h
.venv\Scripts\python.exe -m trade_tool.replay.entry_minutes
.venv\Scripts\python.exe -m trade_tool.replay --round-2
```

`entry_minutes` asks Binance for the 15 one-minute candles after every signal candle of V4 in both periods; for the 4,530 signals of this run it took 26 minutes. `--round-2` reads the candles and the minutes before it starts, runs V5 and V6 on 2021-2024 and then, once, each that meets all limits there on the later period. Both commands end the later period with the last full month before the day they run: the figures here come from December 2026, so it ends on 2026-11-30. From January 2027 on, both take a later month, and the file of minutes then holds more windows than this run's. To get the figures of this document, give both commands the day of this run instead of the last two lines above:

```powershell
.venv\Scripts\python.exe -c "from datetime import date; from trade_tool.replay.entry_minutes import main; raise SystemExit(main([], today=date(2026, 12, 26)))"
.venv\Scripts\python.exe -c "from datetime import date; from trade_tool.replay.__main__ import main; raise SystemExit(main(['--round-2'], today=date(2026, 12, 26)))"
```

A run writes a Markdown and a JSON file to `storage/replay/`. Each of the two runs made here took about two minutes at full speed. Running the command twice on the same files gave files that are equal byte for byte.

The run behind this document:

- Commit: `e0502b32f83b0da46bd8eaac3e44f5586883d1ea`
- Minutes after the signals: SHA-256 `88fd22045793b95991d16cdb82eec48ba586802f7bbec4c5d604ad165398e403`, 4530 windows, 0 of them without a candle
- Candle fingerprints (SHA-256), one for each run:

| Run | Candles | Period | Fingerprint |
| --- | --- | --- | --- |
| V5 | 4h | 2021-01-01 to 2024-12-31 | cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1 |
| V6 | 4h | 2021-01-01 to 2024-12-31 | cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1 |
| V5, later period | 4h | 2025-01-01 to 2026-11-30 | be53d021a53f62689f745a56c765d6d486a4b8a6197121b06983c19d4e7ebea0 |
| V6, later period | 4h | 2025-01-01 to 2026-11-30 | be53d021a53f62689f745a56c765d6d486a4b8a6197121b06983c19d4e7ebea0 |

### 3. What else the runs show

These figures are information only and have no effect on the result. All of them are after costs.

**How certain the averages are.** The standard error of the average R. About two standard errors on either side of the average make the usual 95% range.

| Run | Average R | Standard error |
| --- | --- | --- |
| V5 | +0.180 | 0.079 |
| V6 | +0.180 | 0.079 |
| V5, later period | -0.030 | 0.086 |
| V6, later period | -0.030 | 0.086 |

**The years**, by the year in which a trade closed. Each cell holds the closed trades, the profit factor and the average R.

| Year | V5 | V6 | V5, later period | V6, later period |
| --- | --- | --- | --- | --- |
| 2021 | 212, 1.289, +0.199 | 212, 1.264, +0.199 | - | - |
| 2022 | 171, 1.143, +0.077 | 171, 1.129, +0.077 | - | - |
| 2023 | 190, 1.604, +0.337 | 190, 1.576, +0.337 | - | - |
| 2024 | 185, 1.179, +0.093 | 185, 1.170, +0.093 | - | - |
| 2025 | - | - | 178, 0.766, -0.109 | 178, 0.753, -0.109 |
| 2026 | - | - | 154, 1.073, +0.061 | 154, 1.053, +0.061 |

**Half and double cost.** The same trades at half and at double of both costs: 0.015% and 0.04% per fill, or 0.06% and 0.16%. Each cell holds the profit factor, the average R and the maximum drawdown.

| The same trades at | half the cost | double the cost |
| --- | --- | --- |
| V5 | 1.340, +0.190, 11.67% | 1.270, +0.161, 13.30% |
| V6 | 1.321, +0.190, 16.99% | 1.251, +0.161, 19.67% |
| V5, later period | 0.932, -0.018, 14.79% | 0.871, -0.053, 19.27% |
| V6, later period | 0.913, -0.018, 22.41% | 0.854, -0.053, 28.81% |

**Funding.** The replay books no funding. An estimate of 0.025% per day of the value of every position, long or short, comes to:

| Run | Sum in dollars | Average R per trade |
| --- | --- | --- |
| V5 | 83.59 | +0.016 |
| V6 | 144.69 | +0.016 |
| V5, later period | 26.26 | +0.018 |
| V6, later period | 37.28 | +0.018 |

**Windows of 40 trades.** Every run of 40 trades that closed one after another, held against two of the emergency limits of DEC-3:

| Run | Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- | --- |
| V5 | 719 | 0 | 0 | 0 |
| V6 | 719 | 0 | 0 | 0 |
| V5, later period | 293 | 0 | 20 | 20 |
| V6, later period | 293 | 0 | 20 | 20 |

**First stops on their limits.** The closed trades whose first stop lies on the limit of 0.5% or of 8% of the price:

| Run | Candles | Closed trades | First stop at 0.5% | First stop at 8% |
| --- | --- | --- | --- | --- |
| V5 | 4h | 758 | 0 (0.0%) | 280 (36.9%) |
| V6 | 4h | 758 | 0 (0.0%) | 280 (36.9%) |
| V5, later period | 4h | 332 | 0 (0.0%) | 37 (11.1%) |
| V6, later period | 4h | 332 | 0 (0.0%) | 37 (11.1%) |

### 4. Limits of the method

- Whether an order is filled is judged by one-minute candles of the spot market and by the price trading beyond the limit, not by the place in the queue.
- An order that is reached is taken as filled completely.
- The cost of 0.03% assumes that the order rests in the book.
- A filled order counts as a position from the opening of its candle, so the trailing stop after that candle can take a high of the minutes before the fill (for a short, a low).
- The way of the price inside a candle is not known. A stop is compared with the high and the low of the candle, and the trailing stop moves only after a candle has closed.
- There is no slippage beyond these costs.
- Funding is not booked; the figure in section 3 is only an estimate.
- The application is taken to run all the time: every candle is looked at, and every order is placed when its signal candle closes.
- The eight pairs are those of today's list. A list chosen at the start of the first period could have held other pairs.
- The limits of DEC-1 were set after an estimate for 2024 to 2026 was known.
- The maximum drawdown is measured after each closed trade, so the losses of positions that are still open are not in it.
- The candles are Binance's as they are. The four-hour history lacks none, and each of the 4,530 windows of minutes holds all 15 candles.
- The versions were written after the results of 2024 to 2026 were known.
- V5 and V6 are built on V4, which was picked for its result, so they look better than they are.
- The later period was already used in round 1, for V4, whose signals V5 and V6 share. It is not new data for them.

### 5. The full report

This is the Markdown file that the command wrote, with its headings moved three levels down. The JSON file of the same run also lists every trade; it is not part of the repository, and the commands of section 2 write it again.

#### Round 2 of the versions: NOT KEEP

Commit: e0502b32f83b0da46bd8eaac3e44f5586883d1ea
Entry minutes: SHA-256 88fd22045793b95991d16cdb82eec48ba586802f7bbec4c5d604ad165398e403, 4530 windows, 0 of them without a candle

Result: NOT KEEP
Version to adopt: none
Next: RETIRE

Reason: V5 misses these limits in the later period: profit factor, average R. V6 misses these limits in the later period: profit factor, average R.
What follows: the strategy is retired, because no version meets all KEEP limits of both periods.

##### The versions on 2021-01-01 to 2024-12-31

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 400 (1h), 300 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V5 | 4h | 758 (met) | 1.364 | 1.316 (met) | +0.200 | +0.180 (met) | 12.20% (met) | met |
| V6 | 4h | 758 (met) | 1.345 | 1.297 (met) | +0.200 | +0.180 (met) | 17.85% (met) | met |

##### V5 on 2025-01-01 to 2026-11-30

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 200 (1h), 150 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V5 | 4h | 332 (met) | 0.953 | 0.911 (missed) | -0.007 | -0.030 (missed) | 16.28% (met) | missed |

Closed trades of the two periods together: 1090. KEEP needs at least 500: met.

##### V6 on 2025-01-01 to 2026-11-30

| Version | Candles | Closed trades | Profit factor before costs | Profit factor | Average R before costs | Average R | Maximum drawdown | All limits |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| KEEP limit | - | at least 200 (1h), 150 (4h) | - | at least 1.15 | - | at least +0.07 | at most 25% | - |
| V6 | 4h | 332 (met) | 0.934 | 0.893 (missed) | -0.007 | -0.030 (missed) | 24.54% (met) | missed |

Closed trades of the two periods together: 1090. KEEP needs at least 500: met.

##### Report of V5: 2021-01-01 to 2024-12-31

- Period: 2021-01-01 to 2024-12-31 (UTC days, both included)
- Candles: SHA-256 cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1
- Setting start: "2021-01-01T00:00:00+00:00"
- Setting end: "2025-01-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "4h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting limit_order_cost: 0.0003
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "4h", "breakout_lookback": 20, "trend_ema_period": 50, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 25, "regime_slow_ema": 100, "trailing_atr_multiplier": 3.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 15, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.5, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}
- Limit orders: 805 placed, 760 filled

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 758 | at least 300 | met |
| Profit factor | 1.364 | 1.316 | at least 1.15 | met |
| Average R | +0.200 | +0.180 | at least +0.07 | met |
| Maximum drawdown | - | 12.20% | at most 25% | met |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.079 |
| Profit factor in R | 1.360 |
| Trades per month | 15.8 |
| Positions open at the end | 2 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 280 |
| Funding estimate, sum in dollars | 83.59 |
| Funding estimate, average R | +0.016 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 1654.16 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 1.340 | +0.190 | 11.67% |
| double the cost | 1.270 | +0.161 | 13.30% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 719 | 0 | 0 | 0 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021 | 212 | 1.289 | +0.199 |
| 2022 | 171 | 1.143 | +0.077 |
| 2023 | 190 | 1.604 | +0.337 |
| 2024 | 185 | 1.179 | +0.093 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021-Q1 | 58 | 1.475 | +0.357 |
| 2021-Q2 | 68 | 0.826 | -0.110 |
| 2021-Q3 | 39 | 3.156 | +0.974 |
| 2021-Q4 | 47 | 0.604 | -0.193 |
| 2022-Q1 | 38 | 1.378 | +0.182 |
| 2022-Q2 | 43 | 2.180 | +0.475 |
| 2022-Q3 | 43 | 0.530 | -0.201 |
| 2022-Q4 | 47 | 0.757 | -0.117 |
| 2023-Q1 | 44 | 1.676 | +0.467 |
| 2023-Q2 | 49 | 1.081 | +0.050 |
| 2023-Q3 | 45 | 0.937 | -0.020 |
| 2023-Q4 | 52 | 2.531 | +0.808 |
| 2024-Q1 | 54 | 0.815 | -0.093 |
| 2024-Q2 | 50 | 0.575 | -0.204 |
| 2024-Q3 | 41 | 1.722 | +0.270 |
| 2024-Q4 | 40 | 2.161 | +0.537 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 440 | 1.541 | +0.325 |
| SHORT | 318 | 0.956 | -0.019 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 89 | 1.144 | +0.075 |
| AVAX/USDT | 115 | 1.474 | +0.385 |
| BTC/USDT | 85 | 2.127 | +0.442 |
| DOGE/USDT | 81 | 0.883 | -0.029 |
| ETH/USDT | 91 | 1.849 | +0.366 |
| LINK/USDT | 103 | 0.798 | -0.116 |
| SOL/USDT | 113 | 1.525 | +0.275 |
| XRP/USDT | 81 | 0.986 | -0.024 |

##### Report of V6: 2021-01-01 to 2024-12-31

- Period: 2021-01-01 to 2024-12-31 (UTC days, both included)
- Candles: SHA-256 cfde8f93cec0d1d355e6ee3118285853607a368ef75c753f075f49fe5d4a41c1
- Setting start: "2021-01-01T00:00:00+00:00"
- Setting end: "2025-01-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "4h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting limit_order_cost: 0.0003
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "4h", "breakout_lookback": 20, "trend_ema_period": 50, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 25, "regime_slow_ema": 100, "trailing_atr_multiplier": 3.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 15, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.75, "atr_stop_multiplier": 2.5, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}
- Limit orders: 805 placed, 760 filled

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 758 | at least 300 | met |
| Profit factor | 1.345 | 1.297 | at least 1.15 | met |
| Average R | +0.200 | +0.180 | at least +0.07 | met |
| Maximum drawdown | - | 17.85% | at most 25% | met |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.079 |
| Profit factor in R | 1.360 |
| Trades per month | 15.8 |
| Positions open at the end | 2 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 280 |
| Funding estimate, sum in dollars | 144.69 |
| Funding estimate, average R | +0.016 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 2008.06 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 1.321 | +0.190 | 16.99% |
| double the cost | 1.251 | +0.161 | 19.67% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 719 | 0 | 0 | 0 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021 | 212 | 1.264 | +0.199 |
| 2022 | 171 | 1.129 | +0.077 |
| 2023 | 190 | 1.576 | +0.337 |
| 2024 | 185 | 1.170 | +0.093 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021-Q1 | 58 | 1.445 | +0.357 |
| 2021-Q2 | 68 | 0.820 | -0.110 |
| 2021-Q3 | 39 | 3.047 | +0.974 |
| 2021-Q4 | 47 | 0.597 | -0.193 |
| 2022-Q1 | 38 | 1.361 | +0.182 |
| 2022-Q2 | 43 | 2.138 | +0.475 |
| 2022-Q3 | 43 | 0.530 | -0.201 |
| 2022-Q4 | 47 | 0.753 | -0.117 |
| 2023-Q1 | 44 | 1.606 | +0.467 |
| 2023-Q2 | 49 | 1.070 | +0.050 |
| 2023-Q3 | 45 | 0.926 | -0.020 |
| 2023-Q4 | 52 | 2.447 | +0.808 |
| 2024-Q1 | 54 | 0.802 | -0.093 |
| 2024-Q2 | 50 | 0.567 | -0.204 |
| 2024-Q3 | 41 | 1.702 | +0.270 |
| 2024-Q4 | 40 | 2.143 | +0.537 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 440 | 1.506 | +0.325 |
| SHORT | 318 | 0.952 | -0.019 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 89 | 1.141 | +0.075 |
| AVAX/USDT | 115 | 1.383 | +0.385 |
| BTC/USDT | 85 | 2.142 | +0.442 |
| DOGE/USDT | 81 | 0.858 | -0.029 |
| ETH/USDT | 91 | 1.840 | +0.366 |
| LINK/USDT | 103 | 0.795 | -0.116 |
| SOL/USDT | 113 | 1.507 | +0.275 |
| XRP/USDT | 81 | 1.003 | -0.024 |

##### Report of V5: 2025-01-01 to 2026-11-30

- Period: 2025-01-01 to 2026-11-30 (UTC days, both included)
- Candles: SHA-256 be53d021a53f62689f745a56c765d6d486a4b8a6197121b06983c19d4e7ebea0
- Setting start: "2025-01-01T00:00:00+00:00"
- Setting end: "2026-12-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "4h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting limit_order_cost: 0.0003
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "4h", "breakout_lookback": 20, "trend_ema_period": 50, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 25, "regime_slow_ema": 100, "trailing_atr_multiplier": 3.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 15, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.5, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}
- Limit orders: 362 placed, 334 filled

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 332 | at least 150 | met |
| Profit factor | 0.953 | 0.911 | at least 1.15 | missed |
| Average R | -0.007 | -0.030 | at least +0.07 | missed |
| Maximum drawdown | - | 16.28% | at most 25% | met |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.086 |
| Profit factor in R | 0.944 |
| Trades per month | 14.5 |
| Positions open at the end | 2 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 37 |
| Funding estimate, sum in dollars | 26.26 |
| Funding estimate, average R | +0.018 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 804.71 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 0.932 | -0.018 | 14.79% |
| double the cost | 0.871 | -0.053 | 19.27% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 293 | 0 | 20 | 20 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025 | 178 | 0.766 | -0.109 |
| 2026 | 154 | 1.073 | +0.061 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025-Q1 | 48 | 0.454 | -0.307 |
| 2025-Q2 | 44 | 0.866 | -0.063 |
| 2025-Q3 | 49 | 1.125 | +0.083 |
| 2025-Q4 | 37 | 0.597 | -0.160 |
| 2026-Q1 | 44 | 0.804 | -0.096 |
| 2026-Q2 | 36 | 1.606 | +0.297 |
| 2026-Q3 | 46 | 0.913 | -0.033 |
| 2026-Q4 | 28 | 1.288 | +0.161 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 163 | 0.831 | -0.082 |
| SHORT | 169 | 1.006 | +0.021 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 31 | 2.005 | +0.443 |
| AVAX/USDT | 37 | 0.660 | -0.153 |
| BTC/USDT | 50 | 0.847 | -0.081 |
| DOGE/USDT | 38 | 1.013 | +0.031 |
| ETH/USDT | 42 | 0.951 | -0.000 |
| LINK/USDT | 40 | 0.919 | -0.022 |
| SOL/USDT | 51 | 0.708 | -0.143 |
| XRP/USDT | 43 | 0.692 | -0.162 |

##### Report of V6: 2025-01-01 to 2026-11-30

- Period: 2025-01-01 to 2026-11-30 (UTC days, both included)
- Candles: SHA-256 be53d021a53f62689f745a56c765d6d486a4b8a6197121b06983c19d4e7ebea0
- Setting start: "2025-01-01T00:00:00+00:00"
- Setting end: "2026-12-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "4h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting limit_order_cost: 0.0003
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "4h", "breakout_lookback": 20, "trend_ema_period": 50, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 25, "regime_slow_ema": 100, "trailing_atr_multiplier": 3.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 15, "min_volume_ratio": null, "min_atr_pct": null}
- Setting risk: {"max_risk_per_trade_pct": 0.75, "atr_stop_multiplier": 2.5, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}
- Limit orders: 362 placed, 334 filled

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 332 | at least 150 | met |
| Profit factor | 0.934 | 0.893 | at least 1.15 | missed |
| Average R | -0.007 | -0.030 | at least +0.07 | missed |
| Maximum drawdown | - | 24.54% | at most 25% | met |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.086 |
| Profit factor in R | 0.944 |
| Trades per month | 14.5 |
| Positions open at the end | 2 |
| Entries skipped by the minimum risk (DEC-4) | 0 |
| First stops at the lower limit (0.5% of the price) | 0 |
| First stops at the upper limit (8% of the price) | 37 |
| Funding estimate, sum in dollars | 37.28 |
| Funding estimate, average R | +0.018 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 701.11 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 0.913 | -0.018 | 22.41% |
| double the cost | 0.854 | -0.053 | 28.81% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 293 | 0 | 20 | 20 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025 | 178 | 0.753 | -0.109 |
| 2026 | 154 | 1.053 | +0.061 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025-Q1 | 48 | 0.447 | -0.307 |
| 2025-Q2 | 44 | 0.861 | -0.063 |
| 2025-Q3 | 49 | 1.101 | +0.083 |
| 2025-Q4 | 37 | 0.592 | -0.160 |
| 2026-Q1 | 44 | 0.792 | -0.096 |
| 2026-Q2 | 36 | 1.586 | +0.297 |
| 2026-Q3 | 46 | 0.892 | -0.033 |
| 2026-Q4 | 28 | 1.270 | +0.161 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 163 | 0.814 | -0.082 |
| SHORT | 169 | 0.987 | +0.021 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 31 | 1.962 | +0.443 |
| AVAX/USDT | 37 | 0.657 | -0.153 |
| BTC/USDT | 50 | 0.829 | -0.081 |
| DOGE/USDT | 38 | 0.995 | +0.031 |
| ETH/USDT | 42 | 0.929 | -0.000 |
| LINK/USDT | 40 | 0.901 | -0.022 |
| SOL/USDT | 51 | 0.689 | -0.143 |
| XRP/USDT | 43 | 0.685 | -0.162 |
