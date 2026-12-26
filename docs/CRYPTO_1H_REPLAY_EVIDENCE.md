# Crypto 1H replay evidence

This document reports one test of the crypto 1H rules of this project: what they would have done over the stored price history, and what that means under limits the maintainer had set before the run. The project trades on paper only, and no real order was placed at any point.

The rules in short. Eight cryptocurrencies against USDT (BTC, ETH, SOL, XRP, DOGE, ADA, AVAX, LINK), on one-hour candles. A long position is opened when a candle closes above the highest price of the 20 candles before it and above its 200-candle average, with the trend-strength reading ADX above 20, and only while Bitcoin trends up (its price and its 100-candle average both above its 400-candle average). Short positions are the mirror image. The entry is made at the market price, at most ten minutes after that close. The first stop lies two average candle ranges (ATR) from the entry, kept between 0.5% and 8% of the price; from then on it follows 2.5 ATR behind the best price and only tightens. There is no take-profit. A trade risks 0.5% of the account and at most four positions are open at once; further limits cap the total open risk, the total value of the positions and the loss of one day.

The test is a replay: the application's own code makes every decision, hour by hour, from only the candles known at that moment, and every fill is charged 0.08% of its value. It covers two periods, 2021-01-01 to 2024-12-31 and 2025-01-01 to 2026-11-30, each on its own account of 1,000 dollars.

## 1. Result

**The result is CHANGE.** It is not KEEP: in both periods the profit factor after costs, the average R after costs and the maximum drawdown miss their limits, and only the number of trades is met. It is not RETIRE: before costs the profit factor is 1.155 in 2021-2024 and 1.106 in 2025-2026, both at least 1.05, and after costs it is 0.995 and 0.923, both at least 0.90. One such figure in one period is enough for CHANGE.

What follows is fixed in the maintainer's decision DEC-1 ([DEVELOPMENT_PLAN.md](../DEVELOPMENT_PLAN.md)). After CHANGE, six versions of the rules that were written down before this run (V1 to V6) are tried next (milestone M2 of the plan). The current rules do not go on to the paper run (milestone M3), which is the step after KEEP. The whole strategy is retired only when none of the versions reaches KEEP.

| Figure | 2021-01-01 to 2024-12-31 | 2025-01-01 to 2026-11-30 | KEEP needs, in both periods |
| --- | --- | --- | --- |
| Closed trades | 3027 (met) | 1342 (met) | at least 400 and 200; 1,000 together (4369, met) |
| Profit factor after costs | 0.995 (missed) | 0.923 (missed) | at least 1.15 |
| Average R after costs | +0.009 (missed) | -0.024 (missed) | at least +0.07 |
| Maximum drawdown | 46.14% (missed) | 48.89% (missed) | at most 25% |
| Profit factor before costs | 1.155 | 1.106 | no KEEP limit |
| Average R before costs | +0.079 | +0.064 | no KEEP limit |

What the figures mean:

- **Profit factor:** all gains added up, divided by all losses added up. Above 1 the run made money.
- **R:** the result of a trade divided by what it risked, which is its amount times the distance from the entry to the first stop. An average of +0.07 R means that a trade gains 7% of what it risked.
- **Maximum drawdown:** the largest fall of the account from its highest value so far, measured after each closed trade.
- **Closed trades:** positions still open at the end of a period are not counted.

The rule of DEC-1: KEEP needs every limit of the table in both periods. Without KEEP, the result is CHANGE when at least one period has a profit factor of at least 1.05 before costs or 0.90 after costs, and RETIRE when none has.

## 2. How to repeat it

Start from a clone of this repository that has no `storage/history/` folder yet. The download has to start on 2020-10-01: the fingerprints below cover every stored candle before the end of a period, and the indicators are calculated from all of them. The commands are for Windows PowerShell, in the repository's root, with Python 3.13. The candles are public Binance data, and no key is needed.

```powershell
git checkout 650085a
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h
.venv\Scripts\python.exe -m trade_tool.replay --evidence
```

`--evidence` runs both periods and gives the outcome. Its later period ends with the last full month before the day of the run: the figures here come from December 2026, so it ends on 2026-11-30. From January 2027 on, run the two periods with these commands instead. They give the same figures for each period, without the outcome.

```powershell
.venv\Scripts\python.exe -m trade_tool.replay --from 2021-01-01 --to 2024-12-31
.venv\Scripts\python.exe -m trade_tool.replay --from 2025-01-01 --to 2026-11-30
```

A run writes a Markdown and a JSON file to `storage/replay/`. The download takes about three minutes and the run for both periods ten to fifteen minutes in the two runs made here. Running the command twice on the same candles gave files that are equal byte for byte. The run behind this document:

- Commit: `650085a4320a1b032e6b90590e674676af7f561f`
- Candle fingerprint of 2021-01-01 to 2024-12-31 (SHA-256): `06ce3bea705f5f7e09227135229597c48eb5cdd734701f275b96c029f032bfdb`
- Candle fingerprint of 2025-01-01 to 2026-11-30 (SHA-256): `284f91be09b293dd3ce09bbc34e77f1827d84fe0336d714bcdc8480094e152f3`

## 3. What else the run shows

These figures are information only and have no effect on the result. All of them are after costs.

- **How certain the average is.** The standard error of the average R after costs is 0.025 in 2021-2024 and 0.040 in 2025-2026. About two standard errors on either side of the average make the usual 95% range.
- **The years.** By the year in which a trade closed (2026 up to 30 November):

| Year | Trades | Profit factor after costs | Average R after costs |
| --- | --- | --- | --- |
| 2021 | 839 | 0.983 | -0.002 |
| 2022 | 725 | 0.845 | -0.072 |
| 2023 | 739 | 1.223 | +0.117 |
| 2024 | 724 | 0.957 | -0.008 |
| 2025 | 711 | 0.826 | -0.085 |
| 2026 | 631 | 1.074 | +0.044 |

- **Half and double cost.** The same trades at 0.04% and at 0.16% per fill:

| The same trades at | 2021-2024: profit factor, average R, maximum drawdown | 2025-2026: profit factor, average R, maximum drawdown |
| --- | --- | --- |
| half the cost | 1.071, +0.044, 28.82% | 1.009, +0.020, 32.70% |
| double the cost | 0.862, -0.061, 108.05% | 0.779, -0.113, 85.03% |

In this calculation the trades keep the sizes they had. A drawdown above 100% therefore means that at that cost these trades would have lost more than the account held; a real run would have made them smaller as the account shrank.

- **Funding.** The replay books no funding. An estimate of 0.025% per day of the value of every position, long or short, comes to 70.89 dollars (+0.005 R per trade) in 2021-2024 and 34.75 dollars (+0.006 R per trade) in 2025-2026.
- **Windows of 40 trades.** Two of the emergency limits that decision DEC-3 sets for the paper run are a drawdown above 22% and more than 20 losses in a row. Every run of 40 trades that closed one after another was held against them. Of the 2988 windows in 2021-2024, none breaks either limit. Of the 1303 windows in 2025-2026, none has a drawdown above 22% and 45 have more than 20 losses in a row.

## 4. Check of the tool

An estimate of these rules for 2024 to 2026 was made on 2026-12-25 with a separate script that is not part of this repository (section 1 of [DEVELOPMENT_PLAN.md](../DEVELOPMENT_PLAN.md)). The tool was compared with it at the estimate's settings, which are not those of the result above: 1% risk per trade and no smallest position. The year 2024 was compared before the official run:

| 2024, 1% risk, no smallest position | Trades | Profit factor before costs | After costs | Worst drawdown |
| --- | --- | --- | --- | --- |
| Estimate as published: four quarters, each with a new account, joined by calculation | 689 | 1.053 | 0.897 | 50.4% |
| The estimate's script on one account that pays the costs | 689 | 1.066 | 0.908 | 47.5% |
| The same without the entries at half past | 672 | 1.137 | 0.965 | 40.9% |
| The tool with the three old rules put back | 672 | 1.136 | 0.964 | 41.0% |
| The tool | 675 | 1.124 | 0.954 | 40.7% |

The tool differs from the published estimate by more than 0.05 in the profit factor, and the cause lies in the estimate. Most of the difference is this: its script looked at the market twice an hour, at the opening of a candle and again at half past, and the application of that day still accepted an entry at half past, at the old closing price (24 of the script's 689 entries in 2024). Since then an entry later than ten minutes after the close is refused (decision DEC-2), so the tool does not make those entries. A smaller part is that the published figure joins four quarters that each began with a new account (the first two rows). Without the entries at half past, the script agrees with the tool when the tool is given the three old rules: the third and the fourth row come from two different programs with the same rules.

The three old rules are: the entry booked at the closing price of the signal candle, every stop filled at its stop price, and the Bitcoin trend calculated over the whole history instead of the last 1,000 candles. Together they move the profit factor by about 0.01 (the last two rows). The rows two to four come from repeats with scripts and a changed copy of the tool that are not part of this repository.

The second comparison, 2025-01-01 to 2026-12-25, was made after the official run:

| 2025-01-01 to 2026-12-25, 1% risk, no smallest position | Trades | Profit factor before costs | After costs | Worst drawdown |
| --- | --- | --- | --- | --- |
| Estimate as published | not given | 1.007 | 0.852 | 73% |
| **TO BE ADDED: the estimate's script on one account without the entries at half past** | **TO BE ADDED** | **TO BE ADDED** | **TO BE ADDED** | **TO BE ADDED** |
| The tool | 1236 | 1.056 | 0.890 | 65.5% |

**TO BE ADDED before this document is published:** the second row, the estimate's script on one account without the entries at half past. Here the tool differs from the published estimate by less than 0.05 in the profit factor (0.049 before and 0.038 after costs), in the same direction as in 2024. The difference was not examined further.

## 5. Limits of the method

- The way of the price inside a candle is not known. A stop is compared with the high and the low of the candle, and the trailing stop moves only after a candle has closed.
- There is no slippage beyond the cost of 0.08% per fill.
- Funding is not booked; the figure in section 3 is only an estimate.
- The application is taken to run all the time: every hour is looked at, and every entry is made at the opening price of the next candle.
- The eight pairs are those of today's list. A list chosen at the start of the first period could have held other pairs.
- The limits of DEC-1 were set after the estimate for 2024 to 2026 was known.
- The maximum drawdown is measured after each closed trade, so the losses of positions that are still open are not in it.
- The candles are Binance's as they are. The one-hour history lacks 20 candles in 10 gaps between late 2020 and March 2023, the same for all eight pairs.

## 6. The full report

This is the Markdown file that the command wrote, with its headings moved two levels down. The JSON file of the same run also lists every trade; it is not part of the repository, and the commands of section 2 write it again.

### Replay evidence: CHANGE

Commit: 650085a4320a1b032e6b90590e674676af7f561f

Result: CHANGE

KEEP needs every limit in both periods. Without KEEP, the result is CHANGE when at least one period has a profit factor of at least 1.05 before costs or 0.90 after costs, and RETIRE when none has.

Closed trades of both periods together: 4369. KEEP needs at least 1000: met.

#### 2021-01-01 to 2024-12-31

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
- Setting breakout: {"timeframe": "1h", "breakout_lookback": 20, "trend_ema_period": 200, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 100, "regime_slow_ema": 400, "trailing_atr_multiplier": 2.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 10}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.0, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 3027 | at least 400 | met |
| Profit factor | 1.155 | 0.995 | at least 1.15 | missed |
| Average R | +0.079 | +0.009 | at least +0.07 | missed |
| Maximum drawdown | - | 46.14% | at most 25% | missed |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.025 |
| Profit factor in R | 1.019 |
| Trades per month | 63.1 |
| Positions open at the end | 0 |
| Entries skipped by the minimum risk (DEC-4) | 28 |
| Funding estimate, sum in dollars | 70.89 |
| Funding estimate, average R | +0.005 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 965.50 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 1.071 | +0.044 | 28.82% |
| double the cost | 0.862 | -0.061 | 108.05% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 2988 | 0 | 0 | 0 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021 | 839 | 0.983 | -0.002 |
| 2022 | 725 | 0.845 | -0.072 |
| 2023 | 739 | 1.223 | +0.117 |
| 2024 | 724 | 0.957 | -0.008 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2021-Q1 | 224 | 1.092 | +0.047 |
| 2021-Q2 | 202 | 1.036 | +0.020 |
| 2021-Q3 | 209 | 0.951 | -0.016 |
| 2021-Q4 | 204 | 0.848 | -0.065 |
| 2022-Q1 | 183 | 1.028 | +0.028 |
| 2022-Q2 | 188 | 1.083 | +0.046 |
| 2022-Q3 | 164 | 0.511 | -0.250 |
| 2022-Q4 | 190 | 0.709 | -0.131 |
| 2023-Q1 | 192 | 1.100 | +0.058 |
| 2023-Q2 | 167 | 1.095 | +0.071 |
| 2023-Q3 | 169 | 1.157 | +0.104 |
| 2023-Q4 | 211 | 1.459 | +0.216 |
| 2024-Q1 | 190 | 0.718 | -0.138 |
| 2024-Q2 | 164 | 0.660 | -0.142 |
| 2024-Q3 | 175 | 1.249 | +0.120 |
| 2024-Q4 | 195 | 1.241 | +0.119 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 1726 | 1.071 | +0.037 |
| SHORT | 1301 | 0.889 | -0.029 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 362 | 1.021 | +0.031 |
| AVAX/USDT | 394 | 1.111 | +0.060 |
| BTC/USDT | 370 | 0.870 | -0.054 |
| DOGE/USDT | 350 | 1.024 | +0.020 |
| ETH/USDT | 391 | 0.974 | +0.013 |
| LINK/USDT | 396 | 1.006 | +0.026 |
| SOL/USDT | 441 | 1.014 | +0.008 |
| XRP/USDT | 323 | 0.933 | -0.043 |

#### 2025-01-01 to 2026-11-30

- Period: 2025-01-01 to 2026-11-30 (UTC days, both included)
- Candles: SHA-256 284f91be09b293dd3ce09bbc34e77f1827d84fe0336d714bcdc8480094e152f3
- Setting start: "2025-01-01T00:00:00+00:00"
- Setting end: "2026-12-01T00:00:00+00:00"
- Setting symbols: ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT"]
- Setting timeframe: "1h"
- Setting window_candles: 1000
- Setting initial_cash: 1000.0
- Setting cost_per_fill: 0.0008
- Setting strategy: {"rsi_period": 14, "rsi_oversold": 35.0, "rsi_overbought": 70.0, "macd_fast": 12, "macd_slow": 26, "macd_signal": 9, "sma_period": 200, "stop_loss_pct": 2.0, "take_profit_pct": 5.0, "initial_cash": 1000.0, "max_concurrent_positions": 4, "allocation_per_trade": 250.0, "enable_sentiment_filter": false, "sentiment_reject_threshold": 0.2, "sentiment_fng_weight": 0.6, "sentiment_news_weight": 0.4}
- Setting breakout: {"timeframe": "1h", "breakout_lookback": 20, "trend_ema_period": 200, "adx_period": 14, "adx_threshold": 20.0, "regime_symbol": "BTC/USDT", "regime_fast_ema": 100, "regime_slow_ema": 400, "trailing_atr_multiplier": 2.5, "entry_priority": ["BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK"], "max_entry_delay_minutes": 10}
- Setting risk: {"max_risk_per_trade_pct": 0.5, "atr_stop_multiplier": 2.0, "take_profit_risk_multiplier": null, "min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0, "min_risk_reward_ratio": 1.5, "max_allocation_per_trade": null, "max_daily_loss_pct": 5.0, "max_portfolio_risk_pct": 6.0, "max_gross_exposure_pct": 150.0, "max_directional_exposure_pct": 150.0, "min_notional_crypto": 10.0, "min_notional_equity": 1.0, "default_crypto_step_size": 0.0001, "default_equity_step_size": 1.0, "min_planned_risk_share": 0.35}

| Figure | Before costs | After costs | KEEP limit | Limit is |
| --- | --- | --- | --- | --- |
| Closed trades | - | 1342 | at least 200 | met |
| Profit factor | 1.106 | 0.923 | at least 1.15 | missed |
| Average R | +0.064 | -0.024 | at least +0.07 | missed |
| Maximum drawdown | - | 48.89% | at most 25% | missed |

Information only, without effect on the result. All after costs.

| Figure | Value |
| --- | --- |
| Standard error of the average R | 0.040 |
| Profit factor in R | 0.951 |
| Trades per month | 58.4 |
| Positions open at the end | 0 |
| Entries skipped by the minimum risk (DEC-4) | 65 |
| Funding estimate, sum in dollars | 34.75 |
| Funding estimate, average R | +0.006 |
| Starting cash | 1000.00 |
| Free cash at the end, without the margin of open positions | 785.37 |

| The same trades at | Profit factor | Average R | Maximum drawdown |
| --- | --- | --- | --- |
| half the cost | 1.009 | +0.020 | 32.70% |
| double the cost | 0.779 | -0.113 | 85.03% |

Windows of 40 trades in a row against the limits of DEC-3:

| Windows | Drawdown above 22% | More than 20 losses in a row | Either |
| --- | --- | --- | --- |
| 1303 | 0 | 45 | 45 |

| Year | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025 | 711 | 0.826 | -0.085 |
| 2026 | 631 | 1.074 | +0.044 |

| Quarter | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| 2025-Q1 | 170 | 0.806 | -0.082 |
| 2025-Q2 | 160 | 1.072 | +0.061 |
| 2025-Q3 | 197 | 0.898 | -0.038 |
| 2025-Q4 | 184 | 0.468 | -0.266 |
| 2026-Q1 | 170 | 1.251 | +0.134 |
| 2026-Q2 | 192 | 0.629 | -0.189 |
| 2026-Q3 | 158 | 1.418 | +0.207 |
| 2026-Q4 | 111 | 1.173 | +0.077 |

| Side | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| LONG | 614 | 0.943 | -0.004 |
| SHORT | 728 | 0.905 | -0.042 |

| Pair | Trades | Profit factor | Average R |
| --- | --- | --- | --- |
| ADA/USDT | 151 | 1.063 | +0.040 |
| AVAX/USDT | 164 | 0.832 | -0.082 |
| BTC/USDT | 204 | 0.723 | -0.145 |
| DOGE/USDT | 170 | 1.089 | +0.058 |
| ETH/USDT | 152 | 1.363 | +0.184 |
| LINK/USDT | 166 | 0.720 | -0.130 |
| SOL/USDT | 183 | 0.904 | -0.023 |
| XRP/USDT | 152 | 0.837 | -0.050 |
