# Development Plan

**Dated:** 2026-12-25
**Base:** `main` at `f1f17c1`
**Status:** in force since 2026-12-25 (PR #152). M0, M1, M2, M5 and M10 are finished: no strategy
of crypto, Borsa Istanbul or US stocks has passed its test. Automatic trading rests at a
checkpoint, and the work goes to a panel for daily use (DEC-17, M11). DEC-1 to DEC-4, DEC-8,
DEC-11 and DEC-14 to DEC-17 are decided; the others wait until they are needed
([section 4](#4-decisions-the-maintainer-makes))

This file puts the work after 2026-12-25 in order and cuts it into issues that one
implementation chat can finish one at a time. It replaces the order of the older plans, not
their content: `ARCHITECTURE.md`, `EXTERNAL_DATA_INTEGRATION_PLAN.md` and
`PHASE_2A0_DESIGN.md` stay in the repository, and their safety rules still apply
([section 8](#8-what-happened-to-the-older-plans)).

Milestones are called M0 to M11 so that nobody confuses them with the roadmap phases, the
financial phases or the external-data gates. Decisions are called DEC-1 to DEC-17, because
`BUGS.md` already uses D1 to D9.

1. [Starting point](#1-starting-point)
2. [Order of work](#2-order-of-work)
3. [Issue list](#3-issue-list)
4. [Decisions the maintainer makes](#4-decisions-the-maintainer-makes)
5. [Rules for the implementation chat](#5-rules-for-the-implementation-chat)
6. [Issues in detail: M0, M1 and M3](#6-issues-in-detail-m0-m1-and-m3)
7. [Outlines: M2 and M4 to M11](#7-outlines-m2-and-m4-to-m11)
8. [What happened to the older plans](#8-what-happened-to-the-older-plans)
9. [Keeping this plan current](#9-keeping-this-plan-current)

---

## 1. Starting point

**Working:** the multi-market data layer, the risk engine, the decision engine with a
replayable audit, the crypto 1H strategy in paper mode, and the offline AI schemas.

**Not started:** the paper evaluation of the crypto strategy (the ledger holds 0 trades), any
running AI, and a strategy for BIST or US stocks.

### Evidence behind this order

On 2026-12-25 a throwaway script drove the app's own signal, risk and execution code over
Binance 1H candles from 2024-01-01 to 2026-12-25, with the eight pairs and the rules of that day,
including 1% risk per trade. R is the amount a trade risks: position size times the distance
from entry to the first stop.

| Question | Result |
|----------|--------|
| How many trades? | 1,945 closed, about 54 a month |
| How long do 60 closed trades take? | 22 to 51 days when the app runs all the time |
| Does the strategy earn money? | Profit factor 1.09 before costs, 0.92 after costs. DEC-1 asks for 1.15 after costs |
| And with the quarters joined into one account by calculation? | 2024: 1.053 before and 0.897 after costs, worst drawdown 50%. 2025 to now: 1.007, 0.852 and 73%. The drawdowns belong to 1% risk; DEC-1 now sets 0.5% |
| What does one trade bring on average? | +0.05 R before costs, -0.03 R after. Costs take 0.08 R |
| Is it stable? | Net profit factor per quarter from 0.46 to 1.42, above 1.0 in 5 of 12 quarters |
| What would the old 60-trade test have said? | Of all 60-trade windows, 27% end in PASS, 7% in NOT PASSED and 66% in EMERGENCY STOP |
| What if the app is off for nine hours every night (21:00 to 06:00 UTC)? | About 38 closed trades a month instead of 50 (2026) |

A second script that shares no code with the app (own indicators, no shared cash limit) gave
2,829 trades and a net profit factor of 0.98.

These are planning estimates. The scripts are not reviewed and not in the repository. Unless the
table says otherwise, the account starts again with $1,000 every quarter. Stops fill exactly at
the stop price, and short positions pay no funding. The script also entered at half past the hour,
which DEC-2 has ruled out since; most of the difference to the tested tool comes from this. M1 has
replaced the estimate: [the evidence report](docs/CRYPTO_1H_REPLAY_EVIDENCE.md) holds the figures
that count.

What follows:

1. **History first.** The estimate showed no edge after costs. The tested replay (M1) confirmed
   this on 2026-12-26 with the outcome CHANGE. On 2026-12-27 both rounds of versions (M2) ended
   without one that meets the limits of DEC-1, so the strategy is retired.
2. **The strategy question comes before the paper-run tools.** They are only worth building for
   a strategy that has passed DEC-1, so the strategy rounds (M2) come before the paper run (M3).
3. **The paper run gets a different job.** Sixty trades cannot tell a good strategy from a
   lucky one: an average edge of 0.1 R needs about 1,050 trades to show. The paper run proves
   that the live app does what the replay does.
4. **AI comes after the strategy question.** An AI filter cannot be judged on top of a
   strategy that may still be replaced.

---

## 2. Order of work

The rows run from top to bottom.

```text
M0 Base --> M1 Replay --> not KEEP --> M2 Strategy rounds --> M3 Paper run --> counted run
                |                                              ^               (in the background)
                +--------> KEEP: skip M2 ----------------------+

No version reaches KEEP in M2: the strategy is retired, and M3 waits until BIST needs it.

M4 AI shadow --> M5 BIST --> M6 News --> M7 AI analysts --> M8 Comparison --> M9 Veto test
                    |
                    +--> M10 US stocks

R  ML research: any time after M1-2, never blocks the rest

M11 Panel: now, while automatic trading rests (DEC-17)
```

**Where this stands (2027-01-01).** Three markets have been tested, and no strategy has passed.
Crypto: M1 ended with CHANGE and both rounds of M2 with NOT KEEP, so the app opens no new crypto
positions. Borsa Istanbul: RETIRE twice on 2026-12-27, in round 1 (DEC-8) and in the last round
(DEC-16); the last exam was never opened ([evidence](docs/BIST_STRATEGY_TEST.md)). US stocks: U4
passed round 1 and failed the last exam on 2026-12-30 (DEC-11,
[evidence](docs/US_STRATEGY_TEST.md)).

On 2027-01-01 the maintainer put automatic trading on hold, to come back to it later. [The
checkpoint](docs/AUTO_TRADING_CHECKPOINT.md) keeps code, data, results and the way back. The work
goes to the panel (M11). Everything that needs a strategy that has passed, above all the rest of
M3, waits.

| Milestone | What exists afterwards | Finished when |
|-----------|------------------------|---------------|
| M0 Base | A setup that can be rebuilt, tests on every pull request | A pull request shows a green test run |
| M1 Replay evidence | The rules of DEC-1, DEC-2 and DEC-4 in the app, and a tested tool that replays the strategy over years of candles | The evidence report is merged and says KEEP, CHANGE or RETIRE |
| M2 Strategy rounds | A version that passes DEC-1, or a retired strategy | The passing version is the app's rule set, or crypto entries are switched off |
| M3 Paper run | Own state folder, fixed rules, coverage report, comparison with the replay | A 7-day trial covers at least 95% of the hours, every difference from its replay is explained, and the counted run has started |
| M4 AI shadow | AI can watch and be recorded, never act (roadmap Phase 3A) | The acceptance list of #133 is met |
| M5 BIST daily | BIST data, strategy, replay and paper trading (Financial Phase 2) | The evidence report is merged and the BIST paper run has started |
| M6 News | Stored, normalized news and a news analyst in shadow (Gate C, Phase 3B) | The analyst runs on stored news only |
| M7 AI analysts | Market analyst and post-trade reviewer in shadow (Phases 3C, 3D) | Both write validated records linked to decisions |
| M8 Comparison | Baseline against baseline plus AI (rest of Phase 4) | The evidence report is merged and DEC-10 can be decided |
| M9 Veto test | AI may block entries in a paper experiment (first step of Phase 5) | The result is compared with shadow mode |
| M10 US stocks | The M5 path for US stocks (Financial Phase 3) | Same as M5 |
| M11 Panel | A page for daily use with the state of the market, the position size and the portfolio, and a daily message (DEC-17) | The maintainer has used it for a week, and every figure agreed with its source |

Real-money trading, broker credentials and the `ENFORCED` AI mode are not part of this plan.

---

## 3. Issue list

Sizes: **S** is up to about 150 changed lines of production code, **M** up to about 400.
Nothing larger is planned; larger work is split.

States: **Ready** is fully described and needs no decision. **Decision** waits for section 4.
**Outline** becomes a full issue when its milestone comes up. **Waits** is described, but needs a
strategy that has passed its replay. **In work** has a session. **Done** is merged into `main`.
**Closed** will not be done.

| Order | ID | Issue | Size | Risk | Needs | State |
|-------|----|-------|------|------|-------|-------|
| 1 | M0-1 | Runtime requirements file ([#153](https://github.com/erenkaracafd/trading-tool/issues/153)) | S | low | - | Done ([PR #163](https://github.com/erenkaracafd/trading-tool/pull/163)) |
| 2 | M0-2 | Tests on every pull request ([#154](https://github.com/erenkaracafd/trading-tool/issues/154)) | S | low | M0-1 | Done ([PR #164](https://github.com/erenkaracafd/trading-tool/pull/164)) |
| 3 | M1-1 | Simulated clock and in-memory state ([#155](https://github.com/erenkaracafd/trading-tool/issues/155)) | M | high | M0-2 | Done ([PR #165](https://github.com/erenkaracafd/trading-tool/pull/165)) |
| 4 | M1-2 | Candle history store ([#156](https://github.com/erenkaracafd/trading-tool/issues/156)) | M | medium | M0-2 | Done ([PR #167](https://github.com/erenkaracafd/trading-tool/pull/167)) |
| 5 | M1-3 | Entry at the live price, for ten minutes ([#157](https://github.com/erenkaracafd/trading-tool/issues/157)) | S | high | M1-1 | Done ([PR #169](https://github.com/erenkaracafd/trading-tool/pull/169)) |
| 6 | M1-4 | Stops on closed candles ([#158](https://github.com/erenkaracafd/trading-tool/issues/158)) | M | high | M1-1 | Done ([PR #171](https://github.com/erenkaracafd/trading-tool/pull/171)) |
| 7 | M1-5 | Position size ([#159](https://github.com/erenkaracafd/trading-tool/issues/159)) | S | high | M0-2 | Done ([PR #173](https://github.com/erenkaracafd/trading-tool/pull/173)) |
| 8 | M1-6 | Replay runner ([#160](https://github.com/erenkaracafd/trading-tool/issues/160)) | M | high | M1-1 to M1-5 | Done ([PR #175](https://github.com/erenkaracafd/trading-tool/pull/175), corrected in [PR #180](https://github.com/erenkaracafd/trading-tool/pull/180)) |
| 9 | M1-7 | Replay report ([#161](https://github.com/erenkaracafd/trading-tool/issues/161)) | M | medium | M1-6 | Done ([PR #177](https://github.com/erenkaracafd/trading-tool/pull/177)) |
| 10 | M1-8 | Evidence report for the current rules ([#162](https://github.com/erenkaracafd/trading-tool/issues/162)) | S | low | M1-7 | Done ([PR #181](https://github.com/erenkaracafd/trading-tool/pull/181)) |
| 11 | M2-1 | Versions as data ([#183](https://github.com/erenkaracafd/trading-tool/issues/183)) | M | medium | M1-8 | Done ([PR #189](https://github.com/erenkaracafd/trading-tool/pull/189)) |
| 12 | M2-2 | Round 1: V1 to V4 ([#187](https://github.com/erenkaracafd/trading-tool/issues/187)) | S | medium | M2-1 | Done ([PR #190](https://github.com/erenkaracafd/trading-tool/pull/190)) |
| 13 | M2-3 | Round 2: V5 and V6 ([#192](https://github.com/erenkaracafd/trading-tool/issues/192), [#196](https://github.com/erenkaracafd/trading-tool/issues/196)) | M | medium | M2-2 | Done ([PR #197](https://github.com/erenkaracafd/trading-tool/pull/197), [PR #204](https://github.com/erenkaracafd/trading-tool/pull/204)) |
| 14 | M2-4 | Switch crypto entries off ([#202](https://github.com/erenkaracafd/trading-tool/issues/202)) | S | high | M2-3 | Done ([PR #209](https://github.com/erenkaracafd/trading-tool/pull/209)) |
| 15 | M3-1 | State folder ([#184](https://github.com/erenkaracafd/trading-tool/issues/184)) | S | high | M0-2 | Done ([PR #188](https://github.com/erenkaracafd/trading-tool/pull/188)) |
| 16 | M3-2 | Run file with fixed rules | M | high | M3-1 | Waits |
| 17 | M3-3 | Dashboard observer mode | M | high | M3-2 | Waits |
| 18 | M3-4 | Ledger safety ([#185](https://github.com/erenkaracafd/trading-tool/issues/185)) | S | high | M0-2 | Done ([PR #191](https://github.com/erenkaracafd/trading-tool/pull/191)) |
| 19 | M3-5 | Coverage report | S | medium | M3-2 | Waits |
| 20 | M3-6 | Give up quickly when Binance does not answer ([#186](https://github.com/erenkaracafd/trading-tool/issues/186)) | S | medium | M0-2 | Done ([PR #193](https://github.com/erenkaracafd/trading-tool/pull/193)) |
| 21 | M3-7 | Paper run criteria | S | medium | M3-2 | Waits |
| 22 | M3-8 | Paper run guide | S | low | M3-3, M3-4, M3-5, M3-7 | Waits |
| 23 | M3-9 | Compare a paper run with its replay | M | medium | M1-7, M3-8, 7 days of trial run | Waits |
| 24 | M4-1 | Shadow service ([#147](https://github.com/erenkaracafd/trading-tool/issues/147)) | M | medium | M0-2 | Done ([PR #198](https://github.com/erenkaracafd/trading-tool/pull/198)) |
| 25 | M4-2 | AI audit store ([#199](https://github.com/erenkaracafd/trading-tool/issues/199)) | S | medium | M3-1, M4-1 | Done ([PR #201](https://github.com/erenkaracafd/trading-tool/pull/201)) |
| 26 | M5-1 | BIST analysis without a key ([#195](https://github.com/erenkaracafd/trading-tool/issues/195), [#207](https://github.com/erenkaracafd/trading-tool/issues/207)) | S | medium | M0-2 | Done ([PR #200](https://github.com/erenkaracafd/trading-tool/pull/200), [PR #216](https://github.com/erenkaracafd/trading-tool/pull/216)) |
| 27 | M5-3 | XIST calendar ([#203](https://github.com/erenkaracafd/trading-tool/issues/203)) | M | medium | M0-2 | Done ([PR #210](https://github.com/erenkaracafd/trading-tool/pull/210)) |
| 28 | M5-2 | BIST data check ([#208](https://github.com/erenkaracafd/trading-tool/issues/208)) | M | medium | M5-1, M5-3 | Done ([PR #218](https://github.com/erenkaracafd/trading-tool/pull/218)) |
| 29 | M4-3 | Loop integration with the mock ([#206](https://github.com/erenkaracafd/trading-tool/issues/206)) | S | high | M2-4, M4-2 | Done ([PR #211](https://github.com/erenkaracafd/trading-tool/pull/211)) |
| 30 | M4-4 | Phase 3A closeout ([#133](https://github.com/erenkaracafd/trading-tool/issues/133)) | S | low | M4-3 | Done |
| 31 | M4-5, M4-6 | First AI vendor, shadow risk score | M | medium | M4-3, a strategy that has passed its replay | Decision DEC-6, DEC-7 |
| 32 | M5-4, M5-5 | Daily stock engine with a separate TRY account ([#226](https://github.com/erenkaracafd/trading-tool/issues/226)) | M | high | M5-3 | Done ([PR #234](https://github.com/erenkaracafd/trading-tool/pull/234)) |
| 33 | M5-6 | BIST rules B1 to B6 and the daily choice of stocks ([#227](https://github.com/erenkaracafd/trading-tool/issues/227)) | M | high | M5-3 | Done ([PR #232](https://github.com/erenkaracafd/trading-tool/pull/232)) |
| 34 | M5-9 | Official files and the data of the test ([#231](https://github.com/erenkaracafd/trading-tool/issues/231), [#242](https://github.com/erenkaracafd/trading-tool/issues/242)) | M | high | M5-3, the files (DEC-15) | Done ([PR #238](https://github.com/erenkaracafd/trading-tool/pull/238), [PR #243](https://github.com/erenkaracafd/trading-tool/pull/243)) |
| 35 | M5-7 | Judgement, command and official run ([#235](https://github.com/erenkaracafd/trading-tool/issues/235), [#239](https://github.com/erenkaracafd/trading-tool/issues/239)): RETIRE after round 1 | M | high | M5-4, M5-6, M5-9 | Done ([PR #237](https://github.com/erenkaracafd/trading-tool/pull/237), [PR #240](https://github.com/erenkaracafd/trading-tool/pull/240), [evidence](docs/BIST_STRATEGY_TEST.md)) |
| 36 | M5-10 | Dollar account and last round of B1 and B2 (DEC-16, [#245](https://github.com/erenkaracafd/trading-tool/issues/245)): RETIRE | M | high | DEC-16 | Done ([PR #247](https://github.com/erenkaracafd/trading-tool/pull/247), [evidence](docs/BIST_STRATEGY_TEST.md)) |
| 37 | M5-8 | BIST paper trading | M | high | A BIST version with KEEP; there is none | Closed |
| 38 | M6-1 | News record and provider contract ([#223](https://github.com/erenkaracafd/trading-tool/issues/223)) | S | low | M4-3 | Done ([PR #225](https://github.com/erenkaracafd/trading-tool/pull/225)) |
| 39 | M6-2 | Study of news sources ([#224](https://github.com/erenkaracafd/trading-tool/issues/224)) | S | low | M4-3 | Done ([PR #233](https://github.com/erenkaracafd/trading-tool/pull/233)) |
| 40 | M10-1 | Study of data sources for US stocks ([#249](https://github.com/erenkaracafd/trading-tool/issues/249)) | S | low | M5-10 | Done ([PR #250](https://github.com/erenkaracafd/trading-tool/pull/250), [study](docs/US_STOCK_DATA_SOURCES.md)) |
| 41 | M10-2 | Rules U1 to U6 and the US account in the stock engine ([#253](https://github.com/erenkaracafd/trading-tool/issues/253)) | M | high | M5-10 | Done ([PR #254](https://github.com/erenkaracafd/trading-tool/pull/254)) |
| 42 | M10-3 | Free US prices and index members on disk ([#256](https://github.com/erenkaracafd/trading-tool/issues/256), [#257](https://github.com/erenkaracafd/trading-tool/issues/257), [#259](https://github.com/erenkaracafd/trading-tool/issues/259)) | M | high | M10-1 | Done ([PR #258](https://github.com/erenkaracafd/trading-tool/pull/258), [PR #261](https://github.com/erenkaracafd/trading-tool/pull/261), [PR #264](https://github.com/erenkaracafd/trading-tool/pull/264)) |
| 43 | M10-4 | Judgement, command and official rounds of U1 to U4 ([#260](https://github.com/erenkaracafd/trading-tool/issues/260)) | M | high | M10-2, M10-3 | Done ([PR #263](https://github.com/erenkaracafd/trading-tool/pull/263)); round 1 EXAM for U4, the exam RETIRE ([evidence](docs/US_STRATEGY_TEST.md)) |
| 44 | M10-5 | US paper trading | M | high | A US version with KEEP | Dropped: no version passed |
| 45 | M11-1 | Checkpoint of automatic trading ([page](docs/AUTO_TRADING_CHECKPOINT.md)) | S | low | DEC-17 | Done |
| 46 | M11-2 | US stocks and SPY from Alpaca ([#266](https://github.com/erenkaracafd/trading-tool/issues/266)) | M | medium | M10-3 | Done ([PR #269](https://github.com/erenkaracafd/trading-tool/pull/269)) |
| 47 | M11-3 | The page with the position size ([#267](https://github.com/erenkaracafd/trading-tool/issues/267)) | M | medium | DEC-17 | Done ([PR #271](https://github.com/erenkaracafd/trading-tool/pull/271)) |
| 48 | M11-4 | State of the market and watchlist ([#270](https://github.com/erenkaracafd/trading-tool/issues/270), [#273](https://github.com/erenkaracafd/trading-tool/issues/273)) | M | medium | M11-2, M11-3 | Done ([PR #275](https://github.com/erenkaracafd/trading-tool/pull/275), [PR #280](https://github.com/erenkaracafd/trading-tool/pull/280)) |
| 49 | M11-5 | BIST 100 and dollar rate from the central bank ([#277](https://github.com/erenkaracafd/trading-tool/issues/277)) | S | medium | M11-3 | Done ([PR #279](https://github.com/erenkaracafd/trading-tool/pull/279)); shown once the maintainer has set the free key |
| 50 | M11-6 | Portfolio beside the indices ([#272](https://github.com/erenkaracafd/trading-tool/issues/272), [#278](https://github.com/erenkaracafd/trading-tool/issues/278), [#282](https://github.com/erenkaracafd/trading-tool/issues/282)) | M | medium | M11-4, M11-5 | Done ([PR #274](https://github.com/erenkaracafd/trading-tool/pull/274), [PR #281](https://github.com/erenkaracafd/trading-tool/pull/281), [PR #285](https://github.com/erenkaracafd/trading-tool/pull/285)) |
| 51 | M11-7 | Daily message to the phone ([#284](https://github.com/erenkaracafd/trading-tool/issues/284)) | S | medium | M11-6, a bot of the maintainer | Done ([PR #286](https://github.com/erenkaracafd/trading-tool/pull/286)); the bot and the task of Windows were set up on 2027-01-02 |
| 52 | M11-8 | The daily message tries again by itself ([#288](https://github.com/erenkaracafd/trading-tool/issues/288)) | S | low | M11-7 | Done ([PR #292](https://github.com/erenkaracafd/trading-tool/pull/292)) |
| 53 | M11-9 | Price pictures in the panel ([#289](https://github.com/erenkaracafd/trading-tool/issues/289)) | M | low to medium | M11-4, M11-6 | Done ([PR #293](https://github.com/erenkaracafd/trading-tool/pull/293)) |
| 54 | M11-10 | The picture of the whole portfolio ([#290](https://github.com/erenkaracafd/trading-tool/issues/290)) | S | medium | M11-9 | Done ([PR #297](https://github.com/erenkaracafd/trading-tool/pull/297)) |
| 55 | M11-11 | What has changed since the day before ([#291](https://github.com/erenkaracafd/trading-tool/issues/291)) | S | low to medium | M11-4, M11-7 | Done ([PR #296](https://github.com/erenkaracafd/trading-tool/pull/296)) |
| 56 | M11-12 | From the calculator into `Karnem` ([#294](https://github.com/erenkaracafd/trading-tool/issues/294)) | S | low | M11-6 | Done ([PR #299](https://github.com/erenkaracafd/trading-tool/pull/299)) |
| 57 | M11-13 | The list in one line each ([#295](https://github.com/erenkaracafd/trading-tool/issues/295)) | S | low | M11-9, M11-11 | Done ([PR #300](https://github.com/erenkaracafd/trading-tool/pull/300)) |
| 58 | M11-14 | First steps on an empty panel ([#298](https://github.com/erenkaracafd/trading-tool/issues/298)) | S | low | M11-12 | Done ([PR #301](https://github.com/erenkaracafd/trading-tool/pull/301)) |
| 59 | M11-15 | Sell a part, change a purchase, take back a sale ([#303](https://github.com/erenkaracafd/trading-tool/issues/303)) | S | medium | M11-6 | Done ([PR #304](https://github.com/erenkaracafd/trading-tool/pull/304)) |
| 60 | M11-16 | Lira are never read as dollars ([#305](https://github.com/erenkaracafd/trading-tool/issues/305)) | S | medium | M11-4, M11-12 | Done ([PR #309](https://github.com/erenkaracafd/trading-tool/pull/309)) |
| 61 | M11-17 | The totals of `Karnem` leave out what has no price ([#306](https://github.com/erenkaracafd/trading-tool/issues/306)) | S | low to medium | M11-6 | Done ([PR #310](https://github.com/erenkaracafd/trading-tool/pull/310)) |
| 62 | M11-18 | The daily message waits for a missing price ([#307](https://github.com/erenkaracafd/trading-tool/issues/307)) | S | low | M11-8 | Done ([PR #308](https://github.com/erenkaracafd/trading-tool/pull/308)) |
| 63 | M11-19 | `Karnem` says when a price does not fit its day ([#311](https://github.com/erenkaracafd/trading-tool/issues/311)) | S | low to medium | M11-6 | Done ([PR #313](https://github.com/erenkaracafd/trading-tool/pull/313)) |
| 64 | M11-20 | The calculator remembers the money ([#312](https://github.com/erenkaracafd/trading-tool/issues/312)) | S | low to medium | M11-16 | Done ([PR #314](https://github.com/erenkaracafd/trading-tool/pull/314)) |
| 65 | M11-21 | A click on the currency brings its own money ([#315](https://github.com/erenkaracafd/trading-tool/issues/315)) | S | medium | M11-16, M11-20 | Done ([PR #316](https://github.com/erenkaracafd/trading-tool/pull/316)) |
| 66 | M11-22 | What a purchase has cost and what it is worth ([#318](https://github.com/erenkaracafd/trading-tool/issues/318)) | S | low | M11-6 | Done ([PR #319](https://github.com/erenkaracafd/trading-tool/pull/319)) |
| 67 | M6-3 to M6-5 | First news adapter and store, news analyst, comparison | - | - | M6-1, M6-2 | Decision DEC-9 |
| 68 | M7 to M9 | Later milestones | - | - | see section 7 | Outline |

**No idle time.** If an issue has to wait, take the next Ready issue whose needs are merged.

**No strategy has passed, and automatic trading rests** (DEC-17). The rest of M3, and any trial
paper run, waits for a strategy that has passed. What a new idea needs is there and stays: the
replay for crypto, and for daily stocks an engine with an account in lira or dollars, rules as
data, judgement and commands ([checkpoint](docs/AUTO_TRADING_CHECKPOINT.md)). Nobody runs a new
version on real prices before its rules are written down in section 4 and have an issue. The plan
of the machine learning research ([document](docs/ML_RESEARCH_PLAN.md)) and the study of news
sources ([document](docs/NEWS_SOURCES.md)) are written.

---

## 4. Decisions the maintainer makes

Financial decisions are never filled in by a chat. A decision is written here with its date
before the issues that need it start. DEC-1 to DEC-4 were made on 2026-12-25, before any tested
result existed. Their limits do not change once the first evidence run has started.

### DEC-1 Keep, change or retire the crypto strategy

The replay covers two periods: 2021 to 2024, and 2025 to the last full month. Each period runs on
one continuous account, without restarts, with **0.5% risk per trade**. All figures are after
costs of 0.08% per fill unless a line says otherwise.

| Result | Condition |
|--------|-----------|
| KEEP | In **both** periods: profit factor at least 1.15, average at least +0.07 R, maximum drawdown at most 25%, and enough closed trades |
| CHANGE | Not KEEP, but in at least one period the profit factor is at least 1.05 before costs or at least 0.90 after costs |
| RETIRE | In both periods the profit factor is below 1.05 before costs and below 0.90 after costs. The current 1H rules are dropped |

| Enough closed trades | 2021 to 2024 | From 2025 on | Both together |
|----------------------|--------------|--------------|---------------|
| Rules on 1H candles | 400 | 200 | 1,000 |
| Rules on 4H candles | 300 | 150 | 500 |

After CHANGE and after RETIRE, the versions below are tried. The whole strategy is retired only
when none of them reaches KEEP.

- Why two periods: 2021 to 2024 holds a full market cycle, 2025 on shows the present. Passing
  only one of them can be luck.
- Why RETIRE does not end the rounds: costs weigh heavily on the current rules, and the 4H and the
  filtered versions lower exactly this burden.
- Why fewer trades on 4H candles: a position is held longer, so there are fewer of them.
- Why 0.5% risk: at 1%, the drawdown limit did not fit the other limits. The known trades were
  shuffled and improved to +0.10 R on average, which is better than DEC-1 asks for. On 1H candles
  the typical worst drawdown was still 39% to 51% at 1% risk, and 22% to 29% at 0.5%.

**Versions.** At most two rounds with six fixed versions. No version is added after a result is
known. What a row does not name follows the rules of the app, including DEC-2, DEC-4 and 0.5%
risk per trade.

| Version | Round | Rules |
|---------|-------|-------|
| V1 | 1 | 4H candles: BTC regime with EMA25 and EMA100, trend filter EMA50, breakout of the previous 20 candles |
| V2 | 1 | 1H candles: breakout of the previous 48 candles, first stop 2.5 x ATR14, trailing stop 3.5 x ATR14 |
| V3 | 1 | 1H candles with two more entry conditions: volume above 1.2 x its 20-candle average, and ATR14 at least 1.2% of the price |
| V4 | 1 | V1 with wider stops: first stop 2.5 x ATR14, trailing stop 3.5 x ATR14 |
| V5 | 2 | The best version of round 1 with limit orders for the entry: 0.03% cost for the entry, 0.08% for the exit |
| V6 | 2 | V5 with 0.75% risk per trade |

- **Round 1.** V1 to V4 compete on 2021 to 2024. The best one is the version with the highest
  profit factor after costs among those that meet all KEEP limits there. It is tested on the later
  period once. If no version meets them all, the later period is not used, and the best one is the
  version with the highest profit factor after costs among those with enough trades. Reason:
  otherwise a version that breaks a limit could push out one that meets them all.
- **Round 2.** Only if the best version misses KEEP but has a profit factor of at least 1.15
  before costs in 2021 to 2024. Otherwise the strategy is retired without round 2. An entry counts
  only if the price comes back to the limit in time. If V5 and V6 both pass, V5 wins. Reason: a
  stop always pays the taker cost, and limit orders that are always filled show a profit that does
  not exist.
- **Funding.** The history of funding payments is not part of the test. The report shows an
  estimate, 0.025% of the position size per day held, as information only.

**Outcome (2026-12-27): the strategy is retired.** No set of rules meets the limits in both
periods. Each cell shows profit factor and average R after costs, and the maximum drawdown:

| Rules | 2021 to 2024 | 2025-01 to 2026-11 | Result |
|-------|--------------|--------------------|--------|
| 1H rules of the app | 0.995, +0.009 R, 46.14% | 0.923, -0.024 R, 48.89% | CHANGE |
| V4, the best of round 1 | 1.353, +0.194 R, 12.52% | 0.902, -0.034 R, 16.87% | NOT KEEP |
| V5 | 1.316, +0.180 R, 12.20% | 0.911, -0.030 R, 16.28% | NOT KEEP |
| V6 | 1.297, +0.180 R, 17.85% | 0.893, -0.030 R, 24.54% | NOT KEEP |

V1, V2 and V3 missed a limit in 2021 to 2024 already. From 2025 on, V4, V5 and V6 lose money even
before costs. All figures are in the
[evidence report](docs/CRYPTO_1H_REPLAY_EVIDENCE.md) and in the
[document of the rounds](docs/CRYPTO_STRATEGY_ROUNDS.md).

### DEC-2 Late entries and missed stops

- An entry is booked at the live price of the cycle that opens it, never at an old closing price.
- It is allowed for 10 minutes after the signal candle closed, 15 minutes for a 4H version. Then
  the signal is cancelled and the next closed candle counts.
- Every closed candle is checked once against the stop, whether the app was running or off. If
  the candle reached the stop, the position closes at the stop price. If it opened beyond the
  stop, the position closes at that opening price. The usual exit cost applies.

Reason: nobody gets a price from 40 minutes ago, and a real stop order waits on the exchange
around the clock and reacts even to a touch of one second.

### DEC-3 What the replay judges and what the paper run judges

- **The replay** says whether the strategy earns money, with the number of trades from DEC-1.
- **The paper run** says whether the app does what the replay does. It uses 0.5% risk per trade
  too. These rules replace the old ones (60 trades, profit factor, 14 losses in a row):

| Result | Condition |
|--------|-----------|
| Sample | At least 30 days and at least 40 closed trades |
| PASS | At least 95% of signals and directions match the replay of the same period, fills differ by at most 0.15% on average, maximum drawdown at most 22%, no accounting or stop error |
| EMERGENCY STOP | Drawdown above 22%, or more than 20 losses in a row, or the average R of the last 20 closed trades is more than 0.15 R worse than in the replay of the same period |

Reason: 60 trades are mostly noise, and 14 losses in a row are normal bad luck when 34% of the
trades win.

### DEC-4 Smallest position

An entry is skipped when its real risk would be less than 35% of the planned risk, and the slot
stays free. Reason: a very small position adds little and can block a full-size trade. At the old
1% risk, this would have skipped about 5% of the entries in the estimate. At 0.5%, cash runs short
less often.

### DEC-8 BIST strategy

Decided on 2026-12-27, before any of these rules ran on real prices.

**Stocks.** At the close of every trading day: of the stocks that are in the BIST 100 on that day,
the 30 with the highest median traded value over the last 60 trading days. A stock that leaves
this list is not bought any more, but an open position keeps its own exits. If the official files
(DEC-15) cannot be used, the same choice is made from all listed stocks, and a stock whose price
level jumps is left out for 200 trading days after its last jump.

**Direction and market filter.** Purchases only. A new one only while the BIST 100 closes above
its 200-day average. When it does not, open positions stay as they are, with their stops.

**Versions.** At most two rounds with six fixed versions. No version is added after a result is
known. For all of them: a first stop nearer than 2% of the price becomes 2%, and one farther than
15% means no purchase on that day.

| Version | Round | Purchase | First stop | Trailing stop | Other exits, size |
|---------|-------|----------|------------|---------------|-------------------|
| B1 | 1 | Close above the high of the 10 days before and above EMA50, ADX14 above 18, volume above its 20-day average | 2.0 x ATR14 | 2.5 x ATR14 | - |
| B2 | 1 | Close above the high of the 20 days before and above EMA100, ADX14 above 18 | 2.5 x ATR14 | 3.5 x ATR14 | - |
| B3 | 1 | Close above EMA200, EMA50 above EMA200, RSI(5) below 35, close above the opening | 2.0 x ATR14 | 2.5 x ATR14 | Sold at the close of the 20th trading day |
| B4 | 1 | Every 10 trading days: close above SMA100, the best by the return of 60 days divided by the deviation of the last 20 daily returns | 2.5 x ATR14 | 3.0 x ATR14 | Every 10 trading days: sold when no longer among the best 15 or below SMA100. Each position gets 10% of the equity |
| B5 | 2 | The best version of round 1, with the 100-day average of the BIST 100 as the filter | | | |
| B6 | 2 | The best version of round 1, with both stops 0.5 x ATR14 wider, or for B4 with 20 trading days in place of 10 | | | |

**Fills.** The decision is made at the close and the purchase at the next opening. Size and first
stop use that real price. There is no purchase when the stock opens more than 3% above the last
close or at its upper limit. A stop that is reached sells at the stop price, or at the opening
price when the stock opens below it. A stock that is locked at its lower limit all day is sold on
the next day, and a suspended one at the opening of the day on which it trades again.

**Risk.** 0.5% of the equity per trade, at most 10 positions, at most 15% of the equity in one
stock and 100% in all, no credit. After a day with a loss of 5% there is no purchase on the next
day. An entry with less than 35% of the planned risk is skipped; for B4, one with less cash than
3.5% of the equity. When there are more signals than free places, B1 and B2 first take the stock
that is the least ATR above the broken high, B3 the one with the lowest RSI(5). Ties go to the
higher volume against its 20-day average, then to the higher median traded value.

**Costs, dividends, cash.** 0.15% for each purchase and each sale. A dividend counts after 15%
tax, and the stop falls by its gross amount. Indicators use prices that are adjusted for capital
increases but not for dividends. Cash earns nothing. The account starts each period with 100,000
TRY, apart from the crypto account, and buys whole shares only.

**Periods.** The versions compete in 2010 to 2022, or in 2016 to 2022 if the older files do not
pass their check. 2023 to November 2026 is the last exam and runs once.

| Outcome | Condition |
|---------|-----------|
| KEEP | In both periods, after costs: profit factor at least 1.20, average R at least +0.10, maximum drawdown in TRY at most 20%, a gain in US dollars, and the gain divided by the maximum drawdown, both in dollars, better than holding the BIST 100 with its dividends (return index). At least 450 closed trades in the first period (250 from 2016 on) and 120 in the second. With the fallback data: profit factor 1.25 and average R +0.12 |
| CHANGE | No version of round 1 meets KEEP in the first period, but the best one has a profit factor of at least 1.10 after costs and a gain in dollars. Then B5 and B6 run |
| RETIRE | Neither KEEP nor CHANGE after round 1, or no version that meets KEEP in both periods after round 2 |

**Outcome on 2026-12-27:** RETIRE after round 1 ([evidence](docs/BIST_STRATEGY_TEST.md)). B1 was
the best version and missed only the two limits in dollars. Round 2 and the last exam did not run.

The best version is the one with the highest gain divided by maximum drawdown, in dollars, among
those that meet every limit in the first period. Only this one sits the last exam. If none meets
them, the exam does not run.

- Why the members of the day: today's members are the winners of the past. In 2016 to 2022 their
  plain average did 5.5 to 29.7 points a year better than the most traded stocks of the time.
- Why at most 15% and not 8% as in crypto: with 2.5 x ATR14, 8% would have shortened the stop on
  about every second day.
- Why the limit of 3% at the opening: running after a gap makes the stop wide and the reward
  small.
- Why dollars: gains in TRY hide inflation. From January 2016 to December 2026 the BIST 100 rose
  15.7-fold in TRY and fell by 11% in dollars.
- Why 2022 belongs to the first period: it was an exceptional year and would make the exam easy.

### DEC-11 The US stock strategy

Decided on 2026-12-30 in two steps, before any of these rules ran on real prices.

**Data.** No money is spent on data. The prices come from the free plan of Alpaca: daily bars of
all US exchanges since January 2016. The members of the S&P 500 on each day come from an open
list ([study](docs/US_STOCK_DATA_SOURCES.md)).

**Stocks.** At the close of every trading day: every stock that is in the S&P 500 on that day. A
stock that leaves the index is not bought any more, but an open position keeps its own exits.

**Direction and market filter.** Purchases only. A new one only while SPY closes above its
200-day average. When it does not, open positions stay as they are, with their exits.

**Versions.** At most two rounds with six fixed versions. No version is added after a result is
known. For all of them: a first stop nearer than 2% of the price becomes 2%, and one farther than
15% means no purchase on that day.

| Version | Round | Purchase | First stop | Trailing stop | Other exits, size |
|---------|-------|----------|------------|---------------|-------------------|
| U1 | 1 | RSI(2) below 10, close above SMA200 | 3.0 x ATR14 | none | Sold at the opening after a close above SMA5, at the latest at the close of the 10th trading day |
| U2 | 1 | RSI(5) below 30, close above SMA200, EMA50 above EMA200 | 2.5 x ATR14 | none | As U1 |
| U3 | 1 | Every 21 trading days: close above SMA200, the best by the return from 252 to 21 days ago divided by the deviation of the last 60 daily returns | 3.0 x ATR14 | 4.0 x ATR14 | Every 21 trading days: sold when no longer among the best 20 or below SMA200. Each position gets 10% of the equity |
| U4 | 1 | As U3, with the return from 126 to 21 days ago | 3.0 x ATR14 | 3.5 x ATR14 | As U3 |
| U5 | 2 | The best version of round 1, with the 150-day average of SPY as the filter | | | |
| U6 | 2 | The best version of round 1. U1 or U2: the exit above SMA10 in place of SMA5. U3 or U4: 15 stocks with 6.67% each, sold outside the best 30 | | | |

When there are more signals than free places, U1 first takes the stock with the lowest RSI(2), U2
the one with the lowest RSI(5), U3 and U4 the one with the best rank. Ties go to the higher
median traded value of the last 60 trading days.

**Fills.** The decision is made at the close and the purchase at the next opening. Size and first
stop use that real price. There is no purchase when the stock opens more than 3% above the last
close, and no other stock takes its place. A stop that is reached sells at the stop price, or at
the opening price when the stock opens below it. A stock whose trading was halted is sold at the
opening of the day on which it trades again.

**Risk.** U1 and U2 risk 0.5% of the equity per trade, U3 and U4 buy by the weight above. For
all: at most 10 positions (15 when U6 comes from U3 or U4), at most 15% of the equity in one
stock and 100% in all, no credit. After a day with a loss of 5% there is no purchase on the next
day. An entry with less than 35% of the planned risk is skipped; for U3 and U4, one with less
cash than 35% of the planned value.

**Costs, dividends, cash.** 0.10% for each purchase and each sale; the result is also shown at
0.05% and 0.20%. A dividend counts after 20% tax, and the stop falls by its gross amount.
Indicators use prices that are adjusted for splits but not for dividends. Cash earns nothing. The
account starts each period with 100,000 US dollars, apart from the other accounts, and buys whole
shares only.

**End of a stock.** A stock that is taken over closes at the price paid, or at its last close
when the source does not give that price. One that disappears without a payment, for example
after a bankruptcy, counts as sold 30% below its last price.

**Periods.** The versions compete in 2017 to 2021. 2022 to November 2026 is the last exam and
runs once. The free prices start in January 2016, and the longest look back needs a year. The
first answer, 1999 to 2016 and 2017 to 2026, had assumed older prices.

| Outcome | Condition |
|---------|-----------|
| KEEP | In both periods, after costs: profit factor at least 1.25, average R at least +0.07, maximum drawdown at most 25%, a gain, the yearly gain divided by the maximum drawdown better than holding SPY with its dividends. In each period at least 300 closed trades for U1 and U2, at least 75 for U3 and U4; U5 and U6 need what their version needs |
| CHANGE | No version of round 1 meets KEEP in the first period, but the best one with enough trades has a profit factor of at least 1.15 after costs and a gain. Then U5 and U6 run |
| RETIRE | Neither KEEP nor CHANGE after round 1, no version of round 2 that meets KEEP in the first period, or a failed exam. Then the US attempts end for good |

The best version is the one with the highest yearly gain divided by maximum drawdown among those
that meet every limit in the first period. Only this one sits the last exam, and only once. If
none meets them, the exam does not run.

**Outcome on 2026-12-30:** RETIRE ([evidence](docs/US_STRATEGY_TEST.md)). Round 1: only U4 met
every limit (profit factor 1.383, drawdown 14.1%). The exam: profit factor 1.236, and a yearly
gain per drawdown of 0.278 against 0.430 of SPY. By this decision the US attempts have ended for
good.

- Why no breakouts: they were tried on crypto and on BIST. Buying a short dip in a rising trend
  and holding the strongest stocks are two other effects, both known for a long time.
- Why +0.07 R and not +0.10: U1 and U2 win often, but little against a wide stop.
- Why cash earns nothing: interest in a falling market would look like a success of the rules.
- Why an end for good: this is the third market, and every further try makes a lucky pass more
  likely.
- Why U1 and U2 sell at the next opening: the close decides, so an order at that same close would
  look ahead. The tool decides after the close, too.
- Why the limits stay although the periods are shorter: both periods have to pass, and one of them
  holds March 2020.

### DEC-14 The next crypto strategy

Decided on 2026-12-27: crypto rests. A new idea is tried only when at least 6 to 12 months of
candles after November 2026 exist, because the older ones have been seen and cannot test an idea
blindly. DEC-13, the pairs, waits with it.

### DEC-15 The data that judge the BIST strategy

Decided on 2026-12-27: the official end-of-day files of Borsa Istanbul and its lists of capital
increases and valuation ratios. The maintainer downloads them by hand. The index values and the
dollar rate come from the data system of the central bank (EVDS), which allows their use with the
source named. The exchange's agreement allows own studies only, so the files stay under `storage/`
(gitignored), only local programs read them, and documents hold figures over many stocks, never
rows. Yahoo Finance remains an optional source for the analysis on the screen (M5-1). It would
judge the strategy only as the fallback of DEC-8, and only on the maintainer's word.

### DEC-16 The last try for BIST

Decided on 2026-12-27, after round 1 and before anything ran under it.

**Versions.** Only B1 and B2, with their purchases, stops, exits and ranking exactly as in DEC-8.
No other version is added.

**Money.** Idle money is held in dollars and earns nothing. It is changed into lira for a purchase
and back after a sale. Each conversion costs 0.25%, on top of the 0.15% of DEC-8 for each purchase
and each sale.

**Risk.** As in DEC-8: 0.5% of the equity per trade, at most 10 positions, 15% in one stock, 100%
in all, no credit, no purchase after a day with a loss of 5%, the rule of 35%. The account is kept
in dollars, and the sizes are calculated at the rate of the day.

**Limits.** All in dollars, after the costs of shares and conversions. A version is kept only when
it meets every one in both periods.

| | 2010 to 2022 | 2023 to November 2026 |
|---|---|---|
| Profit factor | at least 1.20 | at least 1.20 |
| Average R | at least +0.10 | at least +0.10 |
| Maximum drawdown | at most 35% | at most 25% |
| Gain | above 0 | above 0 |
| Gain divided by maximum drawdown | above holding the BIST 100 with its dividends | the same |
| Closed trades | at least 450 | at least 120 |

**The end.** 2010 to 2022 has been seen, so it is only a filter. Of the versions that pass it, the
one with the highest gain divided by maximum drawdown sits the last exam, once. If none passes the
filter, the exam stays closed. If the version misses any limit of the exam, the BIST attempts end
for good.

**Outcome on 2026-12-27:** RETIRE ([evidence](docs/BIST_STRATEGY_TEST.md)). B1: profit factor 1.163,
drawdown 38.4%; B2: 1.097 and 40.2%. The exam stays closed, and the BIST attempts have ended.

- Why dollars and not interest in lira: the high lira interest of 2023 to 2026 would look like a
  success of the rules.
- Why the same rules: the first period has been seen, and other rules or more risk would only fit
  it.

### DEC-17 The panel first, automatic trading on hold

Decided on 2027-01-01.

**Automatic trading rests.** It is not given up: the maintainer wants to come back to it once the
panel works. [The checkpoint](docs/AUTO_TRADING_CHECKPOINT.md) holds where it stopped, the way
back and the prices that no strategy has seen yet. The strategy code, its tests and its data
stay. No strategy work starts before a new decision, and the results of DEC-1, DEC-11 and DEC-16
stand.

**The panel.** The tool gets a page for daily use. It shows facts and calculates. It never says
buy or sell, and it opens no position. Its parts:

1. **State of the market.** For SPY, the BIST 100, Bitcoin and the watchlist: the position
   against the 200-day average, the volatility (ATR in percent of the price) and the fall from
   the peak. It says whether a market is calm, trending or falling.
2. **Position size.** For a purchase that the maintainer plans: capital, entry price, distance to
   the stop (or 2 x ATR as a reference) and a risk share of 0.5% to 1% give the exact quantity,
   the largest loss, the weight of that one asset and the total risk of the portfolio.
3. **Portfolio.** The positions entered by hand and the watchlist, in local money and in dollars,
   with the largest fall, beside SPY and the BIST 100 with dividends over the same time.

**A message every day.** A short summary of the panel goes to the maintainer's phone.

- Why not follow U4 on new days: its yearly gain per drawdown stayed far behind SPY (0.28 against
  0.43), and bending DEC-11 would end the discipline of the tests.
- Why no machine learning now: where the basic effects vanish after costs, a model most likely
  learns noise.

### How the planning chat reads these decisions

The decisions leave some details to the reader. These readings are used in the issues; the
maintainer corrects them here if one is wrong.

- Round 1 runs after CHANGE and after RETIRE. After KEEP nothing has to be replaced, so the rounds
  are skipped.
- Each period of DEC-1 starts with the app's own $1,000. Profit factor is measured in dollars.
  "Before costs" means the same trades without their costs. Drawdown counts closed trades, as the
  scorecard does today.
- V5 and V6 need the number of trades that belongs to their candles. An order that is not filled
  is not a trade. Like in round 1, the later period is calculated only for a version that meets
  all limits in 2021 to 2024.
- The limit order of V5 and V6 stands at the closing price of the signal candle, for the 10 or
  15 minutes of DEC-2. It counts as filled only when the price trades beyond it.
- The first stop is calculated from the real entry price.
- An exit found in a closed candle is dated to the end of that candle, so the loss counts for the
  day on which it happened.
- DEC-4 compares after every reduction: cash, exposure and open risk. A skipped signal is not
  tried again on the same candle.
- A paper trade matches when pair, direction and signal candle are the same. The share is the
  number of matched trades divided by the larger of the two trade counts. The fill difference is
  the average distance, whether better or worse. R is compared before costs, because the paper
  account pays none.
- A paper run that has its sample but misses PASS is NOT PASSED. Its differences become bug
  issues, and a new run starts.

For DEC-8. The maintainer confirmed six of these readings on 2026-12-27: the exits of B4, the
drawdown, the best version, the failed exam, the purchase that lapses and day 1 of B3.

- B4 checks both of its exits only on rebalancing days: the first day of a run and every 10th
  trading day after it. In between only the stops act. A held stock that left the list of the day
  is ranked together with it.
- The maximum drawdown is measured on the equity at every close, open positions included, because
  the comparison with the BIST 100 needs the same measure for both.
- When no version meets KEEP in the first period, the best one is the one with the highest gain
  divided by maximum drawdown among those with enough trades.
- A version that passes the first period and fails the exam retires the strategy. Round 2 is only
  for a first round without a passing version.
- A purchase that lapses because of a gap is not replaced by the next stock. For B3 the day of the
  purchase is day 1. The loss of a day counts closed trades, as in the crypto account.
- The gap of 3% is measured from the last close after subtracting a dividend or a capital increase
  of that morning. The highest price since the purchase falls together with the stop.
- Locked at the lower limit means that a stock traded at one single price all day, below the close
  of the day before.
- A rights issue counts as if the rights were sold at their theoretical value and the money went
  into the share at once, without costs.
- For DEC-16: one dollar rate per trading day for everything on it, the one that the central bank
  announced on that afternoon. The account starts with the dollars that 100,000 TRY buy on the
  first day, without a cost. Net dividends are converted on their day, also at 0.25%. A filter
  without a passing version ends the BIST attempts too, because this was the last try.
- Holding the BIST 100 includes its dividends, because the strategy receives dividends too. So the
  comparison uses the return index of the exchange; the filter uses the price index.

For DEC-11. The readings of DEC-8 hold here too: rebalancing on the first day of a run and then
every 21st trading day, a held stock that left the index ranked together with its members, the
drawdown at every close with open positions, the best version for CHANGE, and the day of a
purchase as day 1.

- A spin-off counts like a rights issue: as if the received shares were sold at once and the
  money went back into the share, without costs. The indicators are adjusted for it, so that the
  fall of that morning is no signal.
- SPY is held from the first close of a period with its gross dividends, the stricter comparison.
  The yearly gain is the compound one.
- Tradable warrants that every holder receives count like a spin-off.
- When all shares of a company are changed one for one into those of a new one, a holder keeps
  the position and the stock its history (Baker Hughes in 2017, Praxair into Linde in 2018,
  Paramount in 2025). Cash paid on top counts as a dividend.
- Wrong single prices of the source are put right by the minutes of the day, by one rule for all
  stocks that was fixed before any version ran
  ([#259](https://github.com/erenkaracafd/trading-tool/issues/259)).
- There are no daily price limits, so nothing waits because a stock is locked at one.
- The data key belongs to a paper-only account that cannot hold money or send a real order. The
  program calls the data address only. Every credential that could trade stays out of the
  project.

For DEC-17:

- "Rising" means that the last close is above the average of the last 200 closes, "falling" that
  it is below. With fewer than 200 closes there is no such word.
- The volatility is ATR14 in percent of the close. It is called calm, normal or restless when it
  lies in the lower, middle or upper third of the values of the same instrument over the last
  year.
- The official source of the BIST 100 has closes only. There the volatility is the average size
  of the daily change over 14 days, and the panel says so.
- The peak is the highest close of the last 52 weeks.
- The position size is for purchases, without credit: never more than the capital can buy. Shares
  are whole. The risk share starts at 0.5%. Costs are left out, and the panel says so.
- The portfolio is compared by putting the money of each purchase into the index on the same day.
- The texts of the panel are in Turkish, because the maintainer uses it. The old dashboard stays
  as it is.
- The daily message passes through Telegram's servers, so it holds words and percentages only, no
  amount of money, no quantity and no price. It names the stocks of Borsa Istanbul without a
  price, because their only free source forbids automated collection.
- M11-8 to M11-22 were added by the planning chat on 2027-01-02, after the maintainer's word to
  develop the panel further. They show or copy figures that are there already. None of them is a
  signal, and none changes a calculation.

What follows from DEC-1 to DEC-4:

- **The counted run needs a computer that is always on.** Of 40 trades, only two may differ. In
  the estimate, nine hours off every night cost a quarter of the trades. This makes DEC-5 more
  urgent.
- **A 4H version needs patience.** At the smallest sample of 500 trades in six years, 40 paper
  trades take almost six months.
- **V6 can only inform.** It makes almost the same trades as V5 with a larger drawdown. In 18,000
  simulated runs it never passed when V5 failed, and if both pass, V5 wins.
- **The daily loss limit of 5% will hardly ever act.** At 0.5% risk it takes about ten full losses
  in one day.
- **The later period is not unseen for the current rules**, because the estimate in section 1
  covers 2024 to 2026. For V1 to V6 nothing has been calculated, on purpose.

### Open decisions

| ID | Kind | Question | Needed for | Suggestion from planning |
|----|------|----------|------------|--------------------------|
| DEC-5 | project | Where does the counted paper run live? | end of M3 | This PC for the trial. A small server for the counted run if this PC is switched off at night |
| DEC-6 | project | Which AI vendor and model, and what monthly budget? | M4-5 | Wait for a strategy that has passed its replay. Until then no signal is traded, and nobody can judge an answer about it |
| DEC-7 | financial | What exactly does the AI risk score mean, and on which scale? | M4-6 | - |
| DEC-9 | project | Which news source, and does its licence allow this use? | M6-3 | [The study](docs/NEWS_SOURCES.md) is there. First choice KAP, once its operator agrees in writing; second choice GDELT, free with a credit. No hurry: news help only a strategy that has passed |
| DEC-10 | project | May AI block entries in a paper experiment? | M9 | Only if M8 shows a benefit after AI costs |
| DEC-12 | project | Remove the unused Codex automation, stop tracking `trades.json`, delete merged branches? | backlog | Yes to all three, each as its own small step |
| DEC-13 | financial | Are the eight crypto pairs still the right ones? | The next crypto strategy, which DEC-14 puts off | Change pairs only between two runs, because the pairs belong to the rules of a run |

---

## 5. Rules for the implementation chat

These add to `CLAUDE.md` and the `/work-issue` skill.

1. One issue per chat. Start a new chat, run `/work-issue <number>`, stop at the draft pull
   request.
2. Read the issue, `CLAUDE.md` and the files the issue names. Do not read whole planning
   documents.
3. "Files" is a closed list. If another file is needed, stop and report it.
4. Never fill an open decision of section 4 with a guess.
5. If the change grows past the size in section 3, or a second behavior appears, stop and
   propose a split.
6. Every issue here follows the Phase 3+ testing policy in `AGENTS.md`: few tests, each for a
   real risk. New tests go into the file the issue names. Existing tests stay as they are,
   unless the issue names the test that changes.
7. Something else is wrong? Write it into the handoff for the planning chat. Do not fix it.
8. Never run a strategy, or a version of one, on real candles before its own issue, not even to
   try it out. A result cannot be unseen.
9. Paper trading only. Never stage `trades.json`.

---

## 6. Issues in detail: M0, M1 and M3

These milestones are described in full, because their rules are decided. M2 is an outline in
section 7: whether it happened depended on the result of M1.

**Validation** is the same for every issue: the new tests and the tests of the changed modules
while working, then the full suite once at the end. From M0-2 on, GitHub runs the full suite.
Section 3 gives the risk class that the testing policy asks for.

### M0-1 Runtime requirements file

**Goal.** Anyone can rebuild the environment in which the tests were measured.

**Today.** Runtime packages are listed in `CLAUDE.md` and `BUGS.md` without versions. The
project's `.venv` holds numpy 2.5.2, pandas 3.0.5, ccxt 4.5.73, requests 2.34.2,
streamlit 1.61.1, plotly 6.9.0, pytest 9.1.1 and pytest-cov 7.1.0.

**Do.**

- Add `requirements.txt` with the six runtime packages at these versions.
- Pin the two test packages in `requirements-dev.txt`.
- Point the setup command in `CLAUDE.md` and the dependency note in `BUGS.md` to the files.

**Files.** `requirements.txt` (new), `requirements-dev.txt`, `CLAUDE.md`, `BUGS.md`,
`ARCHITECTURE.md` (§8 tree), `PROJECT_STATUS.md`.

**Not in this issue.** Upgrades, `pyproject.toml`, hash-locked files.

**Done when.** A new temporary virtual environment, built only from the three requirements
files, passes the full suite with the same count as `main`.

### M0-2 Tests on every pull request

**Goal.** Every pull request carries its own full test result. The implementation chat can
then run focused tests and leave the full suite to GitHub.

**Do.**

- Add a workflow that runs `python -m pytest -q` for pull requests to `main` and pushes to
  `main`: `windows-latest`, Python 3.13, the three requirements files, read-only permissions,
  no secrets.
- State in the testing policy and in the `/work-issue` skill that the green run on `main` counts
  as the baseline before editing, and a green run on the pull request's head commit as the
  full-suite evidence afterwards.

**Files.** `.github/workflows/tests.yml` (new), `AGENTS.md`,
`.claude/skills/work-issue/SKILL.md`, `CLAUDE.md`, `PROJECT_STATUS.md`.

**Not in this issue.** Linters, coverage limits, other operating systems, scheduled runs.

**Done when.** The run on this pull request is green, and its number of passed tests equals a
local run on the same commit.

**Stop and report if** a test passes locally but fails on GitHub for a reason other than plain
runner setup, such as a missing git identity.

### M1-1 Simulated clock and in-memory state

**Goal.** The paper-trading path can run at a simulated time and without touching the disk.
Normal use does not change.

**Today.** `TradeExecutor` reads the real time for entry times, trade times, the daily baseline
and today's realized result. `DecisionEngine.plan_decisions` accepts `now`, but
`evaluate_and_trade_all` does not pass it. Loading, saving and locking always use
`storage_path`.

**Do.**

- `TradeExecutor(..., clock=None)`: a function that returns an aware UTC time. The default is
  the real time, looked up at call time so that existing test patches keep working. The name
  of a corrupt-file backup keeps using the real time.
- `storage_path=None` means in memory: no load, no save, no lock file, no audit file.
- `evaluate_and_trade_all` passes the executor's time to `plan_decisions`.

**Files.** `trade_tool/execution.py`, `trade_tool/pipeline.py`,
`tests/test_simulated_clock.py` (new), `PROJECT_STATUS.md`.

**Not in this issue.** Trading rules, `trade_tool/decision/engine.py`, file formats, CLI,
dashboard.

**Done when.**

- All existing tests pass unchanged.
- With a fixed clock, entry time, trade times, baseline day, today's realized result and plan
  time all come from it.
- The trailing stop moves correctly for a position opened at a simulated past time.
- With `storage_path=None`, a full open, trail and close cycle creates no file.

### M1-2 Candle history store

**Goal.** Complete, checkable candle history for the eight pairs on the local disk.

**Today.** `DataFetcher.fetch_ohlcv` returns only the newest candles, at most 1,000. Binance has
BTC and ETH from August 2017; the youngest pair, AVAX, starts on 2020-09-22. A trial download of
27,720 hourly candles per pair had no gaps.

**Do.**

- `providers/ccxt_history.py`: fetch closed candles page by page, 1,000 per request, with a
  fixed number of retries.
- `history.py`: one CSV per pair and timeframe under `storage/history/` (already ignored by
  git). Two timeframes, 1H and 4H, because V1 and V4 of DEC-1 use 4H candles. Later runs add only
  missing candles. A manifest records first and last candle, count, gaps and SHA-256.
- A loader that returns a date range with the same columns and UTC index as
  `DataFetcher.fetch_ohlcv`.
- A command: `python -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h`.
- Refuse a file with a wrong hash, a wrong order or impossible prices. Never repair data silently.

**Files.** `trade_tool/market_data/history.py` (new),
`trade_tool/market_data/providers/ccxt_history.py` (new), `tests/test_candle_history.py` (new),
`ARCHITECTURE.md` (§8 tree), `CLAUDE.md` (command list), `PROJECT_STATUS.md`.

**Not in this issue.** `DataFetcher`, `CcxtCryptoProvider`, `MarketDataService`, stocks.

**Done when.**

- Offline tests with a fake exchange cover paging, resuming, the retry limit, the unfinished
  last candle, a gap and a damaged file.
- One live run for all eight pairs from 2020-10-01 works in both timeframes. The manifests are in
  the pull request text; the data is not committed.

### M1-3 Entry at the live price, for ten minutes

**Goal.** An entry is booked at a price that was really available (DEC-2).

**Today.** An entry is booked at the closing price of the signal candle, even when it was blocked
at first and became possible only up to an hour later. In the estimate, 3% of the entries came
late like this.

**Do.**

- `TrendBreakoutConfig` gets `max_entry_delay_minutes = 10`.
- Every entry uses the live price of the current cycle for its size, its first stop and its
  recorded price.
- When `evaluate_and_trade_all` gets the strategy settings (`trailing_stop`), it blocks an entry
  whose signal candle closed more than ten minutes ago by the executor's clock, whatever held it
  back before: reason `BLOCK_STALE_SIGNAL`, outcome `BLOCKED_STALE`, not tried again on this
  candle.
- Without these settings there is no time limit, as today, because existing tests use old dates.

**Files.** `trade_tool/config.py`, `trade_tool/decision/engine.py`, `trade_tool/pipeline.py`,
`tests/test_entry_window.py` (new), `tests/test_simulated_clock.py` (two entry times),
`BUGS.md` (D3), `PROJECT_STATUS.md`.

**Not in this issue.** `evaluate_and_trade_symbol`, which the app does not call. Exits. The
15 minutes for 4H candles (M2-4).

**Done when.**

- An entry in the first cycle, and one that becomes possible after five minutes, are booked at the
  live price of their cycle, with the first stop two ATR14 away from it.
- After eleven minutes the entry is refused, the audit shows the reason, and the next candle can
  open a trade again.
- All other existing tests pass unchanged. Two M1-1 tests in `tests/test_simulated_clock.py` open
  their entry 30 minutes after the signal candle closed. They open it after five minutes instead
  and keep every check. A draft passed the other 2,526 tests on 2026-12-26.

### M1-4 Stops on closed candles

**Goal.** A stop that was reached while nobody looked is found and booked (DEC-2).

**Today.** A stop is compared only with the price at the moment of a cycle. What happened between
two cycles, or while the app was off, is never seen. After a break the trailing stop moves once,
from all candles together, instead of candle by candle.

**Do.**

- At the start of a cycle, go through the closed candles after the pair's last processed candle,
  oldest first. Opened beyond the stop: close at the opening price. Reached the stop: close at the
  stop price. Otherwise move the trailing stop with this candle and take the next one. Exits of
  several pairs are booked in the order of time, because the scorecard counts trades in the order
  of booking.
- The candle in which a position was opened counts as a whole, as it does in the replay. Its
  opening price is older than the position, so a stop reached in this candle closes at the stop
  price.
- Date the exit to the last second of that candle, so that a stop reached in the 23:00 candle
  counts for that day. `close_position` gets an optional time for this.
- Check every candle exactly once. Save the moved stop and the last processed candle of a held
  pair together, under the ledger lock. Otherwise, after a crash, a candle could be compared with
  a stop that it moved itself.
- With the strategy settings, only this check moves the last processed candle of a held pair.
  Today every cycle moves it, and a cycle on another timeframe (the dashboard offers four) or with
  older data sets it back.
- A signal on the last closed candle can still open a trade in the same cycle, as it can today
  after a stop inside that candle.
- Run it only with the strategy settings and on their timeframe, like the trailing stop today.
- The exit has its own note in the trade list and appears in the output of the cycle. The audit
  format stays as it is: the exit happens before the planning snapshot, like a moved trailing stop
  today.
- The app loads 1,000 candles, about 40 days. After a longer break, start with the oldest one and
  print a warning.

**Files.** `trade_tool/execution.py`, `trade_tool/stops.py`, `trade_tool/pipeline.py`,
`tests/test_closed_candle_stops.py` (new), `tests/test_simulated_clock.py` (one candle),
`PROJECT_STATUS.md`.

**Not in this issue.** Take-profit prices (off by default), positions with percentage stops,
other timeframes.

**Done when.**

- For LONG and SHORT, a touch, a gap and a miss give the results calculated by hand.
- A break of several hours gives the same exit price and stop as a run without a break, and the
  same exit time for a stop reached inside a candle. A draft gave the calculated result for 150 of
  150 random positions.
- A cycle on another timeframe, or with older data, changes nothing in between.
- A stop reached yesterday does not count for today's loss limit.
- A second cycle on the same candles changes nothing.
- All other existing tests pass unchanged. One M1-1 test in `tests/test_simulated_clock.py` adds a
  closed candle that lies below the trailed stop. That candle gets prices above the stop. A draft
  passed the other 2,538 tests on 2026-12-26.

### M1-5 Position size

**Goal.** An entry risks 0.5% of the account (DEC-1), and none opens with less than 35% of that
(DEC-4).

**Today.** The default in `RiskConfig` is 1%, and the CLI and the dashboard take it from there.
When cash or a portfolio limit is short, a position is made smaller without a lower end.
`RiskConfig` refuses to load a record in which a key is missing, so a new required value would
break older audit records.

**Do.**

- Change the default of `max_risk_per_trade_pct` from 1.0 to 0.5. Older records keep the value
  that is stored in them.
- `RiskConfig` gets an optional `min_planned_risk_share`: off by default, written into a record
  only when it is set, and read as off when a record does not have it. Older records then replay
  with the rules they were made under.
- After all reductions, block the entry when its risk is below this share of
  `max_risk_per_trade_pct`: new reason `BLOCK_RISK_BELOW_MINIMUM`, not tried again on this candle.
- One constant with the value 0.35 in `trade_tool/config.py`. The CLI and the dashboard switch the
  rule on with it.

**Files.** `trade_tool/risk/config.py`, `trade_tool/risk/models.py`,
`trade_tool/risk/portfolio.py`, `trade_tool/config.py`, `trade_tool/cli.py`,
`trade_tool/streamlit_app.py`, `tests/test_minimum_risk.py` (new), the five test files named
below, `PROJECT_STATUS.md`.

**Existing tests.** DEC-1 changes a tested default. Seven tests are updated, no other one:

- They check the default and now expect 0.5: `test_default_valid_config` in `tests/test_risk.py`,
  `test_defaults_match_risk_config` in `tests/test_phase_2d_final_acceptance.py`, and
  `test_original_object_mutation_does_not_affect_snapshot` in `tests/test_decision_hardening.py`.
- They only calculate with it, so they set 1.0 themselves and keep their numbers:
  `test_evaluate_entry_equity_integer_shares_quantization` in `tests/test_risk.py`,
  `test_default_engine_funds_crypto_notional_with_margin_leverage` and
  `test_freshest_breakout_gets_capacity_first` in `tests/test_phase1_trend_breakout.py`, and
  `test_an_entry_is_booked_at_the_live_price` in `tests/test_entry_window.py`.

**Not in this issue.** New flags or input fields, other limits, the order of competing entries.

**Done when.**

- Without flags, the CLI and the dashboard size an entry with 0.5% risk.
- An entry just below 35% of the planned risk is blocked and one at 35% is allowed, for missing
  cash, for the exposure limit and for the limit on open risk.
- A record from before this change loads and replays to the same plan.
- With the seven updates above, all existing tests pass. A draft passed the full suite on
  2026-12-26.

### M1-6 Replay runner

**Goal.** Replay the app's own crypto path over stored candles and get the trades it would have
made.

**Today.** `replay_decision_snapshot` repeats one planning step; nothing replays a period. The
live scan calculates its indicators from the last 1,000 candles. Calculating them once over the
full history is much faster and gives the same signals, except for the BTC regime: its EMA400 has
not settled after 1,000 candles, so its label changes some hours earlier or later. From 2021 to
2024 this alone changes 43 of the app's 3,024 trades, and in three periods of ten days around such
changes 9 of 63.

**Do.**

- New package `trade_tool/replay/` with `runner.py`. It calls `compute_btc_regime`,
  `compute_trend_breakout_signals` and `evaluate_and_trade_all` with a real `RiskEngine` and a
  `TradeExecutor` from M1-1. It contains no trading rule of its own.
- One step per candle, right after it closes: the clock shows the opening time of the next candle,
  and the live price is its opening price. The step belongs to the run when this time lies in the
  period, whose end is not part of it. A stop reached inside a candle is found by the app's own
  rule from M1-4. In a planning check over two quarters, this gave exactly the same 277 trades as
  a version that also simulated the moment inside the candle.
- Calculate the signals once over the full history, but take the BTC regime of each candle from
  the last 1,000 candles at that moment, as the live scan does.
- Each frame holds the last 1,000 candles, as in the app, and of the unfinished candle only its
  opening price: high, low and close are set to it, and it carries no indicator and no signal.
- Inputs: period, pairs, timeframe, strategy and risk settings, cost per fill, starting cash. The
  defaults are the app's own values. They include the 35% rule of DEC-4, which a plain
  `RiskConfig` leaves off.
- One continuous account from start to end. Take both costs of a trade from the account the moment
  it closes, before anything else is opened, so that the next positions are sized from the money
  that is left. Taken with the entry, or only after the cycle, they can push the free cash below
  zero, which the risk engine refuses.
- Return everything the report needs, because M1-7 does not change the runner: each closed trade
  with pair, side, amount, times and prices of entry and exit, first stop and cost; the positions
  still open at the end; how many entries DEC-4 skipped; the cash at the start and at the end; the
  settings; and one SHA-256 over the candles of the run as their fingerprint.

**Files.** `trade_tool/replay/__init__.py` (new), `trade_tool/replay/runner.py` (new),
`tests/test_replay_runner.py` (new), `ARCHITECTURE.md` (§8 tree), `PROJECT_STATUS.md`.

**Not in this issue.** Changes to signal, risk, decision, execution or pipeline code, reports, the
versions of DEC-1, a run on candles of 2025 or later (the first one is M1-8).

**Done when.**

- One LONG and one SHORT, calculated by hand, match through entry, trailing stop, exit and cost.
- Cutting the data after a moment changes no trade that closed before it.
- Two runs on the same input give the same trades, and a run writes no file.
- In a sample of at least 1,000 hours, the entry signals equal those the live scan calculates
  from its last 1,000 candles. The pull request lists every difference.
- Four years for eight pairs finish in under 15 minutes. A draft needed about five minutes on
  2026-12-26.

**Hint.** Each step only needs the symbols that are held or have an entry on the closed candle.
The others would only get their candle marker advanced. A held symbol must be part of every step,
because M1-4 reads its last processed candle. The executor prints every trade and every moved
stop. Keep that out of the terminal. The signal functions have their own tests. A trade calculated
by hand can replace them with a prepared frame.

The clock has to return aware UTC times. The executor does not refuse others, and a naive
time can put the daily baseline and today's realized result on different days.

### M1-7 Replay report

**Goal.** One command turns a replay into a report that a person can judge.

**Do.**

- `python -m trade_tool.replay --from 2021-01-01 --to 2024-12-31` prints a summary and writes one
  Markdown and one JSON file under `storage/replay/`, named after the period. Both dates are UTC
  days, and the last one belongs to the run. The JSON also holds the list of trades.
- The figures of DEC-1 come first: closed trades, profit factor and average R before and after
  costs, maximum drawdown. Those with a KEEP limit are marked as met or missed, the number of
  trades only when the run is one of the two periods of DEC-1. A figure exactly on its limit meets
  it, despite rounding in the calculation.
- `--evidence` runs both periods of DEC-1, the later one up to the end of the last full month,
  prints KEEP, CHANGE or RETIRE and writes both results and the outcome into one Markdown and one
  JSON file. The limits stand in one place in `report.py`, with both sets of trade numbers, for 1H
  and for 4H candles.
- Below that, without effect on the result: the standard error of the average R; the profit factor
  in R; tables by year, quarter, side and pair; trades per month; positions still open at the end;
  entries skipped by DEC-4; the same trades at half and at double cost; the funding estimate of
  DEC-1; and how often a window of 40 trades would break the limits of DEC-3 for drawdown or for
  losses in a row.
- The header names commit, settings, period and candle fingerprint, and says so when files under
  `trade_tool/` differ from the commit.
- How the figures are counted: a trade belongs to the year and quarter of its exit. Its R is its
  result divided by the amount times the distance from entry to first stop. Drawdown compares the
  account after each closed trade with its highest value so far, the starting cash included. The
  standard error is the standard deviation with n - 1, divided by the square root of n. A month
  has 365.25 / 12 days. The figures below the first ones are after costs. Funding is counted on
  amount times entry price for the time held, as a sum in dollars and as an average in R. A window
  is any 40 trades that closed one after the other, and its drawdown starts from the account
  before the first of them.

**Files.** `trade_tool/replay/report.py` (new), `trade_tool/replay/__main__.py` (new),
`tests/test_replay_report.py` (new), `CLAUDE.md` (command list), `ARCHITECTURE.md` (§8 tree),
`PROJECT_STATUS.md`.

**Not in this issue.** Dashboard, charts, `trade_tool/reporting.py`, a run of `--evidence` or of
any candle from 2025 on with real data (M1-8).

**Done when.**

- For a small fixed list of trades, every figure matches a value calculated by hand.
- Tests cover KEEP, CHANGE and RETIRE, a figure exactly on a limit, and a sample that is too
  small.
- A real run over one year works.

**Hint.** In dollars, a shrinking account gives late trades less weight. In the estimate for 2025
to now, the same trades have a profit factor of 0.85 in dollars and 0.92 in R. DEC-1 uses dollars.

### M1-8 Evidence report for the current rules

**Goal.** KEEP, CHANGE or RETIRE for the current rules, in a form that others can check.

**Do.**

- The stored candles have to start on 2020-10-01 and reach the end of the last full month. The
  fingerprint covers every candle that a run gets, also those before the period.
- First check the tool against the estimate in section 1, on one account: call the runner of M1-6
  for 2024 with the old settings, 1% risk and no smallest position. Differences are expected,
  because an entry is now refused later than ten minutes after the close, entries use the live
  price, a stop that the opening price has jumped over fills there, the BTC regime comes from the
  last 1,000 candles, and the costs leave the account when a trade closes. Explain a profit factor
  that differs by more than 0.05 before the next step.
- Run `--evidence` with the app's own rules, including M1-3 to M1-5. From this first run on, no
  limit in DEC-1 changes any more.
- Write `docs/CRYPTO_1H_REPLAY_EVIDENCE.md`: command, commit, fingerprint, both results, the check
  of the tool, the limits of the method, the outcome under DEC-1 and what follows from it. The
  limits of the method include: the way of the price inside a candle is unknown, there is no
  slippage beyond the cost, funding is only estimated, the app is taken to run all the time, the
  eight pairs are those of today, and the limits of DEC-1 were set after the estimate for 2024 to
  2026 was known.
- After the official run, repeat the check of the tool for 2025-01-01 to 2026-12-25, the later
  part of the estimate.

**Files.** `docs/CRYPTO_1H_REPLAY_EVIDENCE.md` (new), `PROJECT_STATUS.md`.

**Not in this issue.** Changing or tuning a rule, running V1 to V6, trading advice.

**Done when.** Someone else can repeat the run from the document and get the same numbers.

### M3-1 State folder

**Goal.** A paper run keeps its ledger outside the code folder.

**Today.** `trades.json` is relative to the working directory and also tracked by git, so a
paper run and development share one file.

**Do.**

- Environment variable `TRADE_TOOL_STATE_DIR`: when set, `trades.json`, its lock file and
  `decision_audit.jsonl` live in that folder, for the CLI and the dashboard. When not set,
  everything stays as it is today.
- A folder that does not exist stops the app with a clear message before the first scan.
- The test suite removes the variable before it imports the app, so tests never touch a real
  run.

**Files.** `trade_tool/config.py`, `trade_tool/cli.py`, `trade_tool/streamlit_app.py`,
`tests/conftest.py`, `tests/test_state_folder.py` (new), `CLAUDE.md`, `PROJECT_STATUS.md`.

**Not in this issue.** File formats, `watchlist.json`, the tracked `trades.json`.

**Done when.** With the variable set, an open and close cycle through the CLI path writes only
inside that folder. Without it, all existing tests pass unchanged.

### M3-2 Run file with fixed rules

**Goal.** A counted run has the same rules from start to end.

**Today.** Risk flags and dashboard inputs can change the rules at any time, and no record says
under which rules a trade was made.

**Do.**

- `app.py --start-run` writes `run.json` into the state folder: run ID, start time, commit,
  pairs, timeframe, strategy and risk parameters, scorecard criteria, and one fingerprint of
  the parameters. It needs a state folder, an empty ledger, and a checkout in which no tracked
  file except `trades.json` is changed. It never overwrites a run.
- If `run.json` exists, the loop compares its own parameters and commit at startup. If one
  differs, it names the difference and does not start.
- `--report` shows the run above the scorecard.

**Files.** `trade_tool/paper_run.py` (new), `trade_tool/cli.py`, `trade_tool/display.py`,
`tests/test_paper_run.py` (new), `ARCHITECTURE.md` (§8 tree), `CLAUDE.md`,
`PROJECT_STATUS.md`.

**Not in this issue.** The `trades.json` format, the dashboard (M3-3), execution code.

**Done when.** Tests cover a normal start, a refused second start, a refused non-empty ledger, a
changed flag and a changed commit that are named, an unchanged setup that is accepted, and the
run in the report.

### M3-3 Dashboard observer mode

**Goal.** Opening the dashboard cannot change a counted run.

**Today.** Every refresh trades on the same ledger with the sidebar's values. Choosing another
timeframe overwrites the candle markers that prevent a second entry on the same candle
(reproduced on 2026-12-25). One click on the reset button wipes everything.

**Do.**

- If `run.json` exists, the dashboard only shows the run: no trading call, no stop update, no
  write to the ledger, no reset button, disabled risk inputs, and a visible line with the run
  ID. The decision table is not shown, because only the loop makes plans.
- Without a run it works as today, except that a reset needs a click on a second, separate
  button. A checkbox would break `test_reset_button_triggers_reset`, which stays unchanged.

**Files.** `trade_tool/streamlit_app.py`, `tests/test_dashboard_observer.py` (new),
`PROJECT_STATUS.md`.

**Not in this issue.** New charts, layout changes, the equity section.

**Done when.** With a run, a refresh with changed sidebar values leaves the ledger identical,
byte for byte. Without a run, all existing dashboard tests pass unchanged.

### M3-4 Ledger safety

**Goal.** A reset or a blocked file never loses a trade record.

**Today.** `reset()` overwrites the ledger. On Windows a save fails while another program has the
file open. The app prints a warning and goes on, and the record reaches the disk only with the
next save (reproduced on 2026-12-25). `evaluate_and_trade_all` saves the last processed candle
without the ledger lock and without reading the file again, so with two processes on one ledger it
can overwrite what the other one has just written.

**Do.**

- `reset()` first copies an existing ledger to `trades.<UTC time>.archive.json` in the same
  folder, and does not reset if the copy fails.
- `_save()` repeats a blocked replace for a short, fixed time before it gives the existing
  warning.
- The last processed candle is saved under the ledger lock, after the file has been read again,
  like every other change.

**Files.** `trade_tool/execution.py`, `trade_tool/pipeline.py`, `tests/test_ledger_safety.py`
(new), `.gitignore`, `BUGS.md`, `PROJECT_STATUS.md`.

**Not in this issue.** The ledger format, SQLite.

**Done when.** Tests cover the archived content, a failed archive, a save that works after a short
block, a save that stays blocked, and a trade of a second process that a cycle no longer
overwrites.

### M3-5 Coverage report

**Goal.** Know for which hours the app was really running.

**Today.** Each cycle with market data adds one line with its UTC time to
`decision_audit.jsonl`: about 1.6 KB, so about 2 MB a day.

**Do.**

- Read only the times, line by line, for the period of the run. Report the hours with a cycle
  within five minutes of the candle close, the hours with any cycle, and the longest break.
- Show it in `--report` next to the scorecard.

**Files.** `trade_tool/paper_run.py`, `trade_tool/cli.py`, `trade_tool/display.py`,
`tests/test_paper_run.py`, `PROJECT_STATUS.md`.

**Not in this issue.** A new log file, alerts, the dashboard.

**Done when.** An audit file with known breaks gives exactly the expected figures. A damaged
line is counted and reported and does not stop the report.

### M3-6 Give up quickly when Binance does not answer

**Goal.** A cycle ends quickly when the exchange cannot be reached.

**Today.** Each pair waits for its own timeout, one after another. In a check on 2026-12-25,
while Binance did not answer, the dashboard had not finished loading after 55 seconds.

**Do.** In the scan through `MarketDataService`, after two `NetworkError` failures in a row, mark
the remaining pairs as failed for this cycle without calling the exchange again. Their stops are
checked again in the next cycle, 60 seconds later. A single failure changes nothing.

**Files.** `trade_tool/pipeline.py`, `tests/test_scan_fail_fast.py` (new), `PROJECT_STATUS.md`.

**Not in this issue.** Threads, extra retries, `DataFetcher`.

**Done when.** With a fake service, two failures in a row stop further calls and every remaining
pair has an error text. With one failure between two successes, all pairs are tried.

### M3-7 Paper run criteria

**Goal.** The scorecard uses the paper rules of DEC-3.

**Today.** `Phase1Criteria` asks for 60 trades and a profit factor of 1.15, and stops after
14 losses in a row. Under DEC-3, PASS depends on the comparison with the replay, which the
scorecard cannot see.

**Do.**

- New values: 30 days, 40 closed trades, 22% drawdown, 20 losses in a row. Profit factor and
  average R are still shown, but no longer decide anything. The description of `Phase1Criteria`
  names 0.5% risk per trade instead of 1%.
- From the ledger alone, the scorecard says EMERGENCY STOP, INSUFFICIENT SAMPLE or, new,
  READY TO COMPARE. PASS and NOT PASSED come only from M3-9.
- The days count from the start in `run.json`, or from the first trade when there is no run.

**Files.** `trade_tool/reporting.py`, `trade_tool/display.py`, `trade_tool/streamlit_app.py`,
`tests/test_phase1_trend_breakout.py`, `PROJECT_STATUS.md`.

**Existing tests.** DEC-3 replaces a tested rule: `test_scorecard_verdicts` is rewritten for the
new limits, and `test_scorecard_metrics` may change in its verdict line. No other existing test
changes.

**Not in this issue.** The comparison itself, stopping the loop automatically.

**Done when.** Tests cover 39 trades, 29 days, 21 losses in a row, a drawdown just above 22%, and
a full sample that asks for the comparison.

### M3-8 Paper run guide

**Goal.** The maintainer can start, check and end a run without help.

**Do.** Write `docs/PAPER_RUN_GUIDE.md`: a separate worktree at a fixed commit, the state
folder, `--start-run`, the loop as a Windows scheduled task that restarts after a failure, power
settings, the log file, reading the coverage, comparing with the replay once a week, ending and
archiving a run. State two rules: code and settings of a run do not change, and the computer of a
counted run is always on.

**Files.** `docs/PAPER_RUN_GUIDE.md` (new), `CLAUDE.md`, `PROJECT_STATUS.md`.

**Not in this issue.** Servers, containers, notifications.

**Done when.** The maintainer has started the 7-day trial run with the guide alone.

### M3-9 Compare a paper run with its replay

**Goal.** Show whether the live app does what the replay says, and give the verdict of DEC-3.

**Do.**

- `python -m trade_tool.replay --compare <state folder>` replays the period of the run with the
  settings of the run, but without costs, because the paper account pays none.
- List the trades as matched, missing or extra, with their differences in time and price.
- Calculate the figures of DEC-3: share of matches, average fill difference, drawdown, longest
  losing streak, and the average R of the last 20 closed trades against the replay's trades of
  the same period.
- Count the errors. Accounting error: the cash recalculated from the trade list differs from the
  stored cash. Stop error: a closed candle reached a position's stop and the position stayed open.
- Print PASS, NOT PASSED, EMERGENCY STOP or INSUFFICIENT SAMPLE.
- Run it on the trial run and record the result in `docs/PAPER_RUN_TRIAL.md`. A break in
  coverage or the 60-second polling explains a difference, or it becomes a bug issue.

**Files.** `trade_tool/replay/compare.py` (new), `trade_tool/replay/__main__.py`,
`tests/test_replay_compare.py` (new), `docs/PAPER_RUN_TRIAL.md` (new), `CLAUDE.md` (command
list), `PROJECT_STATUS.md`.

**Not in this issue.** Fixing the differences, changing rules.

**Done when.** Tests with a small ledger cover a matched, a missing and an extra trade, one error
of each kind and each verdict, and the trial result is recorded.

---

## 7. Outlines: M2 and M4 to M11

### M2 Strategy rounds

Followed M1-8, because the current rules did not reach KEEP. The rules are fixed in DEC-1; this
milestone only carries them out. The rounds are over, and DEC-1 holds their outcome.

| ID | Issue | Content |
|----|-------|---------|
| M2-1 | Versions as data | The replay knows V1 to V4 as data, and `--round-1` carries out round 1 without any further choice. V1, V2 and V4 only change existing settings. V3 needs two new entry conditions, optional and off by default. The app itself does not change |
| M2-2 | Round 1 | V1 to V4 on 2021 to 2024, then the best one on the later period once, if it meets all limits so far. All results go into `docs/CRYPTO_STRATEGY_ROUNDS.md`, bad ones too. Outcome on 2026-12-27: NOT KEEP. V4 meets all limits in 2021 to 2024 and misses two in the later period, so round 2 followed |
| M2-3 | Round 2 | Two issues: limit orders and the command ([#192](https://github.com/erenkaracafd/trading-tool/issues/192)), then the official run ([#196](https://github.com/erenkaracafd/trading-tool/issues/196)). It uses 1-minute candles of the first 15 minutes after each signal, to see whether the limit order was filled. V6 is calculated for information. Outcome on 2026-12-27: NOT KEEP. V5 and V6 meet all limits in 2021 to 2024 and miss two in the later period, so the strategy is retired |
| M2-4 | Switch entries off | [#202](https://github.com/erenkaracafd/trading-tool/issues/202). Done. The app opens no new crypto positions (`CRYPTO_ENTRIES_ENABLED` in `config.py`). Signals are still shown and recorded, and open positions run until their stop. The other way, a passing version as the app's rule set, was not needed |

- The first stop stays between 0.5% and 8% of the price. With 4H candles the upper limit will
  apply more often, so the reports show how often it does.
- The versions were written after the results of 2024 to 2026 were known. Only the counted run
  tests a rule on really new data.
- The strategy is retired, but M1 keeps its value: the BIST strategy goes through the same replay.

### M4 AI shadow

Parent: [#133](https://github.com/erenkaracafd/trading-tool/issues/133).

| ID | Issue | Content |
|----|-------|---------|
| M4-1 | Shadow service | Done ([#147](https://github.com/erenkaracafd/trading-tool/issues/147)). `trade_tool/ai/service.py` asks one provider about a finished decision and checks the answer. It is off by default |
| M4-2 | AI audit store | Done ([#199](https://github.com/erenkaracafd/trading-tool/issues/199)). `trade_tool/ai/audit.py` appends one line per call to `ai_audit.jsonl` in the state folder: fingerprints, answer or error, latency, attempts, usage. No secrets. Separate from `decision_audit.jsonl` |
| M4-3 | Loop integration with the mock | Done ([#206](https://github.com/erenkaracafd/trading-tool/issues/206)). `--ai-mode disabled` (default) or `shadow` for the scan of the command line and its loop. After the trades are saved and printed, the mock is asked about each cycle with an entry signal. A failure leaves an audit record and nothing else |
| M4-4 | Phase 3A closeout | Done. Every point of the acceptance list of [#133](https://github.com/erenkaracafd/trading-tool/issues/133) is met; the evidence is in a comment there |
| M4-5 | First vendor adapter | Needs DEC-6 and a strategy that has passed its replay. Two points are left for it. A provider that hangs is not interrupted yet, so the network client needs a hard deadline. With entries on, a signal that is refused for a reason that can pass (no free place, old data, sentiment) is asked about at every scan of its candle, which costs money |
| M4-6 | Shadow risk score | Needs DEC-7. Left open by PR #150 |

A model already knows the past, so M8 can judge it only on decisions made after its training
cutoff. Recording should start early for that reason. The code of a counted run does not change,
so once M4-5 is merged, a new run with the same rules replaces the counted run and records AI
answers from its first hour.

### M5 BIST daily

The rules are in DEC-8, the data in DEC-15, the result in [the
evidence](docs/BIST_STRATEGY_TEST.md).

| ID | Issue | Content |
|----|-------|---------|
| M5-1 | BIST analysis without a key | Done on the command line ([#195](https://github.com/erenkaracafd/trading-tool/issues/195), `--equity-provider yahoo`) and on the dashboard ([#207](https://github.com/erenkaracafd/trading-tool/issues/207), "Stock prices from"). Yahoo has no search, so exact codes are entered |
| M5-2 | BIST data check | Done ([#208](https://github.com/erenkaracafd/trading-tool/issues/208)). [The document](docs/BIST_DATA_CHECK.md) covers the 100 stocks of BIST 100: 66 can be used from 2013, 26 from their later first row, 8 only from their last jump in the price level (none of them in BIST 30). Opening prices before 2016 look different from those since. One source only; capital increases within the daily price limit stay invisible, and dividends are not in the prices. The second part ([#222](https://github.com/erenkaracafd/trading-tool/issues/222)) covers all 611 listed stocks and shows what today's list does to an average |
| M5-3 | XIST calendar | Done ([#203](https://github.com/erenkaracafd/trading-tool/issues/203)). Every holiday, half day and exceptional closure of Borsa Istanbul from 2013 to 2027 with its official source, in `trade_tool/market_data/calendars/xist.csv` |
| M5-4 | Daily stock engine | [#226](https://github.com/erenkaracafd/trading-tool/issues/226). Decision at the close, fill at the next opening; gaps, the daily price limit, dividends and capital increases. "Close equals next open" holds for crypto, not for stocks. The paper account can use the same code later |
| M5-5 | Separate TRY account | Part of [#226](https://github.com/erenkaracafd/trading-tool/issues/226): own cash, whole shares and costs, never mixed with the USDT ledger |
| M5-6 | Rules of DEC-8 | [#227](https://github.com/erenkaracafd/trading-tool/issues/227). B1 to B6 as data, the 30 stocks of each day, the ranking of B4. Nothing later than the close of the day is used |
| M5-9 | Official files | Done. [#231](https://github.com/erenkaracafd/trading-tool/issues/231): all 227 months from January 2008 to November 2026 are read and checked. [#242](https://github.com/erenkaracafd/trading-tool/issues/242): capital increases, dividends, index values and dollar rate, 282 stocks over 4,747 trading days ([document](docs/BIST_OFFICIAL_DATA.md)). A day may be judged only by what was known on it: the day kinds "thin" and "doubtful" of `stock_history.py` look at later days and must not be used there |
| M5-7 | Judgement and evidence report | Done. [#235](https://github.com/erenkaracafd/trading-tool/issues/235): figures and limits. [#239](https://github.com/erenkaracafd/trading-tool/issues/239): `python -m trade_tool.stocks`. Official round 1 on 2026-12-27: RETIRE ([evidence](docs/BIST_STRATEGY_TEST.md)) |
| M5-10 | Last round in dollars | Done. [#245](https://github.com/erenkaracafd/trading-tool/issues/245): the engine keeps its account in lira or dollars. Official last round on 2026-12-27: RETIRE ([evidence](docs/BIST_STRATEGY_TEST.md)) |
| M5-8 | BIST paper trading | Closed: no BIST version has passed. Stocks stay analysis-only |

### M6 to M10

| Milestone | Issues | Needs |
|-----------|--------|-------|
| M6 News | M6-1 news record, provider contract and offline fake: done ([#223](https://github.com/erenkaracafd/trading-tool/issues/223)). M6-2 source study: done ([#224](https://github.com/erenkaracafd/trading-tool/issues/224)). M6-3 first adapter and local news store. M6-4 news analyst in shadow. M6-5 comparison with the keyword score and the price reaction | M4-3, M5-1, DEC-9 |
| M7 AI analysts | M7-1 market analyst in shadow, only for candidates the rules already found. M7-2 agreement report against the baseline. M7-3 post-trade reviewer for closed paper trades | M4-5, M6-4 |
| M8 Comparison | M8-1 data set that links shadow answers to results, only after the model's training cutoff. M8-2 comparison report: wrong vetoes, wrong approvals, calibration, AI cost. M8-3 evidence report | M7, enough shadow records |
| M9 Veto test | M9-1 safety review of the `VETO_ONLY` mode. M9-2 the mode itself: off by default, no AI answer means no entry. M9-3 paper experiment and comparison | M8, DEC-10 |
| M10 US stocks | Ended on 2026-12-30: U4 passed round 1 and failed the last exam ([evidence](docs/US_STRATEGY_TEST.md)). M10-5, paper trading, is dropped | M5, DEC-11 |

### M11 Panel

The parts are in DEC-17. The panel is a page of its own (`panel.py`, started by `panel.cmd`) and
is served on this computer only. The dashboard of the crypto strategy stays behind `app.py`.

| ID | Issue | Content |
|----|-------|---------|
| M11-1 | Checkpoint of automatic trading | Done: [the page](docs/AUTO_TRADING_CHECKPOINT.md), the git tag and a tested copy of data and results |
| M11-2 | US stocks and SPY from Alpaca | Done ([#266](https://github.com/erenkaracafd/trading-tool/issues/266)). A provider for the free plan that the US test already uses, daily candles only |
| M11-3 | The page with the position size | Done ([#267](https://github.com/erenkaracafd/trading-tool/issues/267)). Plain page in Turkish, exact quantity from capital, prices and risk share |
| M11-4 | State of the market | Done. [#270](https://github.com/erenkaracafd/trading-tool/issues/270): direction, volatility and fall from the peak for Bitcoin and SPY. [#273](https://github.com/erenkaracafd/trading-tool/issues/273): a watchlist of the panel, and its last price and 2 x ATR as a reference in the position size |
| M11-5 | BIST 100 and dollar rate | Done ([#277](https://github.com/erenkaracafd/trading-tool/issues/277)). From the central bank: price and return index of the BIST 100 and the dollar rate, with a free key of the maintainer. Without the key the panel says what is missing |
| M11-6 | Portfolio | Done. [#272](https://github.com/erenkaracafd/trading-tool/issues/272): positions entered by hand, kept in a file that git ignores, and the calculation: gain in local money, lira and dollars, largest fall, the same money in SPY and in the BIST 100. [#278](https://github.com/erenkaracafd/trading-tool/issues/278): all of it on the page. [#282](https://github.com/erenkaracafd/trading-tool/issues/282): stocks with a short history, old purchases, and the stop in the box of a purchase |
| M11-7 | Daily message | Done ([#284](https://github.com/erenkaracafd/trading-tool/issues/284)). One command writes the summary of the panel and sends it by a Telegram bot of the maintainer. A task of Windows on their computer runs it every morning at 09:00, or later when the computer was off |
| M11-8 | Further tries | Done ([#288](https://github.com/erenkaracafd/trading-tool/issues/288)). Windows does not start a task again that ended with an error, so the command itself tries three more times, 10 minutes apart, when Telegram cannot be reached |
| M11-9 | Price pictures | Done ([#289](https://github.com/erenkaracafd/trading-tool/issues/289)). The closes of a year with their 200-day average under every box, and those since a purchase with its price and its stop, behind a switch |
| M11-10 | Picture of the portfolio | Done ([#290](https://github.com/erenkaracafd/trading-tool/issues/290)). What the open purchases have cost and what they were worth, by day in dollars, beside the same dollars in SPY and in the BIST 100 |
| M11-11 | The last day | Done ([#291](https://github.com/erenkaracafd/trading-tool/issues/291)). Boxes and message say how the last close changed and whose direction changed with it. A close older than yesterday is named by its day |
| M11-12 | From the calculator into `Karnem` | Done ([#294](https://github.com/erenkaracafd/trading-tool/issues/294)). A button fills the form of a purchase with the numbers of the calculator; it saves nothing |
| M11-13 | Short list | Done ([#295](https://github.com/erenkaracafd/trading-tool/issues/295)). Each entry of the list is one line that opens |
| M11-14 | First steps | Done ([#298](https://github.com/erenkaracafd/trading-tool/issues/298)). On an empty panel three sentences say what to do first |
| M11-15 | Selling a part | Done ([#303](https://github.com/erenkaracafd/trading-tool/issues/303)). A part of a purchase can be sold, its quantity, price, day and stop changed, and a sale taken back. A sold part is a purchase of its own |
| M11-16 | Lira and dollars | Done ([#305](https://github.com/erenkaracafd/trading-tool/issues/305)). Lira typed into the calculator counted as dollars once an entry in dollars was chosen, and the quantity came out many times too large. Now the money belongs to its currency, and every form says in which money it wants a price |
| M11-17 | Totals without a price | Done ([#306](https://github.com/erenkaracafd/trading-tool/issues/306)). A purchase without a price no longer hides the figures of the others: the box names what it leaves out |
| M11-18 | A missing price | Done ([#307](https://github.com/erenkaracafd/trading-tool/issues/307)). `--send` also tries again when Bitcoin, SPY or the BIST 100 has no price for a reason that may pass |
| M11-19 | A price and its day | Done ([#311](https://github.com/erenkaracafd/trading-tool/issues/311)). The box of a purchase says when its price lies outside what was traded on that day, or when the stock was not traded then. So a slip of the hand or a small bonus issue no longer passes as a loss without a word |
| M11-20 | The money | Done ([#312](https://github.com/erenkaracafd/trading-tool/issues/312)). The amount last typed in each currency is there again in the next visit |
| M11-21 | The click | Done ([#315](https://github.com/erenkaracafd/trading-tool/issues/315)). Also a click on `Para birimi` brings the amount of that currency, or none: an amount never passes from one currency into the other |
| M11-22 | Paid and worth | Done ([#318](https://github.com/erenkaracafd/trading-tool/issues/318)). Each box of `Karnem` says what was paid and what it is worth now, or what the sale brought. A slip in the quantity shows there at once |

Prices of stocks of Borsa Istanbul come from Yahoo Finance only when the maintainer turns that on,
as today. The daily message uses no source that forbids automated collection. Another free source
was looked for on 2027-01-02, and none clearly allows it: EODHD's free plan is for personal use,
but Istanbul is not on its public pages; Marketstack lists the exchange, gives 100 requests a
month and asks for a card; İş Yatırım forbids copies without its permission; CollectAPI has live
values without a history and names neither source nor terms.

### R ML research

| ID | Issue | Content |
|----|-------|---------|
| R0 | Feasibility and experiment plan | [#148](https://github.com/erenkaracafd/trading-tool/issues/148). The plan is written: which stocks beat the median of the day over five sessions, with simple rules as the yardstick |
| R1 | First simple model | Offline only, judged on the validation period like every other idea. Rests with automatic trading (DEC-17); needs the maintainer's yes |
| R2 | Result | Continue or stop |

### Backlog

Nothing here is scheduled. Each item waits for its reason.

| Item | Reason to start |
|------|-----------------|
| Remove Codex skills and the automation queue, with their 300 tests | DEC-12 |
| Stop tracking `trades.json` | DEC-12, after M3-1 |
| Delete the 54 merged branches on GitHub | DEC-12 |
| Split `trade_tool/streamlit_app.py` (1,399 lines) | Before the next large dashboard feature |
| Serve the dashboard only on this computer by default (Streamlit offers it to the whole network, and it has no sign-in) | The maintainer's word, because it changes how the dashboard can be reached |
| SQLite | When a comparison cannot be answered from the JSON files |
| Compare the modeled cost of 0.08% per fill with real fees and spreads (left open by PR #150) | Before the next crypto strategy. For the retired one it changes nothing: V4 to V6 lose money since 2025 even before costs |
| Intraday stocks, ETFs and indices beyond those of the panel, named watchlists, chart-only lookup, macro data (Gate F) | When an approved strategy or the panel needs them |

---

## 8. What happened to the older plans

No older plan is deleted. This is how each part was used:

| Older plan | Judgement | In this plan |
|------------|-----------|--------------|
| Roadmap Phases 0 to 2E | Finished | The base for everything here |
| Open parts of Phase 2A: calendar, intraday stocks, ETFs and indices, named watchlists, chart-only lookup | Useful only when a strategy needs them | Calendar in M5-3, the rest in the backlog |
| Phase 3A | Good and clearly bounded | M4, content unchanged |
| Phases 3B, 3C, 3D | Good, order kept | M6 and M7 |
| Phase 4 | Good content, but it came last | Split: the replay without AI moves to M1, the AI comparison stays in M8 |
| Phase 5 | Good, careful steps | M9, first step only |
| Gates A to F | Good rule: no provider before the code that uses it | Kept. A is cleared, B is M4, C is M6, D only if M7 needs it, F is in the backlog. E is done in parts: crypto candles in M1-2, BIST candles in M5-2, news history in M8 |
| Financial Phases 1 to 3 | Phase 1 was built and is retired after its test, 2 and 3 have no design yet | M1 to M3, M5 and M10 |
| ML research (#148) | Good, but it needs stored history | R |
| Left out of PR #150 | Still open | Shadow risk score in M4-6, maker profile in V5 and V6 of DEC-1, cost check in the backlog |
| Open entries D5 and D6 in `BUGS.md` | No effect on trades by default | D5, the keyword sentiment, is compared in M6-5. D6, fixed offsets in a report text, waits until that text changes |
| SQLite and UI roadmaps (`ARCHITECTURE.md` §31, §32) | Good rule: nothing before it is needed | Backlog, or inside the milestone that needs it |
| Real money (§29) | Stays outside | Not planned |

Three things are new: the replay comes before AI, the paper run is compared with its replay, and
rules are tuned and judged on different periods.

---

## 9. Keeping this plan current

The planning chat keeps this file current. `ARCHITECTURE.md` §37 names the phases and §38 the next
step. The order of work, the issue list and the decisions live here.

**After every merge**, it updates the state in section 3 and reads the handoff for new findings.

**At the end of a milestone**, it checks the gate in section 2 and turns the next outlines into
full issues. Only one milestone is prepared ahead, because results can change what comes next.

**When a decision is made**, it is written into section 4 with its date and copied into the issues
that need it. An issue on GitHub is a copy of its text in section 6 together with these decisions.
When a text changes here, the issue changes with it.

Every new issue uses the shape of section 6:

```text
Goal                one sentence, what is true afterwards
Today               facts from the code, checked on the current main
Do                  the exact scope
Files               closed list, new files marked
Not in this issue   what the implementer may be tempted to add
Done when           results that can be checked
Validation          risk class, plus anything beyond the common rule in section 6
```
