# BIST daily candles: check of the data

Two parts: BIST 100 (issue #208) and all listed stocks (issue #222). These are facts for DEC-8.
On 2026-12-27 the maintainer chose the official end-of-day files of Borsa Istanbul as the source of
every result that counts. The figures of this document come from Yahoo Finance candles stored before
that decision, so they show what to expect and judge no strategy.
The document recommends nothing and holds no result of any trading rule.

## BIST 100

Made on 2026-12-27 for issue #208.

### The facts first

- The daily candles of all 100 stocks of BIST 100 were downloaded. The last row is of 2026-12-25.
- 66 stocks can be used from 2013-01-01, 26 from their first row, which is later, and 8 only from their last jump.
- There are 12 jumps: AYGAZ, CCOLA, CVKMD, EUREN, FENER, HEKTS, KATMR, TUKAS. No BIST 30 stock has one.
- Days not used, from each stock's "usable from" on, all stocks together: 343 no data, 161 thin, 9 doubtful, 1 impossible.
- 167 used days have no volume; 156 of them are of SASA.
- On 2016-01-22, 2020-03-11 and 2024-04-09 most stocks have no row, although the exchange was open.
- The data of 2022-06-27 and 2022-12-16 are incomplete, and the rule marks only a part of those
  rows: 44 of the 83 rows of 2022-06-27 are thin; for 2022-12-16 see Limits.
- No closed day has a row with volume and moving prices.

### Source

- Members: the file of Borsa Istanbul at <https://www.borsaistanbul.com/datum/hisse_endeks_ds.csv>,
  read on 2026-12-27. The date in the file is 28/12/2026.
- Prices: Yahoo Finance through yfinance, the whole history of each stock in one request,
  `auto_adjust` off. Yahoo adjusts earlier prices for the splits that it records, not for dividends.
- The command, which stores the candles under `storage/history/xist/` (not in the repository):
  `python -m trade_tool.market_data.stock_history --symbols-file <file>`. `--offline` checks the
  stored files again and gives the same result.

### How a day is counted

Every weekday from 2013-01-01, or from the first row of the stock, gets one kind. The trading
days come from the calendar of the exchange.

| Kind | Meaning | Used |
| --- | --- | --- |
| closed | not a trading day; a row there is ignored | - |
| no data | no row, or one single price and no volume | no |
| impossible | a price is missing, not above zero, or outside its own low and high | no |
| thin | volume above 0 and below 5% of the median of the 20 trading days around it | no |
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

### The stocks

Index: 30 is in BIST 30 (and in 50 and 100), 50 is in BIST 50 (and in 100), 100 is in BIST 100 only.
The counts start at "usable from". "Run" is the longest run of trading days that are not used.

| Symbol | Index | First row | Usable from | Trading days | No data | Impossible | Thin | Doubtful | Run | No volume | Jumps |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| AEFES | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 5 | 0 | 2 | 0 |  |
| AGHOL | 100 | 2000-05-10 | 2013-01-01 | 3507 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| AHGAZ | 100 | 2022-12-26 | 2022-12-26 | 1001 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| AKBNK | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| AKCNS | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 4 | 0 | 1 | 0 |  |
| AKFYE | 100 | 2023-03-16 | 2023-03-16 | 948 | 1 | 0 | 7 | 0 | 7 | 0 |  |
| AKSA | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| AKSEN | 50 | 2010-05-21 | 2013-01-01 | 3507 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| ALARK | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| ALBRK | 100 | 2007-06-29 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| ALTNY | 100 | 2024-05-16 | 2024-05-16 | 656 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| ANHYT | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 5 | 0 | 1 | 0 |  |
| ANSGR | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 1 | 8 | 0 | 1 | 0 |  |
| ARCLK | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| ASELS | 30 | 2000-05-10 | 2013-01-01 | 3507 | 14 | 0 | 1 | 0 | 11 | 0 |  |
| ASTOR | 30 | 2023-01-18 | 2023-01-18 | 984 | 1 | 0 | 10 | 0 | 4 | 0 |  |
| AYGAZ | 100 | 2000-05-10 | 2022-09-01 | 1083 | 1 | 0 | 0 | 0 | 1 | 0 | 2022-09-01 +72.5% |
| BERA | 100 | 2012-11-23 | 2013-01-01 | 3507 | 3 | 0 | 2 | 2 | 1 | 0 |  |
| BIMAS | 30 | 2005-07-22 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| BINHO | 100 | 2024-03-21 | 2024-03-21 | 691 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| BRSAN | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| BRYAT | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 4 | 0 | 1 | 0 |  |
| BTCIM | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| CANTE | 50 | 2021-04-30 | 2021-04-30 | 1414 | 1 | 0 | 4 | 1 | 1 | 2 |  |
| CCOLA | 50 | 2000-05-10 | 2024-08-01 | 605 | 0 | 0 | 0 | 0 | 0 | 0 | 2024-08-01 -90.8% |
| CIMSA | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| CVKMD | 50 | 2023-04-13 | 2026-08-03 | 104 | 0 | 0 | 0 | 0 | 0 | 0 | 2026-08-03 -61.9% |
| CWENE | 50 | 2023-05-10 | 2023-05-10 | 911 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| DOAS | 50 | 2004-06-17 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| DOHOL | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| ECILC | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| ECZYT | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| EGEEN | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| EGGUB | 100 | 2010-02-22 | 2013-01-01 | 3507 | 6 | 0 | 4 | 0 | 1 | 0 |  |
| EKGYO | 30 | 2010-12-02 | 2013-01-01 | 3507 | 16 | 0 | 2 | 0 | 7 | 0 |  |
| ENERY | 50 | 2023-08-23 | 2023-08-23 | 840 | 1 | 0 | 2 | 0 | 2 | 0 |  |
| ENJSA | 100 | 2018-02-08 | 2018-02-08 | 2222 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| ENKAI | 30 | 2002-07-29 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| ENTRA | 100 | 2024-04-04 | 2024-04-04 | 681 | 0 | 0 | 4 | 1 | 4 | 0 |  |
| EREGL | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| EUREN | 100 | 2022-06-08 | 2024-12-02 | 520 | 0 | 0 | 0 | 0 | 0 | 0 | 2024-12-02 -63.5% |
| FENER | 100 | 2004-02-23 | 2025-12-29 | 250 | 0 | 0 | 0 | 0 | 0 | 0 | 2024-12-09 -59.5%, 2025-06-23 -78.6%, 2025-12-29 -63.7% |
| FROTO | 30 | 2000-05-10 | 2013-01-01 | 3507 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| GARAN | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 3 | 0 | 1 | 0 |  |
| GLRMK | 50 | 2025-01-17 | 2025-01-17 | 487 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| GLYHO | 100 | 2005-01-05 | 2013-01-01 | 3507 | 4 | 0 | 1 | 0 | 1 | 0 |  |
| GRSEL | 100 | 2022-03-09 | 2022-03-09 | 1201 | 1 | 0 | 2 | 0 | 2 | 0 |  |
| GUBRF | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| GWIND | 100 | 2021-04-22 | 2021-04-22 | 1419 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| HALKB | 50 | 2007-05-11 | 2013-01-01 | 3507 | 3 | 0 | 0 | 1 | 1 | 0 |  |
| HEKTS | 50 | 2000-05-10 | 2024-09-09 | 579 | 0 | 0 | 0 | 0 | 0 | 0 | 2021-04-30 +44.1%, 2022-10-12 +29.3%, 2024-09-09 -64.8% |
| ISCTR | 30 | 2007-12-31 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| ISDMR | 100 | 2016-03-28 | 2016-03-28 | 2693 | 7 | 0 | 0 | 0 | 5 | 0 |  |
| ISMEN | 100 | 2007-05-22 | 2013-01-01 | 3507 | 3 | 0 | 15 | 0 | 2 | 0 |  |
| KARSN | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| KATMR | 100 | 2010-11-11 | 2025-04-14 | 428 | 0 | 0 | 0 | 0 | 0 | 0 | 2025-04-14 -28.0% |
| KCAER | 100 | 2022-06-30 | 2022-06-30 | 1124 | 1 | 0 | 0 | 1 | 1 | 0 |  |
| KCHOL | 30 | 2000-05-10 | 2013-01-01 | 3507 | 18 | 0 | 1 | 0 | 12 | 0 |  |
| KORDS | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| KRDMD | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| LMKDC | 100 | 2024-02-22 | 2024-02-22 | 711 | 1 | 0 | 0 | 0 | 1 | 0 |  |
| MAVI | 50 | 2017-06-15 | 2017-06-15 | 2386 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| MGROS | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| MPARK | 100 | 2018-02-13 | 2018-02-13 | 2219 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| OBAMS | 100 | 2024-03-01 | 2024-03-01 | 705 | 1 | 0 | 3 | 0 | 3 | 0 |  |
| ODAS | 100 | 2013-05-21 | 2013-05-21 | 3410 | 4 | 0 | 1 | 0 | 1 | 0 |  |
| OTKAR | 100 | 2000-05-10 | 2013-01-01 | 3507 | 5 | 0 | 1 | 0 | 2 | 0 |  |
| OYAKC | 50 | 2000-05-10 | 2013-01-01 | 3507 | 8 | 0 | 2 | 1 | 5 | 0 |  |
| PAHOL | 100 | 2025-11-21 | 2025-11-21 | 276 | 0 | 0 | 3 | 0 | 1 | 6 |  |
| PETKM | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| PGSUS | 30 | 2013-04-26 | 2013-04-26 | 3426 | 63 | 0 | 1 | 0 | 60 | 0 |  |
| RGYAS | 100 | 2024-05-02 | 2024-05-02 | 666 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| RYSAS | 100 | 2006-02-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SAHOL | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SASA | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 6 | 0 | 2 | 156 |  |
| SISE | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SNGYO | 100 | 2007-06-22 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| SOKM | 100 | 2018-05-18 | 2018-05-18 | 2153 | 2 | 0 | 1 | 0 | 1 | 0 |  |
| TABGD | 100 | 2023-10-26 | 2023-10-26 | 795 | 1 | 0 | 2 | 0 | 2 | 0 |  |
| TAVHL | 30 | 2007-02-26 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TCELL | 30 | 2000-07-12 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 1 |  |
| TCKRC | 100 | 2024-08-26 | 2024-08-26 | 588 | 0 | 0 | 0 | 0 | 0 | 0 |  |
| THYAO | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| TKFEN | 100 | 2007-11-23 | 2013-01-01 | 3507 | 2 | 0 | 0 | 0 | 1 | 0 |  |
| TOASO | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TRALT | 30 | 2010-02-12 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| TRENJ | 100 | 2001-02-08 | 2013-01-01 | 3507 | 4 | 0 | 0 | 0 | 1 | 0 |  |
| TRGYO | 100 | 2010-10-21 | 2013-01-01 | 3507 | 2 | 0 | 2 | 0 | 1 | 0 |  |
| TRMET | 30 | 2003-03-14 | 2013-01-01 | 3507 | 4 | 0 | 1 | 0 | 1 | 0 |  |
| TSKB | 50 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 2 | 1 | 1 | 1 |  |
| TTKOM | 30 | 2008-05-15 | 2013-01-01 | 3507 | 2 | 0 | 2 | 0 | 1 | 0 |  |
| TTRAK | 100 | 2004-06-11 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TUKAS | 100 | 2000-05-10 | 2025-02-03 | 476 | 0 | 0 | 0 | 0 | 0 | 0 | 2025-02-03 -67.4% |
| TUPRS | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 0 |  |
| TURSG | 50 | 2000-05-10 | 2013-01-01 | 3507 | 4 | 0 | 12 | 0 | 2 | 0 |  |
| ULKER | 50 | 2004-02-25 | 2013-01-01 | 3507 | 3 | 0 | 2 | 0 | 1 | 0 |  |
| VAKBN | 30 | 2005-11-21 | 2013-01-01 | 3507 | 3 | 0 | 0 | 1 | 1 | 0 |  |
| VESTL | 100 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 1 | 0 | 1 | 0 |  |
| YKBNK | 30 | 2000-05-10 | 2013-01-01 | 3507 | 3 | 0 | 0 | 0 | 1 | 1 |  |
| ZOREN | 100 | 2000-05-26 | 2013-01-01 | 3507 | 4 | 0 | 0 | 0 | 1 | 0 |  |

### Quiet days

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

### By year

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
| 2022 | 0.44% | 3.63% |
| 2023 | 0.37% | 4.42% |
| 2024 | 0.29% | 3.30% |
| 2025 | 0.29% | 2.98% |
| 2026 | 0.35% | 3.29% |

### Jumps of BIST 30 stocks since 2016

There are none.

### Limits

- One source only. No price here was compared with a second source.
- A capital increase whose price change stays within the daily limit and the 2 points is invisible.
  So is a wrong price within them: on 2022-12-19 ARCLK, DOHOL and ISCTR seem to rise by 11.1% to
  11.7% after the incomplete day before, and the rule does not mark them.
- A row with one single price is thin too when its volume is that small. A day on which a stock
  was locked at a price limit with little trading is therefore not used either.
- A change between the limit of one day and that of two days is read as a wrong close on the day
  before. After the doubtful days of CANTE (2026-01-23), ENTRA (2026-05-26) and KCAER (2024-11-27)
  the price stays at the new level; for ENTRA and KCAER the data record a split on the following
  day. These may be jumps. The check does not count them as jumps.
- Before 2015-11-30 every trading day is given two sessions, half days too. For a half day this may
  allow more than the exchange did.
- Dividends are not in the prices.
- The members of today's index are winners of the past. A test over them looks better than it
  would have been.

## All listed stocks

Made on 2026-12-27 for issue #222.

### The facts first

- The daily candles of 611 stocks were downloaded and checked: the 575 of BIST ALL and 36 listed
  stocks that the index leaves out. All of them have data. The last row is of 2026-12-25.
- 479 of the 611 held a place among the 100 most traded on some day since 2016.
- In each year from 2016 to 2022 the average of today's BIST 100 did better than the average of
  the 100 most traded stocks of the day, by 5.5 to 29.7 percentage points.
- The average of today's BIST 30 did better than that of the 30 most traded in six of these seven
  years, by 4.1 to 24.6 points; in 2022 it was 3.1 points behind.
- Of the stocks that were among the 100 most traded since 2016, 54 have a jump. 14 other stocks
  have one too.
- Eight companies that were merged into Şişecam and OYAK Çimento in 2020 have no data.

### Which stocks

- BIST ALL (`XUTUM`), 575 stocks, from the file of the first part; the date in the file is
  28/12/2026.
- The index leaves some listed stocks out. The page of the markets of the Public Disclosure
  Platform (<https://www.kap.org.tr/tr/Pazarlar>, read on 2026-12-27) adds 36: the 27 stocks of the
  Watchlist Market, and 9 securities investment trusts of the Stars, Main and Sub Markets. (These
  three markets list the stocks of BIST ALL, these 9 and a founder share of İş Bankası, which is
  not a stock and is left out.)
- Not included: the 19 shares of the Pre-Market Trading Platform, which is not one of the share
  markets; funds; and the markets for qualified investors.
- The command is that of the first part, unchanged. BIST ALL was one run, the 36 others a second
  one, and `--offline` then checked all 611 together. No stock failed. The result of each stock is
  in `data_check.json` and `data_check.md` beside the candles, so there is no table of all stocks
  here. The quiet days and the figures by year in those two files are now those of 611 stocks, not
  of the first part. The result of each of the 100 stocks of the first part is the same as before.

### By year

A used day is one of the kind normal or no volume. The second column counts the stocks with a used
day in the year. The third is the daily average of the stocks that have at least 250 used days
before the day, counted from 2013-01-01, where the check starts. 2026 ends on 2026-12-25.

| Year | Stocks with a used day | With 250 used days behind them (daily average) |
| --- | ---: | ---: |
| 2013 | 328 | 0 |
| 2014 | 341 | 310 |
| 2015 | 347 | 332 |
| 2016 | 347 | 343 |
| 2017 | 350 | 347 |
| 2018 | 358 | 349 |
| 2019 | 366 | 358 |
| 2020 | 375 | 362 |
| 2021 | 427 | 369 |
| 2022 | 462 | 396 |
| 2023 | 494 | 446 |
| 2024 | 555 | 480 |
| 2025 | 575 | 534 |
| 2026 | 609 | 569 |

### Jumps

These stocks were among the 100 most traded on some day since 2016 and have a jump since 2013:

| Stock | Jumps |
| --- | --- |
| ADEL | 2024-01-02 (-91%) |
| AKYHO | 2024-08-12 (-47%) |
| ARZUM | 2025-08-26 (-45%) |
| AYGAZ | 2022-09-01 (+73%) |
| BFREN | 2025-04-28 (-75%) |
| BJKAS | 2024-07-03 (-77%), 2025-04-07 (-27%) |
| BNTAS | 2017-03-29 (-23%), 2025-02-18 (-47%) |
| BSOKE | 2024-12-02 (-74%) |
| CCOLA | 2024-08-01 (-91%) |
| CONSE | 2024-07-17 (-29%) |
| CRFSA | 2020-11-24 (+459%) |
| CVKMD | 2026-08-03 (-62%) |
| DARDL | 2025-05-07 (-60%) |
| DENGE | 2025-04-29 (-32%) |
| DMSAS | 2024-02-19 (-45%) |
| EGSER | 2023-05-04 (+55%) |
| EUREN | 2024-12-02 (-64%) |
| FENER | 2024-12-09 (-60%), 2025-06-23 (-79%), 2025-12-29 (-64%) |
| FORMT | 2025-05-07 (-41%) |
| FRIGO | 2015-02-03 (+386%), 2021-11-03 (+109%) |
| GLRYH | 2025-01-20 (-29%) |
| GSRAY | 2024-12-23 (-68%) |
| HDFGS | 2017-08-09 (-37%) |
| HEKTS | 2021-04-30 (+44%), 2022-10-12 (+29%), 2024-09-09 (-65%) |
| IDGYO | 2024-08-05 (-57%), 2024-08-07 (+56%), 2024-08-14 (-31%) |
| IHLAS | 2026-06-02 (-22%) |
| INFO | 2020-11-24 (-61%) |
| IZFAS | 2025-12-09 (+39%) |
| KATMR | 2025-04-14 (-28%) |
| KBORU | 2025-01-02 (-83%) |
| KONTR | 2025-12-01 (-49%) |
| KRGYO | 2025-07-14 (-58%) |
| KRVGD | 2021-09-20 (-23%) |
| MANAS | 2024-11-18 (-46%), 2026-01-20 (-46%) |
| MARTI | 2026-02-17 (-37%) |
| MERKO | 2020-12-21 (-50%), 2026-05-04 (-86%) |
| MNDTR | 2024-02-06 (-62%) |
| MRGYO | 2026-02-10 (-32%) |
| NATEN | 2023-11-29 (+43%) |
| PEKGY | 2025-06-30 (-23%) |
| POLHO | 2025-09-16 (+319%) |
| SEKUR | 2025-11-20 (+40%) |
| SELVA | 2025-10-22 (-42%) |
| SEYKM | 2024-08-07 (-31%), 2024-08-08 (-25%) |
| SKBNK | 2026-10-19 (-25%) |
| TATGD | 2024-12-18 (-44%) |
| TEHOL | 2025-10-13 (-48%) |
| TSPOR | 2024-09-09 (-28%), 2025-06-19 (+95%) |
| TUCLK | 2025-12-02 (-42%) |
| TUKAS | 2025-02-03 (-67%) |
| USAK | 2026-01-26 (-37%) |
| YESIL | 2024-08-27 (-35%), 2024-09-04 (-30%) |
| YKSLN | 2025-12-01 (-41%) |
| YYAPI | 2025-08-26 (-35%) |

14 other stocks have a jump. With "usable from the last jump", each of the 54 stocks of the table
loses every day before its last jump, although each part between two jumps is consistent in itself.

### The most traded stocks of a day

- The traded value of a day is close × volume, on normal days only.
- A stock's usual value on a day is the median over its normal days among the last 60 trading days
  up to and with that day. It needs at least 30 of them.
- Place 1 is the highest usual value among the stocks with a used candle that day. The first places
  are those of the 30th trading day of 2013.
- A place is one stock on one day. The shares below are of all the places of the year.
- "Outside" means held by a stock that is not in today's BIST 100. "Before the last jump" means
  that the day lies before the last jump of the stock.

| Year | Outside: 30 | 50 | 100 | Before the last jump: 30 | 50 | 100 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2013 | 10% | 22% | 45% | 4% | 6% | 10% |
| 2014 | 5% | 22% | 45% | 2% | 5% | 8% |
| 2015 | 11% | 19% | 42% | 1% | 6% | 9% |
| 2016 | 14% | 21% | 45% | 7% | 9% | 11% |
| 2017 | 14% | 25% | 47% | 3% | 8% | 12% |
| 2018 | 5% | 20% | 45% | 2% | 5% | 10% |
| 2019 | 2% | 17% | 43% | 1% | 8% | 12% |
| 2020 | 13% | 24% | 48% | 6% | 8% | 13% |
| 2021 | 4% | 18% | 40% | 3% | 9% | 11% |
| 2022 | 0% | 10% | 37% | 4% | 7% | 9% |
| 2023 | 6% | 14% | 31% | 3% | 6% | 9% |
| 2024 | 6% | 15% | 31% | 4% | 5% | 9% |
| 2025 | 10% | 21% | 37% | 2% | 4% | 7% |
| 2026 | 19% | 28% | 45% | 0% | 1% | 1% |

The number of different stocks that held a place, and the median over the days of the year of the
usual value of the stock at place 30 and at place 100:

| Year | Stocks that held a place: 30 | 50 | 100 | Place 30, million TL | Place 100, million TL |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2013 | 46 | 76 | 153 | 12.9 | 1.7 |
| 2014 | 45 | 82 | 153 | 6.3 | 0.7 |
| 2015 | 49 | 76 | 145 | 9.6 | 1.0 |
| 2016 | 54 | 79 | 146 | 16.7 | 1.8 |
| 2017 | 53 | 83 | 165 | 24.0 | 3.7 |
| 2018 | 43 | 88 | 161 | 29.7 | 4.1 |
| 2019 | 45 | 89 | 159 | 25.1 | 4.1 |
| 2020 | 79 | 126 | 184 | 149.0 | 35.9 |
| 2021 | 53 | 106 | 188 | 159.3 | 36.1 |
| 2022 | 47 | 94 | 196 | 311.4 | 44.8 |
| 2023 | 48 | 83 | 171 | 874.3 | 141.5 |
| 2024 | 57 | 98 | 192 | 787.7 | 177.5 |
| 2025 | 49 | 100 | 191 | 850.1 | 196.1 |
| 2026 | 56 | 101 | 201 | 1,305.0 | 316.4 |

### What today's list does to the average, 2016 to 2022

- The change of a stock on a day is from the close of its last used day to the close of the day,
  with the dividend of the day added. A change over more than 5 trading days or across a jump is
  left out.
- The average of a day is the mean over the chosen stocks that have such a change; a day without
  any counts as 0. The days are multiplied together. There are no costs.
- Today's BIST 30 and today's BIST 100 are the same stocks on every day. The other choices are made
  anew each day from the places of the day before; "of today's BIST 100" ranks those 100 only.
- The BIST 100 index is `XU100.IS` of Yahoo Finance, closes only. It is a price index without
  dividends and weighted by market value.

| Year | BIST 30 of today | BIST 100 of today | 30 most traded of today's BIST 100 | 30 most traded | 50 most traded | 100 most traded | BIST 100 index |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2016 | +19.0% | +16.6% | +8.9% | +3.6% | +12.9% | +11.1% | +8.9% |
| 2017 | +80.1% | +64.8% | +70.6% | +73.0% | +53.5% | +48.9% | +47.6% |
| 2018 | -15.0% | -19.4% | -15.0% | -21.9% | -31.0% | -26.9% | -20.9% |
| 2019 | +44.9% | +67.9% | +38.4% | +40.7% | +39.1% | +56.7% | +25.4% |
| 2020 | +44.5% | +77.7% | +36.3% | +40.4% | +42.2% | +62.1% | +29.1% |
| 2021 | +41.3% | +33.8% | +20.7% | +16.7% | +9.6% | +4.1% | +25.8% |
| 2022 | +234.7% | +250.9% | +242.3% | +237.8% | +255.1% | +229.8% | +196.6% |

Stocks of today's lists that were not listed yet are missing: today's BIST 100 had on average 74
stocks with a change a day in 2016 and 83 in 2022.

The figures of the tables of the most traded stocks and of the averages come from a script that
does not go into the repository. The planning chat compared them with a program of its own on 575 of
the 611 stocks: the averages are equal where the 36 added stocks play no part and differ by less
than 1 point a year otherwise, and the jumps of the BIST 100 stocks are the same.

### Companies that left the exchange

Large companies that have left since 2016 and have no data, as far as announcements of Borsa
Istanbul name them:

- Anadolu Cam, Denizli Cam, Soda Sanayi and Trakya Cam were merged into Şişecam. Their last day of
  trading was 2020-09-30
  ([announcement, as repeated by a broker](https://www.qnbinvest.com.tr/duyuru/borsa-istanbul-as-anacm-dencm-trkcm-soda-sise18092020)).
- Adana Çimento, Aslan Çimento, Bolu Çimento and Ünye Çimento were merged into Mardin Çimento, now
  OYAK Çimento. Their last day of trading was 2020-05-20
  ([announcement, as repeated by a broker](https://www.qnbinvest.com.tr/duyuru/adana-adbgr-adnac-aslan-boluc-unyec-mrdin-hisse-birlesme-ve-kotton-cikma-hk17052020)).
  The candles of `OYAKC` before that day are those of Mardin Çimento.

Yahoo Finance had no rows for any of the eight on 2026-12-27. The list is not complete.

### Limits of this part

- Only stocks that are listed today have data, so this part too looks at survivors only.
- The added stocks are on their market today. The market that a stock was on in the past is not
  known here.
- Share classes of one company count as separate stocks, such as `ISCTR` and `ISATR`.
- Close × volume from Yahoo Finance is not the official traded value.
- The averages assume equal weights again at every close, so that every chosen stock can be bought
  and sold there.
- A day that is not used, such as one locked at a price limit with little trading, drops out of the
  average for that stock. Its move counts with the next used day, and only if the stock is chosen
  on that day too.
- In five cases a dividend falls on a day that is not used, inside a change that counts. It is not
  added.
- All changes are in lira and are not adjusted for inflation.
