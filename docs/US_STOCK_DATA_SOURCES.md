# Data sources for a test of US stocks

Study M10-1 (issue #249), the basis for DEC-11. The maintainer decides.
All pages were read on 2026-12-28, by a program (a page reader) that can shorten or misreport text.
This is a reading of the wording, not legal advice.

## Candidates

"Cl." is a clause of the licence or terms page named in the part. My own conclusions are marked as such.

### 1. Norgate Data (vendor for private persons)

Pages: [packages](https://norgatedata.com/stockmarketpackages.php), [content](https://norgatedata.com/data-content-tables.php),
[FAQ](https://norgatedata.com/faq.php), [package FAQ](https://norgatedata.com/data-package-faq.php),
[licence](https://norgatedata.com/subscribe/eula.php), [trial](https://norgatedata.com/subscribe/freetrial.php),
[updater](https://norgatedata.com/ndu-installation.php).

- **Coverage:** only Platinum and Diamond hold delisted stocks and past index members (24 index series, among them
  S&P 500, Nasdaq-100, Russell 1000 to 3000). Prices start in 1990 (Platinum) or 1950 (Diamond). Silver and Gold hold
  10 and 20 years and no delisted stocks. Exchanges: NYSE, Nasdaq, NYSE American.
- **Rows:** open, high, low, close, volume and traded value (turnover, never adjusted), as traded or adjusted.
  The [Python package](https://pypi.org/project/norgatedata/) also lists an unadjusted close and a dividend column,
  shown on the day before the ex-date. No split ratio field: it follows from unadjusted and adjusted closes.
- **IDs and the end:** a delisted symbol gets a year-and-month suffix (such as `-201806`); `assetid` stays with a
  security for life. No reason, merger price or return for a delisting.
- **Access:** a Windows program (Norgate Data Updater) and a free Python package; no request limits; CSV export.
- **Price (US dollars, 6 or 12 months):** Platinum 346.50 or 630; Diamond 433.13 or 787.50 (Silver 148.50 or 270,
  Gold 198 or 360). Free trial: 3 weeks, 2 years of history. Licensed to individuals for personal use only.
- **Fetch by program:** allowed, export, copy, store and process (cl. 2(iii)), within the AI limits of cl. 2(vi).
- **Keep:** while subscribed (backups, cl. 2(v)). After the end forbidden: delete all data, exports and backups
  (cl. 21). Results may be kept ("Derived Data").
- **Research and paper trading:** research and backtesting are named as personal use; paper trading is not named.
- **Publish figures:** not mentioned as such. Statistics and backtest results are "Derived Data" if they show no
  underlying values (definitions); only selling or publishing them as a data product or service is barred without
  consent (cl. 8(vii)). Giving the data itself to others is barred except permitted extracts (cl. 8(i)).
- **Train a model:** allowed for one's own trading models for personal use, if they cannot give the data back
  (cl. 2, after (vi)). Other AI training is barred (cl. 2(vi)(c)).
- **AI services:** cl. 2(vi)(a) bars using a public AI service through a personal account, paid or not, together with
  the data. My conclusion: the AI chats of this project must never read the data files or rows from them.

### 2. Sharadar (sold on its own site)

Pages: [plans](https://sharadar.com/subscribe), [terms](https://sharadar.com/terms), [home](https://sharadar.com/),
[tickers](https://sharadar.com/docs/tickers), [prices](https://sharadar.com/docs/stocks),
[actions](https://sharadar.com/docs/actions), [S&P 500](https://sharadar.com/docs/sp500).

- **Coverage:** active and delisted US stocks from 31 December 1997 (NYSE, Nasdaq, NYSE American and Arca, Cboe BZX,
  TXSE, OTC). Past S&P 500 members with effective dates, and quarterly snapshots from March 1998. Other indices: not found.
- **Rows:** open, high, low, close and volume are adjusted for splits and stock dividends; only the close is also given
  as traded (`closeunadj`). An actions table gives split ratios, cash dividends per share (split-adjusted too) with
  ex-dates, and how a stock ended: delisting (voluntary or regulatory), bankruptcy, acquisition or merger (ratio or cash).
- **IDs:** a permanent `permaticker`; the price table is keyed by the current ticker.
- **Price (US dollars):** whole history $39 a month or $299 a year; 10 years $19 or $199; 5 years $9 or $99. The S&P
  500 table comes with these plans. Free: a sample of the 30 Dow stocks. For individuals (§1); residence limits: not found.
- **Fetch by program:** the API and programs that use it are part of the service (§1); no ban on own downloads found.
- **Keep:** delete within 30 days after the end, except after a paid year (or 12 paid months): then the downloads may be
  kept and used under the same terms, unless the end came from a breach (§10).
- **Research and paper trading:** personal, non-professional use (§1); professional research and trading for others are
  barred (§2). Paper trading is not named.
- **Publish figures:** §4 bars publishing the data or anything that rebuilds it, and says backtest results, returns,
  summary statistics and trade logs are not the data if they cannot. My conclusion: allowed.
- **Train a model:** own predictive models allowed, but not one that can reproduce the data (§4).
- **AI services:** a hosted AI service may get limited excerpts only, never a full table or a full history, and only if
  it does not train on them and deletes them within 30 days (§4).

### 3. Tiingo (price service)

Pages: [pricing](https://www.tiingo.com/about/pricing), [terms](https://www.tiingo.com/tos),
[end of day](https://www.tiingo.com/documentation/end-of-day), [symbols](https://www.tiingo.com/documentation/appendix/symbology).

- **Coverage:** delisted stocks only as long as the ticker has not gone to a new company; no permanent ID, so a reused
  ticker's old history is lost. "30+ years" of prices; exchanges not named. Past index members: not found.
- **Rows:** raw and adjusted prices, cash dividend and split factor per day; how volume is adjusted: not found.
  No reason for a delisting.
- **Price:** "Power" for one person $30 a month or $300 a year (currency code not stated). Free plan: 500 symbols a month.
  Whether Power can fetch the whole history in one month: not found.
- **Licence:** the data through the API is for internal use (§7.3, from a shortened page). Power: kept only while
  subscribed, then all deleted (§1.6(b)); the free plan may not store it (§1.6(a)). Own research and backtests on Power
  (§1.7(c)). Aggregate backtest results may be permitted if they cannot replace the data (§1.6(c)). Own
  non-generative prediction models allowed on Power (§1.7(c)).

### 4. EODHD (price service with a delisted list)

Pages: [pricing](https://eodhd.com/pricing), [delisted](https://eodhd.com/financial-apis/delisted-stock-companies-data-2),
[terms](https://eodhd.com/financial-apis/terms-conditions),
[S&P 500 history](https://eodhd.com/financial-apis-blog/reworked-sp-500-historical-constituents),
[prices API](https://eodhd.com/financial-apis/api-for-historical-data-and-volumes).

- **Coverage:** stocks delisted before 2018 have prices only, without splits and dividends; after 2018 also splits,
  dividends and fundamentals. How far back delisted stocks go: not found. No page read says which plan holds them.
- **Rows:** open, high, low, close as traded; volume adjusted for splits; splits and dividends by their own API.
  Traded value: not found.
- **IDs and the end:** `SYMBOL.EXCHANGE`, ISIN where known, an ID mapping (CUSIP, ISIN, FIGI, CIK). A reused ticker:
  not found. No reason or merger price for a delisting.
- **Index members:** S&P 500 with start and end dates in the Fundamental Data API. First year not settled (an example
  shows a 2008 departure; a shortened page speaks of April 2012). An add-on, $29.99 a month, covers several indices
  since 2022.
- **Access and price:** API, 100,000 calls a day; one call gives one symbol's whole history. EOD Historical All-World
  $19.99 a month; free tier 1 year. Fundamentals Data Feed $59.99, All-In-One $99.99 a month.
- **Licence (terms, "Personal Use" cl. 1):** a private user may store, change and analyse the data for private,
  non-commercial purposes. It bars showing or passing on the data, also repackaged. Deletion after cancelling,
  publishing statistics and model training: not mentioned. Scripts: not mentioned; the API has a daily limit.
