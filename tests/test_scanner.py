"""Unit and integration tests for Phase 2C3 candidate filtering and ranking engine."""

from __future__ import annotations

from datetime import datetime, timezone
import numpy as np
import pandas as pd
import pytest

from trade_tool.config import StrategyConfig
from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    MarketType,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (
    MarketDataError,
    MarketDataResult,
    ProviderCapabilities,
)
from trade_tool.market_data.service import MarketDataService, RoutePolicy, RouteRule
from trade_tool.pipeline import run_instrument_scan
from trade_tool.scanner import (
    ScanCandidate,
    ScannerCriteria,
    filter_and_rank_candidates,
    score_candidate,
)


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


def _build_natural_long_df() -> pd.DataFrame:
    """Build a raw OHLCV DataFrame that naturally produces a confirmed LONG entry."""
    closes = [100.0, 95.0, 90.0, 85.0, 80.0, 75.0, 70.0, 50.0, 30.0, 42.0, 42.0]
    highs = [c * 1.01 for c in closes]
    lows = [c * 0.99 for c in closes]
    volumes = [1000.0] * len(closes)
    rng = pd.date_range("2024-01-01", periods=len(closes), freq="1D", tz="UTC")
    return pd.DataFrame(
        {"open": closes, "high": highs, "low": lows, "close": closes, "volume": volumes},
        index=rng,
    )


def _build_natural_short_df() -> pd.DataFrame:
    """Build a raw OHLCV DataFrame that naturally produces a confirmed SHORT entry."""
    closes = [10.0, 20.0, 30.0, 50.0, 70.0, 100.0, 97.0, 97.0]
    highs = [c * 1.01 for c in closes]
    lows = [c * 0.99 for c in closes]
    volumes = [1000.0] * len(closes)
    rng = pd.date_range("2024-01-01", periods=len(closes), freq="1D", tz="UTC")
    return pd.DataFrame(
        {"open": closes, "high": highs, "low": lows, "close": closes, "volume": volumes},
        index=rng,
    )


class _ScanFakeProvider:
    def __init__(
        self,
        candle_dict: dict[str, pd.DataFrame],
        provider_id: str = "FAKE",
        error_message: str | None = None,
    ):
        self._candle_dict = candle_dict
        self._provider_id = provider_id
        self._error_message = error_message

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider=self._provider_id,
            asset_classes=frozenset({AssetClass.CRYPTO, AssetClass.EQUITY}),
            supported_timeframes=frozenset({Timeframe("1d")}),
        )

    def search_instruments(self, query: str, asset_class: AssetClass | None = None):
        return []

    def resolve_instrument(self, instrument: Instrument) -> ProviderInstrument | None:
        if self._error_message is not None:
            raise MarketDataError(self._error_message)
        return ProviderInstrument(
            instrument=instrument,
            provider=self._provider_id,
            provider_symbol=instrument.symbol,
            provider_venue_id=instrument.venue,
        )

    def fetch_ohlcv(
        self,
        provider_instrument: ProviderInstrument,
        timeframe: Timeframe,
        limit: int = 300,
        adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW,
    ) -> MarketDataResult:
        if self._error_message is not None:
            raise MarketDataError(self._error_message)
        cid = provider_instrument.instrument.canonical_id
        candles = self._candle_dict[cid]
        now = datetime.now(timezone.utc)
        return MarketDataResult(
            instrument=provider_instrument.instrument,
            timeframe=timeframe,
            candles=candles,
            source=self._provider_id,
            requested_at=now,
            received_at=now,
            last_candle_time=candles.index[-1].to_pydatetime(),
            adjustment=adjustment,
        )

    def supported_timeframes(self, provider_instrument: ProviderInstrument) -> frozenset[Timeframe]:
        return frozenset({Timeframe("1d")})


def _make_service_with_fake(fake_provider: _ScanFakeProvider) -> MarketDataService:
    policy = RoutePolicy(
        rules=(
            RouteRule(provider="FAKE", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
            RouteRule(provider="FAKE", asset_class=AssetClass.EQUITY, venue="XIST"),
            RouteRule(provider="FAKE", asset_class=AssetClass.EQUITY, venue="XNAS"),
        )
    )
    return MarketDataService(
        providers={"FAKE": fake_provider},
        route_policy=policy,
    )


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
        assert cand.sma200 == 90.0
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
            rsi=80.0,
            dist_to_high_pct=1.0,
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
            rsi=20.0,
            dist_to_low_pct=1.0,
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
            {"close": 100.0, "long_entry": True, "short_entry": False, "rsi": 30.0},
            {"close": 105.0, "long_entry": False, "short_entry": True, "rsi": 75.0},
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
                "sma200": 90.0,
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
        assert cand.sma200 == 90.0
        assert cand.sma200_slope == 0.0
        assert cand.return_1bar == 0.0
        assert cand.signal == "NEUTRAL"

    def test_to_dict_serialization(self):
        """ScanCandidate serializes cleanly to dict including sma200, return_1bar, and return_1d."""
        df = _make_candidate_df(sma200=95.0, return_1bar=1.5)
        cand = score_candidate(df, "EQUITY:XNAS:AAPL")
        assert cand is not None
        d = cand.to_dict()
        assert d["canonical_id"] == "EQUITY:XNAS:AAPL"
        assert d["symbol"] == "AAPL"
        assert d["sma200"] == 95.0
        assert d["return_1bar"] == 1.5
        assert d["return_1d"] == 1.5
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

    @pytest.mark.parametrize(
        "signal,close,sma200,slope,should_pass",
        [
            ("BUY", 105.0, 100.0, 0.5, True),   # 1. BUY + close > SMA200 + positive slope -> pass
            ("BUY", 95.0, 100.0, 0.5, False),   # 2. BUY + close < SMA200 + positive slope -> reject
            ("BUY", 105.0, 100.0, -0.5, False),  # 3. BUY + close > SMA200 + negative slope -> reject
            ("SELL", 95.0, 100.0, -0.5, True),  # 4. SELL + close < SMA200 + negative slope -> pass
            ("SELL", 105.0, 100.0, -0.5, False), # 5. SELL + close > SMA200 + negative slope -> reject
            ("SELL", 95.0, 100.0, 0.5, False),  # 6. SELL + close < SMA200 + positive slope -> reject
            ("NEUTRAL", 105.0, 100.0, 0.5, False), # 7. NEUTRAL -> reject when require_trend=True
        ],
    )
    def test_directional_require_trend_exact_scenarios(self, signal, close, sma200, slope, should_pass):
        """Regression tests for all 7 exact directional trend alignment scenarios."""
        df = _make_candidate_df(
            signal=signal,
            long_entry=(signal == "BUY"),
            short_entry=(signal == "SELL"),
            close=close,
            sma200=sma200,
            sma200_slope=slope,
        )
        data = {"TEST_CANDIDATE": df}
        res = filter_and_rank_candidates(data, ScannerCriteria(require_trend=True))
        if should_pass:
            assert len(res) == 1
            assert res[0].canonical_id == "TEST_CANDIDATE"
        else:
            assert len(res) == 0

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
    """End-to-end integration tests connecting real MarketDataService and run_instrument_scan to scanner."""

    def test_real_run_instrument_scan_long_entry_flow(self):
        """Natural OHLCV series passed to run_instrument_scan produces a BUY candidate via scanner without boolean overrides."""
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        raw_df = _build_natural_long_df()

        fake_provider = _ScanFakeProvider({inst.canonical_id: raw_df})
        service = _make_service_with_fake(fake_provider)

        cfg = StrategyConfig(
            rsi_period=3,
            macd_fast=2,
            macd_slow=4,
            macd_signal=2,
            sma_period=3,
            rsi_oversold=35.0,
            rsi_overbought=70.0,
        )

        scan_data, errors = run_instrument_scan(
            instruments=[inst],
            timeframe=Timeframe("1d"),
            limit=300,
            cfg=cfg,
            service=service,
        )

        assert not errors
        assert inst.canonical_id in scan_data
        df_scan = scan_data[inst.canonical_id]

        # Verify SignalGenerator naturally produced long_entry=True on confirmed candle (index -2)
        assert df_scan["long_entry"].iloc[-2] is True or df_scan["long_entry"].iloc[-2] == 1
        assert df_scan["long_entry"].iloc[-1] is False or df_scan["long_entry"].iloc[-1] == 0

        # Feed directly into scanner ranking engine
        candidates = filter_and_rank_candidates(scan_data, top_n=5)
        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.canonical_id == "EQUITY:XIST:THYAO"
        assert cand.signal == "BUY"
        assert cand.composite_score >= 30.0
        assert "Buy signal" in cand.reasons

    def test_real_run_instrument_scan_short_entry_flow(self):
        """Natural OHLCV series passed to run_instrument_scan produces a SELL candidate via scanner without boolean overrides."""
        inst = Instrument.crypto(
            venue="BINANCE",
            symbol="BTC",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        raw_df = _build_natural_short_df()

        fake_provider = _ScanFakeProvider({inst.canonical_id: raw_df})
        service = _make_service_with_fake(fake_provider)

        cfg = StrategyConfig(
            rsi_period=3,
            macd_fast=2,
            macd_slow=4,
            macd_signal=2,
            sma_period=2,
            rsi_oversold=35.0,
            rsi_overbought=70.0,
        )

        scan_data, errors = run_instrument_scan(
            instruments=[inst],
            timeframe=Timeframe("1d"),
            limit=300,
            cfg=cfg,
            service=service,
        )

        assert not errors
        assert inst.canonical_id in scan_data
        df_scan = scan_data[inst.canonical_id]

        # Verify SignalGenerator naturally produced short_entry=True on confirmed candle (index -2)
        assert df_scan["short_entry"].iloc[-2] is True or df_scan["short_entry"].iloc[-2] == 1
        assert df_scan["short_entry"].iloc[-1] is False or df_scan["short_entry"].iloc[-1] == 0

        candidates = filter_and_rank_candidates(scan_data, top_n=5)
        assert len(candidates) == 1
        cand = candidates[0]
        assert cand.canonical_id == inst.canonical_id
        assert cand.signal == "SELL"
        assert cand.composite_score >= 30.0
        assert "Sell signal" in cand.reasons

    def test_confirmed_candle_anti_repainting_guard(self):
        """Confirmed candle evaluation (default) is completely unaffected by changes in the live/forming candle."""
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        raw_df = _build_natural_long_df()

        fake_provider = _ScanFakeProvider({inst.canonical_id: raw_df})
        service = _make_service_with_fake(fake_provider)

        cfg = StrategyConfig(
            rsi_period=3,
            macd_fast=2,
            macd_slow=4,
            macd_signal=2,
            sma_period=3,
            rsi_oversold=35.0,
            rsi_overbought=70.0,
        )

        scan_data, _ = run_instrument_scan([inst], Timeframe("1d"), 300, cfg, service)

        # Default mode (use_confirmed=True) evaluates candle -2 (BUY)
        candidates_confirmed = filter_and_rank_candidates(scan_data, use_confirmed=True)
        assert candidates_confirmed[0].signal == "BUY"

        # Explicit live mode (use_confirmed=False) evaluates candle -1 (NEUTRAL)
        candidates_live = filter_and_rank_candidates(scan_data, use_confirmed=False)
        assert candidates_live[0].signal == "NEUTRAL"


class TestCrossAssetUnifiedRanking:
    """End-to-end multi-provider service routing and cross-asset candidate ranking."""

    def test_mixed_crypto_and_equity_routing_and_ranking(self):
        """Mixed crypto and equity instruments route to respective providers and rank into a single deterministic list."""
        inst_crypto = Instrument.crypto(
            venue="BINANCE",
            symbol="BTC",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        inst_equity1 = Instrument.equity(venue="XIST", symbol="THYAO")
        inst_equity2 = Instrument.equity(venue="XNAS", symbol="AAPL")

        raw_crypto = _build_natural_long_df()
        raw_equity1 = _build_natural_short_df()
        raw_equity2 = _build_natural_long_df()

        fake_crypto = _ScanFakeProvider({inst_crypto.canonical_id: raw_crypto}, "CCXT_BINANCE")
        fake_equity = _ScanFakeProvider(
            {inst_equity1.canonical_id: raw_equity1, inst_equity2.canonical_id: raw_equity2},
            "TWELVE_DATA",
        )

        from trade_tool.market_data.service import RoutePolicy, RouteRule

        policy = RoutePolicy((
            RouteRule(provider="CCXT_BINANCE", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
            RouteRule(provider="TWELVE_DATA", asset_class=AssetClass.EQUITY, venue="XIST"),
            RouteRule(provider="TWELVE_DATA", asset_class=AssetClass.EQUITY, venue="XNAS"),
        ))
        service = MarketDataService(
            providers={"CCXT_BINANCE": fake_crypto, "TWELVE_DATA": fake_equity},
            route_policy=policy,
        )

        cfg = StrategyConfig(
            rsi_period=3,
            macd_fast=2,
            macd_slow=4,
            macd_signal=2,
            sma_period=3,
            rsi_oversold=35.0,
            rsi_overbought=70.0,
        )

        scan_data, errors = run_instrument_scan(
            instruments=[inst_crypto, inst_equity1, inst_equity2],
            timeframe=Timeframe("1d"),
            limit=300,
            cfg=cfg,
            service=service,
        )

        assert not errors
        assert set(scan_data.keys()) == {
            inst_crypto.canonical_id,
            inst_equity1.canonical_id,
            inst_equity2.canonical_id,
        }

        # Filter and rank all candidates together
        candidates = filter_and_rank_candidates(scan_data, top_n=10, use_confirmed=True)
        assert len(candidates) == 3

        # Assert mixed asset classes are in the same deterministic list
        canonical_ids = [c.canonical_id for c in candidates]
        assert inst_crypto.canonical_id in canonical_ids
        assert inst_equity1.canonical_id in canonical_ids
        assert inst_equity2.canonical_id in canonical_ids

        # Ensure candidates are sorted descending by composite score
        scores = [c.composite_score for c in candidates]
        assert scores == sorted(scores, reverse=True)

    def test_partial_provider_failure_crypto_succeeds_equity_fails(self):
        """When equity provider fails or is unconfigured, crypto instruments succeed and rank normally."""
        inst_crypto = Instrument.crypto(
            venue="BINANCE",
            symbol="BTC",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        inst_equity = Instrument.equity(venue="XIST", symbol="THYAO")

        raw_crypto = _build_natural_long_df()
        fake_crypto = _ScanFakeProvider({inst_crypto.canonical_id: raw_crypto}, "CCXT_BINANCE")
        failing_equity = _ScanFakeProvider({}, "TWELVE_DATA", error_message="Twelve Data rate limit exceeded")

        from trade_tool.market_data.service import RoutePolicy, RouteRule

        policy = RoutePolicy((
            RouteRule(provider="CCXT_BINANCE", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
            RouteRule(provider="TWELVE_DATA", asset_class=AssetClass.EQUITY, venue="XIST"),
        ))
        service = MarketDataService(
            providers={"CCXT_BINANCE": fake_crypto, "TWELVE_DATA": failing_equity},
            route_policy=policy,
        )

        cfg = StrategyConfig(
            rsi_period=3,
            macd_fast=2,
            macd_slow=4,
            macd_signal=2,
            sma_period=3,
        )

        scan_data, errors = run_instrument_scan(
            [inst_crypto, inst_equity], Timeframe("1d"), 300, cfg, service
        )

        assert inst_crypto.canonical_id in scan_data
        assert inst_equity.canonical_id in errors
        assert "rate limit" in errors[inst_equity.canonical_id]

        candidates = filter_and_rank_candidates(scan_data, top_n=10)
        assert len(candidates) == 1
        assert candidates[0].canonical_id == inst_crypto.canonical_id
        assert candidates[0].signal == "BUY"

    def test_partial_provider_failure_equity_succeeds_crypto_fails(self):
        """When crypto provider fails, equity instruments succeed and rank normally."""
        inst_crypto = Instrument.crypto(
            venue="BINANCE",
            symbol="BTC",
            base_currency="BTC",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        inst_equity = Instrument.equity(venue="XIST", symbol="THYAO")

        raw_equity = _build_natural_long_df()
        fake_equity = _ScanFakeProvider({inst_equity.canonical_id: raw_equity}, "TWELVE_DATA")
        failing_crypto = _ScanFakeProvider({}, "CCXT_BINANCE", error_message="Binance connection timeout")

        from trade_tool.market_data.service import RoutePolicy, RouteRule

        policy = RoutePolicy((
            RouteRule(provider="CCXT_BINANCE", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
            RouteRule(provider="TWELVE_DATA", asset_class=AssetClass.EQUITY, venue="XIST"),
        ))
        service = MarketDataService(
            providers={"CCXT_BINANCE": failing_crypto, "TWELVE_DATA": fake_equity},
            route_policy=policy,
        )

        cfg = StrategyConfig(
            rsi_period=3,
            macd_fast=2,
            macd_slow=4,
            macd_signal=2,
            sma_period=3,
        )

        scan_data, errors = run_instrument_scan(
            [inst_crypto, inst_equity], Timeframe("1d"), 300, cfg, service
        )

        assert inst_equity.canonical_id in scan_data
        assert inst_crypto.canonical_id in errors
        assert "Binance connection timeout" in errors[inst_crypto.canonical_id]

        candidates = filter_and_rank_candidates(scan_data, top_n=10)
        assert len(candidates) == 1
        assert candidates[0].canonical_id == inst_equity.canonical_id
        assert candidates[0].signal == "BUY"

    def test_empty_and_neutral_only_candidates_handled_deterministically(self):
        """Empty scan data returns empty list, neutral setups are filtered or ranked cleanly."""
        assert filter_and_rank_candidates({}) == []

        df_neutral = _make_candidate_df(signal="NEUTRAL", long_entry=False, short_entry=False)
        data = {"CRYPTO:BINANCE:SPOT:BTC-USDT": df_neutral}

        # With require_trend=True, neutral is filtered out
        res_trend = filter_and_rank_candidates(data, ScannerCriteria(require_trend=True))
        assert res_trend == []

        # With default criteria, neutral is retained with NEUTRAL signal
        res_default = filter_and_rank_candidates(data, top_n=5)
        assert len(res_default) == 1
        assert res_default[0].signal == "NEUTRAL"

    def test_same_symbol_different_venue_retains_distinct_identities(self):
        """Instruments sharing the same ticker on different venues maintain distinct canonical IDs."""
        df1 = _make_candidate_df(close=150.0, long_entry=True, rvol=2.0)
        df2 = _make_candidate_df(close=155.0, long_entry=True, rvol=3.0)

        data = {
            "EQUITY:XNAS:ABC": df1,
            "EQUITY:XNYS:ABC": df2,
        }

        candidates = filter_and_rank_candidates(data, top_n=10)
        assert len(candidates) == 2
        cids = [c.canonical_id for c in candidates]
        assert "EQUITY:XNAS:ABC" in cids
        assert "EQUITY:XNYS:ABC" in cids
        assert candidates[0].canonical_id == "EQUITY:XNYS:ABC"  # Higher RVOL ranks first

    def test_mixed_asset_tie_breaking_order_is_deterministic(self):
        """Ties in composite score break deterministically across asset classes."""
        # Both have identical signal, close, rsi, but diff rvol
        df_crypto = _make_candidate_df(long_entry=True, rvol=2.5, return_1bar=1.0)
        df_equity = _make_candidate_df(long_entry=True, rvol=2.5, return_1bar=1.0)

        data = {
            "EQUITY:XIST:THYAO": df_equity,
            "CRYPTO:BINANCE:SPOT:BTC-USDT": df_crypto,
        }

        # Equal score, equal rvol, equal return_1bar -> tie broken by canonical_id ascending
        cands1 = filter_and_rank_candidates(data, top_n=5)
        cands2 = filter_and_rank_candidates(data, top_n=5)

        assert [c.canonical_id for c in cands1] == [c.canonical_id for c in cands2]
        # "CRYPTO:BINANCE:SPOT:BTC-USDT" < "EQUITY:XIST:THYAO" alphabetically
        assert cands1[0].canonical_id == "CRYPTO:BINANCE:SPOT:BTC-USDT"
        assert cands1[1].canonical_id == "EQUITY:XIST:THYAO"

    def test_bound_scan_universe_policy(self):
        """bound_scan_universe strictly caps requests at 100 instruments without mutating inputs."""
        from trade_tool.pipeline import bound_scan_universe

        equities_93 = [
            Instrument.equity(venue="XIST", symbol=f"SYM{i:03d}") for i in range(93)
        ]
        equities_94 = [
            Instrument.equity(venue="XIST", symbol=f"SYM{i:03d}") for i in range(94)
        ]
        equities_100 = [
            Instrument.equity(venue="XIST", symbol=f"SYM{i:03d}") for i in range(100)
        ]
        cryptos_7 = [
            Instrument.crypto(
                venue="BINANCE",
                symbol=f"C{i}",
                base_currency=f"C{i}",
                quote_currency="USDT",
                market_type=MarketType.SPOT,
            )
            for i in range(7)
        ]

        # 93 equities + 7 cryptos = 100 -> exactly 100, 0 excluded
        res1, excl1 = bound_scan_universe(equities_93, cryptos_7, max_instruments=100)
        assert len(res1) == 100
        assert excl1 == 0
        assert res1[:93] == equities_93
        assert res1[93:] == cryptos_7

        # 94 equities + 7 cryptos = 101 -> bounded to 100, 1 excluded
        res2, excl2 = bound_scan_universe(equities_94, cryptos_7, max_instruments=100)
        assert len(res2) == 100
        assert excl2 == 1
        assert res2[:94] == equities_94
        assert res2[94:] == cryptos_7[:6]

        # 100 equities + 7 cryptos = 107 -> bounded to 100, 7 excluded
        res3, excl3 = bound_scan_universe(equities_100, cryptos_7, max_instruments=100)
        assert len(res3) == 100
        assert excl3 == 7
        assert res3 == equities_100

        # Input lists remain untouched
        assert len(equities_94) == 94
        assert len(cryptos_7) == 7
