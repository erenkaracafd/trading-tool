# US strategy: round 1 and the last exam

**The US attempts have ended.** On 2026-12-30 one of four versions passed round 1 on 2017 to 2021 and failed
the last exam on 2022 to November 2026. By [DEC-11](../DEVELOPMENT_PLAN.md#dec-11-the-us-stock-strategy) that is
RETIRE, for good.

The rules, the periods and the limits were fixed in DEC-11 before any version ran on real prices. The data are the
free daily prices of Alpaca and an open list of the members of the S&P 500
([what they hold](US_STOCK_DATA_SOURCES.md#what-the-free-data-really-hold)). This page holds figures over many trades
only.

## Round 1

- `python -m trade_tool.stocks.us --round-1`, commit `cdfc6d2`, code not modified.
- Data: 725 stocks, 2,763 trading days, SHA-256 `37cf1b363d9af02c5dccf8bf5a52c835137246ef0a294ad26e3c48accd08da23`.
- 2017-01-03 to 2021-12-31, one account of 100,000 dollars for each version. Costs of 0.10% on each side, dividends
  after 20% tax, idle money earns nothing.

| | U1 | U2 | U3 | U4 | Limit |
| --- | ---: | ---: | ---: | ---: | --- |
| Closed trades | 2,748 | 2,755 | 330 | 399 | at least 300 (U1, U2), 75 (U3, U4) |
| Profit factor | 1.027 | 1.034 | 1.042 | 1.383 | at least 1.25 |
| Average R | +0.007 | +0.009 | +0.043 | +0.154 | at least +0.07 |
| Maximum drawdown | 16.7% | 17.0% | 17.2% | 14.1% | at most 25% |
| Gain | +5.3% | +8.5% | +8.8% | +48.4% | above 0% |
| Yearly gain | +1.0% | +1.6% | +1.7% | +8.2% | - |
| Yearly gain per drawdown | 0.062 | 0.097 | 0.099 | 0.583 | above SPY: 0.540 |
| Standard error of the average R | 0.009 | 0.010 | 0.065 | 0.060 | - |
| Average share of the account in stocks | 62% | 68% | 61% | 62% | - |
| Average trading days held | 5 | 4 | 24 | 20 | - |
| Profit factor at half the cost | 1.14 | 1.14 | 1.08 | 1.43 | - |
| Profit factor at double the cost | 0.83 | 0.85 | 0.97 | 1.29 | - |

SPY, held with its dividends, gained 130.6%, 18.2% a year, with a maximum drawdown of 33.8%.

Only U4, the best six-month winners, meets every limit. So it went to the last exam. U3, the same rule with twelve
months, made almost nothing. The result of round 1 was
[written down](https://github.com/erenkaracafd/trading-tool/issues/260#issuecomment-8233930732) before the exam ran.

Profit factor by the year of the exit, after costs:

| Year | U1 | U2 | U3 | U4 |
| --- | ---: | ---: | ---: | ---: |
| 2017 | 0.96 | 0.96 | 1.32 | 1.64 |
| 2018 | 0.85 | 0.85 | 0.60 | 1.24 |
| 2019 | 1.11 | 1.19 | 1.00 | 1.07 |
| 2020 | 1.26 | 1.35 | 1.67 | 1.32 |
| 2021 | 1.04 | 0.97 | 1.05 | 1.63 |

Change of the account and of SPY with its dividends by calendar year:

| Year | U1 | U2 | U3 | U4 | SPY |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2017 | -3% | -3% | +7% | +13% | +21% |
| 2018 | -6% | -7% | -12% | +3% | -5% |
| 2019 | +4% | +9% | +3% | +5% | +31% |
| 2020 | +9% | +12% | +9% | +7% | +18% |
| 2021 | +1% | -1% | +4% | +14% | +29% |

## The last exam

- `python -m trade_tool.stocks.us --exam`, the same commit and data, once.
- U4 on 2022-01-03 to 2026-11-30 with a new account of 100,000 dollars.

| | U4 | Limit |
| --- | ---: | --- |
| Closed trades | 313 | at least 75: met |
| Profit factor | 1.236 | at least 1.25: **missed** |
| Average R | +0.139 | at least +0.07: met |
| Maximum drawdown | 15.4% | at most 25%: met |
| Gain | +22.8% | above 0%: met |
| Yearly gain | +4.3% | - |
| Yearly gain per drawdown | 0.278 | above SPY, 0.430: **missed** |
| Standard error of the average R | 0.068 | - |
| Average share of the account in stocks | 49% | - |
| Profit factor at half and at double the cost | 1.28 and 1.16 | - |

SPY, held with its dividends, gained 63.5%, 10.5% a year, with a maximum drawdown of 24.5%.

| Year | Profit factor of U4 | U4 | SPY |
| --- | ---: | ---: | ---: |
| 2022 | 0.19 | -13% | -19% |
| 2023 | 1.43 | +12% | +26% |
| 2024 | 2.24 | +18% | +25% |
| 2025 | 1.81 | +15% | +18% |
| 2026, to November | 0.71 | -7% | +8% |

**Result: RETIRE.** The profit factor misses its limit by a little, the comparison with SPY by a lot.

## What it shows

The following was calculated after the results, from the same trades. It explains them and changes nothing.

- **The picks were hardly better than the market.** An average trade of U4 gained 1.03% after costs in 2017 to 2021, while
  SPY gained 1.19% over the same days. In 2022 to 2026 it was 0.77% against 0.65%.
- **Less risk came from less money in stocks, not from better stocks.** U4 had 62% of the account in stocks in the first
  period and 49% in the second. In 2022 SPY stood above its 200-day average on 15% of the days, so U4 bought little.
- **Buying short dips has no edge after costs.** U1 and U2 win 62% of their trades, but an average trade earns 0.10% and
  0.12% after costs of 0.20%, against 0.32% for SPY over the same days.
- U4 kept most of its average R in the exam (+0.139 after +0.154). Over all 712 trades it is +0.148 with a standard error of
  0.045. That is a gain, but not one that beats holding the index.

## Checks

- A second program of the planning chat, with an engine, rules and a build of the data of its own, gave the same 6,232
  trades of round 1 and 313 of the exam, the same equity on every day and the same figures. Only the formulas of ATR,
  RSI and EMA are shared; their values do not change when the later prices are cut off (960 comparisons).
- No trade of U4 rests on an error of the data that could be found. Every price step above 18% while a stock was held belongs
  to a known event: results of Vertex, Fluor, Gap, HanesBrands, Nvidia and Seagate. No trade touches the two days with a
  known wrong opening.
- The yearly returns of SPY in the data lie within 0.1 points of those that [Yahoo Finance](https://finance.yahoo.com/quote/SPY/performance/)
  shows for 2022 to 2025.

## What this does not show

- 2017 to November 2026 has now been seen for these rules. A new idea that is shaped by this page cannot be tested blindly
  on it.
- The free prices start in 2016, so the falls of 2000 and 2008 are not in the test.
- Purchases fill at the opening price and stops at their price. The costs of 0.10% stand for commission and slippage.
- The index holds two classes of some companies. U4 bought both seven times, which doubles the weight of one company.
