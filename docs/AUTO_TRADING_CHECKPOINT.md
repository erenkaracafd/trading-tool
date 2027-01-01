# Automatic trading: checkpoint of 2027-01-01

Automatic trading is on hold, not given up
([DEC-17](../DEVELOPMENT_PLAN.md#dec-17-the-panel-first-automatic-trading-on-hold)). The maintainer wants to come
back to it once the panel works. This page holds what a return needs: where the work stopped, how to get back to
it, and which prices can still test a new idea.

## Where it stopped

No strategy has passed its test, so the tool opens no position on its own. These versions came closest:

| Market | Version | First period | Later period | What it missed |
| --- | --- | --- | --- | --- |
| Crypto, eight pairs | V4: breakouts on 4-hour candles | 2021 to 2024: profit factor 1.353, every limit met | 2025 to November 2026: 0.902 | Profit factor and average R in the later period; there it loses even before costs |
| Borsa Istanbul | B1: breakouts on daily candles, idle money in dollars | 2010 to 2022: 1.163 | never opened | Profit factor (at least 1.20) and drawdown (38.4%, at most 35%) |
| US stocks | U4: the strongest stocks of six months | 2017 to 2021: 1.383, every limit met | 2022 to November 2026: 1.236 | Profit factor (at least 1.25) and yearly gain per drawdown (0.278 against 0.430 of SPY) |

The evidence: [crypto, first rules](CRYPTO_1H_REPLAY_EVIDENCE.md), [crypto, V1 to V6](CRYPTO_STRATEGY_ROUNDS.md),
[Borsa Istanbul](BIST_STRATEGY_TEST.md), [US stocks](US_STRATEGY_TEST.md).

## What the checkpoint holds

- **Code:** the git tag `auto-trading-checkpoint-2027-01-01`. The same code stays in `main`, and its tests run with
  every change, so the tag is only needed if something is removed from there one day.
- **Data and results:** `storage/checkpoints/auto-trading-2027-01-01/` on the maintainer's computer, with `data.zip`
  (5,077 files, 496 MB unpacked) and the fingerprint of every file in `MANIFEST.sha256`. It holds the crypto candles,
  the official files of Borsa Istanbul as read and as prepared, the US prices as fetched and as prepared, every
  official report with its trades, and the paper ledger. It is not in the repository, because the licences do not
  allow passing the prices on. SHA-256 of `data.zip`:
  `f86d7cc7accbf6f1337ca313337a718fdab6705f952f0a33be9c51b2cd3ccb10`.
- **Tried out on 2027-01-01:** the zip was unpacked into an empty checkout, and one official run of each market was
  repeated from it. Crypto round 2 gave the same 20,344 values, the last round of Borsa Istanbul and round 1 of the
  US versions the same trades and the same account on every day.

If the exchange asks for its data to be deleted, the files of Borsa Istanbul in this copy have to go too.

## The way back

1. **Code.** Work from `main`. If a part is missing there, take it from the tag.
2. **Data.** If `storage/history/` is gone, unpack `data.zip` into an empty folder and copy `storage` from there into
   the repository.
3. **See that it still works.** Repeat a run into a new folder and compare it with the report in `storage/replay/`:

   ```powershell
   .venv\Scripts\python.exe -m trade_tool.stocks --last-round --output storage/replay/again_bist
   .venv\Scripts\python.exe -m trade_tool.stocks.us --round-1 --output storage/replay/again_us
   ```

   For crypto the command needs the day of the official run; it stands in
   [the rounds](CRYPTO_STRATEGY_ROUNDS.md).
4. **Decide before anything runs.** A new decision in section 4 of the plan names the market, the rules, the
   periods, the limits and what ends the try. DEC-11 and DEC-16 ended their attempts for good, so it also says why
   it opens a market again. Running an old version once more on years it has seen is no test.
5. **After a pass** comes the paper run (M3 of the plan), still without real money.

## Prices that can still test an idea

A rule can only be tested on prices that had no part in choosing it.

| Market | Seen by a strategy | Not seen |
| --- | --- | --- |
| Crypto | until 25 December 2026 | everything later. DEC-14 asks for 6 to 12 months of candles after November 2026 before a new idea is tried |
| Borsa Istanbul | 2010 to 2022 | 2023 to November 2026, which was never opened, and everything later |
| US stocks | 2017 to November 2026 | everything from December 2026 on |

Every month that passes adds unseen prices, so a pause makes the next test better, not worse.

## What the three tests taught

- **Costs decide.** The first crypto rules had a profit factor of 1.155 before costs and 0.995 after them.
- **One good period proves little.** V4 met every limit for four years and lost money in the next two.
- **Lira gains can hide a loss.** In round 1 B1 gained 482% in lira and lost 54% in dollars.
- **A small drawdown can mean little money at work.** U4 had 49% of its account in stocks during its exam, and its
  average trade was hardly better than SPY on the same days.

## Ideas that were not tried

Each needs a decision of the maintainer first.

- Following U4 on paper on days after November 2026, without changing a rule.
- The [machine learning research](ML_RESEARCH_PLAN.md) (R1 of the plan).
