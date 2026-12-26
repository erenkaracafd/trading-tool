"""0.5% risk per trade, and no entry below 35% of it (issue #159).

The sizing numbers are for equity of 10,000 USDT: 0.5% is 50 USDT of planned risk and 35% of
that is 17.5 USDT. The price is 100 and ATR14 is 1, so the stop is 2 away and an entry that
risks R USDT has R / 2 units.
"""

import sys
from unittest.mock import patch

import pytest

from tests.test_entry_window import _Clock, _frame, _utc
from tests.test_streamlit_app import (
    _make_mock_plotly_module,
    _make_mock_streamlit_module,
    _mock_df,
    _run_with_mocks,
)
from trade_tool.cli import run_cli
from trade_tool.config import TREND_BREAKOUT, StrategyConfig
from trade_tool.decision.audit import DecisionAuditStore
from trade_tool.decision.models import (
    CandidateType,
    DecisionCandidate,
    DecisionOutcome,
    DecisionReplaySnapshot,
)
from trade_tool.execution import TradeExecutor
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.pipeline import evaluate_and_trade_all
from trade_tool.risk import RiskConfig, RiskEngine
from trade_tool.risk.models import OpenPositionRiskInput, RiskDecision

# A risk record as written before ``min_planned_risk_share`` existed.
_OLD_RECORD = {
    "max_risk_per_trade_pct": 1.0,
    "atr_stop_multiplier": 2.0,
    "take_profit_risk_multiplier": None,
    "min_stop_distance_pct": 0.5,
    "max_stop_distance_pct": 8.0,
    "min_risk_reward_ratio": 1.5,
    "max_allocation_per_trade": None,
    "max_daily_loss_pct": 5.0,
    "max_portfolio_risk_pct": 6.0,
    "max_gross_exposure_pct": 150.0,
    "max_directional_exposure_pct": 150.0,
    "min_notional_crypto": 10.0,
    "min_notional_equity": 1.0,
    "default_crypto_step_size": 0.0001,
    "default_equity_step_size": 1.0,
}


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _held(amount: float, *, stop: float = 100.0, leverage: float = 1.0) -> PositionRecord:
    """An ETH long bought at 100; with the stop at 100 it has no open risk."""
    return PositionRecord(
        symbol="ETH/USDT", position_side="LONG", amount=amount, entry_price=100.0,
        margin=amount * 100.0 / leverage, position_id=1, entry_time=_utc(9).isoformat(),
        entry_rsi=50.0, entry_macd=0.0, entry_sma200=100.0, leverage=leverage,
        stop_loss_price=stop,
    )


def _entry(config: RiskConfig, held: PositionRecord, side: str = "LONG"):
    """A BTC entry next to ``held``; cash is what its margin leaves of the 10,000."""
    return RiskEngine(config).evaluate_entry(
        symbol="BTC/USDT", side=side, entry_price=100.0, atr=1.0,
        portfolio=Portfolio(cash=10_000.0 - held.margin, active_positions={held.symbol: held}),
        current_prices={held.symbol: 100.0},
        open_positions_risk={
            held.symbol: OpenPositionRiskInput(held.symbol, held.position_side, held.stop_loss_price)
        },
        starting_day_equity=10_000.0,
    )


def _limited(limit: str, left: float, side: str = "LONG", **settings):
    """An entry for which ``limit`` leaves ``left`` USDT of the 50 USDT of planned risk."""
    if limit == "cash":  # the margin of left / 2 units at leverage 2
        settings["max_gross_exposure_pct"] = 200.0
        held = _held((10_000.0 - left * 25) / 100)
    elif limit == "exposure":  # the notional of left / 2 units is free under a cap of 10,000
        settings["max_gross_exposure_pct"] = 100.0
        held = _held((10_000.0 - left * 50) / 100, leverage=2.0)
    else:  # 1% allows 100 USDT of open risk, the held position has the rest
        settings["max_portfolio_risk_pct"] = 1.0
        held = _held((100.0 - left) / 10, stop=90.0)
    return _entry(RiskConfig(**settings), held, side)


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize(
    "limit, reason",
    [
        ("cash", "REDUCED_BY_AVAILABLE_CASH"),
        ("exposure", "REDUCED_BY_EXPOSURE_CAP"),
        ("open_risk", "REDUCED_BY_PORTFOLIO_RISK_CAP"),
    ],
)
def test_an_entry_just_below_35_percent_is_blocked_and_one_at_35_percent_is_not(limit, reason, side):
    below = _limited(limit, 17.49, side, min_planned_risk_share=0.35)
    assert (below.decision, below.reasons) == (RiskDecision.BLOCK, ("BLOCK_RISK_BELOW_MINIMUM",))
    assert below.amount == below.margin == 0.0

    at = _limited(limit, 17.5, side, min_planned_risk_share=0.35)
    assert (at.decision, at.reasons) == (RiskDecision.REDUCE, (reason,))
    assert at.amount == pytest.approx(8.75)


def test_exactly_35_percent_passes_when_the_calculation_comes_out_a_hair_lower():
    # 100 - 98.35 is a hair over 1.65, so the 50 units risk a hair over 82.5 USDT and leave a
    # hair under 17.5 of the 100. The exchange's step size rounds the amount down afterwards,
    # which does not count against the 35%.
    config = RiskConfig(max_portfolio_risk_pct=1.0, min_planned_risk_share=0.35)

    result = _entry(config, _held(50.0, stop=98.35))

    assert result.decision is RiskDecision.REDUCE
    assert result.amount == pytest.approx(8.7499)


def test_with_the_default_settings_a_small_entry_is_reduced_not_blocked():
    result = _limited("cash", 17.49)

    assert (result.decision, result.reasons) == (RiskDecision.REDUCE, ("REDUCED_BY_AVAILABLE_CASH",))
    assert result.amount == pytest.approx(8.745)


def test_the_rule_is_written_to_a_record_only_when_it_is_set():
    assert "min_planned_risk_share" not in RiskConfig().to_dict()

    config = RiskConfig(min_planned_risk_share=1.0)  # the highest share there is
    assert config.to_dict()["min_planned_risk_share"] == 1.0
    assert RiskConfig.from_dict(config.to_dict()) == config


@pytest.mark.parametrize("share", [0, -0.35, 1.01, float("nan"), True])
def test_a_share_outside_zero_to_one_is_refused(share):
    with pytest.raises(ValueError, match="min_planned_risk_share"):
        RiskConfig(min_planned_risk_share=share)


def test_a_record_from_before_the_rule_loads_and_replays_with_1_percent():
    config = RiskConfig.from_dict(_OLD_RECORD)
    assert (config.max_risk_per_trade_pct, config.min_planned_risk_share) == (1.0, None)
    assert config.to_dict() == _OLD_RECORD

    candidate = DecisionCandidate(
        symbol="BTC/USDT", candidate_type=CandidateType.ENTRY_LONG, action="OPEN_LONG",
        signal_price=100.0, confirmed_ts="2024-03-05T09:00:00+00:00", market_data_fresh=True,
        metadata={"atr": 1.0},
    )
    snapshot = DecisionReplaySnapshot(
        candidates=(candidate,), portfolio=Portfolio(cash=10_000.0),
        current_prices={"BTC/USDT": 100.0}, config=StrategyConfig().to_dict(),
        risk_config=_OLD_RECORD, starting_day_equity=10_000.0,
        timestamp="2024-03-05T10:00:00+00:00", cycle_id="before-the-rule",
    )

    [decision] = DecisionReplaySnapshot.from_dict(snapshot.to_dict()).replay_plan().decisions

    assert decision.record.outcome is DecisionOutcome.APPROVED
    assert decision.allocated_amount == pytest.approx(50.0)  # 100 USDT of risk, the stop 2 away


def test_a_too_small_entry_is_refused_audited_and_not_tried_again(tmp_path):
    # 980 of the 1,000 USDT are in an ETH position. The stop of a BTC entry is 4 away (ATR14 is
    # 2), and 20 USDT of cash buys 0.3 units: 1.2 USDT of risk, 24% of the planned 5.
    executor = TradeExecutor(StrategyConfig(), storage_path=None, clock=_Clock(_utc(10, 1)))
    executor.portfolio.cash = 20.0
    executor.portfolio.active_positions["ETH/USDT"] = _held(9.8, stop=99.9)
    data = {"BTC/USDT": _frame(), "ETH/USDT": _frame().assign(long_entry=False)}
    store = DecisionAuditStore(str(tmp_path / "decision_audit.jsonl"))
    engine = RiskEngine(RiskConfig(min_planned_risk_share=0.35))

    def run():
        return evaluate_and_trade_all(
            data, executor, risk_engine=engine, audit_store=store, trailing_stop=TREND_BREAKOUT,
            freshness_by_symbol={"BTC/USDT": True, "ETH/USDT": True},
        )

    assert run() == []
    audit = store.load_latest_cycle_audit()
    [refused] = audit.final_plan.decisions
    assert refused.record.outcome is DecisionOutcome.BLOCKED_RISK
    assert refused.record.reasons == ("BLOCK_RISK_BELOW_MINIMUM",)
    assert audit.replay_snapshot.replay_plan().to_dict() == audit.planned_plan.to_dict()

    executor.close_position("ETH/USDT", 100.0, data["ETH/USDT"].iloc[-2])  # the cash is free
    assert run() == []
    assert executor.last_decision_plan.decisions == ()  # the candle is done


def test_the_cli_sizes_entries_with_half_a_percent_and_the_35_percent_floor():
    with patch.object(sys, "argv", ["app.py"]), \
            patch("trade_tool.cli.TradeExecutor") as executor_class, \
            patch("trade_tool.cli.SentimentAnalyzer"), \
            patch("trade_tool.cli.run_scan", return_value=({}, {})), \
            patch("trade_tool.cli.gather_sentiment", return_value=({}, {})), \
            patch("trade_tool.cli.evaluate_and_trade_all") as evaluate, \
            patch("trade_tool.cli.print_radar_summary"):
        executor_class.return_value.last_decision_plan = None
        run_cli()

    config = evaluate.call_args.kwargs["risk_engine"].config
    assert (config.max_risk_per_trade_pct, config.min_planned_risk_share) == (0.5, 0.35)


def test_the_dashboard_sizes_entries_with_half_a_percent_and_the_35_percent_floor():
    _, _, mocks = _run_with_mocks(
        _make_mock_streamlit_module(), _make_mock_plotly_module(),
        run_scan=({"BTC/USDT": _mock_df()}, {}),
    )

    config = mocks["evaluate_and_trade_all"].call_args.kwargs["risk_engine"].config
    assert (config.max_risk_per_trade_pct, config.min_planned_risk_share) == (0.5, 0.35)
