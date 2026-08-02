"""
Trade Tool — Multi-Asset Long/Short Trading Radar & Portfolio Manager
=======================================================================

A modular cryptocurrency technical-analysis and paper-trading tool that:
  - Scans a watchlist of symbols on Binance via ccxt (public endpoints, no API
    key needed), computing RSI(14), MACD(12,26,9) and SMA(200) for each
  - Generates independent LONG and SHORT entry/exit signals per symbol from a
    triple-confirmation strategy, evaluated ONLY on completed candles to
    prevent repainting
  - Cross-checks every entry signal against a zero-cost SENTIMENT layer (the
    public Crypto Fear & Greed Index + lightweight keyword-scored news
    headlines), rejecting LONG entries into bearish sentiment and SHORT
    entries into bullish sentiment
  - Runs a simulated $1,000 shared-cash margin account, PARTITIONED across up
    to `max_concurrent_positions` simultaneous positions (LONG or SHORT), each
    sized at a fixed `allocation_per_trade` margin — no hedge mode, at most one
    open position (either direction) per symbol at any time
  - Independently monitors every open position (LONG or SHORT) against its own
    entry price for automatic Stop-Loss / Take-Profit exits
  - Persists all portfolio & trade state to `trades.json`, tolerant of legacy
    (long-only, pre-sentiment) files from earlier versions of this tool
  - Produces an End-of-Day Analyst Report with a rule-based, direction-aware
    "post-mortem" for every closed position across every symbol, exportable to
    CSV / Markdown

Run modes
---------
  Web dashboard          :  streamlit run app.py
  Terminal (one-shot scan):  python app.py
  Terminal (unattended)   :  python app.py --loop          (poll every 60s)
  End-of-day report only (no refetch): python app.py --report
  Reset the paper portfolio: python app.py --reset

Important simulation assumptions (for honest interpretation of results)
-------------------------------------------------------------------------
  - This is a SIMPLIFIED perpetual-futures-style simulator: positions are
    modeled at implicit 1x leverage. No funding rates, no liquidation engine,
    and no maintenance-margin mechanics are modeled. A SHORT's PnL is settled
    linearly against its margin, exactly as if 1 unit of margin controlled
    1 unit of notional exposure.
  - Realized PnL on close is floored at zero equity (a position can lose at
    most the margin allocated to it) since there is no liquidation/auto-margin-
    call mechanism to enforce that boundary earlier, as a real exchange would.
  - No trading fees, funding payments, or slippage are modeled.
  - Each position is sized at a fixed `allocation_per_trade` (default $250)
    drawn from the shared cash pool; closing returns 100% of that margin plus/
    minus realized PnL. Cash is shared and finite across all symbols.
  - A symbol can hold at most ONE open position (LONG or SHORT) at a time —
    hedge mode (simultaneous long+short on the same symbol) is not supported.
  - Stop-Loss / Take-Profit are monitored against the latest polled price (not
    true tick-by-tick data), so fills are approximate, not exact.
  - Sentiment is a lightweight, zero-cost HEURISTIC (Fear & Greed Index +
    keyword-scored headlines) — a soft filter on entries, not a validated
    NLP/financial-sentiment model. It only ever blocks would-be entries; it
    never forces an exit or overrides Stop-Loss / Take-Profit.
  - This is a PAPER TRADING simulator. No real orders are ever placed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from typing import Optional

from trade_tool.config import (
    DEFAULT_LIMIT,
    DEFAULT_TIMEFRAME,
    STORAGE_PATH,
    SUPPORTED_TIMEFRAMES,
    VALID_SIDES,
    WATCHLIST,
    StrategyConfig,
    sentiment_label,
)
from trade_tool.models import Portfolio, PositionRecord, TradeRecord

import numpy as np
import pandas as pd

try:
    import ccxt
except ImportError:
    print("Missing dependency 'ccxt'. Install with: pip install ccxt")
    sys.exit(1)

try:
    import requests
except ImportError:
    requests = None  # Sentiment features degrade gracefully; core trading still works without it.


# ---------------------------------------------------------------------------
# Data layer
# ---------------------------------------------------------------------------

class DataFetcher:
    """Wraps ccxt to fetch public OHLCV data for one or many symbols.

    A single exchange instance is reused across all symbols so ccxt's
    built-in rate limiter (enableRateLimit=True) paces every call
    automatically — no manual sleeping required.
    """

    def __init__(self, exchange_id: str = "binance"):
        exchange_class = getattr(ccxt, exchange_id)
        self.exchange = exchange_class({"enableRateLimit": True})

    def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = DEFAULT_LIMIT) -> pd.DataFrame:
        """Fetch candles for a single symbol and return a clean, indexed DataFrame.

        Raises:
            RuntimeError: wraps any ccxt/network error with a clear message.
        """
        try:
            raw = self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except ccxt.BadSymbol as e:
            raise RuntimeError(f"Unknown trading pair '{symbol}' on {self.exchange.id}.") from e
        except ccxt.NetworkError as e:
            raise RuntimeError(f"Network error while contacting {self.exchange.id}: {e}") from e
        except ccxt.ExchangeError as e:
            raise RuntimeError(f"Exchange error from {self.exchange.id}: {e}") from e
        except Exception as e:  # noqa: BLE001 - surface anything unexpected clearly
            raise RuntimeError(f"Unexpected error fetching OHLCV data: {e}") from e

        if not raw:
            raise RuntimeError(f"No OHLCV data returned for {symbol} @ {timeframe}.")
        if len(raw) < 3:
            raise RuntimeError(f"Too few candles returned for {symbol} @ {timeframe} to evaluate signals.")

        df = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)
        return df

    def fetch_all(self, symbols: list[str], timeframe: str, limit: int = DEFAULT_LIMIT
                   ) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
        """Fetch OHLCV for every symbol in the watchlist.

        A failure on one symbol never aborts the scan — it's captured in the
        `errors` dict and the remaining symbols are still fetched.
        """
        data: dict[str, pd.DataFrame] = {}
        errors: dict[str, str] = {}
        for symbol in symbols:
            try:
                data[symbol] = self.fetch_ohlcv(symbol, timeframe, limit)
            except RuntimeError as e:
                errors[symbol] = str(e)
        return data, errors


# ---------------------------------------------------------------------------
# Sentiment layer (zero-cost: Fear & Greed Index + keyword-scored headlines)
# ---------------------------------------------------------------------------

class SentimentAnalyzer:
    """Produces a normalized sentiment_score in [-1.0, +1.0] from two free,
    keyless public sources:

      1. The global Crypto Fear & Greed Index (api.alternative.me/fng/) —
         0-100, remapped to [-1, +1] via (value - 50) / 50.
      2. Asset-specific news headlines, scored with a lightweight bullish/
         bearish keyword heuristic (NOT a trained NLP model — a cheap,
         transparent, zero-cost proxy). Tries the CryptoPanic public
         endpoint first (works better with a free auth token if one is set
         via the CRYPTOPANIC_API_TOKEN environment variable, but degrades
         gracefully without one), then falls back to CryptoCompare's free
         news endpoint if CryptoPanic is unavailable or returns nothing.

    The two are combined with configurable weights into one `sentiment_score`.

    Safety: every network call is wrapped in a broad try/except with a short
    timeout. A failure anywhere in this class NEVER raises and NEVER blocks
    the caller — it degrades to a neutral (0.0) score with an `error` message
    attached, so the main scan loop can always proceed.
    """

    FNG_URL = "https://api.alternative.me/fng/"
    CRYPTOPANIC_URL = "https://cryptopanic.com/api/v1/posts/"
    CRYPTOCOMPARE_NEWS_URL = "https://min-api.cryptocompare.com/data/v2/news/"

    BULLISH_KEYWORDS = [
        "surge", "surges", "rally", "rallies", "bullish", "soar", "soars", "gain", "gains",
        "breakout", "record high", "all-time high", "ath", "upgrade", "adoption", "partnership",
        "approval", "approved", "inflow", "inflows", "accumulate", "accumulation", "outperform",
        "recovery", "rebound", "optimism", "optimistic", "boom", "milestone", "buy signal",
    ]
    BEARISH_KEYWORDS = [
        "crash", "crashes", "plunge", "plunges", "bearish", "selloff", "sell-off", "dump", "dumps",
        "decline", "declines", "drop", "drops", "fall", "falls", "hack", "hacked", "exploit",
        "scam", "fraud", "lawsuit", "sued", "ban", "banned", "crackdown", "liquidation",
        "liquidations", "outflow", "outflows", "downgrade", "fear", "recession", "collapse",
        "insolvency", "bankrupt", "bankruptcy", "investigation", "delist", "delisted",
    ]

    def __init__(self, cfg: StrategyConfig, fng_ttl: int = 1800, news_ttl: int = 600,
                 request_timeout: float = 6.0, cryptopanic_token: Optional[str] = None):
        self.cfg = cfg
        self.fng_ttl = fng_ttl
        self.news_ttl = news_ttl
        self.timeout = request_timeout
        self.cryptopanic_token = cryptopanic_token or os.environ.get("CRYPTOPANIC_API_TOKEN")

        self._fng_cache: Optional[dict] = None
        self._news_cache: dict[str, dict] = {}
        self._warned_no_requests = False

    # -- low-level fetchers (each is fully self-contained and never raises) --

    def _no_requests_result(self, base: dict) -> dict:
        if not self._warned_no_requests:
            print("WARNING: 'requests' library not installed — sentiment features disabled "
                  "(install with: pip install requests). Trading continues without sentiment filtering.")
            self._warned_no_requests = True
        base["error"] = "requests library not installed"
        return base

    def get_fear_greed(self) -> dict:
        """Fetch (and cache) the global Fear & Greed Index.

        Returns: {"score": float, "value": Optional[int], "classification": str,
                  "ts": float, "error": Optional[str]}
        """
        now = time.time()
        if self._fng_cache is not None and (now - self._fng_cache["ts"] < self.fng_ttl):
            return self._fng_cache

        result = {"score": 0.0, "value": None, "classification": "Unknown", "ts": now, "error": None}
        if requests is None:
            self._fng_cache = self._no_requests_result(result)
            return self._fng_cache

        try:
            resp = requests.get(self.FNG_URL, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
            entry = payload["data"][0]
            value = int(entry["value"])
            classification = entry.get("value_classification", "Unknown")
            score = max(-1.0, min(1.0, (value - 50) / 50.0))
            result.update(score=score, value=value, classification=classification)
        except Exception as e:  # noqa: BLE001 - sentiment must never crash the scan
            result["error"] = f"{type(e).__name__}: {e}"

        self._fng_cache = result
        return result

    def _score_headline(self, text: str) -> float:
        """Cheap bullish/bearish keyword heuristic for a single headline,
        returns a value in [-1, 1]. A headline with no matching keywords
        scores exactly 0.0 (neutral, not counted as evidence either way).

        Keywords are matched on word boundaries (\\b), not naive substring
        containment — a plain `kw in text` check would let short keywords
        like "ban" false-positive match inside unrelated words like "bank"
        or "urban". Multi-word keywords (e.g. "record high") still match
        correctly since \\b anchors on the phrase's outer edges.
        """
        text_lower = text.lower()
        bull_hits = sum(1 for kw in self.BULLISH_KEYWORDS
                         if re.search(rf"\b{re.escape(kw)}\b", text_lower))
        bear_hits = sum(1 for kw in self.BEARISH_KEYWORDS
                         if re.search(rf"\b{re.escape(kw)}\b", text_lower))
        total = bull_hits + bear_hits
        if total == 0:
            return 0.0
        return (bull_hits - bear_hits) / total

    def _fetch_cryptopanic_headlines(self, base_currency: str) -> Optional[list[str]]:
        if requests is None:
            return None
        params = {"currencies": base_currency, "public": "true"}
        if self.cryptopanic_token:
            params["auth_token"] = self.cryptopanic_token
        try:
            resp = requests.get(self.CRYPTOPANIC_URL, params=params, timeout=self.timeout)
            if resp.status_code != 200:
                return None
            payload = resp.json()
            results = payload.get("results", [])
            headlines = [item.get("title", "") for item in results if item.get("title")]
            return headlines[:30] if headlines else None
        except Exception:  # noqa: BLE001 - any failure here just triggers the fallback source
            return None

    def _fetch_cryptocompare_headlines(self, base_currency: str) -> Optional[list[str]]:
        if requests is None:
            return None
        params = {"categories": base_currency, "excludeCategories": "Sponsored", "lang": "EN"}
        try:
            resp = requests.get(self.CRYPTOCOMPARE_NEWS_URL, params=params, timeout=self.timeout)
            if resp.status_code != 200:
                return None
            payload = resp.json()
            items = payload.get("Data", [])
            headlines = [item.get("title", "") for item in items if item.get("title")]
            return headlines[:30] if headlines else None
        except Exception:  # noqa: BLE001 - degrade to neutral rather than propagate
            return None

    def get_asset_sentiment(self, symbol: str) -> dict:
        """Fetch (and cache) news-headline sentiment for one symbol.

        Tries CryptoPanic first, falls back to CryptoCompare if that fails or
        returns no headlines. If both fail, returns a neutral score with an
        explanatory `error` — never raises.

        Returns: {"score": float, "headline_count": int, "source": Optional[str],
                  "ts": float, "error": Optional[str]}
        """
        now = time.time()
        cached = self._news_cache.get(symbol)
        if cached is not None and (now - cached["ts"] < self.news_ttl):
            return cached

        base_currency = symbol.split("/")[0]
        result = {"score": 0.0, "headline_count": 0, "source": None, "ts": now, "error": None}

        if requests is None:
            self._news_cache[symbol] = self._no_requests_result(result)
            return self._news_cache[symbol]

        headlines = self._fetch_cryptopanic_headlines(base_currency)
        source = "cryptopanic"
        if not headlines:
            headlines = self._fetch_cryptocompare_headlines(base_currency)
            source = "cryptocompare"

        if not headlines:
            result["error"] = "No news data available (all sources unreachable or empty)"
            result["source"] = "none"
            self._news_cache[symbol] = result
            return result

        scores = [self._score_headline(h) for h in headlines]
        avg_score = sum(scores) / len(scores) if scores else 0.0
        result.update(score=avg_score, headline_count=len(headlines), source=source)
        self._news_cache[symbol] = result
        return result

    def get_combined_sentiment(self, symbol: str) -> dict:
        """The single entry point callers should use: combines the global
        Fear & Greed Index and asset-specific news into one weighted,
        clamped `sentiment_score` in [-1.0, +1.0], plus full diagnostic
        detail for display in the UI/logs.
        """
        fng = self.get_fear_greed()
        news = self.get_asset_sentiment(symbol)

        combined = (self.cfg.sentiment_fng_weight * fng["score"]
                    + self.cfg.sentiment_news_weight * news["score"])
        combined = max(-1.0, min(1.0, combined))

        return {
            "sentiment_score": combined,
            "fng_score": fng["score"], "fng_value": fng["value"],
            "fng_classification": fng["classification"], "fng_error": fng.get("error"),
            "news_score": news["score"], "news_headline_count": news["headline_count"],
            "news_source": news.get("source"), "news_error": news.get("error"),
        }



def gather_sentiment(symbols: list[str], analyzer: SentimentAnalyzer) -> tuple[dict[str, dict], dict]:
    """Fetch combined sentiment for every symbol plus the shared Fear & Greed
    reading. Never raises — SentimentAnalyzer methods are self-protecting."""
    fng = analyzer.get_fear_greed()
    sentiment_data = {sym: analyzer.get_combined_sentiment(sym) for sym in symbols}
    return sentiment_data, fng


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------

class TechnicalIndicators:
    """Pure, stateless indicator calculations added as columns to a copy of the df."""

    @staticmethod
    def rsi(df: pd.DataFrame, period: int = 14, column: str = "close") -> pd.Series:
        delta = df[column].diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        rsi = 100 - (100 / (1 + rs))
        rsi = rsi.fillna(50)
        return rsi

    @staticmethod
    def macd(df: pd.DataFrame, fast: int = 12, slow: int = 26, signal: int = 9,
              column: str = "close") -> tuple[pd.Series, pd.Series, pd.Series]:
        ema_fast = df[column].ewm(span=fast, adjust=False).mean()
        ema_slow = df[column].ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    @staticmethod
    def sma(df: pd.DataFrame, period: int = 200, column: str = "close") -> pd.Series:
        return df[column].rolling(window=period, min_periods=1).mean()

    @classmethod
    def apply_all(cls, df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
        out = df.copy()
        out["rsi"] = cls.rsi(out, cfg.rsi_period)
        macd_line, signal_line, hist = cls.macd(out, cfg.macd_fast, cfg.macd_slow, cfg.macd_signal)
        out["macd"] = macd_line
        out["macd_signal"] = signal_line
        out["macd_hist"] = hist
        out["sma200"] = cls.sma(out, cfg.sma_period)
        return out


# ---------------------------------------------------------------------------
# Signal generation (dual-direction: LONG & SHORT, sentiment-filtered)
# ---------------------------------------------------------------------------

class SignalGenerator:
    """Implements the triple-confirmation strategy for BOTH directions, with
    an optional sentiment veto on new entries.

    LONG  entry -> price above SMA200 AND RSI below oversold and turning up
                   AND MACD line crosses above the MACD signal line
                   AND (sentiment filter disabled OR sentiment_score >= -threshold).
    LONG  exit  -> RSI above the overbought threshold, OR MACD crosses below
                   its signal line. (Sentiment never blocks an exit.)
    SHORT entry -> price below SMA200 AND RSI above overbought and turning
                   down AND MACD line crosses below the MACD signal line
                   AND (sentiment filter disabled OR sentiment_score <= +threshold).
    SHORT exit  -> RSI below the oversold threshold, OR MACD crosses above
                   its signal line. (Sentiment never blocks an exit.)

    All technical conditions are computed vectorized (using .shift()) so every
    row's signal only depends on that row and the one before it — never on
    future data. This is what makes it safe to evaluate a specific "confirmed"
    row (the last CLOSED candle) without repainting. Sentiment is evaluated
    separately, at decision time, since it comes from an independent live feed
    rather than from the OHLCV series itself.

    Entries and exits are computed as four independent boolean columns; which
    one is actionable in any given moment depends on whether (and how) the
    symbol is currently positioned — that contextual decision, including the
    sentiment veto, is made by `evaluate()`, not baked into the columns
    themselves.
    """

    # label -> (color, human-readable reason)
    STATUS_STYLES: dict[str, tuple[str, str]] = {
        "LONG ENTRY": ("green", "Price above SMA200, RSI oversold and turning up, MACD crossed up."),
        "SHORT ENTRY": ("red", "Price below SMA200, RSI overbought and turning down, MACD crossed down."),
        "LONG EXIT": ("orange", "RSI overbought or MACD crossed down — long exit condition met."),
        "SHORT EXIT": ("orange", "RSI oversold or MACD crossed up — short exit condition met."),
        "HOLDING LONG": ("blue", "Long position open; no exit condition met on this candle."),
        "HOLDING SHORT": ("purple", "Short position open; no exit condition met on this candle."),
        "LONG BLOCKED (SENTIMENT)": ("gray", "Long entry conditions were met, but sentiment is bearish — entry rejected."),
        "SHORT BLOCKED (SENTIMENT)": ("gray", "Short entry conditions were met, but sentiment is bullish — entry rejected."),
        "NEUTRAL": ("gray", "No confirmed entry signal on this candle."),
    }

    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg

    def generate(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()

        macd_prev = out["macd"].shift(1)
        signal_prev = out["macd_signal"].shift(1)
        rsi_prev = out["rsi"].shift(1)

        macd_cross_up = (macd_prev <= signal_prev) & (out["macd"] > out["macd_signal"])
        macd_cross_down = (macd_prev >= signal_prev) & (out["macd"] < out["macd_signal"])
        rsi_turning_up = out["rsi"] > rsi_prev
        rsi_turning_down = out["rsi"] < rsi_prev

        out["long_entry"] = (
            (out["close"] > out["sma200"])
            & (out["rsi"] < self.cfg.rsi_oversold)
            & rsi_turning_up
            & macd_cross_up
        )
        out["long_exit"] = (out["rsi"] > self.cfg.rsi_overbought) | macd_cross_down

        out["short_entry"] = (
            (out["close"] < out["sma200"])
            & (out["rsi"] > self.cfg.rsi_overbought)
            & rsi_turning_down
            & macd_cross_down
        )
        out["short_exit"] = (out["rsi"] < self.cfg.rsi_oversold) | macd_cross_up

        return out

    @classmethod
    def evaluate(cls, row: pd.Series, current_side: Optional[str],
                 sentiment_score: Optional[float] = None,
                 sentiment_reject_threshold: float = 0.2,
                 enable_sentiment_filter: bool = True) -> dict:
        """Determine the actionable status of a single (signal-tagged) row,
        given whatever position (if any) is currently open on that symbol,
        and an optional sentiment veto on NEW entries only.

        `sentiment_score=None` means "no sentiment data available" and the
        filter is skipped for this call (fails open on entries — a missing
        sentiment reading never blocks a trade, it just means the veto can't
        be evaluated).

        Returns a dict: {"action", "label", "color", "reason"} where action is
        one of "OPEN_LONG", "OPEN_SHORT", "CLOSE_LONG", "CLOSE_SHORT", "HOLD",
        "NONE".
        """
        if current_side is None:
            if bool(row.get("long_entry", False)):
                if (enable_sentiment_filter and sentiment_score is not None
                        and sentiment_score < -sentiment_reject_threshold):
                    label, action = "LONG BLOCKED (SENTIMENT)", "NONE"
                else:
                    label, action = "LONG ENTRY", "OPEN_LONG"
            elif bool(row.get("short_entry", False)):
                if (enable_sentiment_filter and sentiment_score is not None
                        and sentiment_score > sentiment_reject_threshold):
                    label, action = "SHORT BLOCKED (SENTIMENT)", "NONE"
                else:
                    label, action = "SHORT ENTRY", "OPEN_SHORT"
            else:
                label, action = "NEUTRAL", "NONE"
        elif current_side == "LONG":
            if bool(row.get("long_exit", False)):
                label, action = "LONG EXIT", "CLOSE_LONG"
            else:
                label, action = "HOLDING LONG", "HOLD"
        elif current_side == "SHORT":
            if bool(row.get("short_exit", False)):
                label, action = "SHORT EXIT", "CLOSE_SHORT"
            else:
                label, action = "HOLDING SHORT", "HOLD"
        else:
            raise ValueError(f"Unknown position side: {current_side!r}. Must be one of {VALID_SIDES}.")

        color, reason = cls.STATUS_STYLES[label]
        return {"action": action, "label": label, "color": color, "reason": reason}


def get_confirmed_row(df: pd.DataFrame) -> pd.Series:
    """Return the last COMPLETED candle (index -2), never the still-forming one (-1).

    This is the anti-repainting guard: the most recent row in a freshly polled
    OHLCV series is almost always an in-progress candle whose close price (and
    therefore whose indicator values and signals) will keep changing until it
    closes. Trading decisions must never be based on it.
    """
    if len(df) < 2:
        return df.iloc[-1]
    return df.iloc[-2]


def get_live_row(df: pd.DataFrame) -> pd.Series:
    """Return the most recent (possibly still-forming) candle — for display /
    price monitoring purposes only, never for signal-based trade entry/exit."""
    return df.iloc[-1]


# ---------------------------------------------------------------------------
# Portfolio & Trade Records
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Trade execution (paper trading now, live-ready structure for later)
# ---------------------------------------------------------------------------

class TradeExecutor:
    """Executes trades against a persisted, simulated, multi-asset,
    long-and-short margin portfolio.

    Currently paper-trading only. To go live later: keep this public
    interface (`open_position` / `close_position` /
    `check_stop_loss_take_profit`) and swap the internals for
    `self.exchange.create_order(...)` calls (with the appropriate `side` and
    `reduceOnly`/position-mode flags) using an authenticated ccxt instance —
    the rest of the app (Streamlit UI, CLI, signal logic) does not need to
    change.
    """

    def __init__(self, cfg: StrategyConfig, storage_path: str = STORAGE_PATH, live: bool = False):
        self.cfg = cfg
        self.storage_path = storage_path
        self.live = live

        self.portfolio = Portfolio(cash=cfg.initial_cash)
        self.trade_log: list[TradeRecord] = []
        self.next_trade_id = 1
        self.next_position_id = 1
        self.last_processed_ts: dict[str, Optional[str]] = {}

        self._load()

    # -- persistence ---------------------------------------------------

    def _load(self) -> None:
        if not os.path.exists(self.storage_path):
            return
        try:
            with open(self.storage_path, "r", encoding="utf-8") as f:
                state = json.load(f)
            p = state.get("portfolio", {})
            active_positions = {
                sym: PositionRecord.from_dict(pos) for sym, pos in p.get("active_positions", {}).items()
            }
            self.portfolio = Portfolio(cash=p.get("cash", self.cfg.initial_cash), active_positions=active_positions)
            self.trade_log = [TradeRecord.from_dict(t) for t in state.get("trade_log", [])]
            self.next_trade_id = state.get("next_trade_id", len(self.trade_log) + 1)
            self.next_position_id = state.get("next_position_id", 1)
            self.last_processed_ts = state.get("last_processed_ts", {}) or {}
        except (json.JSONDecodeError, TypeError, KeyError, OSError) as e:
            # Corrupt or incompatible file: back it up and start fresh rather than crash.
            backup_path = f"{self.storage_path}.corrupt.{int(time.time())}.bak"
            try:
                shutil.copy(self.storage_path, backup_path)
            except OSError:
                pass
            print(f"WARNING: could not load '{self.storage_path}' ({e}). "
                  f"Backed up to '{backup_path}' and starting a fresh portfolio.")
            self.portfolio = Portfolio(cash=self.cfg.initial_cash)
            self.trade_log = []
            self.next_trade_id = 1
            self.next_position_id = 1
            self.last_processed_ts = {}

    def _save(self) -> None:
        state = {
            "portfolio": self.portfolio.to_dict(),
            "trade_log": [t.to_dict() for t in self.trade_log],
            "next_trade_id": self.next_trade_id,
            "next_position_id": self.next_position_id,
            "last_processed_ts": self.last_processed_ts,
            "initial_cash": self.cfg.initial_cash,
        }
        tmp_path = f"{self.storage_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, default=str)
            os.replace(tmp_path, self.storage_path)  # atomic on POSIX & Windows
        except OSError as e:
            print(f"WARNING: failed to persist trade state to '{self.storage_path}': {e}")

    def reset(self) -> None:
        """Wipe the simulated portfolio and trade history back to a fresh start."""
        self.portfolio = Portfolio(cash=self.cfg.initial_cash)
        self.trade_log = []
        self.next_trade_id = 1
        self.next_position_id = 1
        self.last_processed_ts = {}
        self._save()

    # -- trading ---------------------------------------------------------

    def _snapshot_indicators(self, row: pd.Series) -> dict:
        return {
            "rsi": float(row.get("rsi", np.nan)),
            "macd": float(row.get("macd", np.nan)),
            "macd_signal": float(row.get("macd_signal", np.nan)),
            "sma200": float(row.get("sma200", np.nan)),
        }

    @staticmethod
    def _position_pnl_pct(side: str, entry_price: float, current_price: float) -> float:
        """Direction-aware PnL %, per spec:
          LONG:  ((current - entry) / entry) * 100
          SHORT: ((entry - current) / entry) * 100
        """
        if side == "LONG":
            return ((current_price - entry_price) / entry_price) * 100.0
        if side == "SHORT":
            return ((entry_price - current_price) / entry_price) * 100.0
        raise ValueError(f"Unknown position side: {side!r}. Must be one of {VALID_SIDES}.")

    def open_position(self, symbol: str, side: str, price: float, row: pd.Series,
                       note: str = "", sentiment_score: Optional[float] = None) -> Optional[TradeRecord]:
        """Open a new fixed-margin LONG or SHORT position for `symbol`.

        Skips (returns None) if: `side` is invalid, the symbol already has an
        open position (either direction — hedge mode is disabled, so a symbol
        can never be simultaneously long and short), the concurrent-position
        cap is reached, or there isn't enough shared cash for the fixed
        margin allocation.
        """
        if side not in VALID_SIDES:
            raise ValueError(f"Unknown position side: {side!r}. Must be one of {VALID_SIDES}.")
        if self.portfolio.is_holding(symbol):
            return None  # one position per symbol max, regardless of direction
        if len(self.portfolio.active_positions) >= self.cfg.max_concurrent_positions:
            return None
        if self.portfolio.cash < self.cfg.allocation_per_trade or price <= 0:
            return None

        margin = self.cfg.allocation_per_trade
        coin_amount = margin / price
        ind = self._snapshot_indicators(row)
        position_id = self.next_position_id
        self.next_position_id += 1
        now_iso = datetime.now(timezone.utc).isoformat()

        self.portfolio.cash -= margin
        self.portfolio.active_positions[symbol] = PositionRecord(
            symbol=symbol,
            position_side=side,
            amount=coin_amount,
            entry_price=price,
            margin=margin,
            position_id=position_id,
            entry_time=now_iso,
            entry_rsi=ind["rsi"],
            entry_macd=ind["macd"],
            entry_sma200=ind["sma200"],
            entry_sentiment_score=sentiment_score,
        )

        trade = TradeRecord(
            id=self.next_trade_id,
            position_id=position_id,
            side="OPEN",
            position_side=side,
            reason="SIGNAL",
            symbol=symbol,
            price=price,
            amount=coin_amount,
            cash_after=self.portfolio.cash,
            timestamp=now_iso,
            note=note,
            sentiment_score=sentiment_score,
            **ind,
        )
        self.trade_log.append(trade)
        self.next_trade_id += 1
        self._log_console(trade)
        self._save()
        return trade

    def close_position(self, symbol: str, price: float, row: pd.Series, note: str = "",
                        reason: str = "SIGNAL", sentiment_score: Optional[float] = None) -> Optional[TradeRecord]:
        """Close `symbol`'s open position (LONG or SHORT) and return its
        margin plus/minus realized PnL to the shared cash pool.

        Realized PnL is floored so that returned proceeds never go negative —
        this simulator does not model a liquidation engine, so a position can
        lose at most the margin that was allocated to it.
        """
        position = self.portfolio.active_positions.get(symbol)
        if position is None or price <= 0:
            return None

        pnl_pct = self._position_pnl_pct(position.position_side, position.entry_price, price)
        proceeds = max(position.margin * (1 + pnl_pct / 100.0), 0.0)
        ind = self._snapshot_indicators(row)

        self.portfolio.cash += proceeds
        del self.portfolio.active_positions[symbol]

        trade = TradeRecord(
            id=self.next_trade_id,
            position_id=position.position_id,
            side="CLOSE",
            position_side=position.position_side,
            reason=reason,
            symbol=symbol,
            price=price,
            amount=position.amount,
            cash_after=self.portfolio.cash,
            timestamp=datetime.now(timezone.utc).isoformat(),
            entry_price=position.entry_price,
            pnl_pct=pnl_pct,
            sentiment_score=sentiment_score,
            note=note,
            **ind,
        )
        self.trade_log.append(trade)
        self.next_trade_id += 1
        self._log_console(trade)
        self._save()
        return trade

    def check_stop_loss_take_profit(self, symbol: str, current_price: float, row: pd.Series) -> Optional[TradeRecord]:
        """Independently monitor ONE symbol's open position (LONG or SHORT)
        against SL/TP, using the latest polled price.

        For a LONG:  loss when price falls, so SL triggers on a price drop and
                      TP triggers on a price rise (relative to entry).
        For a SHORT: loss when price rises, so SL triggers on a price rise and
                      TP triggers on a price drop (relative to entry) — this
                      falls directly out of using the same direction-aware
                      `_position_pnl_pct` for both sides.

        Sentiment is intentionally NOT consulted here: it is only a filter on
        new entries, never an override of an active risk-management exit.

        Note: this intentionally uses the LIVE (possibly still-forming) price,
        not the closed-candle price, because risk-management exits should react
        as fast as the data feed allows — unlike new entries/exits from the
        strategy signals, which must wait for candle confirmation.
        """
        position = self.portfolio.active_positions.get(symbol)
        if position is None:
            return None

        pnl_pct = self._position_pnl_pct(position.position_side, position.entry_price, current_price)

        if pnl_pct <= -abs(self.cfg.stop_loss_pct):
            return self.close_position(symbol, current_price, row,
                                        note=f"Auto Stop-Loss triggered at {pnl_pct:.2f}%", reason="STOP_LOSS")
        if pnl_pct >= abs(self.cfg.take_profit_pct):
            return self.close_position(symbol, current_price, row,
                                        note=f"Auto Take-Profit triggered at {pnl_pct:.2f}%", reason="TAKE_PROFIT")
        return None

    def _log_console(self, trade: TradeRecord) -> None:
        mode = "LIVE" if self.live else "PAPER"
        extra = f" | PnL: {trade.pnl_pct:+.2f}%" if trade.pnl_pct is not None else ""
        sent = f" | Sentiment: {trade.sentiment_score:+.2f}" if trade.sentiment_score is not None else ""
        print(f"[{mode}] {trade.timestamp} {trade.side} {trade.position_side} ({trade.reason}) {trade.symbol} "
              f"@ {trade.price:.2f} amount={trade.amount:.6f}{extra}{sent} — {trade.note}")


# ---------------------------------------------------------------------------
# End-of-Day Analyst Report
# ---------------------------------------------------------------------------

def _pair_trades_by_position(trade_log: list[TradeRecord]) -> list[dict]:
    """Group OPEN/CLOSE trades into closed (and possibly open) positions.

    `position_id` is unique across ALL symbols and BOTH directions, so this
    pairing is correct even when multiple different assets — some long, some
    short — are open at once.
    """
    positions: dict[int, dict] = {}
    for t in trade_log:
        pos = positions.setdefault(t.position_id, {"open": None, "close": None})
        if t.side == "OPEN":
            pos["open"] = t
        else:
            pos["close"] = t
    return [positions[k] for k in sorted(positions.keys())]


def _postmortem_for_position(pos: dict, symbol_df: Optional[pd.DataFrame], cfg: StrategyConfig) -> dict:
    open_t: Optional[TradeRecord] = pos.get("open")
    close_t: Optional[TradeRecord] = pos.get("close")

    if open_t is None:
        return {}  # malformed, shouldn't happen

    side = open_t.position_side
    sentiment_note = ""
    if open_t.sentiment_score is not None:
        sentiment_note = f" Entry sentiment score was {open_t.sentiment_score:+.2f} ({sentiment_label(open_t.sentiment_score, cfg.sentiment_reject_threshold).lower()})."

    if close_t is None:
        # Still open
        return {
            "position_id": open_t.position_id,
            "symbol": open_t.symbol,
            "side": side,
            "entry_time": open_t.timestamp,
            "exit_time": None,
            "entry_price": open_t.price,
            "exit_price": None,
            "pnl_pct": None,
            "reason": "OPEN",
            "analysis": (
                f"Position still open ({side} {open_t.symbol} entered at ${open_t.price:,.2f}, "
                f"RSI {open_t.rsi:.1f}).{sentiment_note} No post-mortem yet — will be evaluated once "
                f"closed by SELL/SIGNAL, Stop-Loss, or Take-Profit."
            ),
        }

    pnl = close_t.pnl_pct or 0.0
    analysis_parts: list[str] = []
    direction_word = "rose" if side == "LONG" else "fell"
    adverse_word = "fell" if side == "LONG" else "rose"

    if close_t.reason == "STOP_LOSS":
        analysis_parts.append(f"Hit Stop-Loss on {side} {close_t.symbol} for {pnl:.2f}% "
                               f"(price {adverse_word} against the position).")
        if side == "LONG" and open_t.rsi >= cfg.rsi_oversold - 5:
            analysis_parts.append(
                f"Entry RSI ({open_t.rsi:.1f}) was fairly close to the oversold threshold "
                f"({cfg.rsi_oversold:.0f}) rather than deeply oversold — the bounce may have been weak, "
                "making a fast reversal into the stop more likely."
            )
        elif side == "SHORT" and open_t.rsi <= cfg.rsi_overbought + 5:
            analysis_parts.append(
                f"Entry RSI ({open_t.rsi:.1f}) was fairly close to the overbought threshold "
                f"({cfg.rsi_overbought:.0f}) rather than deeply overbought — the rejection may have been weak, "
                "making a fast reversal into the stop more likely."
            )
        else:
            analysis_parts.append(
                "Entry conditions looked technically valid; the loss is more likely due to a sharp, "
                "fast move against the position rather than a flawed entry signal."
            )
        analysis_parts.append(
            f"Consider whether a wider stop (> {cfg.stop_loss_pct:.1f}%) or a volatility-based stop "
            "would have avoided a premature exit — check the data to confirm."
        )

    elif close_t.reason == "TAKE_PROFIT":
        analysis_parts.append(f"Take-Profit hit on {side} {close_t.symbol} for +{pnl:.2f}% — target achieved "
                               f"(price {direction_word} in the position's favor).")
        if symbol_df is not None and not symbol_df.empty:
            try:
                exit_ts = pd.to_datetime(close_t.timestamp)
                after = symbol_df[symbol_df.index > exit_ts]
                if not after.empty:
                    if side == "LONG":
                        extreme_after = after["high"].max()
                        upside_missed = ((extreme_after - close_t.price) / close_t.price) * 100.0
                    else:
                        extreme_after = after["low"].min()
                        upside_missed = ((close_t.price - extreme_after) / close_t.price) * 100.0
                    if upside_missed > cfg.take_profit_pct * 0.5:
                        analysis_parts.append(
                            f"Price continued moving in the position's favor to ${extreme_after:,.2f} after the "
                            f"exit (+{upside_missed:.2f}% beyond the close price) — the take-profit target may "
                            "have been set too tight, leaving additional gains on the table."
                        )
                    else:
                        analysis_parts.append("Price did not meaningfully extend beyond the exit level afterward — target sizing looked reasonable.")
            except Exception:  # noqa: BLE001 - post-mortem must never crash the report
                pass

    else:  # normal SIGNAL-based close
        if pnl > 0:
            analysis_parts.append(f"Profitable {side} exit on {close_t.symbol} (+{pnl:.2f}%).")
            trend_ok = (side == "LONG" and close_t.sma200 and close_t.price > close_t.sma200) or \
                       (side == "SHORT" and close_t.sma200 and close_t.price < close_t.sma200)
            if trend_ok:
                analysis_parts.append(f"Price stayed on the correct side of SMA200 for the duration — the "
                                       f"long-term trend filter worked as intended for this {side.lower()}.")
            analysis_parts.append("Exit was triggered by an RSI extreme or an opposing MACD cross, consistent "
                                   "with the strategy's exit rules.")
        else:
            analysis_parts.append(f"Losing {side} exit on {close_t.symbol} ({pnl:.2f}%) via strategy signal (not SL/TP).")
            momentum_against = (side == "LONG" and close_t.macd is not None and close_t.macd_signal is not None
                                 and close_t.macd < close_t.macd_signal) or \
                                (side == "SHORT" and close_t.macd is not None and close_t.macd_signal is not None
                                 and close_t.macd > close_t.macd_signal)
            if momentum_against:
                analysis_parts.append("MACD crossed against the position shortly after entry — momentum may not "
                                       "have been strong enough to confirm the entry.")
            analysis_parts.append("Review whether the RSI/MACD confirmation window was too early relative to the "
                                   "actual trend change.")

    analysis_parts.append(sentiment_note.strip())

    return {
        "position_id": open_t.position_id,
        "symbol": open_t.symbol,
        "side": side,
        "entry_time": open_t.timestamp,
        "exit_time": close_t.timestamp,
        "entry_price": open_t.price,
        "exit_price": close_t.price,
        "pnl_pct": pnl,
        "reason": close_t.reason,
        "analysis": " ".join(p for p in analysis_parts if p),
    }


def generate_eod_report(trade_log: list[TradeRecord], data: dict[str, pd.DataFrame], cfg: StrategyConfig) -> list[dict]:
    """Build the full End-of-Day Analyst Report: one row per position (open or
    closed, LONG or SHORT), across every symbol traded this session."""
    positions = _pair_trades_by_position(trade_log)
    report = []
    for p in positions:
        open_t = p.get("open")
        symbol_df = data.get(open_t.symbol) if open_t else None
        r = _postmortem_for_position(p, symbol_df, cfg)
        if r:
            report.append(r)
    return report


def eod_report_to_markdown(report: list[dict], portfolio: Portfolio, live_prices: dict[str, float], cfg: StrategyConfig) -> str:
    total_value = portfolio.total_value(live_prices)
    net_pnl_pct = ((total_value - cfg.initial_cash) / cfg.initial_cash) * 100.0

    lines = [
        "# End-of-Day Analyst Report",
        f"_Generated: {datetime.now(timezone.utc).isoformat()}_",
        "",
        f"- Starting balance: ${cfg.initial_cash:,.2f}",
        f"- Current portfolio value: ${total_value:,.2f}",
        f"- Net P/L: {net_pnl_pct:+.2f}%",
        f"- Remaining cash: ${portfolio.cash:,.2f}",
        f"- Active positions: {len(portfolio.active_positions)} / {cfg.max_concurrent_positions}",
        f"- Closed positions: {sum(1 for r in report if r['reason'] != 'OPEN')}",
        "",
        "| # | Symbol | Side | Entry Time | Exit Time | Entry $ | Exit $ | PnL % | Reason | Analysis |",
        "|---|--------|------|-----------|-----------|---------|--------|-------|--------|----------|",
    ]
    for r in report:
        exit_price = f"{r['exit_price']:.2f}" if r["exit_price"] is not None else "—"
        exit_time = r["exit_time"] or "—"
        pnl = f"{r['pnl_pct']:+.2f}%" if r["pnl_pct"] is not None else "—"
        lines.append(
            f"| {r['position_id']} | {r['symbol']} | {r['side']} | {r['entry_time']} | {exit_time} | "
            f"{r['entry_price']:.2f} | {exit_price} | {pnl} | {r['reason']} | {r['analysis'].replace('|', '/')} |"
        )
    return "\n".join(lines)


def eod_report_to_csv(report: list[dict]) -> str:
    if not report:
        return "position_id,symbol,side,entry_time,exit_time,entry_price,exit_price,pnl_pct,reason,analysis\n"
    df = pd.DataFrame(report)
    return df.to_csv(index=False)


# ---------------------------------------------------------------------------
# Terminal output helpers
# ---------------------------------------------------------------------------

def print_radar_summary(data: dict[str, pd.DataFrame], errors: dict[str, str], executor: TradeExecutor,
                         sentiment_data: Optional[dict[str, dict]] = None, fng: Optional[dict] = None) -> None:
    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()}
    total_value = executor.portfolio.total_value(live_prices)
    net_pnl_pct = ((total_value - executor.cfg.initial_cash) / executor.cfg.initial_cash) * 100.0

    print("=" * 112)
    print(f"Trade Tool — Multi-Asset Long/Short Radar  ({datetime.now(timezone.utc).isoformat()})")
    if fng is not None:
        fng_txt = (f"{fng['value']} ({fng['classification']})" if fng.get("value") is not None
                   else f"unavailable ({fng.get('error', 'unknown error')})")
        print(f"Global Fear & Greed Index: {fng_txt}")
    print("=" * 112)
    header = f"{'Symbol':<10}{'Price':>12}{'RSI':>8}{'MACD':>10}{'Position':>10}{'Sentiment':>12}{'Signal':>26}"
    print(header)
    print("-" * 112)
    for symbol in data:
        df = data[symbol]
        live_row = get_live_row(df)
        confirmed_row = get_confirmed_row(df)
        current_side = executor.portfolio.side_of(symbol)
        sent = (sentiment_data or {}).get(symbol, {})
        sent_score = sent.get("sentiment_score")
        status = SignalGenerator.evaluate(
            confirmed_row, current_side,
            sentiment_score=sent_score,
            sentiment_reject_threshold=executor.cfg.sentiment_reject_threshold,
            enable_sentiment_filter=executor.cfg.enable_sentiment_filter,
        )
        position_txt = current_side if current_side else "flat"
        sent_txt = f"{sent_score:+.2f}" if sent_score is not None else "n/a"
        print(f"{symbol:<10}{live_row['close']:>12.2f}{live_row['rsi']:>8.1f}"
              f"{live_row['macd']:>10.4f}{position_txt:>10}{sent_txt:>12}{status['label']:>26}")
    for symbol, err in errors.items():
        print(f"{symbol:<10}  ERROR: {err}")
    print("-" * 112)
    print(f"Cash: ${executor.portfolio.cash:,.2f}   Active positions: "
          f"{len(executor.portfolio.active_positions)}/{executor.cfg.max_concurrent_positions}   "
          f"Total value: ${total_value:,.2f}   Net P/L: {net_pnl_pct:+.2f}%")
    print("=" * 112)


def print_eod_report_to_console(executor: TradeExecutor, data: dict[str, pd.DataFrame], cfg: StrategyConfig) -> None:
    report = generate_eod_report(executor.trade_log, data, cfg)
    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()} if data else {}
    print(eod_report_to_markdown(report, executor.portfolio, live_prices, cfg))


# ---------------------------------------------------------------------------
# Core pipeline (shared by both terminal and web modes)
# ---------------------------------------------------------------------------

def compute_signals(raw_df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """Indicators + signal columns for a single symbol's OHLCV dataframe."""
    with_indicators = TechnicalIndicators.apply_all(raw_df, cfg)
    return SignalGenerator(cfg).generate(with_indicators)


def run_scan(symbols: list[str], timeframe: str, limit: int, cfg: StrategyConfig
             ) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """Fetch + compute indicators/signals for every symbol in the watchlist."""
    fetcher = DataFetcher("binance")
    raw_data, errors = fetcher.fetch_all(symbols, timeframe, limit)
    data = {sym: compute_signals(df, cfg) for sym, df in raw_data.items()}
    return data, errors


def evaluate_and_trade_symbol(df: pd.DataFrame, executor: TradeExecutor, symbol: str,
                               sentiment_score: Optional[float] = None) -> Optional[TradeRecord]:
    """Single decision step for ONE symbol, called once per polling cycle. No-repaint safe.

    1. Stop-Loss / Take-Profit are checked first, against the live price
       (sentiment is never consulted here — see `check_stop_loss_take_profit`).
    2. If no SL/TP fired, evaluate the strategy signal (entry or exit,
       whichever is contextually relevant given the current position side —
       or lack thereof) on the last CLOSED candle, applying the sentiment
       veto to NEW entries only, and act at most once per distinct closed
       candle for THIS symbol.
    """
    live_row = get_live_row(df)
    current_price = float(live_row["close"])

    sl_tp_trade = executor.check_stop_loss_take_profit(symbol, current_price, live_row)
    if sl_tp_trade is not None:
        return sl_tp_trade

    confirmed_row = get_confirmed_row(df)
    confirmed_ts = confirmed_row.name.isoformat() if hasattr(confirmed_row.name, "isoformat") else str(confirmed_row.name)

    if confirmed_ts == executor.last_processed_ts.get(symbol):
        return None  # already acted on this closed candle for this symbol

    current_side = executor.portfolio.side_of(symbol)
    status = SignalGenerator.evaluate(
        confirmed_row, current_side,
        sentiment_score=sentiment_score,
        sentiment_reject_threshold=executor.cfg.sentiment_reject_threshold,
        enable_sentiment_filter=executor.cfg.enable_sentiment_filter,
    )

    executed = None
    close_price = float(confirmed_row["close"])
    if status["action"] == "OPEN_LONG":
        executed = executor.open_position(symbol, "LONG", close_price, confirmed_row,
                                           note="Strategy signal (closed candle)", sentiment_score=sentiment_score)
    elif status["action"] == "OPEN_SHORT":
        executed = executor.open_position(symbol, "SHORT", close_price, confirmed_row,
                                           note="Strategy signal (closed candle)", sentiment_score=sentiment_score)
    elif status["action"] in ("CLOSE_LONG", "CLOSE_SHORT"):
        executed = executor.close_position(symbol, close_price, confirmed_row,
                                            note="Strategy signal (closed candle)", reason="SIGNAL",
                                            sentiment_score=sentiment_score)

    executor.last_processed_ts[symbol] = confirmed_ts
    executor._save()
    return executed


def evaluate_and_trade_all(data: dict[str, pd.DataFrame], executor: TradeExecutor,
                            sentiment_data: Optional[dict[str, dict]] = None) -> list[TradeRecord]:
    """Run the per-symbol decision step across the whole watchlist."""
    executed = []
    for symbol, df in data.items():
        sent = (sentiment_data or {}).get(symbol, {})
        trade = evaluate_and_trade_symbol(df, executor, symbol, sentiment_score=sent.get("sentiment_score"))
        if trade is not None:
            executed.append(trade)
    return executed


# ---------------------------------------------------------------------------
# Terminal / CLI mode
# ---------------------------------------------------------------------------

def run_cli() -> None:
    parser = argparse.ArgumentParser(description="Trade Tool — multi-asset long/short terminal mode")
    parser.add_argument("--symbols", nargs="+", default=WATCHLIST, help="Symbols to scan")
    parser.add_argument("--timeframe", default=DEFAULT_TIMEFRAME, choices=SUPPORTED_TIMEFRAMES)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--loop", action="store_true", help="Keep polling every 60s (run unattended)")
    parser.add_argument("--report", action="store_true", help="Print the End-of-Day report from trades.json and exit")
    parser.add_argument("--reset", action="store_true", help="Reset the simulated portfolio and exit")
    parser.add_argument("--no-sentiment", action="store_true", help="Disable the sentiment entry filter for this run")
    args = parser.parse_args()

    cfg = StrategyConfig()
    if args.no_sentiment:
        cfg.enable_sentiment_filter = False
    executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
    analyzer = SentimentAnalyzer(cfg)

    if args.reset:
        executor.reset()
        print("Portfolio reset to initial state.")
        return

    if args.report:
        try:
            data, errors = run_scan(args.symbols, args.timeframe, args.limit, cfg)
            for sym, err in errors.items():
                print(f"WARNING: could not refresh {sym} for lookahead analysis: {err}")
        except RuntimeError as e:
            print(f"Could not refresh price data for lookahead analysis ({e}); "
                  f"generating report without post-exit price context.")
            data = {}
        print_eod_report_to_console(executor, data, cfg)
        return

    while True:
        try:
            data, errors = run_scan(args.symbols, args.timeframe, args.limit, cfg)
            sentiment_data, fng = gather_sentiment(list(data.keys()), analyzer)
            evaluate_and_trade_all(data, executor, sentiment_data)
            print_radar_summary(data, errors, executor, sentiment_data, fng)
        except Exception as e:  # noqa: BLE001 - keep the unattended loop alive
            print(f"ERROR during scan cycle: {e}")

        if not args.loop:
            break
        time.sleep(60)


# ---------------------------------------------------------------------------
# Streamlit web mode
# ---------------------------------------------------------------------------

def run_streamlit_app() -> None:
    import streamlit as st
    import plotly.graph_objects as go

    st.set_page_config(page_title="Trade Tool — Long/Short Radar", layout="wide", page_icon="📡")

    cfg = StrategyConfig()

    # --- Sidebar -----------------------------------------------------------
    st.sidebar.title("⚙️ Settings")
    timeframe = st.sidebar.selectbox("Timeframe (applies to all symbols)", options=SUPPORTED_TIMEFRAMES,
                                      index=SUPPORTED_TIMEFRAMES.index("1h"))
    chart_symbol = st.sidebar.selectbox("📈 Select Chart to View", options=WATCHLIST, index=0)
    candles_to_show = st.sidebar.slider("Candles on chart", min_value=50, max_value=100, value=75, step=5)
    auto_refresh = st.sidebar.checkbox("Auto-refresh every 60s", value=False)

    st.sidebar.markdown("---")
    st.sidebar.subheader("Risk & Allocation")
    cfg.stop_loss_pct = st.sidebar.number_input("Stop-Loss %", min_value=0.1, max_value=50.0,
                                                 value=cfg.stop_loss_pct, step=0.1)
    cfg.take_profit_pct = st.sidebar.number_input("Take-Profit %", min_value=0.1, max_value=100.0,
                                                   value=cfg.take_profit_pct, step=0.1)
    cfg.max_concurrent_positions = st.sidebar.number_input("Max Concurrent Positions", min_value=1, max_value=len(WATCHLIST),
                                                             value=cfg.max_concurrent_positions, step=1)
    cfg.allocation_per_trade = st.sidebar.number_input("Margin per Trade ($)", min_value=10.0, max_value=cfg.initial_cash,
                                                         value=cfg.allocation_per_trade, step=10.0)

    st.sidebar.markdown("---")
    st.sidebar.subheader("Sentiment Filter")
    cfg.enable_sentiment_filter = st.sidebar.checkbox("Enable sentiment veto on entries", value=cfg.enable_sentiment_filter)
    cfg.sentiment_reject_threshold = st.sidebar.slider("Sentiment reject threshold (|score|)", min_value=0.0, max_value=1.0,
                                                         value=cfg.sentiment_reject_threshold, step=0.05)

    st.sidebar.markdown("---")
    st.sidebar.caption(
        "LONG: price > SMA200, RSI oversold & turning up, MACD crosses up — blocked if sentiment < "
        "-threshold. Exit on RSI overbought or MACD cross down.\n\n"
        "SHORT: price < SMA200, RSI overbought & turning down, MACD crosses down — blocked if sentiment > "
        "+threshold. Exit on RSI oversold or MACD cross up.\n\n"
        "Sentiment never blocks an exit or a Stop-Loss/Take-Profit. All decisions use the last CLOSED "
        "candle only, per symbol. One position (either direction) per symbol max. Simplified 1x margin "
        "simulation — no funding/liquidation modeled. Paper trading only."
    )

    if st.sidebar.button("🗑️ Reset Simulated Portfolio", width="stretch"):
        reset_executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
        reset_executor.reset()
        st.session_state.pop("executor", None)
        st.sidebar.success("Portfolio reset. Reloading...")
        st.rerun()

    st.title("📡 Trade Tool — Multi-Asset Long/Short Radar & Portfolio Manager")
    st.caption(f"Data source: Binance (public API via ccxt) · scanning {len(WATCHLIST)} symbols · {timeframe} · "
               f"decisions confirmed on closed candles only · long & short enabled · sentiment-filtered entries")

    # --- Persistent executor & sentiment analyzer (loaded once per session) --
    if "executor" not in st.session_state:
        st.session_state.executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
    executor: TradeExecutor = st.session_state.executor
    executor.cfg.stop_loss_pct = cfg.stop_loss_pct
    executor.cfg.take_profit_pct = cfg.take_profit_pct
    executor.cfg.max_concurrent_positions = cfg.max_concurrent_positions
    executor.cfg.allocation_per_trade = cfg.allocation_per_trade
    executor.cfg.enable_sentiment_filter = cfg.enable_sentiment_filter
    executor.cfg.sentiment_reject_threshold = cfg.sentiment_reject_threshold

    if "sentiment_analyzer" not in st.session_state:
        st.session_state.sentiment_analyzer = SentimentAnalyzer(cfg)
    analyzer: SentimentAnalyzer = st.session_state.sentiment_analyzer
    analyzer.cfg = cfg  # keep weights/thresholds in sync with the sidebar

    # --- Cached multi-symbol scan --------------------------------------------
    @st.cache_data(ttl=55, show_spinner=f"Scanning {len(WATCHLIST)} symbols...")
    def _scan(symbols: tuple, timeframe: str, limit: int, _cfg: StrategyConfig):
        return run_scan(list(symbols), timeframe, limit, _cfg)

    data, errors = _scan(tuple(WATCHLIST), timeframe, DEFAULT_LIMIT, cfg)

    if not data:
        st.error("Could not load market data for any symbol. Check your network connection and try again.")
        for sym, err in errors.items():
            st.caption(f"{sym}: {err}")
        st.stop()

    if errors:
        with st.expander(f"⚠️ {len(errors)} symbol(s) failed to fetch this cycle"):
            for sym, err in errors.items():
                st.caption(f"**{sym}**: {err}")

    # Sentiment has its own internal TTL cache (independent of the 55s price cache), so this is cheap.
    sentiment_data, fng = gather_sentiment(list(data.keys()), analyzer)

    # Evaluate SL/TP + confirmed-candle signal exactly once per data refresh, for every symbol.
    evaluate_and_trade_all(data, executor, sentiment_data)
    print_radar_summary(data, errors, executor, sentiment_data, fng)  # also log to terminal

    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()}

    # --- Sentiment banner -----------------------------------------------------
    scol1, scol2, scol3 = st.columns(3)
    if fng.get("value") is not None:
        scol1.metric("Fear & Greed Index", f"{fng['value']} — {fng['classification']}")
    else:
        scol1.metric("Fear & Greed Index", "Unavailable")
        scol1.caption(f"⚠️ {fng.get('error', 'unknown error')}")
    scol2.metric("Sentiment Filter", "Enabled" if cfg.enable_sentiment_filter else "Disabled")
    scol3.metric("Reject Threshold", f"±{cfg.sentiment_reject_threshold:.2f}")

    # --- Metrics bar ---------------------------------------------------------
    total_value = executor.portfolio.total_value(live_prices)
    net_pnl_pct = ((total_value - cfg.initial_cash) / cfg.initial_cash) * 100.0

    mcol1, mcol2, mcol3, mcol4 = st.columns(4)
    mcol1.metric("Total Portfolio Value", f"${total_value:,.2f}", delta=f"{net_pnl_pct:+.2f}%")
    mcol2.metric("Net P/L vs $1,000", f"{net_pnl_pct:+.2f}%")
    mcol3.metric("Remaining Cash", f"${executor.portfolio.cash:,.2f}")
    mcol4.metric("Active Positions", f"{len(executor.portfolio.active_positions)} / {cfg.max_concurrent_positions}")

    # --- Live Radar Scanner Table --------------------------------------------
    st.subheader("📡 Live Radar Scanner")
    radar_rows = []
    for symbol in WATCHLIST:
        if symbol not in data:
            radar_rows.append({
                "Symbol": symbol, "Price": None, "RSI(14)": None, "MACD": "Error",
                "Position": "—", "Sentiment": "—", "Signal": "FETCH ERROR",
            })
            continue
        df = data[symbol]
        live_row = get_live_row(df)
        confirmed_row = get_confirmed_row(df)
        current_side = executor.portfolio.side_of(symbol)
        sent = sentiment_data.get(symbol, {})
        sent_score = sent.get("sentiment_score")
        status = SignalGenerator.evaluate(
            confirmed_row, current_side,
            sentiment_score=sent_score,
            sentiment_reject_threshold=cfg.sentiment_reject_threshold,
            enable_sentiment_filter=cfg.enable_sentiment_filter,
        )
        macd_state = "Bullish" if live_row["macd"] > live_row["macd_signal"] else "Bearish"
        sent_display = (f"{sent_score:+.2f} ({sentiment_label(sent_score, cfg.sentiment_reject_threshold)})"
                         if sent_score is not None else "n/a")
        radar_rows.append({
            "Symbol": symbol,
            "Price": round(float(live_row["close"]), 2),
            "RSI(14)": round(float(live_row["rsi"]), 1),
            "MACD": macd_state,
            "Position": current_side if current_side else "Flat",
            "Sentiment": sent_display,
            "Signal": status["label"],
        })
    radar_df = pd.DataFrame(radar_rows)
    st.dataframe(radar_df, width="stretch", hide_index=True)

    # --- Active Positions Table ----------------------------------------------
    st.subheader("💼 Active Positions")
    if executor.portfolio.active_positions:
        pos_rows = []
        for symbol, pos in executor.portfolio.active_positions.items():
            current_price = live_prices.get(symbol, pos.entry_price)
            unrealized_pct = TradeExecutor._position_pnl_pct(pos.position_side, pos.entry_price, current_price)
            pos_rows.append({
                "Symbol": symbol,
                "Side": pos.position_side,
                "Amount": round(pos.amount, 6),
                "Margin ($)": round(pos.margin, 2),
                "Entry Price": round(pos.entry_price, 2),
                "Current Price": round(current_price, 2),
                "Unrealized P/L %": round(unrealized_pct, 2),
                "Entry Sentiment": (f"{pos.entry_sentiment_score:+.2f}" if pos.entry_sentiment_score is not None else "n/a"),
                "Entry Time": pos.entry_time,
            })
        pos_df = pd.DataFrame(pos_rows)
        st.dataframe(pos_df, width="stretch", hide_index=True)
    else:
        st.caption("No active positions — fully in cash.")

    # --- Chart for the selected symbol only -----------------------------------
    st.subheader(f"📈 Chart: {chart_symbol}")
    if chart_symbol not in data:
        st.warning(f"No data available for {chart_symbol} this cycle "
                    f"({errors.get(chart_symbol, 'unknown error')}).")
    else:
        chart_df = data[chart_symbol].tail(candles_to_show)

        fig = go.Figure()
        fig.add_trace(go.Candlestick(
            x=chart_df.index,
            open=chart_df["open"], high=chart_df["high"],
            low=chart_df["low"], close=chart_df["close"],
            name=chart_symbol,
        ))
        fig.add_trace(go.Scatter(
            x=chart_df.index, y=chart_df["sma200"],
            mode="lines", name="SMA 200",
            line=dict(color="#3366ff", width=1.5),
        ))

        long_entries = chart_df[chart_df["long_entry"]]
        long_exits = chart_df[chart_df["long_exit"]]
        short_entries = chart_df[chart_df["short_entry"]]
        short_exits = chart_df[chart_df["short_exit"]]

        fig.add_trace(go.Scatter(
            x=long_entries.index, y=long_entries["low"] * 0.998,
            mode="markers", name="LONG ENTRY",
            marker=dict(symbol="triangle-up", size=14, color="#00cc44", line=dict(width=1, color="black")),
        ))
        fig.add_trace(go.Scatter(
            x=long_exits.index, y=long_exits["high"] * 1.002,
            mode="markers", name="LONG EXIT",
            marker=dict(symbol="triangle-down", size=12, color="#ffaa00", line=dict(width=1, color="black")),
        ))
        fig.add_trace(go.Scatter(
            x=short_entries.index, y=short_entries["high"] * 1.002,
            mode="markers", name="SHORT ENTRY",
            marker=dict(symbol="triangle-down", size=14, color="#ff3333", line=dict(width=1, color="black")),
        ))
        fig.add_trace(go.Scatter(
            x=short_exits.index, y=short_exits["low"] * 0.998,
            mode="markers", name="SHORT EXIT",
            marker=dict(symbol="triangle-up", size=12, color="#00bfff", line=dict(width=1, color="black")),
        ))

        fig.update_layout(
            height=550,
            xaxis_rangeslider_visible=False,
            template="plotly_dark",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            margin=dict(l=10, r=10, t=30, b=10),
        )
        st.plotly_chart(fig, width="stretch")

        with st.expander("Show RSI & MACD sub-charts"):
            sub1, sub2 = st.columns(2)

            rsi_fig = go.Figure()
            rsi_fig.add_trace(go.Scatter(x=chart_df.index, y=chart_df["rsi"], name="RSI", line=dict(color="#ffaa00")))
            rsi_fig.add_hline(y=70, line_dash="dash", line_color="red")
            rsi_fig.add_hline(y=35, line_dash="dash", line_color="green")
            rsi_fig.update_layout(height=300, template="plotly_dark", title="RSI (14)",
                                   margin=dict(l=10, r=10, t=40, b=10))
            sub1.plotly_chart(rsi_fig, width="stretch")

            macd_fig = go.Figure()
            macd_fig.add_trace(go.Scatter(x=chart_df.index, y=chart_df["macd"], name="MACD", line=dict(color="#00bfff")))
            macd_fig.add_trace(go.Scatter(x=chart_df.index, y=chart_df["macd_signal"], name="Signal", line=dict(color="#ff66cc")))
            macd_fig.add_trace(go.Bar(x=chart_df.index, y=chart_df["macd_hist"], name="Histogram", marker_color="gray"))
            macd_fig.update_layout(height=300, template="plotly_dark", title="MACD (12, 26, 9)",
                                    margin=dict(l=10, r=10, t=40, b=10))
            sub2.plotly_chart(macd_fig, width="stretch")

        confirmed_row = get_confirmed_row(data[chart_symbol])
        current_side = executor.portfolio.side_of(chart_symbol)
        chart_sent = sentiment_data.get(chart_symbol, {})
        confirmed_status = SignalGenerator.evaluate(
            confirmed_row, current_side,
            sentiment_score=chart_sent.get("sentiment_score"),
            sentiment_reject_threshold=cfg.sentiment_reject_threshold,
            enable_sentiment_filter=cfg.enable_sentiment_filter,
        )
        banner_colors = {
            "green": ("#0d3b1f", "#00ff66"),
            "red": ("#3b0d0d", "#ff5555"),
            "orange": ("#3b2a0d", "#ffaa00"),
            "blue": ("#0d1f3b", "#3399ff"),
            "purple": ("#2a0d3b", "#bb66ff"),
            "gray": ("#2b2b2b", "#bbbbbb"),
        }
        bg, fg = banner_colors[confirmed_status["color"]]
        sent_score_val = chart_sent.get("sentiment_score")
        sent_line = (f"Asset sentiment: {sent_score_val:+.2f} "
                     f"({sentiment_label(sent_score_val, cfg.sentiment_reject_threshold)}) — "
                     f"F&G {fng.get('value', 'n/a')}, news source: {chart_sent.get('news_source', 'n/a')} "
                     f"({chart_sent.get('news_headline_count', 0)} headlines)" if sent_score_val is not None
                     else "Asset sentiment: unavailable this cycle")
        st.markdown(
            f"""
            <div style="
                background-color:{bg};
                border: 2px solid {fg};
                border-radius: 12px;
                padding: 24px;
                text-align: center;
                margin-top: 20px;
            ">
                <div style="font-size: 32px; font-weight: 800; color:{fg};">{chart_symbol} — {confirmed_status['label']}</div>
                <div style="font-size: 15px; color:{fg}; opacity:0.85; margin-top:6px;">{confirmed_status['reason']}</div>
                <div style="font-size: 12px; color:{fg}; opacity:0.7; margin-top:6px;">{sent_line}</div>
                <div style="font-size: 12px; color:{fg}; opacity:0.6; margin-top:4px;">Based on last closed candle: {confirmed_row.name}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # --- Raw trade log -----------------------------------------------------
    with st.expander("📒 Raw trade log (persisted in trades.json)"):
        if executor.trade_log:
            log_df = pd.DataFrame([t.to_dict() for t in executor.trade_log])
            st.dataframe(log_df, width="stretch", hide_index=True)
        else:
            st.caption("No simulated trades yet.")

    # --- End-of-Day Analyst Report ------------------------------------------
    st.markdown("---")
    st.header("📊 End-of-Day Analyst Report")
    st.caption("A rule-based, direction-aware post-mortem for every closed position this session, across every "
               "symbol — what worked, what didn't, and why.")

    report = generate_eod_report(executor.trade_log, data, cfg)

    if not report:
        st.info("No trades have been executed yet. The report will populate once a position is opened and closed.")
    else:
        for r in report:
            is_open = r["reason"] == "OPEN"
            pnl_txt = f"{r['pnl_pct']:+.2f}%" if r["pnl_pct"] is not None else "OPEN"
            icon = "🟡" if is_open else ("🟢" if r["pnl_pct"] >= 0 else "🔴")
            side_icon = "⬆️" if r["side"] == "LONG" else "⬇️"
            with st.container(border=True):
                st.markdown(f"**{icon} Position #{r['position_id']} — {side_icon} {r['side']} {r['symbol']} — "
                            f"{pnl_txt} ({r['reason']})**")
                st.caption(f"Entry: {r['entry_time']} @ ${r['entry_price']:,.2f}"
                           + (f"  →  Exit: {r['exit_time']} @ ${r['exit_price']:,.2f}" if not is_open else ""))
                st.write(r["analysis"])

        st.subheader("Export")
        md_report = eod_report_to_markdown(report, executor.portfolio, live_prices, cfg)
        csv_report = eod_report_to_csv(report)

        ecol1, ecol2 = st.columns(2)
        ecol1.download_button(
            "⬇️ Export Report (Markdown)",
            data=md_report,
            file_name=f"eod_report_{datetime.now().strftime('%Y%m%d_%H%M')}.md",
            mime="text/markdown",
            width="stretch",
        )
        ecol2.download_button(
            "⬇️ Export Report (CSV)",
            data=csv_report,
            file_name=f"eod_report_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv",
            width="stretch",
        )

    if auto_refresh:
        time.sleep(60)
        st.rerun()


# ---------------------------------------------------------------------------
# Entry point — detect whether we're running under `streamlit run` or `python`
# ---------------------------------------------------------------------------

def _running_under_streamlit() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx() is not None
    except Exception:  # noqa: BLE001
        return False


if _running_under_streamlit():
    run_streamlit_app()
elif __name__ == "__main__":
    run_cli()
