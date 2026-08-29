"""Unit tests for Phase 2C3 candidate filtering and ranking engine."""

from __future__ import annotations

import pandas as pd
import pytest

from trade_tool.scanner import (
    ScanCandidate,
    ScannerCriteria,
    filter_and_rank_candidates,
    score_candidate,
)


def _make_candidate_df(
    close: float = 100.0,
    signal: str = "BUY",
    rsi: float = 30.0,
    macd_hist: float = 1.5,
    atr_pct: float = 3.5,
    rvol: float = 2.2,
    sma200: float = 90.0,
    sma200_slope: float = 0.5,
    return_1d: float = 2.0,
    dist_to_high_pct: float = 10.0,
    dist_to_low_pct: float = 1.0,
) -> pd.DataFrame:
    """Helper to build a single-row DataFrame simulating full Phase 2C scan output."""
    return pd.DataFrame([
        {
            "open": close * 0.99,
            "high": close * 1.02,
            "low": close * 0.98,
            "close": close,
            "volume": 1000.0,
            "rsi": rsi,
            "macd": 2.0,
            "macd_signal": 0.5,
            "macd_hist": macd_hist,
            "sma200": sma200,
            "sma_ready": True,
            "atr": close * (atr_pct / 100.0),
            "atr_pct": atr_pct,
            "vol_sma20": 500.0,
            "rvol": rvol,
            "ema20": close * 0.98,
            "ema50": close * 0.95,
            "sma200_slope": sma200_slope,
            "return_1d": return_1d,
            "recent_high_20": close * (1.0 + dist_to_high_pct / 100.0),
            "recent_low_20": close * (1.0 - dist_to_low_pct / 100.0),
            "dist_to_high_pct": dist_to_high_pct,
            "dist_to_low_pct": dist_to_low_pct,
            "signal": signal,
        }
    ])


class TestScoreCandidate:
    """Characterize candidate feature extraction and composite scoring."""

    def test_score_candidate_complete_data(self):
        """Complete candle with buy setup produces a high composite score and explanatory reasons."""
        df = _make_candidate_df(
            close=100.0,
            signal="BUY",
            rsi=30.0,
            rvol=2.5,
            sma200=90.0,
            sma200_slope=1.0,
            dist_to_low_pct=1.0,
        )
        cand = score_candidate(df, "EQUITY:XIST:THYAO")
        assert cand is not None
        assert cand.canonical_id == "EQUITY:XIST:THYAO"
        assert cand.symbol == "THYAO"
        assert cand.signal == "BUY"
        assert cand.close == 100.0
        assert cand.rsi == 30.0
        assert cand.rvol == 2.5
        assert cand.composite_score >= 80.0
        assert "Buy signal" in cand.reasons
        assert "Uptrend (above rising SMA200)" in cand.reasons
        assert "RSI oversold (30.0)" in cand.reasons
        assert "Near key support (1.0%)" in cand.reasons

    def test_score_candidate_empty_or_invalid(self):
        """Empty, None, or zero-close DataFrame safely returns None."""
        assert score_candidate(None, "BTC/USDT") is None
        assert score_candidate(pd.DataFrame(), "BTC/USDT") is None
        assert score_candidate(pd.DataFrame([{"close": 0.0}]), "BTC/USDT") is None

    def test_score_candidate_missing_indicators_fallback(self):
        """DataFrame missing Phase 2C columns falls back safely without crashing."""
        df = pd.DataFrame([{"close": 50.0}])
        cand = score_candidate(df, "CRYPTO:BINANCE:BTC/USDT")
        assert cand is not None
        assert cand.close == 50.0
        assert cand.rsi == 50.0
        assert cand.rvol == 1.0
        assert cand.composite_score == 0.0

    def test_to_dict_serialization(self):
        """ScanCandidate serializes cleanly to dict."""
        df = _make_candidate_df()
        cand = score_candidate(df, "EQUITY:XNAS:AAPL")
        assert cand is not None
        d = cand.to_dict()
        assert d["canonical_id"] == "EQUITY:XNAS:AAPL"
        assert d["symbol"] == "AAPL"
        assert isinstance(d["reasons"], list)


class TestFilterAndRankCandidates:
    """Characterize deterministic candidate filtering and ranking engine."""

    def test_empty_scan_data(self):
        """Empty scan data returns empty list."""
        assert filter_and_rank_candidates({}) == []

    def test_invalid_top_n_raises(self):
        """Non-positive top_n raises ValueError."""
        with pytest.raises(ValueError, match="top_n must be a positive int"):
            filter_and_rank_candidates({}, top_n=0)
        with pytest.raises(ValueError, match="top_n must be a positive int"):
            filter_and_rank_candidates({}, top_n=-5)

    def test_filtering_criteria(self):
        """Filtering by RVOL, RSI, ATR, Trend, and Signal correctly isolates matches."""
        data = {
            "EQUITY:XIST:THYAO": _make_candidate_df(signal="BUY", rvol=2.5, rsi=30.0, atr_pct=4.0, sma200_slope=1.0),
            "EQUITY:XIST:GARAN": _make_candidate_df(signal="SELL", rvol=1.1, rsi=75.0, atr_pct=2.0, sma200_slope=-0.5),
            "EQUITY:XIST:ASELS": _make_candidate_df(signal="NEUTRAL", rvol=1.5, rsi=50.0, atr_pct=3.0, sma200_slope=0.2),
        }

        # Filter: Only BUY signals
        res_buy = filter_and_rank_candidates(data, ScannerCriteria(signal_filter="BUY"))
        assert len(res_buy) == 1
        assert res_buy[0].canonical_id == "EQUITY:XIST:THYAO"

        # Filter: Min RVOL 2.0
        res_rvol = filter_and_rank_candidates(data, ScannerCriteria(min_rvol=2.0))
        assert len(res_rvol) == 1
        assert res_rvol[0].canonical_id == "EQUITY:XIST:THYAO"

        # Filter: Max RSI 40.0
        res_rsi = filter_and_rank_candidates(data, ScannerCriteria(max_rsi=40.0))
        assert len(res_rsi) == 1
        assert res_rsi[0].canonical_id == "EQUITY:XIST:THYAO"

        # Filter: Require trend (positive slope)
        res_trend = filter_and_rank_candidates(data, ScannerCriteria(require_trend=True))
        assert len(res_trend) == 2
        assert {c.canonical_id for c in res_trend} == {"EQUITY:XIST:THYAO", "EQUITY:XIST:ASELS"}

        # Filter: ATR bounds (2.5% to 5.0%)
        res_atr = filter_and_rank_candidates(data, ScannerCriteria(min_atr_pct=2.5, max_atr_pct=5.0))
        assert len(res_atr) == 2
        assert {c.canonical_id for c in res_atr} == {"EQUITY:XIST:THYAO", "EQUITY:XIST:ASELS"}

    def test_ranking_order_and_top_n(self):
        """Candidates are sorted deterministically descending by composite score, bounded by top_n."""
        data = {
            "A": _make_candidate_df(signal="NEUTRAL", rvol=1.0),
            "B": _make_candidate_df(signal="BUY", rvol=3.0, rsi=25.0), # highest score
            "C": _make_candidate_df(signal="BUY", rvol=1.5, rsi=40.0), # medium score
        }
        res = filter_and_rank_candidates(data, top_n=2)
        assert len(res) == 2
        assert res[0].canonical_id == "B"
        assert res[1].canonical_id == "C"
        assert res[0].composite_score >= res[1].composite_score
