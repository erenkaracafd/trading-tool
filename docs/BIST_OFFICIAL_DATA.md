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

## Limits

- **After 2015-11-30 a rename is read from two facts only.** The first row of a new code has no
  previous close there. So a code that starts on the day after another one ended, near its price,
  is taken as a rename. A rename with one trading day or more in between is not seen.
- **The size of a corporate action is missing after May 2018.** From 2015-11-30 to 2018-05-31 the
  previous close is adjusted on most days with a code (509 of 542 rows). After that it is the plain
  last close, so these files say that a day is an ex-date, but not how large the step is.
- **No index values.** The files say which shares are in BIST 100 and BIST 30, but not where the
  indexes closed.
- **The calendar starts in 2013.** The days of 2008 to 2012 are not compared with anything.
