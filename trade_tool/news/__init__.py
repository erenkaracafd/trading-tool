"""News about instruments in one form, whatever source delivers it.

The package's own imports are the standard library and ``trade_tool.instruments``.
"""

from trade_tool.news.fake_provider import FakeNewsProvider  # noqa: F401
from trade_tool.news.models import (  # noqa: F401
    NEWS_SCHEMA_VERSION,
    NewsBatch,
    NewsItem,
    deduplicate,
)
from trade_tool.news.provider import (  # noqa: F401
    NewsAuthenticationError,
    NewsError,
    NewsInvalidResponseError,
    NewsNetworkError,
    NewsProvider,
    NewsProviderUnavailableError,
    NewsRateLimitError,
)
