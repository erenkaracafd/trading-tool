# BIST strategy: round 1 and the last round

**The BIST attempts have ended.** Round 1 (DEC-8) and the last round (DEC-16) both ended with RETIRE on
2026-12-27. The last exam, 2023 to November 2026, was never opened.

**Round 1.** None of the versions B1 to B4 meets every limit of DEC-8 in 2010 to 2022, and
the best one has no gain in dollars. So round 2 did not run. No version has traded after 2022.

The rules, the periods and the limits were fixed in [DEC-8](../DEVELOPMENT_PLAN.md#dec-8-bist-strategy) before any
version ran on real prices. The data are the official files of the exchange and the index and dollar table of
the central bank ([data](BIST_OFFICIAL_DATA.md)). This page holds figures over many trades only.

## Round 1: the run

- `python -m trade_tool.stocks --round-1`, commit `9be4899`, code not modified.
- Data: 282 stocks, 4,747 trading days, SHA-256 `fc9cc3a49548ce037a759f6f9a17506cc5ec9387332ca5bb6ea54ccd6c386794`.
- 2010-01-04 to 2022-12-30, one account of 100,000 TRY for each version. Costs of 0.15% on each side,
  dividends after 15% tax, idle money earns nothing.

| | B1 | B2 | B3 | B4 | Limit |
| --- | ---: | ---: | ---: | ---: | --- |
| Closed trades | 1,071 | 683 | 656 | 1,029 | at least 450 |
| Profit factor | 2.14 | 2.43 | 1.01 | 1.36 | at least 1.20 |
| Average R | +0.353 | +0.443 | +0.017 | +0.179 | at least +0.10 |
| Maximum drawdown in TRY | 18.8% | 20.6% | 21.4% | 40.7% | at most 20% |
| Gain in dollars | -53.9% | -63.8% | -92.0% | -78.2% | above 0% |
| Gain per drawdown in dollars | -0.72 | -0.79 | -0.99 | -0.86 | above the BIST 100: 0.22 |
| Gain in TRY | +482% | +357% | +1% | +175% | - |
| Average share of the account in stocks | 35% | 36% | 17% | 52% | - |
| Average trading days held | 13 | 23 | 12 | 17 | - |
| Profit factor at double the cost | 1.95 | 2.26 | 0.91 | 1.27 | - |

Holding the BIST 100 with its dividends gained 15.4% in dollars, with a maximum drawdown of 71.1%.

B1 misses only the two limits in dollars. B2 also misses the drawdown by 0.6 points. B3 has no edge
after costs, and B4 falls too far. DEC-8 allows round 2 only when the best version gains in dollars, so
the strategy is retired.

Profit factor by the year of the exit, after costs, in TRY:

| Year | B1 | B2 | B3 | B4 |
| --- | ---: | ---: | ---: | ---: |
| 2010 | 1.39 | 1.74 | 0.62 | 0.95 |
| 2011 | 1.04 | 0.59 | 0.40 | 1.38 |
| 2012 | 1.41 | 1.39 | 2.83 | 1.09 |
| 2013 | 1.30 | 1.51 | 0.92 | 0.93 |
| 2014 | 1.98 | 0.98 | 0.81 | 1.83 |
| 2015 | 0.44 | 0.50 | 0.79 | 0.32 |
| 2016 | 0.69 | 0.76 | 0.94 | 0.41 |
| 2017 | 2.68 | 3.85 | 1.78 | 1.88 |
| 2018 | 1.20 | 1.32 | 0.19 | 0.81 |
| 2019 | 1.97 | 1.47 | 0.74 | 0.69 |
| 2020 | 2.16 | 2.03 | 0.65 | 1.01 |
| 2021 | 2.52 | 5.41 | 0.67 | 1.64 |
| 2022 | 3.88 | 5.26 | 1.74 | 4.34 |

Change of the account and of the BIST 100 in dollars, by calendar year:

| Year | B1 | B2 | B3 | B4 | BIST 100 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2010 | +5% | +6% | -10% | -2% | +25% |
| 2011 | -18% | -23% | -22% | -17% | -35% |
| 2012 | +25% | +22% | +23% | +18% | +64% |
| 2013 | -20% | -19% | -18% | -25% | -27% |
| 2014 | +6% | -5% | -7% | +11% | +17% |
| 2015 | -30% | -29% | -25% | -39% | -31% |
| 2016 | -21% | -19% | -17% | -31% | -7% |
| 2017 | +46% | +35% | +6% | +40% | +42% |
| 2018 | -33% | -32% | -33% | -42% | -41% |
| 2019 | +14% | +2% | -12% | -2% | +15% |
| 2020 | -6% | -5% | -25% | -25% | +5% |
| 2021 | -28% | -24% | -48% | -41% | -28% |
| 2022 | +20% | +23% | -20% | +83% | +118% |

## Checks

- A second program that shares no code with the engine, the rules or the report (only the indicator formulas are
  the same) was run by the planning chat on the same data: the same trades, figures and conclusion for all
  four versions, without a difference.
- The price change of 3,367 of the 3,439 trades could be compared with the stored prices of Yahoo Finance. Two
  differ by more than 22%: one goes over the demerger of AKGRT in January 2010, the other is HEKTS in 2022,
  where Yahoo shows a larger gain. So the profits are not an effect of a missed split.

## Why the dollars are missing

The following was calculated after the result, from the same trades. It explains the result and changes nothing
in it.

- One dollar cost 12.6 times as many lira at the end as at the start. An account had to gain about 1,160% in
  TRY only to keep its value in dollars.
- On average 65% of the account of B1 lay idle in lira without interest, 64% of B2. The market filter was open on
  68% of the days, and a risk of 0.5% per trade makes small positions.
- The trades themselves, each in dollars after costs, against the return index over the same days:

| | B1 | B2 | B3 | B4 |
| --- | ---: | ---: | ---: | ---: |
| Average change per trade | +1.13% | +1.20% | -0.84% | -0.28% |
| Index over the same days | +0.93% | +0.82% | +0.18% | +0.31% |
| Profit factor in dollars | 1.25 | 1.12 | 0.80 | 0.85 |

- So the profit factors above 2 in lira are mostly the rise of all prices in lira. In dollars B1 and B2 keep a
  small edge, and a small one over the index; B3 and B4 have none.
- An estimate from the daily share of idle money, not a run: the same trades with the idle money in dollars would
  have made about +153% (drawdown 31%) for B1, +78% (35%) for B2, -33% (41%) for B3 and -40% (75%) for B4.

## What this does not show

- 2010 to 2022 has now been seen. A new idea that is shaped by this page can be tested blindly only on 2023 to
  November 2026, and that only once.
- Purchases fill at the opening price and stops at their price. The costs of 0.15% stand for commission and slippage.
- The amounts of some dividends are estimates ([limits](BIST_OFFICIAL_DATA.md#limits)).

## The last round

After round 1 the maintainer decided one last try ([DEC-16](../DEVELOPMENT_PLAN.md#dec-16-the-last-try-for-bist)), written
down before it ran: B1 and B2 with unchanged rules, idle money in dollars without interest, 0.25% for each
conversion on top of the 0.15% for each purchase and sale, and every limit in dollars.

- `python -m trade_tool.stocks --last-round`, commit `6be2153`, code not modified, the same data as in round 1.

| | B1 | B2 | Limit |
| --- | ---: | ---: | --- |
| Closed trades | 1,071 | 683 | at least 450 |
| Profit factor | 1.163 | 1.097 | at least 1.20 |
| Average R | +0.1101 | +0.0995 | at least +0.10 |
| Maximum drawdown | 38.4% | 40.2% | at most 35% |
| Gain | +61.7% | +40.6% | above 0% |
| Gain per drawdown | 1.61 | 1.01 | above the BIST 100: 0.22 |
| Profit factor at half the cost | 1.31 | 1.20 | - |
| Profit factor at double the cost | 0.93 | 0.92 | - |

**Result: RETIRE.** Both versions miss the profit factor and the drawdown, B2 also the average R. By DEC-16 this ends
the BIST attempts for good, and the exam stays closed.

What it shows:

- The idle lira was the reason for the losses of round 1: with dollars in its place B1 gained 62% and B2 41%, against
  15% of the BIST 100 with its dividends, and fell about half as far as the index.
- The rules themselves earn too little. After all costs a trade of B1 brings +0.11 R with a standard error of 0.06, and at
  double the cost both versions lose.
- The worst fall of B1 lasted from January 2013 to November 2016, that of B2 from January 2013 to January 2017.

| Year | B1 | B2 | BIST 100 |
| --- | ---: | ---: | ---: |
| 2010 | +5% | +8% | +25% |
| 2011 | -3% | -9% | -35% |
| 2012 | +13% | +12% | +64% |
| 2013 | -11% | -9% | -27% |
| 2014 | +6% | -5% | +17% |
| 2015 | -22% | -20% | -31% |
| 2016 | -9% | -5% | -7% |
| 2017 | +53% | +48% | +42% |
| 2018 | -10% | -8% | -41% |
| 2019 | +17% | +7% | +15% |
| 2020 | +13% | +14% | +5% |
| 2021 | -21% | -24% | -28% |
| 2022 | +46% | +53% | +118% |

(Change in dollars.) The planning chat calculated the last round again with its own engine, rules and judgement: the
same trades, figures and conclusion, without a difference.
