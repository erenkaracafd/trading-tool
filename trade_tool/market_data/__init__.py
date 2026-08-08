"""Market-data package — provider contracts and adapters.

Re-exports ``DataFetcher`` from the CCXT crypto provider for backward
compatibility with ``from trade_tool.market_data import DataFetcher``.
"""

from trade_tool.market_data.providers.ccxt_crypto import DataFetcher  # noqa: F401
