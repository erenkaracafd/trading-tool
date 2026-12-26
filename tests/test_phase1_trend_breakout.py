"""Phase 1 crypto 1H trend breakout (Gemini financial decisions).

Covers the behaviours this phase introduced: breakout levels without
lookahead, BTC regime gating, trailing stops that only tighten, isolated
margin leverage for crypto, the realized-loss daily kill switch, the ranking of
entries that compete on one candle, persistence of the new fields, and the
Phase 1 pass/fail scorecard.
"""

from __future__ import annotations

import dataclasses
import json

import numpy as np
import pandas as pd
import pytest

from trade_tool.config import TREND_BREAKOUT, StrategyConfig
from trade_tool.decision.engine import DecisionEngine
from trade_tool.decision.models import DecisionCandidate, DecisionReplaySnapshot
from trade_tool.display import decision_plan_to_dataframe
from trade_tool.execution import TradeExecutor
from trade_tool.indicators import TechnicalIndicators
from trade_tool.models import Portfolio, PositionRecord, TradeRecord
from trade_tool.pipeline import _scan_regime
from trade_tool.reporting import (
    PHASE1_EMERGENCY_STOP,
    PHASE1_INSUFFICIENT_SAMPLE,
    PHASE1_NOT_PASSED,
    PHASE1_PASS,
    Phase1Criteria,
    compute_phase1_scorecard,
)
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.engine import RiskEngine
from trade_tool.risk.models import (
    PortfolioRiskState,
    PositionSizingResult,
    RiskDecision,
    RiskReason,
)
from trade_tool.risk.portfolio import evaluate_portfolio_risk_state, validate_new_position_risk
from trade_tool.risk.sizing import calculate_atr_stop_levels
from trade_tool.signals import (
    REGIME_BEAR,
    REGIME_BULL,
    REGIME_NEUTRAL,
    REGIME_TIMEFRAME_OFF,
    REGIME_UNAVAILABLE,
    REGIME_WARMUP,
    TREND_BREAKOUT_STRATEGY_ID,
    TrendBreakoutSignalGenerator,
    compute_btc_regime,
)
from trade_tool.stops import calculate_close_proceeds, calculate_trailing_stop, ratchet_stop


def _ohlcv(closes, spread: float = 0.005) -> pd.DataFrame:
    closes = np.asarray(closes, dtype=float)
    index = pd.date_range(end=pd.Timestamp("2026-12-01", tz="UTC"), periods=len(closes), freq="1h")
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * (1 + spread),
            "low": closes * (1 - spread),
            "close": closes,
            "volume": 1000.0,
        },
        index=index,
    )


def _trend_with_breakout(step: float, jump: float, n: int = 460) -> pd.DataFrame:
    """Steady trend; the confirmed candle (iloc[-2]) breaks out by ``jump``."""
    closes = 100.0 * step ** np.arange(n)
    closes[-2] = closes[-3] * jump
    closes[-1] = closes[-2]  # still-forming candle
    return _ohlcv(closes)


def _position(**overrides) -> PositionRecord:
    fields = dict(
        symbol="BTC/USDT", position_side="LONG", amount=15.0, entry_price=100.0, margin=1000.0,
        position_id=1, entry_time="2026-12-01T00:00:00+00:00", entry_rsi=50.0, entry_macd=0.0,
        entry_sma200=90.0, stop_loss_price=96.0,
    )
    fields.update(overrides)
    return PositionRecord(**fields)


# ---------------------------------------------------------------------------
# Signals: breakout levels, BTC regime, no lookahead
# ---------------------------------------------------------------------------

def test_breakout_level_uses_only_earlier_candles():
    df = _ohlcv(np.arange(1.0, 31.0))  # every candle makes a new high
    prior = TechnicalIndicators.prior_high(df, window=20)
    assert prior.iloc[:20].isna().all()
    for i in range(20, 30):
        assert prior.iloc[i] == df["high"].iloc[i - 20:i].max()
        assert prior.iloc[i] < df["high"].iloc[i]


def test_signals_on_a_prefix_match_the_full_history():
    rng = np.random.default_rng(3)
    df = _ohlcv(100.0 * np.exp(np.cumsum(rng.normal(0.001, 0.01, 520))))
    generator = TrendBreakoutSignalGenerator()
    full = generator.generate(df, REGIME_BULL)
    assert full["long_entry"].any()  # the check below is not vacuous
    for cut in (430, 470, 519):
        part = generator.generate(df.iloc[:cut], REGIME_BULL)
        for col in ("long_entry", "short_entry", "breakout_high", "ema_trend", "adx"):
            pd.testing.assert_series_equal(part[col], full[col].iloc[:cut])


@pytest.mark.parametrize(
    "regime, expected",
    [(REGIME_BULL, True), (REGIME_NEUTRAL, False), (REGIME_BEAR, False), (None, False)],
)
def test_long_breakout_needs_bull_regime(regime, expected):
    out = TrendBreakoutSignalGenerator().generate(_trend_with_breakout(1.001, 1.02), regime)
    signal = out.iloc[-2]
    assert signal["adx"] > TREND_BREAKOUT.adx_threshold
    assert bool(signal["long_entry"]) is expected
    assert not bool(signal["short_entry"])


def test_short_breakdown_needs_bear_regime():
    df = _trend_with_breakout(0.999, 0.98)
    generator = TrendBreakoutSignalGenerator()
    assert bool(generator.generate(df, REGIME_BEAR).iloc[-2]["short_entry"]) is True
    assert bool(generator.generate(df, REGIME_BULL).iloc[-2]["short_entry"]) is False


def test_no_entry_before_minimum_history():
    df = _trend_with_breakout(1.001, 1.02, n=TREND_BREAKOUT.min_history_bars)
    assert not TrendBreakoutSignalGenerator().generate(df, REGIME_BULL)["long_entry"].any()


def test_btc_regime_states_come_from_closed_candles():
    up = _ohlcv(100.0 * 1.001 ** np.arange(802))
    regime = compute_btc_regime(up)
    assert up.index[-1] not in regime.index  # the forming candle is never used
    assert (regime.iloc[:799] == REGIME_WARMUP).all()
    assert regime.iloc[799] == REGIME_BULL

    assert compute_btc_regime(_ohlcv(100.0 * 0.999 ** np.arange(802))).iloc[-1] == REGIME_BEAR

    crash = 100.0 * 1.001 ** np.arange(802)
    crash[-3:] = crash[-4] * 0.7  # close < EMA400 while EMA100 is still above it
    assert compute_btc_regime(_ohlcv(crash)).iloc[-1] == REGIME_NEUTRAL


def test_candle_without_a_closed_btc_candle_blocks_entry():
    df = _trend_with_breakout(1.001, 1.02)
    regime = pd.Series(REGIME_BULL, index=df.index[:-2], dtype=object)
    out = TrendBreakoutSignalGenerator().generate(df, regime)
    assert out.iloc[-3]["btc_regime"] == REGIME_BULL
    assert out.iloc[-2]["btc_regime"] == REGIME_UNAVAILABLE
    assert not out.iloc[-2]["long_entry"]


def test_scan_regime_is_fail_closed():
    def unavailable(_symbol):
        raise RuntimeError("exchange down")

    assert _scan_regime(["ETH/USDT"], {}, "4h", 1000, unavailable, TREND_BREAKOUT) == (REGIME_TIMEFRAME_OFF, None)
    regime, error = _scan_regime(["ETH/USDT"], {}, "1h", 1000, unavailable, TREND_BREAKOUT)
    assert regime is None
    assert "BTC regime source unavailable" in error

    calls = []
    assert _scan_regime(["ETH/USDT"], {}, "1h", 300, calls.append, TREND_BREAKOUT) == (REGIME_WARMUP, None)
    assert calls == []


# ---------------------------------------------------------------------------
# Exits: trailing stop
# ---------------------------------------------------------------------------

def test_trailing_stop_level_and_ratchet():
    assert calculate_trailing_stop("LONG", 120.0, 2.0, 2.5) == 115.0
    assert calculate_trailing_stop("SHORT", 80.0, 2.0, 2.5) == 85.0
    assert ratchet_stop("LONG", 116.0, 115.0) == 116.0
    assert ratchet_stop("LONG", 110.0, 115.0) == 115.0
    assert ratchet_stop("SHORT", 84.0, 85.0) == 84.0
    assert ratchet_stop("SHORT", 90.0, 85.0) == 85.0


def test_executor_trails_from_closed_candles_since_entry(tmp_path):
    executor = TradeExecutor(StrategyConfig(), storage_path=str(tmp_path / "trades.json"))
    index = pd.date_range(end=pd.Timestamp.now(tz="UTC").floor("h"), periods=12, freq="1h")
    df = pd.DataFrame({"high": 101.0, "low": 99.0, "close": 100.0, "atr": 2.0}, index=index)
    df.loc[index[2], "high"] = 150.0   # before entry: ignored
    df.loc[index[8], "high"] = 110.0   # best closed high since entry
    df.loc[index[-1], "high"] = 130.0  # still-forming candle: ignored
    executor.portfolio.active_positions["BTC/USDT"] = _position(
        amount=1.0, margin=100.0, entry_time=index[5].isoformat()
    )

    updates = executor.update_trailing_stops({"BTC/USDT": df}, atr_multiplier=2.5, timeframe="1h")
    assert updates == {"BTC/USDT": (96.0, 105.0)}  # 110 - 2.5 x 2

    df.loc[index[8], "high"] = 101.0
    assert executor.update_trailing_stops({"BTC/USDT": df}, atr_multiplier=2.5, timeframe="1h") == {}
    assert executor.portfolio.active_positions["BTC/USDT"].stop_loss_price == 105.0


# ---------------------------------------------------------------------------
# Sizing: isolated margin leverage for crypto
# ---------------------------------------------------------------------------

def test_leveraged_pnl_accrues_on_notional():
    pnl_pct, proceeds = calculate_close_proceeds("LONG", 100.0, 110.0, 15.0, 1000.0, leverage=1.5)
    assert pnl_pct == pytest.approx(10.0)
    assert proceeds == pytest.approx(1150.0)  # margin + 10% of the 1,500 notional

    short = _position(position_side="SHORT", leverage=1.5)
    portfolio = Portfolio(cash=500.0, active_positions={"BTC/USDT": short})
    assert portfolio.total_value({"BTC/USDT": 90.0}) == pytest.approx(500.0 + 1150.0)
    state = evaluate_portfolio_risk_state(portfolio, current_prices={"BTC/USDT": 100.0})
    assert state.short_exposure == pytest.approx(1500.0)  # notional, not margin


def test_default_engine_funds_crypto_notional_with_margin_leverage():
    engine = RiskEngine(RiskConfig(max_risk_per_trade_pct=1.0))
    res = engine.evaluate_entry(
        symbol="BTC/USDT", side="LONG", entry_price=50000.0, atr=1000.0,
        portfolio=Portfolio(cash=10000.0), starting_day_equity=10000.0,
    )
    assert res.decision is RiskDecision.ALLOW
    assert res.amount == pytest.approx(0.05)  # 1% of 10,000 over a 2,000 stop distance
    assert res.margin == pytest.approx(0.05 * 50000.0 / 1.5)
    assert res.stop_levels.take_profit_price is None
    assert engine.margin_leverage_for("BTC/USDT") == 1.5
    assert engine.margin_leverage_for("AAPL") == 1.0  # equities stay cash-funded


def test_gross_cap_limits_notional_not_margin():
    levels = calculate_atr_stop_levels("LONG", 100.0, 1.0, take_profit_multiplier=None)
    candidate = PositionSizingResult(
        decision=RiskDecision.ALLOW, amount=5.0, margin=500.0 / 1.5, side="LONG",
        stop_levels=levels, risk_amount=10.0, risk_pct=1.0, reasons=(RiskReason.OK.value,),
    )
    state = PortfolioRiskState(
        portfolio_cash=1000.0, total_equity=1000.0, open_margin=800.0, open_risk_amount=0.0,
        open_risk_pct=0.0, open_risk_complete=True, missing_risk_symbols=(), valuation_complete=True,
        missing_price_symbols=(), daily_loss_available=True, daily_pnl=0.0, daily_loss_pct=0.0,
        daily_realized_pnl=0.0, current_unrealized_pnl=0.0, long_exposure=600.0,
        short_exposure=600.0, gross_exposure=1200.0, net_exposure=0.0, active_position_count=2,
    )
    res = validate_new_position_risk(candidate, "ETH/USDT", state, RiskConfig(), leverage=1.5)
    assert res.decision is RiskDecision.REDUCE
    assert res.amount == pytest.approx(3.0)    # 300 notional left under the 150% cap
    assert res.margin == pytest.approx(200.0)  # 300 / 1.5


# ---------------------------------------------------------------------------
# Daily kill switch: realized losses, including exits planned this cycle
# ---------------------------------------------------------------------------

def _signal_frame(*, long_entry: bool = False, long_exit: bool = False) -> pd.DataFrame:
    index = pd.date_range(end=pd.Timestamp.now(tz="UTC").floor("h"), periods=251, freq="1h")
    flags = [False] * 249
    return pd.DataFrame(
        {
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0,
            "rsi": 30.0, "macd": 1.0, "macd_signal": 0.5, "sma200": 90.0, "atr": 2.0,
            "adx": 30.0, "volume_ratio": 1.5,
            "long_entry": flags + [long_entry, False], "short_entry": False,
            "long_exit": flags + [long_exit, False], "short_exit": False,
        },
        index=index,
    )


def test_planned_exit_loss_counts_toward_the_kill_switch():
    held = _position(symbol="ETH/USDT", amount=2.0, entry_price=125.0, margin=250.0, stop_loss_price=None)
    portfolio = Portfolio(cash=750.0, active_positions={"ETH/USDT": held})
    data = {"ETH/USDT": _signal_frame(long_exit=True), "BTC/USDT": _signal_frame(long_entry=True)}
    candidates = tuple(
        dataclasses.replace(c, market_data_fresh=True)
        for c in DecisionEngine.extract_candidates(data, portfolio)
    )
    engine = RiskEngine(RiskConfig(max_daily_loss_pct=3.0))

    def btc_entry(realized):
        plan = DecisionEngine.plan_decisions(
            candidates, portfolio, risk_engine=engine,
            current_prices={"ETH/USDT": 100.0, "BTC/USDT": 100.0},
            starting_day_equity=1000.0, realized_pnl_today=realized,
        )
        return next(d for d in plan.decisions if d.candidate.symbol == "BTC/USDT")

    # The ETH exit realizes -50 (5% of 1,000) before the BTC entry is sized
    blocked = btc_entry(0.0)
    assert blocked.approved is False
    assert RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value in blocked.record.reasons
    # A realized gain earlier today offsets it (net -10, 1%)
    assert btc_entry(40.0).approved is True


# ---------------------------------------------------------------------------
# Entry ranking: competing breakouts on one candle
# ---------------------------------------------------------------------------

def _breakout_frame(side: str = "LONG", *, dist: float = 0.5, price: float = 100.0,
                    atr_pct: float = 0.5, volume: float = 1000.0,
                    avg_volume: float = 1000.0) -> pd.DataFrame:
    """Confirmed Phase 1 entry whose close is ``dist`` ATR14 past the broken level."""
    is_long = side == "LONG"
    atr = price * atr_pct / 100.0
    level = price - dist * atr if is_long else price + dist * atr
    return pd.DataFrame(
        {
            "open": price, "high": price, "low": price, "close": price,
            "volume": volume, "vol_sma20": avg_volume, "atr": atr,
            "breakout_high": level, "breakout_low": level,
            "long_entry": is_long, "short_entry": not is_long,
            "long_exit": False, "short_exit": False,
            "strategy_id": TREND_BREAKOUT_STRATEGY_ID,
        },
        index=pd.date_range(end=pd.Timestamp("2026-12-01", tz="UTC"), periods=3, freq="1h"),
    )


def _entry_plan(data, risk_config=None):
    portfolio = Portfolio(cash=1000.0, active_positions={})
    candidates = tuple(
        dataclasses.replace(c, market_data_fresh=True)
        for c in DecisionEngine.extract_candidates(data, portfolio)
    )
    return DecisionEngine.plan_decisions(
        candidates, portfolio, cfg=StrategyConfig(), risk_engine=RiskEngine(risk_config or RiskConfig()),
        current_prices={sym: float(df["close"].iloc[-1]) for sym, df in data.items()},
        starting_day_equity=1000.0,
    )


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_freshest_breakout_gets_capacity_first(side):
    # BTC has the best volume and liquidity, but its candle is the most stretched
    data = {
        "BTC/USDT": _breakout_frame(side, dist=1.8, volume=9000.0),
        "LINK/USDT": _breakout_frame(side, dist=0.2),
        "SOL/USDT": _breakout_frame(side, dist=0.9, volume=5000.0),
    }
    plan = _entry_plan(data, RiskConfig(max_risk_per_trade_pct=1.0))

    # Every entry wants 100% of equity in notional; the gross cap has room for 150%
    assert [(d.candidate.symbol, d.approved) for d in plan.decisions] == [
        ("LINK/USDT", True), ("SOL/USDT", True), ("BTC/USDT", False),
    ]
    assert [d.allocated_amount * 100.0 for d in plan.decisions] == pytest.approx([1000.0, 500.0, 0.0], rel=1e-3)
    assert decision_plan_to_dataframe(plan)["Score"].tolist() == ["0.20 ATR", "0.90 ATR", "1.80 ATR"]


def test_equal_distances_rank_by_volume_then_fixed_liquidity_order():
    data = {
        "ZEC/USDT": _breakout_frame(),
        "AAVE/USDT": _breakout_frame(),
        "DOGE/USDT": _breakout_frame(avg_volume=float("nan")),
        "XRP/USDT": _breakout_frame(avg_volume=0.0),
        "ADA/USDT": _breakout_frame(price=0.37),
        "ETH/USDT": _breakout_frame(price=3_071.3),
        "BTC/USDT": _breakout_frame(price=90_123.7),
        "LINK/USDT": _breakout_frame(volume=3000.0),
    }
    expected = [
        "LINK/USDT",                            # more volume behind an equal distance
        "BTC/USDT", "ETH/USDT", "ADA/USDT",     # equal volume: liquidity order, not the alphabet
        "AAVE/USDT", "ZEC/USDT",                # not in the liquidity order: last, alphabetical
        "XRP/USDT", "DOGE/USDT",                # unknown average volume counts as 0.0
    ]
    portfolio = Portfolio(cash=1000.0, active_positions={})
    for scan_order in (list(data), list(reversed(data)), sorted(data)):
        candidates = DecisionEngine.extract_candidates({sym: data[sym] for sym in scan_order}, portfolio)
        assert [c.symbol for c in candidates] == expected

    # A persisted replay snapshot keeps everything the tie-breakers need
    restored = [DecisionCandidate.from_dict(json.loads(json.dumps(c.to_dict()))) for c in reversed(candidates)]
    assert [c.symbol for c in DecisionEngine.sort_candidates(restored)] == expected


@pytest.mark.parametrize("atr_pct", [0.0, float("nan")])
def test_entry_without_a_breakout_distance_is_blocked(atr_pct):
    plan = _entry_plan({"BTC/USDT": _breakout_frame(atr_pct=atr_pct), "LINK/USDT": _breakout_frame(dist=3.0)})
    outcome = {d.candidate.symbol: (d.approved, d.record.reasons) for d in plan.decisions}
    assert outcome["BTC/USDT"] == (False, ("BLOCK_SCANNER_SCORING_FAILED",))
    assert outcome["LINK/USDT"][0] is True


# ---------------------------------------------------------------------------
# Persistence of the new fields
# ---------------------------------------------------------------------------

def test_leverage_and_realized_pnl_survive_persistence_and_replay():
    pos = _position(leverage=1.5)
    assert pos.to_dict()["leverage"] == 1.5
    assert PositionRecord.from_dict(pos.to_dict()).leverage == 1.5
    legacy = PositionRecord.from_dict({k: v for k, v in pos.to_dict().items() if k != "leverage"})
    assert legacy.leverage == 1.0
    assert "leverage" not in legacy.to_dict()  # unleveraged records keep the old shape

    snapshot = DecisionReplaySnapshot(
        candidates=(),
        portfolio=Portfolio(cash=500.0, active_positions={"BTC/USDT": pos}),
        current_prices={"BTC/USDT": 100.0},
        config=StrategyConfig().to_dict(),
        risk_config=RiskConfig().to_dict(),
        starting_day_equity=1000.0,
        realized_pnl_today=-12.5,
    )
    restored = DecisionReplaySnapshot.from_dict(json.loads(json.dumps(snapshot.to_dict())))
    assert restored.realized_pnl_today == -12.5
    assert restored.portfolio.active_positions["BTC/USDT"].leverage == 1.5
    assert RiskConfig.from_dict(restored.risk_config).take_profit_risk_multiplier is None


# ---------------------------------------------------------------------------
# Phase 1 scorecard
# ---------------------------------------------------------------------------

def _round_trips(pnls, *, stop_distance: float = 10.0) -> list[TradeRecord]:
    """One LONG round trip per PnL (1 unit at 100, initial stop 100 - stop_distance)."""
    log = []
    for pid, pnl in enumerate(pnls, start=1):
        common = dict(
            position_id=pid, position_side="LONG", symbol="BTC/USDT", amount=1.0, cash_after=0.0,
            timestamp="2026-12-01T00:00:00+00:00", rsi=50.0, macd=0.0, macd_signal=0.0, sma200=0.0,
        )
        log.append(TradeRecord(id=2 * pid - 1, side="OPEN", reason="SIGNAL", price=100.0,
                               stop_loss_price=100.0 - stop_distance, **common))
        log.append(TradeRecord(id=2 * pid, side="CLOSE", reason="STOP_LOSS", price=100.0 + pnl,
                               entry_price=100.0, pnl_pct=float(pnl), **common))
    return log


NO_COST = Phase1Criteria(planned_cost_per_side=0.0)


def test_scorecard_metrics():
    card = compute_phase1_scorecard(_round_trips([20, -10, -10]), 1000.0, NO_COST)
    assert card["closed_trades"] == 3
    assert card["profit_factor"] == pytest.approx(1.0)
    assert card["avg_r"] == pytest.approx(0.0)  # (+2R - 1R - 1R) / 3
    assert card["net_return_pct"] == pytest.approx(0.0)
    assert card["max_drawdown_pct"] == pytest.approx(20.0 / 1020.0 * 100.0)
    assert card["longest_losing_streak"] == 2
    assert card["verdict"] == PHASE1_INSUFFICIENT_SAMPLE

    with_costs = compute_phase1_scorecard(_round_trips([10]), 1000.0)
    assert with_costs["modeled_costs"] == pytest.approx(0.0008 * (100.0 + 110.0))
    assert with_costs["net_return_pct"] == pytest.approx((10.0 - 0.168) / 1000.0 * 100.0)


@pytest.mark.parametrize(
    "pnls, verdict",
    [
        ([10, -5] * 30, PHASE1_PASS),                 # PF 2.0, shallow drawdown
        ([11, -10] * 30, PHASE1_NOT_PASSED),          # PF 1.1 < 1.15
        ([9, -10] * 30, PHASE1_EMERGENCY_STOP),       # PF < 1.0 after 60 trades
        ([-1] * 15, PHASE1_EMERGENCY_STOP),           # 15 losses in a row
        ([-12] * 10 + [50] * 50, PHASE1_EMERGENCY_STOP),  # drawdown above 22%
    ],
)
def test_scorecard_verdicts(pnls, verdict):
    card = compute_phase1_scorecard(_round_trips(pnls), 500.0, NO_COST)
    assert card["verdict"] == verdict
