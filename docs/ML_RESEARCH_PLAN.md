# BIST machine learning research: the plan

Made on 2026-12-27 for issue [#148](https://github.com/erenkaracafd/trading-tool/issues/148) (R0). This is a plan
for research, not a strategy: nothing here trades, no package is installed and no model is trained. The settings
below are research settings. The maintainer can change them before R1 starts, not after a result is known.

**No research issue starts before the maintainer has decided on the data source** (part 10). The figures below come
from Yahoo candles that are already stored: a first estimate, to be repeated with the chosen source.

## 1. The question

Can a small model that sees only past prices and volumes tell, better than a one-line rule, which BIST stocks do
better than the others over the next five sessions, by enough to pay for their costs?

The most likely answer is no. Even then we learn how large the noise is, what simple rules gave, whether the data can
carry such a test, and how to test without looking ahead.

## 2. Rows and target

- **Stocks of a day t:** the 100 most traded of all listed stocks, as issue
  [#222](https://github.com/erenkaracafd/trading-tool/issues/222) defines it (the places of the day before), with a
  used candle on t and at least 121 used days (the longest feature needs them) since their first row or last jump, up
  to and with t. The most traded can be bought near their price. Not today's index: it holds them because they did well.
- **Moment:** after the close of t. Nothing later may be known. Entry at the open of t+1, exit at the close of t+5
  (trading days of the exchange).
- **Gross return:** `(close[t+5] + dividends of t+2 to t+5) / open[t+1] - 1`, dividends before tax. Costs: 0.30% for
  the round trip, an assumption until DEC-8 names the figure.
- **Target:** 1 if the return after costs is above the median gross return of the day's stocks, else 0. In lira, the
  share of positive returns moves with the market and inflation from year to year; the comparison with the median
  hardly does (table below).
- **No target** when one of t+1 to t+5 has no used candle, when a jump is dated t+1 to t+5 (the price level moved),
  or when the stock opens at its upper price limit, because nobody sells there
  (`open[t+1] >= close[t] * (1 + limit - 0.005)`; limit 20% before 2020-03-13, 10% from then on). The median is of
  the rows that have a target. A close at the lower limit, where nobody buys, still counts as an exit: a weakness.
- **Rows from 2016 on,** because the openings before look different: the median gap from a close to the next open was
  0.7% to 1.1% in 2013 to 2015 and 0.3% to 0.5% from 2016 to 2022 ([data check](BIST_DATA_CHECK.md), BIST 100).

Rows from 2016 to 2022, a first estimate. "No candle", "Jump" and "Upper limit" count rows without a target;
"Spread" is the standard deviation of one day's gross returns, median over the days.

| Year | Rows | With a target | No candle | Jump | Upper limit | Ones | Positive after costs | Spread |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2016 | 24,760 | 24,236 | 522 | 0 | 2 | 45.3% | 45.2% | 4.3% |
| 2017 | 25,009 | 24,983 | 20 | 5 | 1 | 45.6% | 49.1% | 5.0% |
| 2018 | 24,743 | 24,687 | 50 | 0 | 6 | 46.5% | 39.1% | 6.0% |
| 2019 | 24,831 | 24,784 | 45 | 0 | 2 | 46.1% | 52.3% | 5.3% |
| 2020 | 24,896 | 24,328 | 488 | 0 | 80 | 46.8% | 53.8% | 6.4% |
| 2021 | 22,962 | 22,859 | 65 | 5 | 33 | 46.6% | 46.0% | 5.4% |
| 2022 | 24,037 | 23,197 | 313 | 5 | 30 | 47.1% | 57.2% | 6.5% |

In 2022, 492 more rows have no target (it would reach into 2023). A 1 needs the median plus 0.30%, so under half are 1.

## 3. Features

Twelve, each turned into its rank among the stocks of the same day, from 0 to 1. A session is a used day of the stock
since its first row or last jump. Changes have the dividends added back.

1. to 5. Change over 1, 5, 20, 60 and 120 sessions.
6. Standard deviation of the daily changes of 20 sessions.
7. ATR14, as `trade_tool/indicators.py` computes it, divided by the close.
8. Place of the close between the low and the high of 60 sessions.
9. Close divided by the high of 120 sessions.
10. Highest daily change of 20 sessions.
11. Median traded value of 5 sessions divided by that of 60 (traded value: close × volume of normal days).
12. Median traded value of 60 sessions.

Ranks need no fitted scaling, and price level and inflation drop out. Never a feature: name, sector, date, age of the
listing or anything else that lets the model recognise a stock.

## 4. Baselines without learning

Fixed now, so that no rule is picked after a look: the constant (the share of ones in the training years, as every
stock's probability); last week's losers (change over 5 sessions, low is good); the winners of 120 sessions (high is
good); calm stocks (standard deviation of 20 sessions, low is good).

## 5. Models

- Logistic regression with C = 0.01, 0.1 and 1.
- LightGBM with 8 fixed settings: 7 or 15 leaves; at least 500 or 2,000 rows per leaf; 300 trees at learning rate
  0.02 or 100 trees at 0.05. Fixed seed, no early stopping on the judged year.

Few fixed settings, because a long search on noisy data finds luck. All 11 are reported, also the bad ones; the best
looks better than it is, and only the exam shows how much. A small PyTorch network comes only afterwards and counts
only if one of the 11 met the limits and it beats that one. As an exercise it may be built, judged on 2019 to 2022.

## 6. Time

| Train on | Judge |
| --- | --- |
| 2016 to 2018 | 2019 |
| 2016 to 2019 | 2020 |
| 2016 to 2020 | 2021 |
| 2016 to 2021 | 2022 |

A training row is dropped when its target reaches into the judged year.

**The exam** is January 2023 to the last full month: one frozen recipe (of those that meet every limit, the one with
the highest mean rank correlation), a new fit each year. It opens once, after the recipe is committed, the strategy
versions of DEC-8 are fixed in the plan (the baselines show how simple rules did then) and the maintainer says yes.
The report says whether the BIST strategy was judged on these years before.

## 7. Measures and limits to go on

On 2019 to 2022, a model must meet all four:

- The mean over the days of the rank correlation between score and gross return is at least 0.03 and above that of
  every baseline that ranks stocks.
- The 95% interval of that mean, from blocks of 20 sessions drawn at random (targets overlap), lies above 0.
- The ten best stocks of a day against the average of all, after 0.30%, lie above 0 for the four years together and
  in at least three of them.
- The log loss is below that of the constant in at least three of the four years. A table of predicted against
  observed share goes with it.

**Why 0.03.** Scores with a known rank correlation were made from the returns of 2019 to 2022 (a first estimate) and
noise (the normal score of each day's return ranks, weighted, plus normal noise), 200 draws each:

| Rank correlation | Ten best minus all | After 0.30% | Draws that meet the third limit |
| ---: | ---: | ---: | ---: |
| 0.02 | 0.21% | -0.09% | 2% |
| 0.03 | 0.31% | 0.01% | 30% |
| 0.04 | 0.41% | 0.11% | 86% |
| 0.05 | 0.52% | 0.22% | 100% |

At 0.03 the ten best only just cover the costs, so the third limit is the stricter one: with a true 0.03 it is met in
3 of 10 draws of noise, with 0.04 in almost 9 of 10.

**The noise.** Random scores give a rank correlation with a standard deviation of 0.10 for one day of 98 stocks, and
0.0071 for the mean of 199 weekly days (95% within ±0.014). A slowly changing rule can be noisier, hence the blocks.

**Not met:** stop, write the result, the exam stays closed. **Met in the exam too,** with the same limits: a useful
signal and a new question for the maintainer, never a trade.

## 8. Tests against leaks (built in R1)

- The features of day t are equal when everything after t is cut off or changed.
- No training target touches the judged year.
- With the targets shuffled within each day, the correlation is near 0.
- A forbidden feature (tomorrow's change) must raise it strongly, which shows that the measurement works.
- Rows from 2023 on cannot be loaded without the exam switch.

The first test needs new day kinds, because those of the data check look ahead: "thin" uses the 10 trading days before
and after a day, and "doubtful" the next used day. R1 must give a day its kind from the days up to and with it. With
the 20 days before, 1,135 stock days of 2016 to 2022 change between thin and not. The figures use the old kinds.

## 9. Repeatable

- One frozen copy of the data for the whole research: a later download can differ (Yahoo rewrites prices at a split).
- Per run one line in `storage/research/runs.jsonl` (gitignored): fingerprints of the candles (SHA-256 of the
  manifests), calendar and recipe, commit, seeds, versions, all figures. In the repository only the summary.

## 10. Data and permission

**Stored today:** daily prices, volume, dividends and splits of 611 listed stocks from Yahoo Finance through yfinance,
downloaded on 2026-12-27 for issue #222; the [data check](BIST_DATA_CHECK.md) describes BIST 100. Missing: companies
that left the exchange (survivors only), a second source, openings before 2016 like the later ones, capital increases
within the daily limit that Yahoo does not record, the tax on dividends.

**What the terms say** (read on 2026-12-27; my reading, not legal advice):

- The [Yahoo Terms of Service](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) (updated 11 December 2026),
  section 2, "Member conduct", forbid collecting data from Yahoo's services by automated means "for any purpose
  without our express, prior permission". yfinance is such a means; its
  [own notice](https://pypi.org/project/yfinance/) calls the API meant for personal use and gives no permission.
- The [Copyright and Disclaimer Notice](https://www.borsaistanbul.com/en/copyright-and-disclaimer-notice) of Borsa
  Istanbul allows no copying or storing of its information without its written consent. The data check takes its
  member lists from that site.

On 2026-09-17 the maintainer chose Yahoo through yfinance for personal, research and paper use and accepted its
licensing risk ([#136](https://github.com/erenkaracafd/trading-tool/issues/136),
[Gate A disposition](GATE_A_FINAL_DISPOSITION.md)), without a word on automated collection.

**The planning chat proposes the exchange's own DataStore instead: Yahoo's terms speak against the present source.**
It read the pages and the agreement on 2026-12-27 without signing in. No link: the agreement bars links to it.

- Share market, file *Gün Sonu Fiyat ve İşlem Hacmi Bilgileri* (end-of-day prices and volumes): one a month, from
  before September 2008 to November 2026, each shown at 0 TL. It needs an account that only the maintainer can open.
- Its fields, for each share of the day (so of companies that left later too): date, code, market, in BIST 100 and 30,
  previous close, open, low, high, close and average price, traded value and quantity, reference price, gross
  settlement, trading halt. The reference price should show capital increases and dividends exactly; a file has to prove it.
- Its agreement allows the user's own studies only: no sharing or publishing of the data, no robots or collecting
  software on the account, and the exchange can ask for copies and analyses to be deleted. So the files are downloaded
  by hand and read only by local programs, with no raw row in the repository or a chat and only figures over many
  stocks in documents.

**The maintainer decides the source before R1a;** no research issue starts before. No paid data and no key.

## 11. Computer

A laptop with an RTX 5060 (8 GB) and 12 GB of memory.

- **Size:** first estimate: 261,141 rows from 2016 to 2026-12-25 (rows from 2023 on are only counted, no return of
  theirs was computed), about 33 MB with 16 columns of 8 bytes. All but the optional network runs on the processor.
- **Ready builds for Python 3.13 on Windows** (official pages, 2026-12-27; nothing installed): yes for
  [scikit-learn 1.10.0](https://pypi.org/project/scikit-learn/#files), for
  [LightGBM 4.7.0](https://pypi.org/project/lightgbm/#files) (one build for every Python 3) and for
  [PyTorch 2.16.0 with CUDA 13.2](https://download.pytorch.org/whl/cu132/torch/).
- **The card** is listed with [compute capability 12.0](https://developer.nvidia.com/cuda/gpus). PyTorch supports
  that architecture (Blackwell) [since 2.7, with CUDA 12.8](https://pytorch.org/blog/pytorch-2-7/), and the builds
  offered today use newer CUDA versions. R1 checks that the driver is new enough and that the build lists `sm_120`, and
  it measures the training times: none is estimated here.

## 12. Later: a local language model (Qwen with LoRA)

It predicts no price; the question is whether it explains a finished analysis better than a template. First needed: the
decision for explanations (M7), checked examples, a blind comparison with the template and the untrained model, licence
and memory from official pages, and no test on days that the model may have read about.

## 13. The next issues

R1a starts when DEC-8 is recorded (costs, list of stocks, its versions fixed), the data source is decided and the
maintainer has said yes to R1. Each later issue needs its own yes.

**R1a: table, tests against leaks, baselines on 2019 to 2022.**

- Files: `research/` (new, top level, numpy and pandas only), `tests/test_research.py`, one line for `research/` in
  [ARCHITECTURE.md](../ARCHITECTURE.md) section 8.
- Done when: the table is built from the frozen copy with day kinds that use no later day, and the measures of the
  baselines for 2019 to 2022 are written.
- Tests: those of part 8, and one that nothing in `trade_tool` imports `research`.
- The place fits the architecture: no provider call (section 3.1), an approved need (3.5), the app never depends on it.

**R1b: the 11 models.**

- Files: `research/`, `tests/test_research.py`, `requirements-research.txt` (scikit-learn and LightGBM, pinned, never
  needed by the app), the result in `docs/ML_RESEARCH_RESULT.md`.
- Done when: all 11 are reported with every measure of part 7, and pass or fail is stated.
- Tests: those of part 8 on the model path, and the same seed gives the same figures twice. GitHub does not install
  these packages today, so the issue says how these tests run there.

**R2: the exam, or stop.**

- Files: `research/` (the exam switch) and the result document.
- Done when: the figures of the exam are written once, or the stop is written.
- Tests: those of part 8 stay green.
