# trading-tool

[![Tests](https://github.com/erenkaracafd/trading-tool/actions/workflows/tests.yml/badge.svg)](https://github.com/erenkaracafd/trading-tool/actions/workflows/tests.yml)

A tool for market analysis and paper trading, written in Python. It reads crypto candles from
Binance and daily stock candles from Borsa Istanbul and the US.

It never sends a real order, and there is no code that could: it holds no exchange keys and calls
no order function.

## Where it stands

Automatic strategies were tested on stored prices of three markets: crypto on 1-hour and 4-hour
candles, daily stocks of Borsa Istanbul and daily US stocks. Rules and limits were fixed before each
run. No version met every limit, so the tool opens no position on its own. It still shows and
records the crypto signals, and it still manages positions that are already open.

The evidence: [crypto, the first rules](docs/CRYPTO_1H_REPLAY_EVIDENCE.md),
[crypto, six other versions](docs/CRYPTO_STRATEGY_ROUNDS.md),
[Borsa Istanbul](docs/BIST_STRATEGY_TEST.md) and [US stocks](docs/US_STRATEGY_TEST.md).

Automatic trading is on hold, not given up: [the checkpoint](docs/AUTO_TRADING_CHECKPOINT.md) holds
the way back. The [plan](DEVELOPMENT_PLAN.md) goes on with a panel for daily use. It shows the state
of the market, calculates the size of a position and keeps count of what was bought. It never says
buy or sell.

## What works today

- The panel, a plain page in Turkish: how many units can be bought without losing more than a chosen
  share of the money, whether the markets and the stocks of an own list are rising, falling or
  restless, and what the purchases entered by hand have brought beside SPY and the BIST 100. Pictures
  show the prices of a year and the way of the whole portfolio.
- Its summary as a daily message to the phone, sent by a Telegram bot of one's own, with what the last
  day has changed. It holds words and percentages, no amounts.
- Crypto signals and the state of the Bitcoin market, on a web dashboard or in the terminal.
- A deterministic risk engine: position size from volatility, portfolio limits, and a verdict of
  allow, reduce or block.
- Decisions recorded in an audit file that is only appended to.
- A replay that runs the app's own decision code over stored candles.
- Daily analysis of stocks and crypto with RSI, MACD and the 200-day average. Analysis only: it
  opens no position.
- An AI observer with an offline mock. It records its answers and can change nothing.

## Quick start

You need Python 3.13 and git.

### Windows (PowerShell)

```powershell
git clone https://github.com/erenkaracafd/trading-tool.git
cd trading-tool
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-yahoo.txt -r requirements-bist.txt
```

The panel opens with a double click on `panel.cmd`, in the browser of this computer only.

The dashboard of the crypto strategy, one scan in the terminal and the tests:

```powershell
.venv\Scripts\python.exe -m streamlit run app.py   # stop it with Ctrl+C
.venv\Scripts\python.exe app.py
.venv\Scripts\python.exe -m pytest -q
```

### Linux and macOS

```bash
git clone https://github.com/erenkaracafd/trading-tool.git
cd trading-tool
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-yahoo.txt -r requirements-bist.txt
```

Then `.venv/bin/python -m streamlit run app.py`, `.venv/bin/python app.py` and
`.venv/bin/python -m pytest -q`. The automated tests run on Windows only.

## Main commands

Run them in the folder of the repository. On Linux and macOS write `.venv/bin/python`.

| Task | Command |
|------|---------|
| The panel | `panel.cmd` |
| Its daily message, only printed | `.venv\Scripts\python.exe -m trade_tool.panel.message` |
| One scan | `.venv\Scripts\python.exe app.py` |
| Scan every 60 seconds | `.venv\Scripts\python.exe app.py --loop` |
| End-of-day report | `.venv\Scripts\python.exe app.py --report` |
| Analyse a BIST stock without a key | `.venv\Scripts\python.exe app.py --equity-provider yahoo --equity-analyze EQUITY:XIST:THYAO` |
| Download candle history | `.venv\Scripts\python.exe -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h` |
| Replay a period | `.venv\Scripts\python.exe -m trade_tool.replay --from 2021-01-01 --to 2024-12-31` |

The replay reads the downloaded history, so download it first. `--help` lists every option.
`app.py --reset` wipes the paper portfolio after it has copied it to an archive file.

## Data and keys

| Data | Source | Key |
|------|--------|-----|
| Crypto candles and prices | Binance public data | none |
| Daily stock candles of Borsa Istanbul and the US | Twelve Data | `TWELVE_DATA_API_KEY` |
| Daily stock candles of Borsa Istanbul, only when asked for | Yahoo Finance | none |
| Daily candles of SPY and US stocks for the panel | Alpaca, free plan | `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY` |
| BIST 100 and dollar rate for the panel | EVDS of the central bank (TCMB) | `EVDS_API_KEY`, free |
| The daily message, with `--connect` once and then `--send` | a Telegram bot of one's own | `TELEGRAM_BOT_TOKEN`, free |
| Fear and Greed index and news headlines | alternative.me, CryptoPanic, CryptoCompare | `CRYPTOPANIC_API_TOKEN`, optional |

Which stocks a Twelve Data key may read depends on its plan. Keys are read from environment
variables only; the app does not load a `.env` file.

The app keeps its files here:

- `trades.json`: the paper portfolio and the trade history.
- `storage/`: the audit files, the candle history and the replay reports. Git ignores it.
- `watchlist.json`: the saved stocks.

With `TRADE_TOOL_STATE_DIR` set to an existing folder, `trades.json` and the audit files go there.

## How the work is organized

The maintainer decides the direction and what gets merged. Approved decisions become GitHub
issues, and each issue is delivered as its own pull request. The [plan](DEVELOPMENT_PLAN.md) holds
the order of work, the [status page](PROJECT_STATUS.md) says where it stands, and the
[architecture text](ARCHITECTURE.md) holds the rules the code keeps to.

## Limits

- Fills are simulated. A real order would fill at another price.
- No funding costs are booked, and there is no liquidation.
- The data comes from free or free-tier sources without a guarantee. It can be late, wrong or
  missing.
- The dashboard has no sign-in. Streamlit also serves it to your network unless you add
  `--server.address 127.0.0.1`.
- This is no investment advice.
