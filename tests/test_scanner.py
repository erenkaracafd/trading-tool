"""Unit and integration tests for Phase 2C3 candidate filtering and ranking engine."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.indicators import TechnicalIndicators
from trade_tool.pipeline import compute_signals
from trade_tool.scanner import (
    ScanCandidate,
    ScannerCriteria,
    filter_and_rank_candidates,
    score_candidate,
)
from trade_tool.signals import SignalGenerator


def _make_candidate_df(
    close: float = 100.0,
    signal: str = "BUY",
    long_entry: bool = False,
    short_entry: bool = False,
    rsi: float = 30.0,
    macd_hist: float = 1.5,
    atr_pct: float = 3.5,
    rvol: float = 2.2,
    sma200: float = 90.0,
    sma200_slope: float = 0.5,
    return_1bar: float = 2.0,
    dist_to_high_pct: float = 10.0,
    dist_to_low_pct: float = 1.0,
) -> pd.DataFrame:
    """Helper to build a 2-row DataFrame simulating full Phase 2C scan output."""
    row = {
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
        "return_1bar": return_1bar,
        "return_1d": return_1bar,
        "recent_high_20": close * (1.0 + dist_to_high_pct / 100.0),
        "recent_low_20": close * (1.0 - dist_to_low_pct / 100.0),
        "dist_to_high_pct": dist_to_high_pct,
        "dist_to_low_pct": dist_to_low_pct,
        "long_entry": long_entry,
        "short_entry": short_entry,
        "signal": signal,
    }
    # Return 2 identical rows so confirmed row (iloc[-2]) and live row (iloc[-1]) match by default
    return pd.DataFrame([row, row])


class TestScoreCandidate:
    """Characterize candidate feature extraction and composite scoring."""

    def test_score_candidate_complete_data_buy(self):
        """Complete candle with BUY setup produces high composite score and reasons."""
        df = _make_candidate_df(
            close=100.0,
            long_entry=True,
            rsi=30.0,
            rvol=2.5,
            macd_hist=1.0,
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
        assert "MACD histogram positive" in cand.reasons

    def test_score_candidate_complete_data_sell(self):
        """Complete candle with SELL setup produces high composite score and reasons."""
        df = _make_candidate_df(
            close=100.0,
            short_entry=True,
            rsi=75.0,
            rvol=2.5,
            macd_hist=-1.0,
            sma200=110.0,
            sma200_slope=-1.0,
            dist_to_high_pct=1.0,
        )
        cand = score_candidate(df, "CRYPTO:BINANCE:BTC/USDT")
        assert cand is not None
        assert cand.signal == "SELL"
        assert cand.composite_score >= 80.0
        assert "Sell signal" in cand.reasons
        assert "Downtrend (below falling SMA200)" in cand.reasons
        assert "RSI overbought (75.0)" in cand.reasons
        assert "Near key resistance (1.0%)" in cand.reasons
        assert "MACD histogram negative" in cand.reasons

    def test_score_candidate_directional_isolation(self):
        """BUY setups never receive points for overbought RSI or near resistance; SELL setups never for support."""
        df_buy_overbought = _make_candidate_df(
            long_entry=True,
            rsi=80.0, # overbought on a BUY
            dist_to_high_pct=1.0, # near resistance on a BUY
            dist_to_low_pct=20.0,
            sma200_slope=1.0,
            rvol=1.0,
            macd_hist=-0.5,
        )
        cand_buy = score_candidate(df_buy_overbought, "A")
        assert cand_buy is not None
        assert "RSI overbought" not in str(cand_buy.reasons)
        assert "Near key resistance" not in str(cand_buy.reasons)
        assert "Near key support" not in str(cand_buy.reasons)

        df_sell_oversold = _make_candidate_df(
            short_entry=True,
            rsi=20.0, # oversold on a SELL
            dist_to_low_pct=1.0, # near support on a SELL
            dist_to_high_pct=20.0,
            sma200_slope=-1.0,
            rvol=1.0,
            macd_hist=0.5,
        )
        cand_sell = score_candidate(df_sell_oversold, "B")
        assert cand_sell is not None
        assert "RSI oversold" not in str(cand_sell.reasons)
        assert "Near key support" not in str(cand_sell.reasons)
        assert "Near key resistance" not in str(cand_sell.reasons)

    def test_score_candidate_confirmed_vs_live_candle(self):
        """Confirmed candle uses iloc[-2] by default; live candle uses iloc[-1]."""
        df = pd.DataFrame([
            {"close": 100.0, "long_entry": True, "rsi": 30.0},  # row 0 (confirmed) -> BUY
            {"close": 105.0, "short_entry": True, "rsi": 75.0}, # row 1 (live/forming) -> SELL
        ])
        cand_confirmed = score_candidate(df, "TEST", use_confirmed=True)
        cand_live = score_candidate(df, "TEST", use_confirmed=False)

        assert cand_confirmed.signal == "BUY"
        assert cand_confirmed.close == 100.0

        assert cand_live.signal == "SELL"
        assert cand_live.close == 105.0

    def test_score_candidate_empty_or_invalid(self):
        """Empty, None, or zero-close DataFrame safely returns None."""
        assert score_candidate(None, "BTC/USDT") is None
        assert score_candidate(pd.DataFrame(), "BTC/USDT") is None
        assert score_candidate(pd.DataFrame([{"close": 0.0}]), "BTC/USDT") is None
        assert score_candidate(pd.DataFrame([{"close": -10.0}]), "BTC/USDT") is None

    def test_score_candidate_robustness_malformed_values(self):
        """DataFrame with non-numeric, inf, or NaN values falls back safely without crashing."""
        df = pd.DataFrame([
            {
                "close": "100.0",
                "rsi": np.nan,
                "rvol": np.inf,
                "sma200_slope": "invalid",
                "return_1bar": None,
                "dist_to_high_pct": np.nan,
                "dist_to_low_pct": -np.inf,
                "signal": None,
            }
        ])
        cand = score_candidate(df, "CRYPTO:BINANCE:BTC/USDT")
        assert cand is not None
        assert cand.close == 100.0
        assert cand.rsi == 50.0
        assert cand.rvol == 1.0
        assert cand.sma200_slope == 0.0
        assert cand.return_1bar == 0.0
        assert cand.signal == "NEUTRAL"

    def test_to_dict_serialization(self):
        """ScanCandidate serializes cleanly to dict."""
        df = _make_candidate_df()
        cand = score_candidate(df, "EQUITY:XNAS:AAPL")
        assert cand is not None
        d = cand.to_dict()
        assert d["canonical_id"] == "EQUITY:XNAS:AAPL"
        assert d["symbol"] == "AAPL"
        assert d["return_1bar"] == cand.return_1bar
        assert d["return_1d"] == cand.return_1d
        assert isinstance(d["reasons"], list)


class TestFilterAndRankCandidates:
    """Characterize deterministic candidate filtering and ranking engine."""

    def test_empty_scan_data(self):
        """Empty scan data returns empty list."""
        assert filter_and_rank_candidates({}) == []

    @pytest.mark.parametrize("invalid_top_n", [0, -1, 2.5, True, False, "10", None])
    def test_invalid_top_n_raises(self, invalid_top_n):
        """Non-int, bool, or non-positive top_n strictly raises ValueError."""
        with pytest.raises(ValueError, match="top_n must be a positive int"):
            filter_and_rank_candidates({}, top_n=invalid_top_n)

    def test_directional_require_trend(self):
        """require_trend=True demands positive slope for BUY, negative for SELL, and excludes NEUTRAL."""
        data = {
            "BUY_UP": _make_candidate_df(long_entry=True, sma200_slope=1.0, close=100.0, sma200=90.0),
            "BUY_DOWN": _make_candidate_df(long_entry=True, sma200_slope=-1.0, close=100.0, sma200=90.0),
            "SELL_DOWN": _make_candidate_df(short_entry=True, sma200_slope=-1.0, close=90.0, sma200=100.0),
            "SELL_UP": _make_candidate_df(short_entry=True, sma200_slope=1.0, close=90.0, sma200=100.0),
            "NEUTRAL_UP": _make_candidate_df(signal="NEUTRAL", sma200_slope=1.0, close=100.0, sma200=90.0),
        }

        res = filter_and_rank_candidates(data, ScannerCriteria(require_trend=True))
        matched_ids = {c.canonical_id for c in res}
        assert matched_ids == {"BUY_UP", "SELL_DOWN"}

    def test_filtering_criteria(self):
        """Filtering by RVOL, RSI, ATR, and Signal correctly isolates matches."""
        data = {
            "THYAO": _make_candidate_df(long_entry=True, rvol=2.5, rsi=30.0, atr_pct=4.0),
            "GARAN": _make_candidate_df(short_entry=True, rvol=1.1, rsi=75.0, atr_pct=2.0),
            "ASELS": _make_candidate_df(signal="NEUTRAL", rvol=1.5, rsi=50.0, atr_pct=3.0),
        }

        # Filter: Only BUY signals
        res_buy = filter_and_rank_candidates(data, ScannerCriteria(signal_filter="BUY"))
        assert len(res_buy) == 1
        assert res_buy[0].canonical_id == "THYAO"

        # Filter: Min RVOL 2.0
        res_rvol = filter_and_rank_candidates(data, ScannerCriteria(min_rvol=2.0))
        assert len(res_rvol) == 1
        assert res_rvol[0].canonical_id == "THYAO"

        # Filter: Max RSI 40.0
        res_rsi = filter_and_rank_candidates(data, ScannerCriteria(max_rsi=40.0))
        assert len(res_rsi) == 1
        assert res_rsi[0].canonical_id == "THYAO"

        # Filter: ATR bounds (2.5% to 5.0%)
        res_atr = filter_and_rank_candidates(data, ScannerCriteria(min_atr_pct=2.5, max_atr_pct=5.0))
        assert len(res_atr) == 2
        assert {c.canonical_id for c in res_atr} == {"THYAO", "ASELS"}

    def test_ranking_order_and_tie_breaking(self):
        """Candidates are sorted deterministically descending by composite score, RVOL, return_1bar, and canonical_id."""
        data = {
            "LOW": _make_candidate_df(signal="NEUTRAL", rvol=1.0, return_1bar=0.0),
            "HIGH": _make_candidate_df(long_entry=True, rvol=3.0, rsi=25.0, return_1bar=3.0),
            "HIGH_TIE_A": _make_candidate_df(long_entry=True, rvol=3.0, rsi=25.0, return_1bar=3.0),
            "MED": _make_candidate_df(long_entry=True, rvol=1.5, rsi=40.0, return_1bar=1.0),
        }
        res = filter_and_rank_candidates(data, top_n=3)
        assert len(res) == 3
        # HIGH and HIGH_TIE_A have equal scores; tie-break uses canonical_id alphabetically
        assert res[0].canonical_id == "HIGH"
        assert res[1].canonical_id == "HIGH_TIE_A"
        assert res[2].canonical_id == "MED"


class TestPipelineIntegration:
    """Integration tests connecting real compute_signals output to the scanner engine."""

    def test_real_pipeline_buy_signal_integration(self, ohlcv_300):
        """Real compute_signals output with long entry setup is recognized by the scanner."""
        cfg = StrategyConfig()
        # Force a long entry on candle -2 (confirmed row)
        df_ind = TechnicalIndicators.apply_all(ohlcv_300, cfg)
        df_sig = SignalGenerator(cfg).generate(df_ind)

        # Make confirmed candle index -2 a genuine long entry
        df_sig.iloc[-2, df_sig.columns.get_loc("long_entry")] = True
        df_sig.iloc[-2, df_sig.columns.get_loc("short_entry")] = False

        scan_data = {"EQUITY:XIST:THYAO": df_sig}
        candidates = filter_and_rank_candidates(scan_data, top_n=5)

        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.canonical_id == "EQUITY:XIST:THYAO"
        assert cand.signal == "BUY"
        assert cand.composite_score >= 30.0
        assert "Buy signal" in cand.reasons

    def test_real_pipeline_sell_signal_integration(self, ohlcv_300):
        """Real compute_signals output with short entry setup is recognized by the scanner."""
        cfg = StrategyConfig()
        df_ind = TechnicalIndicators.apply_all(ohlcv_300, cfg)
        df_sig = SignalGenerator(cfg).generate(df_ind)

        # Make confirmed candle index -2 a genuine short entry
        df_sig.iloc[-2, df_sig.columns.get_loc("long_entry")] = False
        df_sig.iloc[-2, df_sig.columns.get_loc("short_entry")] = True

        scan_data = {"CRYPTO:BINANCE:ETH/USDT": df_sig}
        candidates = filter_and_rank_candidates(scan_data, top_n=5)

        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.canonical_id == "CRYPTO:BINANCE:ETH/USDT"
        assert cand.signal == "SELL"
        assert cand.composite_score >= 30.0
        assert "Sell signal" in cand.reasons
