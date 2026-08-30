"""Trade Tool — multi-asset long/short trading radar and portfolio manager."""

from trade_tool.cli import run_cli  # noqa: F401
from trade_tool.display import (  # noqa: F401
    decision_plan_to_dataframe,
    print_decision_plan_summary,
    print_eod_report_to_console,
    print_radar_summary,
)

from trade_tool.execution import TradeExecutor  # noqa: F401 — re-export for convenience
from trade_tool.market_data import DataFetcher  # noqa: F401
from trade_tool.streamlit_app import run_streamlit_app  # noqa: F401
from trade_tool.pipeline import (  # noqa: F401
    bound_scan_universe,
    compute_signals,
    default_crypto_instruments,
    evaluate_and_trade_all,
    evaluate_and_trade_symbol,
    run_scan,
)
from trade_tool.reporting import (  # noqa: F401
    _pair_trades_by_position,
    _postmortem_for_position,
    eod_report_to_csv,
    eod_report_to_markdown,
    generate_eod_report,
)
from trade_tool.sentiment import SentimentAnalyzer, gather_sentiment  # noqa: F401
from trade_tool.risk import (  # noqa: F401
    AssetClass,
    OpenPositionRiskInput,
    PortfolioRiskState,
    PositionSizingResult,
    RiskConfig,
    RiskDecision,
    RiskEngine,
    RiskReason,
    StopLevels,
    apply_asset_precision_and_limits,
    calculate_atr_stop_levels,
    calculate_risk_budget_sizing,
    evaluate_portfolio_risk_state,
    infer_asset_class,
    quantize_amount_down,
    validate_new_position_risk,
)
from trade_tool.scanner import (  # noqa: F401
    ScanCandidate,
    ScannerCriteria,
    filter_and_rank_candidates,
    score_candidate,
)
