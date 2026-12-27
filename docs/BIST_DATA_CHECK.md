# BIST 100 daily candles: check of the data

Made on 2026-12-27 for issue #208. These are facts for DEC-8. The document recommends nothing
and holds no result of any trading rule.

## The facts first

- The daily candles of all 100 stocks of BIST 100 were downloaded. The last row is of 2026-12-25.
- 66 stocks can be used from 2013-01-01, 26 from their first row, which is later, and 8 only from their last jump.
- There are 12 jumps: AYGAZ, CCOLA, CVKMD, EUREN, FENER, HEKTS, KATMR, TUKAS. No BIST 30 stock has one.
- Days not used, from each stock's "usable from" on, all stocks together: 343 no data, 72 thin, 10 doubtful, 1 impossible.
- 167 used days have no volume; 156 of them are of SASA.
- On 2016-01-22, 2020-03-11 and 2024-04-09 most stocks have no row, although the exchange was open.
- The data of 2022-06-27 and 2022-12-16 are incomplete. The rule does not mark all of it (see Limits).
- No closed day has a row with volume and moving prices.

## Source

- Members: the file of Borsa Istanbul at <https://www.borsaistanbul.com/datum/hisse_endeks_ds.csv>,
  read on 2026-12-27. The date in the file is 28/12/2026.
- Prices: Yahoo Finance through yfinance, the whole history of each stock in one request,
  `auto_adjust` off. Yahoo adjusts earlier prices for the splits that it records, not for dividends.
- The command, which stores the candles under `storage/history/xist/` (not in the repository):
  `python -m trade_tool.market_data.stock_history --symbols-file <file>`. `--offline` checks the
  stored files again and gives the same result.

## How a day is counted

Every weekday from 2013-01-01, or from the first row of the stock, gets one kind. The trading
days come from the calendar of the exchange.

| Kind | Meaning | Used |
| --- | --- | --- |
| closed | not a trading day; a row there is ignored | - |
| no data | no row, or one single price and no volume | no |
| impossible | a price is missing, not above zero, or outside its own low and high | no |
| thin | prices move, volume below 5% of the median of the 20 trading days around it | no |
| doubtful | the close before a change that no price limit allows, when the change without it fits | no |
| no volume | prices move, volume 0 | yes |
| normal | everything else | yes |

A close, with the dividends since added back, is compared with the close of the last used day. The
change may be as large as the daily price limits of the trading days in between allow together
(multiplied), plus 2 percentage points. A larger change means that the close before was wrong
(that day is doubtful), or that the level of the price moved (a jump). A stock can be used from the
day of its last jump; without one, from 2013-01-01 or from its first row, whichever is later.

The daily price limits of shares on the large markets:

| From | Limit of one day | Source |
| --- | --- | --- |
| 2013-01-01 | +21% / -19% (two sessions of 10% each) | [announcement of 2015-11-30](https://borsaistanbul.com/duyuru/11699/borsa-istanbulda-tek-seans-donemi) |
| 2015-11-30 | 20% | the same announcement |
| 2020-03-13 | 10% | [announcement 2020/20](https://borsaistanbul.com/en/announcement/13357/changes-price-limits-equity-and-derivatives-markets) |

## The stocks

Index: 30 is in BIST 30 (and in 50 and 100), 50 is in BIST 50 (and in 100), 100 is in BIST 100 only.
The counts start at "usable from". "Run" is the longest run of trading days that are not used.

| Symbol | Index | First row | Usable from | Trading days | No data | Impossible | Thin | Doubtful | Run | No volume | Jumps |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| AEFES | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 4 | 0 | 2 | 0 |  |
| AGHOL | 100 | 2000-05-10 | 2013-01-01 | 3507 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| AHGAZ | 100 | 2022-12-26 | 2022-12-26 | 1001 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| AKBNK | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| AKCNS | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 3 | 0 | 1 | 0 |  |
| AKFYE | 100 | 2023-03-16 | 2023-03-16 | 948 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| AKSA | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| AKSEN | 50 | 2010-05-21 | 2013-01-01 | 3507 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| ALARK | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| ALBRK | 100 | 2007-06-29 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| ALTNY | 100 | 2024-05-16 | 2024-05-16 | 656 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| ANHYT | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 4 | 0 | 1 | 0 |  |
| ANSGR | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 1 | 8 | 0 | 1 | 0 |  |
| ARCLK | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| ASELS | 30 | 2000-05-10 | 2013-01-01 | 3507 | 14 | 0 | 0 | 0 | 11 | 0 |  |
| ASTOR | 30 | 2023-01-18 | 2023-01-18 | 984 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| AYGAZ | 100 | 2000-05-10 | 2022-09-01 | 1083 | 1 | 0 | 0 | 0 | 1 | 0 | 2022-09-01 +72.5% |
| BERA | 100 | 2012-11-23 | 2013-01-01 | 3507 | 3 | 0 | 0 | 3 | 1 | 0 |  |
| BIMAS | 30 | 2005-07-22 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| BINHO | 100 | 2024-03-21 | 2024-03-21 | 691 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| BRSAN | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| BRYAT | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 3 | 0 | 1 | 0 |  |
| BTCIM | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| CANTE | 50 | 2021-04-30 | 2021-04-30 | 1414 | 1 | 0 | 3 | 1 | 1 | 2 |  |
| CCOLA | 50 | 2000-05-10 | 2024-08-01 | 605 | 0 | 0 | 0 | 0 | 0 | 0 | 2024-08-01 -90.8% |
| CIMSA | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| CVKMD | 50 | 2023-04-13 | 2026-08-03 | 104 | 0 | 0 | 0 | 0 | 0 | 0 | 2026-08-03 -61.9% |
| CWENE | 50 | 2023-05-10 | 2023-05-10 | 911 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| DOAS | 50 | 2004-06-17 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| DOHOL | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| ECILC | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| ECZYT | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| EGEEN | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| EGGUB | 100 | 2010-02-22 | 2013-01-01 | 3507 | 6 | 0 | 3 | 0 | 1 | 0 |  |
| EKGYO | 30 | 2010-12-02 | 2013-01-01 | 3507 | 16 | 0 | 1 | 0 | 7 | 0 |  |
| ENERY | 50 | 2023-08-23 | 2023-08-23 | 840 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| ENJSA | 100 | 2018-02-08 | 2018-02-08 | 2222 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| ENKAI | 30 | 2002-07-29 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| ENTRA | 100 | 2024-04-04 | 2024-04-04 | 681 | 0 | 0 | 0 | 1 | 1 | 0 |  |
| EREGL | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| EUREN | 100 | 2022-06-08 | 2024-12-02 | 520 | 0 | 0 | 0 | 0 | 0 | 0 | 2024-12-02 -63.5% |
| FENER | 100 | 2004-02-23 | 2025-12-29 | 250 | 0 | 0 | 0 | 0 | 0 | 0 | 2024-12-09 -59.5%, 2025-06-23 -78.6%, 2025-12-29 -63.7% |
| FROTO | 30 | 2000-05-10 | 2013-01-01 | 3507 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| GARAN | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| GLRMK | 50 | 2025-01-17 | 2025-01-17 | 487 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| GLYHO | 100 | 2005-01-05 | 2013-01-01 | 3507 | 4 | 0 | 0 | 0 | 1 | 0 |  |
| GRSEL | 100 | 2022-03-09 | 2022-03-09 | 1201 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| GUBRF | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| GWIND | 100 | 2021-04-22 | 2021-04-22 | 1419 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| HALKB | 50 | 2007-05-11 | 2013-01-01 | 3507 | 3 | 0 | 0 | 1 | 1 | 0 |  |
| HEKTS | 50 | 2000-05-10 | 2024-09-09 | 579 | 0 | 0 | 0 | 0 | 0 | 0 | 2021-04-30 +44.1%, 2022-10-12 +29.3%, 2024-09-09 -64.8% |
| ISCTR | 30 | 2007-12-31 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| ISDMR | 100 | 2016-03-28 | 2016-03-28 | 2693 | 7 | 0 | 0 | 0 | 5 | 0 |  |
| ISMEN | 100 | 2007-05-22 | 2013-01-01 | 3507 | 3 | 0 | 13 | 0 | 1 | 0 |  |
| KARSN | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| KATMR | 100 | 2010-11-11 | 2025-04-14 | 428 | 0 | 0 | 0 | 0 | 0 | 0 | 2025-04-14 -28.0% |
| KCAER | 100 | 2022-06-30 | 2022-06-30 | 1124 | 1 | 0 | 0 | 1 | 1 | 0 |  |
| KCHOL | 30 | 2000-05-10 | 2013-01-01 | 3507 | 18 | 0 | 0 | 0 | 12 | 0 |  |
| KORDS | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| KRDMD | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| LMKDC | 100 | 2024-02-22 | 2024-02-22 | 711 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| MAVI | 50 | 2017-06-15 | 2017-06-15 | 2386 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| MGROS | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| MPARK | 100 | 2018-02-13 | 2018-02-13 | 2219 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| OBAMS | 100 | 2024-03-01 | 2024-03-01 | 705 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| ODAS | 100 | 2013-05-21 | 2013-05-21 | 3410 | 4 | 0 | 0 | 0 | 1 | 0 |  |
| OTKAR | 100 | 2000-05-10 | 2013-01-01 | 3507 | 5 | 0 | 0 | 0 | 2 | 0 |  |
| OYAKC | 50 | 2000-05-10 | 2013-01-01 | 3507 | 8 | 0 | 1 | 1 | 5 | 0 |  |
| PAHOL | 100 | 2025-11-21 | 2025-11-21 | 276 | 0 | 0 | 2 | 0 | 1 | 6 |  |
| PETKM | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| PGSUS | 30 | 2013-04-26 | 2013-04-26 | 3426 | 63 | 0 | 0 | 0 | 60 | 0 |  |
| RGYAS | 100 | 2024-05-02 | 2024-05-02 | 666 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| RYSAS | 100 | 2006-02-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SAHOL | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SASA | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 6 | 0 | 2 | 156 |  |
| SISE | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SNGYO | 100 | 2007-06-22 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SOKM | 100 | 2018-05-18 | 2018-05-18 | 2153 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| TABGD | 100 | 2023-10-26 | 2023-10-26 | 795 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| TAVHL | 30 | 2007-02-26 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TCELL | 30 | 2000-07-12 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 1 |  |
| TCKRC | 100 | 2024-08-26 | 2024-08-26 | 588 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| THYAO | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TKFEN | 100 | 2007-11-23 | 2013-01-01 | 3507 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| TOASO | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TRALT | 30 | 2010-02-12 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TRENJ | 100 | 2001-02-08 | 2013-01-01 | 3507 | 4 | 0 | 0 | 0 | 1 | 0 |  |
| TRGYO | 100 | 2010-10-21 | 2013-01-01 | 3507 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| TRMET | 30 | 2003-03-14 | 2013-01-01 | 3507 | 4 | 0 | 0 | 0 | 1 | 0 |  |
| TSKB | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 1 | 1 | 1 |  |
| TTKOM | 30 | 2008-05-15 | 2013-01-01 | 3507 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| TTRAK | 100 | 2004-06-11 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TUKAS | 100 | 2000-05-10 | 2025-02-03 | 476 | 0 | 0 | 0 | 0 | 0 | 0 | 2025-02-03 -67.4% |
| TUPRS | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TURSG | 50 | 2000-05-10 | 2013-01-01 | 3507 | 4 | 0 | 9 | 0 | 2 | 0 |  |
| ULKER | 50 | 2004-02-25 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| VAKBN | 30 | 2005-11-21 | 2013-01-01 | 3507 | 3 | 0 | 0 | 1 | 1 | 0 |  |
| VESTL | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| YKBNK | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 1 |  |
| ZOREN | 100 | 2000-05-26 | 2013-01-01 | 3507 | 4 | 0 | 0 | 0 | 1 | 0 |  |

## Quiet days

Days on which the median stock traded less than a third of its usual volume.
A stock without a row counts as 0%.

| Day | Median stock | Reason |
| --- | ---: | --- |
| 2013-08-07 | 31.3% | half day before a public holiday (calendar) |
| 2013-10-14 | 31.2% | half day before a public holiday (calendar) |
| 2014-12-25 | 25.6% | foreign holiday: Christmas |
| 2014-12-26 | 33.1% | foreign holiday: 26 December, closed in much of Europe |
| 2015-12-25 | 31.0% | foreign holiday: Christmas |
| 2016-01-22 | 0.0% | incomplete data: Yahoo has no row for 74 of 74 stocks |
| 2016-07-04 | 21.9% | half day before a public holiday (calendar) |
| 2018-08-20 | 28.6% | half day before a public holiday (calendar) |
| 2020-03-11 | 0.0% | incomplete data: Yahoo has no row for 69 of 79 stocks |
| 2021-07-19 | 30.9% | half day before a public holiday (calendar) |
| 2022-05-10 | 21.5% | open: the median daily range was under half of that of the days around it, the gap to the next open more than twice as large |
| 2022-06-27 | 3.4% | incomplete data: 46 of 83 rows have one single price |
| 2022-07-08 | 30.7% | half day before a public holiday (calendar) |
| 2022-10-28 | 32.2% | half day before a public holiday (calendar) |
| 2022-12-16 | 28.8% | incomplete data: several closes do not fit the next day |
| 2023-02-06 | 28.5% | earthquake of 6 February 2023 |
| 2024-04-09 | 0.0% | incomplete data: Yahoo has no row for 93 of 95 stocks |

## By year

All used days of all 100 stocks, also those before a jump.

| Year | Median gap, close to next open | Median daily range |
| --- | ---: | ---: |
| 2013 | 1.06% | 2.37% |
| 2014 | 0.75% | 1.58% |
| 2015 | 0.72% | 1.75% |
| 2016 | 0.34% | 2.30% |
| 2017 | 0.29% | 2.14% |
| 2018 | 0.43% | 3.01% |
| 2019 | 0.40% | 2.80% |
| 2020 | 0.52% | 3.28% |
| 2021 | 0.36% | 2.97% |
| 2022 | 0.45% | 3.62% |
| 2023 | 0.37% | 4.42% |
| 2024 | 0.29% | 3.30% |
| 2025 | 0.29% | 2.98% |
| 2026 | 0.35% | 3.29% |

## Jumps of BIST 30 stocks since 2016

There are none.

## Limits

- One source only. No price here was compared with a second source.
- A capital increase whose price change stays within the daily limit and the 2 points is invisible.
  So is a wrong price within them: on 2022-12-19 ARCLK, DOHOL and ISCTR seem to rise by 11.1% to
  11.7% after the incomplete day before, and the rule does not mark them.
- A row with one single price and some volume is normal, however small the volume. From each
  stock's "usable from" on there are 88 such rows below 5% of the usual volume, 40 of them on
  2022-06-27. Some of the others may be days locked at a price limit.
- A change between the limit of one day and that of two days is read as a wrong close on the day
  before. After the doubtful days of CANTE (2026-01-23), ENTRA (2026-05-26) and KCAER (2024-11-27)
  the price stays at the new level; for ENTRA and KCAER the data record a split on the following
  day. These may be jumps. The check does not count them as jumps.
- Before 2015-11-30 every trading day is given two sessions, half days too. For a half day this may
  allow more than the exchange did.
- Dividends are not in the prices.
- The members of today's index are winners of the past. A test over them looks better than it
  would have been.
