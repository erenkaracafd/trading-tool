"""Unit tests for Phase 2E DecisionEngine candidate extraction and deterministic sorting."""

from datetime import datetime, timedelta, timezone
import pandas as pd
import pytest

from trade_tool.decision.engine import DecisionEngine
from trade_tool.decision.models import CandidateType, DecisionCandidate
from trade_tool.models import Portfolio, PositionRecord


def _make_sample_df(
    *,
    live_close: float = 50000.0,
    confirmed_close: float = 50000.0,
    long_entry: bool = False,
    short_entry: bool = False,
    long_exit: bool = False,
    short_exit: bool = False,
    hours_ago: int = 0,
) -> pd.DataFrame:
    now = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    dates = [now - timedelta(hours=250 - i) for i in range(251)]
    # Confirmed candle is at index 249
    le = [False] * 249 + [long_entry, False]
    se = [False] * 249 + [short_entry, False]
    lx = [False] * 249 + [long_exit, False]
    sx = [False] * 249 + [short_exit, False]

    closes = [50000.0] * 249 + [confirmed_close, live_close]

    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [100.0] * 251,
            "rsi": [30.0] * 251,
            "macd": [1.0] * 251,
            "macd_signal": [0.5] * 251,
            "sma200": [48000.0] * 251,
            "atr": [1000.0] * 251,
            "long_entry": le,
            "short_entry": se,
            "long_exit": lx,
            "short_exit": sx,
        },
        index=pd.DatetimeIndex(dates),
    )


class TestDecisionEngineSorting:
    """Test deterministic candidate sorting and prioritization."""

    def test_priority_order_stops_before_exits_before_entries(self):
        stop_cand = DecisionCandidate(
            symbol="BTC/USDT",
            candidate_type=CandidateType.DYNAMIC_STOP,
            action="STOP_LOSS",
            signal_price=48000.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=9999.0,
        )
        exit_cand = DecisionCandidate(
            symbol="ETH/USDT",
            candidate_type=CandidateType.EXIT_SIGNAL,
            action="CLOSE_LONG",
            signal_price=3100.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=9000.0,
        )
        entry_a = DecisionCandidate(
            symbol="SOL/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=140.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=70.0,
        )
        entry_b = DecisionCandidate(
            symbol="AVAX/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=25.0,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=95.0,
        )

        # Unsorted input
        raw_list = [entry_a, exit_cand, entry_b, stop_cand]
        sorted_list = DecisionEngine.sort_candidates(raw_list)

        assert sorted_list == [stop_cand, exit_cand, entry_b, entry_a]

    def test_deterministic_tie_breaking(self):
        # Two entries with identical score sorted alphabetically by symbol
        cand_xrp = DecisionCandidate(
            symbol="XRP/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=0.5,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=80.0,
        )
        cand_ada = DecisionCandidate(
            symbol="ADA/USDT",
            candidate_type=CandidateType.ENTRY_LONG,
            action="OPEN_LONG",
            signal_price=0.4,
            confirmed_ts="2026-08-30T12:00:00Z",
            score=80.0,
        )

        sorted_1 = DecisionEngine.sort_candidates([cand_xrp, cand_ada])
        sorted_2 = DecisionEngine.sort_candidates([cand_ada, cand_xrp])

        assert sorted_1 == [cand_ada, cand_xrp]
        assert sorted_2 == [cand_ada, cand_xrp]


class TestDecisionEngineExtraction:
    """Test candidate extraction across the market data universe."""

    def test_extract_stop_loss_candidate(self):
        portfolio = Portfolio(cash=5000.0)
        portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=0.1,
            entry_price=50000.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=48000.0,
            stop_loss_price=48000.0,
            take_profit_price=55000.0,
        )

        # Live price dropped to 47500 (below SL)
        df = _make_sample_df(live_close=47500.0, confirmed_close=49000.0)
        candidates = DecisionEngine.extract_candidates({"BTC/USDT": df}, portfolio)

        assert len(candidates) == 1
        assert candidates[0].symbol == "BTC/USDT"
        assert candidates[0].candidate_type is CandidateType.DYNAMIC_STOP
        assert candidates[0].action == "STOP_LOSS"
        assert candidates[0].signal_price == 47500.0

    def test_extract_exit_signal_candidate(self):
        portfolio = Portfolio(cash=5000.0)
        portfolio.active_positions["BTC/USDT"] = PositionRecord(
            symbol="BTC/USDT",
            position_side="LONG",
            amount=0.1,
            entry_price=50000.0,
            margin=1000.0,
            position_id=1,
            entry_time="2026-08-30T00:00:00Z",
            entry_rsi=30.0,
            entry_macd=1.0,
            entry_sma200=48000.0,
            stop_loss_price=45000.0,
            take_profit_price=60000.0,
        )

        # Strategy produces long_exit on confirmed candle
        df = _make_sample_df(live_close=52000.0, confirmed_close=52000.0, long_exit=True)
        candidates = DecisionEngine.extract_candidates({"BTC/USDT": df}, portfolio)

        assert len(candidates) == 1
        assert candidates[0].symbol == "BTC/USDT"
        assert candidates[0].candidate_type is CandidateType.EXIT_SIGNAL
        assert candidates[0].action == "CLOSE_LONG"

    def test_extract_entry_candidate_and_rank_by_score(self):
        portfolio = Portfolio(cash=5000.0)
        df_btc = _make_sample_df(long_entry=True)
        df_eth = _make_sample_df(long_entry=True)

        data = {"BTC/USDT": df_btc, "ETH/USDT": df_eth}
        scanner_scores = {"BTC/USDT": 45.0, "ETH/USDT": 85.0}

        candidates = DecisionEngine.extract_candidates(
            data,
            portfolio,
            scanner_scores=scanner_scores,
            freshness_by_symbol={"BTC/USDT": True, "ETH/USDT": True},
        )

        assert len(candidates) == 2
        # ETH has higher score (85.0 vs 45.0) -> ranks first
        assert candidates[0].symbol == "ETH/USDT"
        assert candidates[0].candidate_type is CandidateType.ENTRY_LONG
        assert candidates[0].score == 85.0

        assert candidates[1].symbol == "BTC/USDT"
        assert candidates[1].score == 45.0

    def test_already_processed_candle_skipped_for_new_entry(self):
        portfolio = Portfolio(cash=5000.0)
        df_btc = _make_sample_df(long_entry=True)
        confirmed_row = df_btc.iloc[-2]
        confirmed_ts = (
            confirmed_row.name.isoformat()
            if hasattr(confirmed_row.name, "isoformat")
            else str(confirmed_row.name)
        )

        candidates = DecisionEngine.extract_candidates(
            {"BTC/USDT": df_btc},
            portfolio,
            last_processed_ts={"BTC/USDT": confirmed_ts},
        )
        assert len(candidates) == 0
