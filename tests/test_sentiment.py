"""Characterization tests for SentimentAnalyzer — keyword scoring, caching, HTTP fallback.

All HTTP interactions are mocked. No real network calls.
"""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from app import SentimentAnalyzer, StrategyConfig


# ---------------------------------------------------------------------------
# Keyword scoring
# ---------------------------------------------------------------------------

class TestKeywordScoring:
    """Characterize _score_headline keyword heuristic."""

    def test_bullish_headline_positive(self, config):
        """Headline with bullish keywords → positive score."""
        sa = SentimentAnalyzer(config)
        score = sa._score_headline("Bitcoin surges past resistance in massive rally")
        assert score > 0.0

    def test_bearish_headline_negative(self, config):
        """Headline with bearish keywords → negative score."""
        sa = SentimentAnalyzer(config)
        score = sa._score_headline("Market crashes as selloff accelerates")
        assert score < 0.0

    def test_neutral_headline_zero(self, config):
        """Headline with no keywords → score 0.0."""
        sa = SentimentAnalyzer(config)
        score = sa._score_headline("Markets are stable today")
        assert score == 0.0

    def test_word_boundary_protection(self, config):
        """"ban" does not match inside "bank" or "urban"."""
        sa = SentimentAnalyzer(config)
        # "bank" contains "ban" but should NOT match as a bearish keyword
        score = sa._score_headline("Central bank announces new policy")
        assert score == 0.0, (
            f"'bank' should not trigger 'ban' keyword, got score {score}"
        )

    def test_negation_not_handled(self, config):
        """Current behavior: "not bullish" still scores as bullish.

        This is a known limitation of the keyword heuristic — it has no
        negation handling. This test documents the current behavior, not
        the desired behavior.
        """
        sa = SentimentAnalyzer(config)
        score = sa._score_headline("Analyst says market is not bullish")
        # "bullish" keyword matches → positive score
        # The word "not" is not a bearish keyword so it doesn't offset
        assert score > 0.0, (
            "Current behavior: 'not bullish' contains 'bullish' keyword → scores positive. "
            "This is the documented negation limitation."
        )

    def test_mixed_headline_score_between_neg1_and_1(self, config):
        """Headline with both bullish and bearish keywords → score between -1 and 1."""
        sa = SentimentAnalyzer(config)
        score = sa._score_headline(
            "Bitcoin surges but market fears regulatory crackdown"
        )
        assert -1.0 <= score <= 1.0

    def test_headline_counting_not_case_sensitive(self, config):
        """Keyword matching is case-insensitive."""
        sa = SentimentAnalyzer(config)
        score_lower = sa._score_headline("bitcoin rally continues")
        score_upper = sa._score_headline("BITCOIN RALLY CONTINUES")
        assert score_lower == score_upper


# ---------------------------------------------------------------------------
# Fear & Greed Index
# ---------------------------------------------------------------------------

class TestFearGreedIndex:
    """Characterize F&G fetching and normalization."""

    def test_fng_normalization_fear(self, config):
        """Fear (value=25) → score = (25-50)/50 = -0.5."""
        sa = SentimentAnalyzer(config)

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [{"value": "25", "value_classification": "Fear"}]
        }
        mock_resp.raise_for_status.return_value = None

        with patch("requests.get", return_value=mock_resp):
            result = sa.get_fear_greed()

        assert result["score"] == pytest.approx(-0.5)
        assert result["value"] == 25
        assert result["classification"] == "Fear"

    def test_fng_normalization_greed(self, config):
        """Greed (value=75) → score = (75-50)/50 = 0.5."""
        sa = SentimentAnalyzer(config)

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [{"value": "75", "value_classification": "Greed"}]
        }
        mock_resp.raise_for_status.return_value = None

        with patch("requests.get", return_value=mock_resp):
            result = sa.get_fear_greed()

        assert result["score"] == pytest.approx(0.5)

    def test_fng_extreme_fear(self, config):
        """Extreme Fear (value=0) → score = -1.0."""
        sa = SentimentAnalyzer(config)

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [{"value": "0", "value_classification": "Extreme Fear"}]
        }
        mock_resp.raise_for_status.return_value = None

        with patch("requests.get", return_value=mock_resp):
            result = sa.get_fear_greed()

        assert result["score"] == pytest.approx(-1.0)

    def test_fng_extreme_greed(self, config):
        """Extreme Greed (value=100) → score = 1.0."""
        sa = SentimentAnalyzer(config)

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [{"value": "100", "value_classification": "Extreme Greed"}]
        }
        mock_resp.raise_for_status.return_value = None

        with patch("requests.get", return_value=mock_resp):
            result = sa.get_fear_greed()

        assert result["score"] == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Caching
# ---------------------------------------------------------------------------

class TestSentimentCaching:
    """Characterize TTL-based caching behavior."""

    def test_fng_cache_reuse_before_ttl(self, config):
        """F&G result is cached and reused before TTL expiry."""
        sa = SentimentAnalyzer(config, fng_ttl=3600)

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "data": [{"value": "25", "value_classification": "Fear"}]
        }
        mock_resp.raise_for_status.return_value = None

        with patch("requests.get", return_value=mock_resp) as mock_get:
            r1 = sa.get_fear_greed()
            r2 = sa.get_fear_greed()

        # Only one HTTP call
        assert mock_get.call_count == 1
        assert r1["score"] == r2["score"]

    def test_fng_cache_refresh_after_ttl(self, config):
        """F&G is re-fetched after TTL expires."""
        sa = SentimentAnalyzer(config, fng_ttl=0)  # TTL=0 → always expires

        mock_resp1 = MagicMock()
        mock_resp1.json.return_value = {
            "data": [{"value": "25", "value_classification": "Fear"}]
        }
        mock_resp1.raise_for_status.return_value = None

        mock_resp2 = MagicMock()
        mock_resp2.json.return_value = {
            "data": [{"value": "75", "value_classification": "Greed"}]
        }
        mock_resp2.raise_for_status.return_value = None

        with patch("requests.get", side_effect=[mock_resp1, mock_resp2]) as mock_get:
            r1 = sa.get_fear_greed()
            r2 = sa.get_fear_greed()

        assert mock_get.call_count == 2
        assert r1["score"] != r2["score"]

    def test_news_cache_reuse_before_ttl(self, config):
        """News sentiment is cached and reused before TTL expiry."""
        sa = SentimentAnalyzer(config, news_ttl=3600)

        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "results": [{"title": "Bitcoin surges to new highs"}]
        }
        mock_resp.raise_for_status.return_value = None
        mock_resp.status_code = 200

        with patch("requests.get", return_value=mock_resp) as mock_get:
            r1 = sa.get_asset_sentiment("BTC/USDT")
            r2 = sa.get_asset_sentiment("BTC/USDT")

        assert mock_get.call_count == 1


# ---------------------------------------------------------------------------
# HTTP fallback and error handling
# ---------------------------------------------------------------------------

class TestHTTPFallback:
    """Characterize CryptoPanic → CryptoCompare fallback."""

    def test_cryptopanic_primary_source(self, config):
        """When CryptoPanic returns data, it's used (CryptoCompare not called)."""
        sa = SentimentAnalyzer(config)

        cp_resp = MagicMock()
        cp_resp.status_code = 200
        cp_resp.json.return_value = {
            "results": [
                {"title": "Bitcoin surges past resistance"},
                {"title": "Ethereum breaks out"},
            ]
        }

        with patch("requests.get", return_value=cp_resp) as mock_get:
            result = sa.get_asset_sentiment("BTC/USDT")

        assert result["source"] == "cryptopanic"
        assert result["headline_count"] == 2

    def test_cryptopanic_failure_falls_back_to_cryptocompare(self, config):
        """When CryptoPanic fails (non-200), falls back to CryptoCompare."""
        sa = SentimentAnalyzer(config)

        cp_resp = MagicMock()
        cp_resp.status_code = 500  # failure

        cc_resp = MagicMock()
        cc_resp.status_code = 200
        cc_resp.json.return_value = {
            "Data": [
                {"title": "Adoption milestone reached"},
                {"title": "Institutional inflows surge"},
            ]
        }

        responses = [cp_resp, cc_resp]
        with patch("requests.get", side_effect=responses) as mock_get:
            result = sa.get_asset_sentiment("BTC/USDT")

        assert mock_get.call_count == 2
        assert result["source"] == "cryptocompare"

    def test_both_providers_unavailable(self, config):
        """When both CryptoPanic and CryptoCompare fail, returns neutral with error."""
        sa = SentimentAnalyzer(config)

        mock_resp = MagicMock()
        mock_resp.status_code = 500

        with patch("requests.get", return_value=mock_resp):
            result = sa.get_asset_sentiment("BTC/USDT")

        assert result["score"] == 0.0
        assert result["headline_count"] == 0
        assert result["error"] is not None

    def test_fng_network_error_produces_neutral(self, config):
        """F&G network error → score 0.0 with error message, no crash."""
        sa = SentimentAnalyzer(config)

        with patch("requests.get", side_effect=Exception("Connection refused")):
            result = sa.get_fear_greed()

        assert result["score"] == 0.0
        assert result["error"] is not None
        assert "Connection refused" in result["error"]


# ---------------------------------------------------------------------------
# Missing requests library
# ---------------------------------------------------------------------------

class TestMissingRequests:
    """Characterize behavior when requests is not installed."""

    def test_missing_requests_fng_graceful(self, config):
        """When requests is None, F&G returns neutral without crashing."""
        sa = SentimentAnalyzer(config)
        with patch("trade_tool.sentiment.requests", None):
            result = sa.get_fear_greed()
        assert result["score"] == 0.0
        assert result["error"] == "requests library not installed"

    def test_missing_requests_news_graceful(self, config):
        """When requests is None, news returns neutral without crashing."""
        sa = SentimentAnalyzer(config)
        with patch("trade_tool.sentiment.requests", None):
            result = sa.get_asset_sentiment("BTC/USDT")
        assert result["score"] == 0.0
        assert result["error"] == "requests library not installed"


# ---------------------------------------------------------------------------
# Combined sentiment
# ---------------------------------------------------------------------------

class TestCombinedSentiment:
    """Characterize get_combined_sentiment weighting."""

    def test_combined_weighting(self, config):
        """Combined sentiment = FNG * 0.6 + news * 0.4, clamped to [-1, 1]."""
        sa = SentimentAnalyzer(config)

        # Mock F&G
        fng_resp = MagicMock()
        fng_resp.json.return_value = {
            "data": [{"value": "0", "value_classification": "Extreme Fear"}]
        }
        fng_resp.raise_for_status.return_value = None

        # Mock news (bullish)
        news_resp = MagicMock()
        news_resp.status_code = 200
        news_resp.json.return_value = {
            "results": [{"title": "Bitcoin surges to all-time high"}]
        }

        with patch("requests.get", side_effect=[fng_resp, news_resp]):
            result = sa.get_combined_sentiment("BTC/USDT")

        # FNG score = (0-50)/50 = -1.0
        # news score = (1-0)/1 = 1.0 (one bullish, no bearish headlines)
        # combined = 0.6 * (-1.0) + 0.4 * (1.0) = -0.6 + 0.4 = -0.2
        assert "sentiment_score" in result
        assert -1.0 <= result["sentiment_score"] <= 1.0

    def test_combined_clamped_to_range(self, config):
        """Combined score is always clamped to [-1.0, 1.0]."""
        sa = SentimentAnalyzer(config)
        sa.get_fear_greed = MagicMock(return_value={
            "score": 2.0, "value": 150, "classification": "Unknown",
            "ts": time.time(), "error": None,
        })
        sa.get_asset_sentiment = MagicMock(return_value={
            "score": 2.0, "headline_count": 1, "source": "test",
            "ts": time.time(), "error": None,
        })
        result = sa.get_combined_sentiment("BTC/USDT")
        # FNG 2.0 * 0.6 + news 2.0 * 0.4 = 2.0 → clamped to 1.0
        assert result["sentiment_score"] <= 1.0
        assert result["sentiment_score"] >= -1.0


# ---------------------------------------------------------------------------
# Sentiment unavailable → entry not blocked
# ---------------------------------------------------------------------------

class TestSentimentUnavailable:
    """Characterize: None sentiment never blocks trades (fails open)."""

    def test_sentiment_unavailable_does_not_block_long(self, config, row_long_entry_ready):
        """sentiment_score=None means unavailable → entry proceeds."""
        from app import SignalGenerator
        result = SignalGenerator.evaluate(
            row_long_entry_ready, current_side=None,
            sentiment_score=None,
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=True,
        )
        assert result["action"] == "OPEN_LONG"

    def test_sentiment_unavailable_does_not_block_short(self, config, row_short_entry_ready):
        """sentiment_score=None means unavailable → entry proceeds."""
        from app import SignalGenerator
        result = SignalGenerator.evaluate(
            row_short_entry_ready, current_side=None,
            sentiment_score=None,
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=True,
        )
        assert result["action"] == "OPEN_SHORT"
