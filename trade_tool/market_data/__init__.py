"""Market-data package — provider contracts and adapters.

Re-exports ``DataFetcher`` from the CCXT crypto provider for backward
compatibility with ``from trade_tool.market_data import DataFetcher``.
"""

from trade_tool.market_data.diagnostics import (  # noqa: F401
    EquityDailyDiagnostics,
    EquityDailyFreshnessState,
    ProviderHealthStatus,
    diagnose_equity_daily_freshness,
)
from trade_tool.market_data.freshness import (  # noqa: F401
    CandleFreshness,
    FreshnessState,
    classify_crypto_freshness,
)
from trade_tool.market_data.providers.ccxt_crypto import DataFetcher  # noqa: F401
from trade_tool.market_data.smoke_test_twelve_data import (  # noqa: F401
    run_twelve_data_smoke_test,
)
from trade_tool.market_data.validation import validate_daily_ohlcv  # noqa: F401
