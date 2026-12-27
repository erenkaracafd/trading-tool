# The official price files of Borsa Istanbul

The maintainer downloaded the monthly end-of-day price files of the exchange by hand. They are
the data that judge the BIST strategy (DEC-15). The agreement of the exchange allows own studies
only. The files are not in this repository. This document holds no row, price or volume of them.

This is a check of the data, made on 2026-12-27 for issue #231. No signal, return or result of a
trading rule was computed from the files.

## Run it

    python -m trade_tool.market_data.bist_files --source <folder>

The folder holds one file per month, `PP_GUNSONUFIYATHACIM.M.YYYYMM.csv` or `.zip`. Other files
are named and ignored. A missing month, a month with two files or a line that cannot be read
stops the command. Nothing is written then. An error names the file and the line, never the
content of the line.

The result goes to `storage/history/bist/` (not in the repository). The same input gives the
same bytes.

| File | Content |
| --- | --- |
| `<CODE>.csv` | one row per day on which the share traded |
| `manifest.json` | names, sizes and SHA-256 of the files read, and counts of lines and rows |
| `check.json`, `check.md` | the check: counts per year and the lists behind them |

## One row per share and day

The files have two forms. The old form, to 2015-11-27, has one row per share and session. There
are up to two sessions a day. The new form, from 2015-11-30, has one row per instrument and day.
Fields are found by their name. Only ordinary shares are read: series `E` in the old form,
instrument type `MSPOTEQT` in the new one. All prices are raw: nothing is repaired, filled or
adjusted.

| Column | Content |
| --- | --- |
| `day` | the trading day |
| `open` | the first price of the day; in the old form, the price of the opening session |
| `high`, `low`, `close` | of the day |
| `volume`, `value` | shares traded, and their value in Turkish lira |
| `bist100`, `bist30` | membership on that day; `bist30` is empty in the old form |
| `ex_codes` | the codes of the exchange for a corporate action on that day; new form only |
| `base` | the starting price of the day, where the file gives one (see below) |
| `wap` | the average price of the day; in the old form, of the last session with a trade |
| `open_marked` | 1 when `open` is the average price |

In the old form the two sessions make one row: the highest high, the lowest low, the close of the
last session with a trade, and the volume and value of both. `open` and `base` are those of the
first session. When that session has no opening price, `open` is the average price of the first
session with a trade, and `open_marked` is 1.

In the new form `open` is the first price of the day (`ACILIS FIYATI`), not the price of the
opening session, which many days lack. `base` is filled only where the previous close of the file
differs from the last close of the share. Most of these rows are days with a code.

## Renamed codes

Two rules join an old code and a new one. In both the old code never trades again, and a pair is
joined only when neither code has a second candidate. All rows go under the newest code.

- **Previous close:** the new code starts at most 6 trading days later, and its first previous
  close is the last close of the old one.
- **Next day:** the new form gives no previous close on the first day of a code. There the new code
  starts on the next trading day, and its first opening is within the daily price limit of the last
  close of the old one.

The check names the rule of each join. A code that trades again after more than 250 trading days is
listed. It stays one history.

## What the check found

- 227 monthly files, January 2008 to November 2026.
- 749 shares after the joins (864 codes with a trade) and 2,035,872 rows.
- 4,747 days with trades. From 2013 they are exactly the trading days of the calendar: none is
  missing and none is extra.
- Five days of February 2023 have rows without any trade. These are the days after the
  earthquake, which the calendar closes.
- BIST 100 has 100 members on every day but 14: 99 on 13 days (12 in 2020, 1 in 2017) and 104 on
  one day of 2010.
- BIST 30 has 30 members on every day of the new form.
- No row has a low, high, opening or closing price that contradicts the others.
- 2 days of a share have a volume and no price. They are left out.
- 135,349 rows have no opening price of their own (`open_marked`); 6,393 of them are of BIST 100
  members. All are rows of the old form. No row of the new form is marked.
- 115 renamed codes are joined: 55 by the previous close (2009 to 2015) and 60 by the next day
  (2016 to 2026). 36 of them involve a BIST 100 member. A second test fits all 55 of the first
  kind: the base price of the first day of the new code is within 0.7% of the last average price
  of the old one.
- 3 codes trade again after more than 250 trading days. None of them was ever a BIST 100 member.
- 122 shares stop trading before the end of the data.

## Large moves

The check lists each day on which the close differs from the last close by more than the daily
price limit: +21% / -19% (also used before 2013), +/-20% from 2015-11-30 and +/-10% from
2020-03-13. Half a point more is allowed for the rounding of the limit price.

| | All shares | BIST 100 members |
| --- | ---: | ---: |
| Large moves | 1,381 | 258 |
| the day has a code for a corporate action | 783 | 146 |
| no code, but a base price that explains the move | 247 | 74 |
| neither | 351 | 38 |

From 2015-11-30, every large move of a member has a code. The 38 unexplained moves of members are
all from the old form. There the limit of a session was counted from its base price and not from
the last close. In 99.8% of the rows of that form the base price is within 0.7% of the average
price of the day before. So an unexplained move is not always an error.

## The data of the test

    python -m trade_tool.stocks.prepare --source <folder of the lists>

This makes the data that the rounds of the BIST versions read, `storage/history/bist_test/` (not in
the repository), from the histories above and the maintainer's lists. It was made on 2026-12-27 for
issue #242. No signal, return or result of a trading rule was computed. Install the two readers of
Excel files once: `python -m pip install -r requirements-bist.txt`.

### Sources

| File | Content |
| --- | --- |
| `serart<YYYYMM>.zip`, later `serart_M_<YYYYMM>.zip` | the exchange's capital increases of a year up to that month |
| `degoran<YYYYMM>.zip`, later `degoran_M_<YYYYMM>.zip` | the exchange's valuation ratios at the end of that month: market value and net cash dividend |
| `EVDS_BIST100_USDTRY.csv` | BIST 100 price and return index and the dollar rate. Source: Central Bank of the Republic of Türkiye, EVDS |

Each zip holds one Excel file (the newest ratio list also a readme). Columns are found by their
names, in any case and place. A code goes to its newest name through the joins above. An event that
stands in two lists counts once; if they differ, the later list counts. A missing column, a text
where a number belongs or a date that is no date stops the command with the file, the sheet and the
row, never the content.

The capital increases of every year from 2009 on are needed (each list up to December, the last one
up to the last month of the prices), and the ratios of every year with a dividend day that needs
them. A missing list stops the command. Nothing is written then.

### Result

`market.csv` and `stocks/<CODE>.csv`, as `trade_tool/stocks/data.py` describes: every share that was
in the BIST 100 on at least one day since 2010, with all its rows since 2008. Prices, volume and
value are those of the exchange; `member` is the membership of the day. `market.csv` holds every
day with a trade. The dollar of a day is the first rate dated after the day, because the bank dates
a rate with the business day after its announcement.

### Splits

An event counts on the first row of a share on or after its ex-day. With P the last close, D the
dividend of the day, r and s the new shares with rights and their price, b the bonus and stock
dividend shares (all per share) and a the decrease of the capital:

    split = (P - D) x (1 - a) x (1 + r + b) / (P - D + (1 - a) x r x s)

Rights count as sold at their theoretical value and the money reinvested. Rights that cost no less
than a share without them, (P - D) / ((1 - a)(1 + b)), are worth nothing. A decrease counts only
with a rights issue on the same day. A capital increase without rights for shareholders changes
nothing. A demerger counts only when the opening is beyond the price limit of the last close; the
split is then (P - D) divided by the opening.

The sheets of 2009 to 2013 differ:

- They have no column for demergers. So a decrease without rights counts like a demerger, when the
  opening is beyond the limit.
- Their percentages of bonus shares are at times empty, so the amounts are used.
- A decrease and the rights on what is left of the capital can stand in two rows, one with a number
  after the code. These make one event.

### Dividends

Gross TRY per share of the day before.

- Up to 2018-05-31 from the base price B of the price file: D = L + (1 - a) r s - B (1 - a)(1 + r + b),
  with L the last average price in the old form and the last close in the new one. In the old form it
  counts when B is more than 0.6% below its value without a dividend (1% on a day with an event) and
  the gap is at least 0.01 TRY. In the new form it counts on a day with code 06, when B shows one.
- From 2018-06-01, and on days with code 06 whose base is missing or not adjusted, from the ratio
  list: the net total of the year divided by (1 - tax), less what is already known of that year,
  divided by the number of shares on the day. The tax is 15% to 2021, 10% from 2022 to 2024 and 15%
  from 2025 (decrees 4936 of 2021-12-22 and 9286 of 2024-12-22), and none for a trade name that ends
  in "YATIRIM ORTAKLIĞI A.Ş.".
- The shares are the market value divided by the last close at the end of the list's month, taken
  back through the later events of the capital lists, those without rights included. The list is the
  last one of the year in which the code stands. Several days of one year without an amount get equal
  parts, which the check marks. A day without an amount gets 0 and is listed.

In the ratio lists both figures are those of the code. A company with several listed classes has
them for each class (checked on İş Bankası, Kardemir and Adana Çimento); for a company with one
listed code they cover its whole capital, unlisted groups included. So the share count follows the
company's row of a capital increase, and the share's own row only where there is none. The lists to
2025 count in thousand TRY, the list of November 2026 in TRY; only the two figures together are used,
so the unit changes no result.

### The check of the data

`check.json` and `check.md` beside the data hold names, dates, counts and relative sizes only:
splits and dividends per year; every row whose close is still beyond the price limit after split and
dividend; base against theoretical price; events without a row within ten trading days; codes 01 or
03 without an event; steps of the old form above 20% without an event; demergers; events where the
company's row and the share's row give another share count; and the SHA-256 of every input file and
of the result.

### What it found

29 lists, the table and the 749 price histories gave 282 shares over 4,747 trading days. SHA-256 of
the data: `097688d3f3817f00bb7a23b97add5a569b0debdb51674cb0474f89e76169a6f9`.

- 651 days with a capital event that counts: 448 bonus, 168 rights, 14 both, 6 a decrease with
  rights, 8 demergers and 7 with rights worth nothing.
- 1,926 days with a dividend: 1,014 sized from the prices, 645 from a list, 265 in equal parts and 2
  without an amount (CLEBI 2021-01-04, TKFEN 2021-01-05).
- 83 days still beyond the price limit, 34 of them of BIST 100 members. 73 are moves of at most 30%
  in the old form, where each session had its own limit. The other ten:
  - AFYON 2010-01-18: the list gives a bonus of 2400%, the price fell to about a quarter only, so
    the close stands 494% above the theoretical price. AFYON 2010-04-30: -50% with no event and no
    base price.
  - TRENJ 2008-02-15, KUTPO 2008-06-12 and 2008-08-08: 2008, before the first capital list.
  - OYAKC 2020-05-21 (a merger) and QNBTR 2025-09-03 (after a halt).
  - DEVA 2020-04-27 and DOAS 2022-11-14, 2023-08-24: the dividend from the list does not fit the
    day's move.
- Base against theoretical price: 319 days within 1%, 13 further off (in the check).
- No event without a row. One day with code 03 and no event (CEMTS 2017-06-28).
- 26 steps of the old form above 20% without an event: 24 in 2008 and 2 in 2009 (CLEBI
  2009-03-23, MGROS 2009-08-04). Each counts as a dividend.
- 8 demergers: ISYHO 2009-09-09, OZGYO 2009-10-02, AKGRT 2010-01-14, TEKTU 2010-03-02,
  NTHOL 2010-12-03, IHLGM 2011-05-24, MUTLU 2013-07-24, POLHO 2025-09-16. ISYHO, OZGYO, TEKTU,
  NTHOL and IHLGM are decreases without rights of the old sheets: the base price of the exchange
  was the last price divided by (1 - a), and the price followed.
- 36 events where the company's row and the share's row give another share count. The company's row
  counts: the market values of the ratio lists before the events match it, not the share's row.

## Limits

- **No capital list of 2008.** Its bonus and rights issues stand as dividends. All of them lie before
  the first year of a test.
- **A list gives the dividend of a year, not of a day.** Several days of a year get equal parts. An
  installment paid in January may be in the total of the year before, and the newest list may hold
  payments that are announced and not yet made.
- **After 2015-11-30 a rename is read from two facts only.** The first row of a new code has no
  previous close there. So a code that starts on the day after another one ended, near its price,
  is taken as a rename. A rename with one trading day or more in between is not seen.
- **The size of a corporate action is missing after May 2018.** From 2015-11-30 to 2018-05-31 the
  previous close is adjusted on most days with a code (509 of 542 rows). After that it is the plain
  last close, so these files say that a day is an ex-date, but not how large the step is. The data
  of the test takes it from the lists.
- **No index values.** The files say which shares are in BIST 100 and BIST 30, but not where the
  indexes closed. The data of the test takes them from the bank's table.
- **The calendar starts in 2013.** The days of 2008 to 2012 are not compared with anything.
