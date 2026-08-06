"""Sentiment analysis — Fear & Greed Index + keyword-scored news headlines."""

from __future__ import annotations

import os
import re
import time
from typing import Optional

from trade_tool.config import StrategyConfig

try:
    import requests
except ImportError:
    requests = None  # Sentiment features degrade gracefully; core trading still works without it.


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
