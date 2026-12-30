# Data sources for a test of US stocks

Study M10-1 (issue #249), the basis for DEC-11. The maintainer decides. The pages were read on 2026-12-28, those of Alpaca and QuantConnect's tiers on
2026-12-30 in a browser. Sharadar's terms, plans, FAQ, fund and download
pages and Norgate's packages were also read in full text in a browser; of Norgate's licence and Tiingo's terms the clauses named here. The other pages were
read only by a page reader, which can shorten or misquote: read the named clauses before paying. This is a reading of the wording, not legal advice; a line
marked "Conclusion" is this study's own reading of a clause. Prices are in US dollars.

## Choice of 2026-12-30: free prices from 2016

The maintainer spends no money on data. The source is therefore the free Basic plan of Alpaca (part 11), with the open list of index members (part 10). It
needs an e-mail address and no card.

- **What it covers:** daily bars of all US exchanges since January 2016. The rules of DEC-11 need up to 252 trading days before the first decision, so a test
  can judge 2017 to 2026. The falls of 2000 and 2008 stay untested, and with fewer years luck weighs more.
- **What was open** (whether the free account gives the full market's history, and whether delisted members are there) is answered: see the next part.
- **What the maintainer did:** opened a paper-only account, made a pair of keys and stored it on the own computer as `APCA_API_KEY_ID` and
  `APCA_API_SECRET_KEY`. A key never goes into a chat, a file of the repository or a report.

## What the free data really hold

Looked at on 2026-12-30 with the maintainer's key, by programs that print dates, counts and ratios only. What is wrong or missing stands in
`trade_tool/market_data/us_events.csv`, each row with an official page.

- **Complete since January 2016.** The paper-only account gets the daily bars of all exchanges. All 782 stays of a company in the index since 2016 have bars,
  delisted ones too; 726 have every trading day, the others lack one to five days between the last trading day and the removal from the index.
- **Tickers.** `asof` links most renames. For four stays (AA, DLPH, FTI, IR) the bars have to be asked as the ticker traded (`asof=-`), because it went to
  another company. Twelve changes of ticker are not linked or linked wrongly and stand in the events.
- **After the end of a stock** the last price may go on for years with a volume of 0. Later another company may trade under the ticker, always after a pause
  of at least 150 trading days, except on the days that the events name.
- **Splits and spin-offs.** Real splits are right; one is missing (Charter, 2016). Before 2020 a spin-off is often written as a split or missing, so all 83
  spin-offs of members stand in the events. Each ratio fits the price step of its morning, as far as the new company has a price. Left out are the warrants
  of Occidental (2020, about 4% of the price): the stock stood below its 200-day average from October 2018 to November 2020, so no version could hold it.
- **Dividends** are nearly complete. Against the yearly sums that about 500 companies reported to the SEC, few payments are missing; 14 stand in the events,
  two cash parts of mergers among them. Some are entered twice, some under the company's later ticker. From 2023 on the amounts of Irish companies are after
  25% Irish tax; they stay as they are (less than 0.02% of a portfolio a year).
- **Wrong prices** are rare: single lows and highs that no trade around them supports; on 24 January 2023, when the opening auctions of the New York Stock
  Exchange failed, also openings; and one day that mixes the trades of two stocks (Nordstrom, 26 March 2018). The minutes of those days show them. Of 188
  openings on other days that looked wrong, 186 were real.
- **Takeovers** are in the list of corporate actions from 2020 on. Before that the last close stands for the price paid.

The answer below is that of 2026-12-28. It holds if money is spent one day.

## Answer

**Conclusion: Sharadar is the only price source read whose wording allows fetching, keeping, publishing figures and training a model of one's own.** Paper
trading is not named. Conclusion: it is covered, as Sharadar counts research, backtesting and automated trading of one's own account as personal use (FAQ).
No limit on where a buyer lives was found.

- **Best: Sharadar, the price plan with the whole history, $299 for one year.** Delisted stocks, splits, dividends, how each stock ended, past S&P 500
  members and SPY as the return index; the downloads may be kept afterwards (§10). A test could cover 1998 to 2026. Gaps: open, high, low and volume come
  split-adjusted (the FAQ gives the way back), and other indices were not found.
- **Cheaper: one month of the whole history, $39.** Write and test the reader on the free sample (30 Dow stocks), pay the month, run every round and the
  exam in it, and delete the data within 30 days of the end (§10); results may stay. Twelve paid months also give the right to keep the downloads, so
  starting by the month loses nothing if the work goes on. Next comes the 10-year plan, $199 a year (about 2017 to 2026, without 2000 and 2008).
- **Best free: none fits.** Past S&P 500 members are free (an open list from 1996). No free source read gives a long history with delisted stocks that may
  be kept. Short but free: Alpaca (part 11). QuantConnect's cloud reaches back to 1998, but its free tier takes a one-time $1 charge since December 2026, the
  test would have to be written for its system, and only summary results may leave (§2.6(e)).
- Norgate reaches further back (1990 or 1950) and has more indices, but its data must be deleted when the subscription ends (cl. 21). Its AI limits (cl.
  2(vi)) do not apply where the AI has no access to the data. Conclusion: with no row in a chat and the data out of its reach, a personal AI account does
  not rule Norgate out; the deletion does.

If Sharadar is chosen, the maintainer does this in person:

1. Open an account, read terms §1, §2, §4, §9, §10 and §18, and save them as they stand on the day of payment: they can change at any time, and further use
   counts as consent (§18).
2. Pay (a year, or a month for the cheaper way) and download every table of the plan.
3. Cancel in time if no new days are wanted: the card is billed until then and nothing paid is refunded (§9).
4. Check that the AI service in use meets §4 (no training on excerpts, deletion within 30 days). AI sessions must not get whole tables or full histories;
   the rule for the BIST files (no row in a chat) is the simple way.
5. Optional written question to Sharadar: what does its estimate of 99% (FAQ) rest on?

Open: an independent measure of how complete the delisted stocks are, and what a holder of a bankrupt stock gets in the test.

## Comparison

n.m.: no clause read speaks of it. n.f.: not found in the pages read. Numbers are clauses or sections of the terms linked in each part. The price is the
smallest purchase found that gives the whole history.

| Source | Delisted since | First year | Index members | Price | Fetch by program | Keep after the end | Research, paper trading | Publish figures | Train own model |
|---|---|---|---|---|---|---|---|---|---|
| Norgate | 1990 or 1950 | 1990 or 1950 | S&P 500 and more | $346.50 or $433.13, 6 months | yes (2(iii)) | no (21) | yes (definitions); paper n.m. | n.m.; data products barred (8(vii)) | trading models yes (2) |
| Sharadar | 1990s | end of 1997 | S&P 500 | $39, 1 month; $299 a year to keep | yes (§1) | yes after a paid year (§10) | yes (§1, FAQ); paper n.m., covered (conclusion) | yes (§4, §6) | yes (§4) |
| Tiingo | n.f.; reused tickers lost | 30+ years | n.f. | $30, 1 month (limits unclear) | API, internal use (§7.3) | no (§1.6(b)) | paid plan yes (§1.7(c)); paper n.m. | may be (§1.6(c)) | non-generative (§1.7(c)) |
| EODHD | n.f.; prices only before 2018 | 1962 | S&P 500, start unclear | $19.99, 1 month (delisted: n.f.) | API, daily limit (3) | n.m. | yes (1); paper n.m. | n.m. | n.m. |
| Massive | n.f. | 20+ years | n.f. | $199, 1 month | yes (§2) | unclear (§8) | yes (§2); paper n.m. | n.m. | no (§5(g)) |
| FirstRate | 2000, with gaps | 2000 | n.f. | one-off, amount n.f. | n.m. | n.m. | yes (v); paper n.m. | in research (v) | n.m. |
| Alpaca | 2016 (an open project) | 2016 | n.f. | free | yes, an interface for programs | n.m. | personal, non-commercial | data barred; figures n.m. | n.m. |
| QuantConnect | 1998 (stated) | 1998 | n.f. | $1 once, for 40 backtests | official interfaces (§3.3(b)(x)) | data stays there (§2.6(b)) | yes (§2.1); paper n.m. | n.m.; own results may be exported (§2.6(e)) | n.m. |
| SEC filings | - | 2019 | fund holdings | free | 10 requests a second | yes, copy | n.m. | yes | n.m. |
| Wikipedia | - | n.f. | changes | free | n.m. | yes (CC BY-SA) | yes (CC BY-SA) | with credit, same licence | n.m. |
| Open list | - | 1996 | members by date | free | n.m. | yes (MIT) | yes (MIT) | yes (MIT) | yes (MIT) |

## What can be combined

- **Past members from another source:** the open list (10, MIT licence) is free. Wikipedia's text is CC BY-SA 4.0, so a published table built on it needs
  credit and the same licence. SEC fund filings give holdings from late 2019 only.
- **Return index:** SPY with its dividends can stand in. Sharadar's price plan has both (its actions table covers funds too), so it covers the whole need.
- **Choosing by traded value without any member list** works as data where delisted stocks are held (Sharadar, Norgate): close times volume gives the
  traded value, also when both are split-adjusted. Not with EODHD before 2018 or with Tiingo. It changes the universe of the strategy, which is the
  maintainer's decision.

## What the program that reads the data has to know

**Sharadar**

- Open, high, low, close and volume are adjusted for splits and stock dividends; only the close is also given as traded (`closeunadj`). The FAQ gives the
  way back: open, high and low as traded = value x closeunadj / close; volume as traded = volume x close / closeunadj (test on a split day).
- The actions table gives split ratios (by effective date) and cash dividends per share (by ex-date). Dividends are split-adjusted too and need the same
  ratio of the day before. Whether they are gross: not found.
- Members come from the dated additions and removals in the S&P 500 table, which carries current tickers: map them to `permaticker` through the ticker
  table. OTC listings are in the data, so filter by exchange.
- Tickers (FAQ): a reused ticker stays with the active company and the delisted one gets a number added; a company that changes its ticker takes its whole
  history along; `permaticker` never changes. Conclusion: join tables and later downloads on it.
- A stock ends with an action. For a delisting or bankruptcy the value is the final market cap, not a price, so the test needs a rule for what a holder
  gets. An acquisition gives cash per share or a share ratio.

**Norgate**, if chosen instead: take unadjusted prices (turnover is never adjusted); the dividend column sits on the day before the ex-date; no split ratio
field was found (compare unadjusted and capital-adjusted closes); a listing's end is only its last day; `assetid` and the `-YYYYMM` suffix tell reused
tickers apart.

**Alpaca**

- Ask for `feed=sip` (all exchanges) and an end at least 15 minutes ago; `iex` is one exchange with a small part of the volume. Ask for raw bars and take splits,
  dividends and spin-offs from the corporate actions, or from the difference between raw and adjusted bars.
- `asof` reads a ticker as it was on a day and returns the whole history of that company, through changes of its ticker. So ask for each membership spell as
  of a day inside it.
- After the end of a stock its last price may be repeated with a volume of zero, a reused ticker brings a second company under the same name, and the corporate
  actions miss the older takeovers.

**The open member list** names stocks by the symbol of each day: match them to the price source's ID, or a reused symbol gives the wrong company.

## Candidates

### 1. Norgate Data
Pages: [packages](https://norgatedata.com/stockmarketpackages.php), [content](https://norgatedata.com/data-content-tables.php), [FAQ](https://norgatedata.com/faq.php), [package FAQ](https://norgatedata.com/data-package-faq.php), [licence](https://norgatedata.com/subscribe/eula.php), [trial](https://norgatedata.com/subscribe/freetrial.php), [updater](https://norgatedata.com/ndu-installation.php), [Python](https://pypi.org/project/norgatedata/).
- **Coverage:** delisted stocks and past index members only in Platinum (from 1990) and Diamond (from 1950): 24 index series, among them S&P 500,
  Nasdaq-100 and Russell 1000 to 3000. NYSE, Nasdaq, NYSE American.
- **Rows, IDs, end:** open, high, low, close, volume and turnover, as traded or adjusted; a dividend column. A delisted symbol gets a `-YYYYMM` suffix;
  `assetid` stays for life. No reason or merger price for a delisting.
- **Access:** a Windows program (Norgate Data Updater) and a free Python package; no request limits; CSV export. Whether everything fits into one term: not
  stated; the shortest one shown is 6 months.
- **Price and buyer:** 6 or 12 months: Platinum $346.50 or $630, Diamond $433.13 or $787.50; Silver ($148.50 or $270) and Gold ($198 or $360) hold 10 and
  20 years without delisted stocks. Trial: 3 weeks, 2 years of history. Individuals only.
- **Licence:** export and store by program (cl. 2(iii)). At the end delete all data, exports and backups (cl. 21); results ("Derived Data") may be kept.
  Research and backtesting are personal use; paper trading is not named. Statistics are Derived Data if they reveal no underlying values; publishing them
  as a data product or service needs consent (cl. 8(vii)); other publishing of them is not mentioned. Own trading models may be trained if they cannot give
  the data back (cl. 2); other AI training is barred (cl. 2(vi)(c)). A public AI service on a personal account, paid or not, may not be used with the data
  (cl. 2(vi)(a)), but the AI limits of cl. 2(vi) do not apply where the AI has no access to the data; software development and starting scripts are named
  as examples.

### 2. Sharadar
Pages: [plans](https://sharadar.com/subscribe), [terms](https://sharadar.com/terms), [home](https://sharadar.com/), [tickers](https://sharadar.com/docs/tickers), [prices](https://sharadar.com/docs/stocks), [actions](https://sharadar.com/docs/actions), [S&P 500](https://sharadar.com/docs/sp500), [funds](https://sharadar.com/docs/funds), [downloads](https://sharadar.com/docs/bulk), [FAQ](https://sharadar.com/docs/faqs).
- **Coverage:** active and delisted US stocks from 31 December 1997: NYSE, Nasdaq, NYSE American and Arca, Cboe BZX, TXSE, OTC. Past S&P 500 members with
  effective dates (quarterly snapshots from March 1998); other indices: not found. Fund prices, SPY among them, from December 1997. By the vendor's own
  estimate (FAQ) the data is 99% free of survivorship bias, and the payment is known for about 99% of acquisitions and mergers.
- **Rows, IDs, end:** split-adjusted open, high, low, close and volume, plus the close as traded; an actions table with split ratios, dividends and how a
  stock ended; a permanent `permaticker`.
- **Access:** an interface (API); each table also comes as one zipped CSV file in one request, with 5 or 10 years or the whole history as the plan allows
  (full history on 26 December 2026: stocks 878 MB, funds 317 MB, actions 12 MB, S&P 500 0.3 MB, tickers 4.7 MB). Conclusion: one paid month is enough.
- **Price and buyer:** whole history $39 a month or $299 a year; 10 years $19 or $199; 5 years $9 or $99. The S&P 500 table and fund prices come with these
  plans. Free: the ticker table and a sample of the 30 Dow stocks; trial: not found. Individuals, personal and non-professional use (§1).
- **Licence:** programs that use the interface are part of the service (§1). Conclusion: fetching by program is allowed. Personal use covers research,
  backtesting and automated trading of one's own account (FAQ). After the end delete within 30 days, except after one paid year or 12 paid months: the
  downloads may then be kept and used under the same terms, not after a breach (§10). Professional uses are barred, publication among them (§2). The data
  and anything that rebuilds it may not be published; backtest results, statistics and trade logs that cannot rebuild it are not the data (§4), and display
  in one's own unpaid, non-commercial work is allowed (§6). Conclusion: publishing such figures is allowed. Own predictive models may be trained, but not
  ones that reproduce the data; a hosted AI service gets limited excerpts only, without training on them, deleted within 30 days (§4).

### 3. Tiingo
Pages: [pricing](https://www.tiingo.com/about/pricing), [terms](https://www.tiingo.com/tos), [end of day](https://www.tiingo.com/documentation/end-of-day), [symbols](https://www.tiingo.com/documentation/appendix/symbology).
- **Coverage:** delisted stocks only while the ticker has not gone to a new company, with no permanent ID found: a reused ticker's history is lost. 30
  years or more of prices; exchanges not named; past index members: not found.
- **Rows and end:** raw and adjusted prices, cash dividend and split factor per day; how volume is adjusted: not found. A delisting shows only as the last
  day.
- **Access, price:** an interface; "Power" for one person $30 a month or $300 a year (currency code not stated): 100,000 requests a day, 111,045 symbols
  and 40 GB a month; whether all history fits into one month: not found. Free: 500 symbols a month.
- **Licence:** data from the interface is for internal use (§7.3); scraping the website is barred (§1.4(e)). The free plan may not store the data
  (§1.6(a)); Power may while subscribed, then all is deleted (§1.6(b)). Research and backtests on Power for own purposes (§1.7(c)). Analyses may not be
  published (§1.4(h)), except aggregate backtest results that cannot replace the data, which may be permitted (§1.6(c)). Own non-generative models on Power
  (§1.7(c)).

### 4. EODHD
Pages: [pricing](https://eodhd.com/pricing), [delisted](https://eodhd.com/financial-apis/delisted-stock-companies-data-2), [terms](https://eodhd.com/financial-apis/terms-conditions), [S&P 500 history](https://eodhd.com/financial-apis-blog/reworked-sp-500-historical-constituents), [prices](https://eodhd.com/financial-apis/api-for-historical-data-and-volumes), [ID mapping](https://eodhd.com/financial-apis/id-mapping-api-cusip-isin-figi-lei-cik-%e2%86%94-symbol), [fundamentals](https://eodhd.com/financial-apis/stock-etfs-fundamental-data-feeds).
- **Coverage:** how far back delisted stocks go: not found. Before 2018 they have prices only; after 2018 also splits, dividends and fundamentals. All US
  venues. No page read says which plan holds them.
- **Rows, IDs, end:** open, high, low, close as traded, volume adjusted for splits; splits and dividends separately. ISIN where known and a mapping to
  other IDs; a reused ticker: not found. No reason or merger price for a delisting.
- **Index members:** S&P 500 with start and end dates; first year not settled (an example shows a departure in 2008, a page read in part speaks of April
  2012). A $29.99 a month add-on covers several indices since 2022.
- **Access, price:** an interface, 100,000 requests a day, one per symbol for its whole history (conclusion: one month is enough). "All World" $19.99 a
  month or $199 a year; free plan: 1 year. Fundamentals Data Feed $59.99, All-In-One $99.99 a month.
- **Licence:** a private, non-professional user may store, change and analyse the data for private, non-commercial purposes, but may not show or pass it
  on, also repackaged ("Personal Use" cl. 1). Requests have a daily limit ("Access" cl. 3). Deletion after cancelling, statistics and training: not
  mentioned.

### 5. Massive (formerly Polygon.io)
Pages: [pricing](https://massive.com/pricing), [delisted](https://massive.com/knowledge-base/article/what-does-polygon-do-with-delisted-tickers), [individual terms](https://massive.com/legal/individuals-terms-of-service), [use policy](https://massive.com/legal/terms), [market data terms](https://massive.com/legal/market-data-terms-of-service) (second half not read).
- **Coverage:** delisted tickers stay in the data; since when: not found. A reused symbol has to be told apart by date; a stock that ends has a delisting
  date and no reason. Adjustment, past index members, exchanges: not found.
- **Price:** "Stocks Advanced" $199 a month with 20 years or more of history, individual use only. Cheaper plans, a trial and limits: not in the text read.
- **Licence:** use through their interfaces in own applications, for personal use (individual terms §2). The market data terms bar publishing the data
  (§5(c)) and training AI or ML models unless expressly permitted (§5(g)); statistics: not mentioned. When a licence ends, delete within 30 days; a paid
  period that ends counts as a change to the free plan, and the clause also names data obtained before (§8). Whether downloads may stay is unclear: ask.

### 6. FirstRate Data
Pages: [licence](https://firstratedata.com/about/license), [FAQ](https://firstratedata.com/about/faq), [all US stocks bundle](https://firstratedata.com/b/22/stock-complete-historical-intraday) (long; only the start read).
- **Coverage:** over 7,000 delisted stocks, January 2000 to December 2026; the FAQ says the delisted list is incomplete since 2000, with more gaps further
  back. Main US exchanges, no OTC. Past index members: not in the pages read.
- **Rows and end:** unadjusted, split-adjusted and fully adjusted files; splits and dividends in files per stock; no mergers or spin-offs. A delisted
  symbol ends in `-DELISTED`. How a stock ended: not found.
- **Price, access:** a one-off purchase with a month of updates, then $59.95 a month for more; zipped CSV files on a personal page that is open while
  updates are paid; a free sample. The amount for the bundle was not shown.
- **Licence (unnumbered):** private use (duties (ii)); own models and published research allowed, with credit (licence (v), duties (iv)). No end date in
  the clauses; only the page's summary says the data is yours for good. Downloads by program and AI training: not in the clauses (the FAQ allows training
  and describes an interface).

### 7. QuantConnect (the test runs on their servers)
Pages: [US equity docs](https://www.quantconnect.com/docs/v2/writing-algorithms/datasets/algoseek/us-equities), [terms](https://www.quantconnect.com/terms/), [pricing](https://www.quantconnect.com/pricing).
- **Coverage:** US stocks from January 1998, about 27,500 securities, free of survivorship bias by its own statement, with splits and dividends, no OTC.
  Past index members, unadjusted prices, IDs and how a stock ended: not found.
- **Price** ([tiers](https://www.quantconnect.com/docs/v2/cloud-platform/organizations/tier-features)): the free tier
  takes a one-time $1 charge, which becomes a credit of $10. A backtest or a research session costs $0.25 of it, so it lasts for 40. All data sets can be used there from minutes to days. Local copies are paid per file in credits (100 to the dollar).
- **Licence:** personal or internal use (§2.1). The data is used on the site only (§2.6(b)); own summary results may be taken out if not built to carry the
  data (§2.6(e)). Pulling data out through their interfaces is barred (§2.6(c)(vi)), except files bought under a separate agreement. Programs only through
  official interfaces (§3.3(b)(x)). Publishing and training: not mentioned.

### 8. Index fund filings at the SEC
Pages: [reuse of sec.gov](https://www.sec.gov/about/privacy-information), [Form N-PORT data sets](https://www.sec.gov/data-research/sec-markets-data/form-n-port-data-sets).
- Fund holdings at month-end (one sentence says funds report quarterly), of trust ETFs too, in data sets posted each quarter, from the last quarter of
  2019; not all available information. Making a member list from one S&P 500 fund is own work.
- Public information on the site may be copied and passed on without permission; the SEC asks to be cited. Programs: at most 10 requests a second, no
  unclassified bots.

### 9. Wikipedia
Pages: [current list](https://en.wikipedia.org/wiki/List_of_S%26P_500_companies), [historical components](https://en.wikipedia.org/wiki/Historical_components_of_the_S%26P_500), [copyrights](https://en.wikipedia.org/wiki/Wikipedia:Copyrights).
- The list shows current members with the date each was added; past changes are in the second article. How far back they go and whether they are complete:
  not established (only the start of the long page was read).
- Article text is CC BY-SA 4.0 (and GFDL): credit the source and share changes under the same licence. Free.

### 10. Open list of S&P 500 members (fja05680/sp500)
Pages: [repository](https://github.com/fja05680/sp500), [licence file](https://github.com/fja05680/sp500/blob/master/LICENSE).
- Members by date from 2 January 1996 and each symbol's entry and exit dates, symbols as they were on each day. No prices; its README says delisted prices
  need a paid source. Updated December 2026.
- Built from Wikipedia, S&P announcements, SEC filings and company and exchange notices, on an original list that came with a book; 689 change dates before
  2013 rest on that list alone and may be off by a day or more.
- MIT licence: use, copy, change, publish and pass on, keeping the notice. It is written for software and does not speak of data; whether others hold
  rights in the list: not found.

### 11. Alpaca, Basic plan (free, chosen on 2026-12-30)
Pages: [plans](https://docs.alpaca.markets/us/docs/about-market-data-api), [FAQ](https://docs.alpaca.markets/us/docs/market-data-faq), [paper trading](https://docs.alpaca.markets/us/docs/paper-trading), [terms](https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf) (PDF of August 2021), [open project](https://github.com/Ade-omole/sp500-survivorship-free-data).
- **Coverage:** US stocks and funds since 2016, from the two consolidated feeds, which hold all of the market's volume. Without a subscription everything
  except the last 15 minutes. Delisted stocks: not promised on the pages read; the open project fetched them.
- **Rows, IDs, end:** open, high, low, close, volume and average price per day, raw or adjusted. Renames are linked by `asof`; no permanent ID in the bars. A
  separate list of corporate actions has mergers and worthless removals.
- **Access, price:** an interface with a key pair, 200 calls a minute, free. Anyone in the world may open a paper-only account with an e-mail address. The same
  page says that such an account is entitled to the data of one exchange (IEX) only, while the FAQ opens the history of all exchanges to everyone. The FAQ is right.
- **Licence:** personal and non-commercial use. Nothing may be copied or passed on for publication, distribution or a business without written consent.
  Conclusion: a private copy for one's own test is allowed, publishing prices is not. Statistics, how long a copy may be kept, training and AI services: not
  mentioned. Access can end at any time. The terms call the service "intended for United States residents only"; the newer page invites everyone.

## Dropped

- **Twelve Data** (already used here): its [US market page](https://support.twelvedata.com/en/articles/9935903-us-stock-market-data) speaks of listed
  stocks only; delisted stocks and a first year: not found.
- **Alpha Vantage:** full daily history needs a paid key; the [documentation](https://www.alphavantage.co/documentation/) read does not say delisted stocks
  have prices; its [terms](https://www.alphavantage.co/terms_of_service/) are a PDF the reader could not read.
- **Databento:** its [stocks page](https://databento.com/stocks) gives history from 2018 and does not mention delisted stocks.

## Not found or not read

- **Not read by program** (the maintainer can open them): Financial Modeling Prep's
  [pricing](https://site.financialmodelingprep.com/developer/docs/pricing) and [terms](https://site.financialmodelingprep.com/terms-of-service) (refused,
  HTTP 403), [Stooq](https://stooq.com/) (an empty page), [Nasdaq Data Link](https://data.nasdaq.com/databases/SEP) and QuantConnect's [dataset
  page](https://www.quantconnect.com/datasets/algoseek-us-equity) (no usable text).
- **Read only in part:** Massive's market data terms, both Wikipedia articles, FirstRate's bundle page and some pages of EODHD, Tiingo and Alpha Vantage.
- **Not found anywhere:** a limit on where a buyer lives, and an independent measure of how complete any source's delisted stocks are.
