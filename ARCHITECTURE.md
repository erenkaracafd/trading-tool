# Trading Tool Architecture and Roadmap

**Status:** Active architectural contract  
**Current stage:** Phase 1C complete; Phase 1D pending  
**Execution mode:** Paper trading only  
**Planned first AI provider:** DeepSeek

---

## 1. Purpose

This document is the persistent architectural context for developers and coding agents.

Before modifying the project:

1. Read this file.
2. Read `BUGS.md`.
3. Inspect `git status` and recent commits.
4. Run the complete test suite.
5. Confirm the exact approved phase.
6. Do not implement later phases.

This document exists to prevent:

- Scope creep.
- Silent behavior changes during refactoring.
- Accidental coupling between AI, execution, UI and persistence.
- Language-model output bypassing deterministic financial controls.
- Repeating completed phases in a new Claude Code session.
- Premature enterprise architecture.

When an ad-hoc plan conflicts with this document, stop and request approval.

---

## 2. Product Vision

The target is not an unrestricted “AI trading bot.”

The target is a layered cryptocurrency market-intelligence and paper-trading platform:

```text
Market and news data
        ↓
Deterministic normalization and features
        ↓
Deterministic technical candidate generation
        ↓
Structured AI contextual analysis
        ↓
Deterministic risk calculations
        ↓
Deterministic decision policy
        ↓
Paper-trading execution
        ↓
Persistence, audit, replay and evaluation
```

The AI is an analyst and bounded policy input. It is not the owner of:

- Portfolio accounting.
- Position mutation.
- Final SL/TP arithmetic.
- Position sizing.
- Persistence.
- Execution.
- Hard risk limits.

---

## 3. Absolute Safety Rules

- AI must never directly mutate portfolio state.
- AI must never directly open, close or resize a position.
- AI must never perform authoritative accounting.
- AI must not invent unrestricted Stop-Loss or Take-Profit values.
- AI must not bypass deterministic risk constraints.
- Invalid or unavailable AI output must never become approval.
- AI-dependent execution must fail closed.
- Shadow-mode AI failure must be recorded and visible but must not interrupt baseline paper trading.
- Real-money trading is outside scope until separately designed and approved.
- Outputs must not be presented as certainty or financial advice.
- Secrets must never be stored in source, logs, state files or reports.

---

## 4. Current Product Behavior

The application currently:

- Fetches Binance public OHLCV through `ccxt`.
- Uses spot OHLCV as the default source.
- Supports BTC, ETH, SOL, BNB, XRP, ADA and DOT against USDT.
- Supports 15m, 1h, 4h and 1d.
- Calculates RSI, MACD and SMA200.
- Generates LONG and SHORT entry and exit signals.
- Evaluates strategy signals on the last completed candle.
- Uses the latest polled price for SL/TP monitoring.
- Uses Fear & Greed plus keyword-scored headlines as a heuristic sentiment filter.
- Runs a shared-cash paper portfolio.
- Allows multiple symbols but one open position per symbol.
- Persists state in `trades.json`.
- Supports legacy state.
- Provides CLI, Streamlit, reporting and CSV/Markdown exports.
- Does not place real orders.

---

## 5. Intentional Simulation Assumptions

Current behavior intentionally omits:

- Leverage beyond implicit 1x exposure.
- Liquidation.
- Maintenance margin.
- Funding.
- Fees.
- Slippage.
- Spread reserve.
- Partial fills.
- Real order-book execution.
- Tick-level stops.
- Correlation-aware sizing.
- Dynamic volatility-based SL/TP.

Other assumptions:

- Position losses are floored at allocated margin.
- Fixed allocation per trade.
- Fixed percentage SL/TP.
- Spot OHLCV is used while SHORT positions are simulated.
- No same-symbol hedge mode.
- Paper trading only.

These assumptions must not be silently changed during structural phases.

---

## 6. Completed Development Phases

### Phase 0 — Characterization baseline

Completed:

- Project-local `.venv`.
- `pytest` and `pytest-cov`.
- 167 deterministic characterization tests.
- Offline mocks and fixtures.
- `BUGS.md`.
- Approximately 61% total coverage.
- No Phase 0 change to `app.py` or `trades.json`.

### Phase 1A — Config and models

Created:

```text
trade_tool/config.py
trade_tool/models.py
```

Moved:

- `StrategyConfig`
- Constants
- `sentiment_label`
- `TradeRecord`
- `PositionRecord`
- `Portfolio`

### Phase 1B — Indicators and signals

Created:

```text
trade_tool/indicators.py
trade_tool/signals.py
```

Moved:

- `TechnicalIndicators`
- `SignalGenerator`
- `get_confirmed_row`
- `get_live_row`

Mathematics and current edge cases were preserved.

### Phase 1C — Execution

Created:

```text
trade_tool/execution.py
```

Moved:

- `TradeExecutor`
- Embedded load/save persistence.
- Position opening and closing.
- LONG/SHORT PnL.
- SL/TP.
- Reset and console trade logging.

Persistence was intentionally not separated yet.

---

## 7. Current Repository Structure

```text
trading-tool/
├── app.py
├── ARCHITECTURE.md
├── BUGS.md
├── requirements-dev.txt
├── trades.json
├── trade_tool/
│   ├── __init__.py
│   ├── config.py
│   ├── models.py
│   ├── indicators.py
│   ├── signals.py
│   └── execution.py
└── tests/
    ├── conftest.py
    ├── test_indicators.py
    ├── test_signals.py
    ├── test_portfolio.py
    ├── test_execution.py
    ├── test_persistence.py
    ├── test_pipeline.py
    ├── test_sentiment.py
    ├── test_eod_report.py
    └── test_imports.py
```

---

## 8. Phase 1 Refactor Contract

Phase 1 is structural only.

Rules:

- Move code; do not redesign.
- Preserve formulas exactly.
- Preserve pandas operations.
- Preserve defaults and public names.
- Preserve JSON schema.
- Preserve legacy behavior.
- Preserve exception and console behavior where relevant.
- Preserve imports from `app.py` until compatibility removal is separately approved.
- Do not fix `BUGS.md` items.
- Do not add features.
- Do not add dependencies.
- Do not modify real `trades.json` during validation.
- Do not combine unrelated modules into one commit.
- Do not introduce factories, repositories, service layers or abstract interfaces without an actual need.
- Do not create empty future-provider adapters.
- Use `.venv/bin/python` for Python commands.

A structural phase succeeds only if the same inputs produce the same outputs and side effects.

---

## 9. Dependency Direction

Preferred direction:

```text
config and domain models
        ↓
market data / sentiment / indicators / signals
        ↓
deterministic feature layer
        ↓
deterministic risk engine
        ↓
AI consumes snapshots and bounded risk candidates
        ↓
decision policy
        ↓
execution
        ↓
pipeline
        ↓
CLI and Streamlit
```

Constraints:

- Risk must not import AI.
- Execution must not import AI.
- Domain models must not import UI.
- Indicators and signals must not know providers.
- Provider adapters must not import UI or execution.
- UI must not own financial business logic.
- `app.py` should become a thin compatibility and entry-point layer.
- Circular imports are prohibited.

Future shared-domain direction:

```text
domain models
   ↑        ↑
risk       AI
   \        /
 decision policy
        ↓
   execution
```

---

## 10. Known Bugs and Limitations

`BUGS.md` is canonical. Important items include:

### Verified bug: wrong top-level JSON type

A valid JSON list causes `_load()` to call `.get()` on a list and raise uncaught `AttributeError`.

Do not fix during Phase 1.

### RSI zero-denominator behavior

The current RSI calculation replaces zero average loss with `NaN` and later fills `NaN` with 50.

Consequences include pure trends appearing as RSI 50.

Correct later in an isolated correctness phase.

### Partial SMA200

`min_periods=1` produces a value before 200 candles exist.

It is labeled SMA200 despite using the available partial window.

### One-shot-per-candle

`last_processed_ts` is updated after successful, blocked, failed and neutral evaluations.

The candle is not retried.

This requires an explicit product decision.

### Streamlit cache behavior

Leading-underscore config parameters may be excluded from hashing, allowing stale calculations until TTL expiry.

### Keyword sentiment

The heuristic does not understand:

- Negation.
- Source credibility.
- Duplicate stories.
- Article bodies.
- Publication-to-price causality.
- Coin-specific versus market-wide reaction.

### EOD scope

The “End-of-Day” report currently includes all persisted history.

### Concurrent writers

CLI and Streamlit can overwrite each other’s `trades.json` changes.

### Legacy position IDs

Legacy state may reuse position IDs if the next counter defaults to 1.

### Temporary and backup files

- Stale `.tmp` is not proactively cleaned.
- Backup names use second precision and may collide.

---

## 11. Remaining Phase 1 Plan

Do not perform all remaining extraction in one change.

### Phase 1D1 — Market data and sentiment

Potential modules:

```text
trade_tool/market_data.py
trade_tool/sentiment.py
```

Move only:

- `DataFetcher`
- `SentimentAnalyzer`
- `gather_sentiment`

Preserve:

- URLs.
- Timeouts.
- Cache behavior.
- Fallback order.
- Error text.
- Fail-open semantics.
- Keyword boundaries.
- Optional `requests` behavior.
- Existing `ccxt` behavior.

Do not move pipeline, reports, CLI or Streamlit in the same subphase.

### Phase 1D2 — Reporting and terminal display

Potential modules:

```text
trade_tool/reporting.py
trade_tool/display.py
```

Move only reporting and console-rendering functions.

Preserve report content, pairing, date behavior and output formats.

### Phase 1D3 — Pipeline

Potential module:

```text
trade_tool/pipeline.py
```

Move:

- `compute_signals`
- `run_scan`
- `evaluate_and_trade_symbol`
- `evaluate_and_trade_all`

Do not change evaluation order, SL/TP priority or `last_processed_ts`.

### Phase 1D4 — CLI and Streamlit

Potential modules:

```text
trade_tool/cli.py
trade_tool/streamlit_app.py
```

`app.py` should become a thin entry point and compatibility layer.

Each subphase requires:

- Clean baseline.
- Full tests.
- Coverage.
- Compile/import checks.
- Separate commit and push.

---

## 12. Phase 2 — Correctness Work

Phase 2 begins only after Phase 1 is complete.

Recommended sequence:

### 2A — Indicator correctness

- Correct RSI zero-loss and zero-gain handling.
- Decide how warm-up should be represented.
- Gate or correct SMA200 before 200 candles.
- Measure effect on candidate frequency.

### 2B — Persistence correctness

- Handle wrong top-level JSON type.
- Prevent legacy ID collisions.
- Improve backup precision.
- Decide stale `.tmp` policy.

### 2C — Pipeline semantics

Decide whether to retry same-candle candidates after:

- Insufficient cash.
- Position cap.
- Sentiment veto.
- Other temporary conditions.

### 2D — Reporting semantics

- Add date range.
- Distinguish daily, session and full-history reports.

### 2E — Streamlit correctness

- Correct config hashing.
- Clarify session state.
- Prevent unexpected rerun behavior.
- Surface freshness.

Each bug fix must have separate before/after tests and a focused commit.

---

## 13. Phase 3 — Deterministic Feature Layer

AI must receive stable typed snapshots.

Potential features:

- ATR and ATR percentage.
- SMA slope.
- Multi-timeframe context.
- Average and anomalous volume.
- Realized volatility.
- Recent returns.
- Swing highs/lows.
- Support/resistance candidates.
- BTC-relative movement.
- Broader-market movement.
- Market regime.
- Data freshness.
- News timestamps.
- Headline deduplication.
- Source metadata.
- Futures OHLCV.
- Funding.
- Open interest.
- Mark price.

Every feature proposal must document:

- Purpose.
- Source.
- Formula.
- Failure mode.
- Freshness.
- Required tests.
- Whether it affects current decisions.

New features should initially be observational.

---

## 14. Spot and Futures Strategy

Spot remains the early default.

Futures data will be added as an optional parallel source.

```text
Spot:
- Baseline OHLCV compatibility.

Futures:
- Futures OHLCV.
- Funding.
- Open interest.
- Mark price.
- Derivatives context.
```

Every snapshot must identify market type:

```text
SPOT
PERPETUAL
FUTURES
```

Never silently combine sources.

---

## 15. AI Responsibilities

### News analyst

Determine:

- Coin relevance.
- Freshness and duplication.
- Source credibility.
- Confirmed versus speculative status.
- Sentiment and uncertainty.
- Impact horizon.
- Price, volume and volatility reaction.
- Reaction before or after publication.
- Coin-specific versus market-wide move.
- Whether priced in.
- Suggested effect: block long, block short, reduce confidence, increase risk, no effect.

News alone must not create an unconditional trade.

### Market analyst

Analyze deterministic candidates and manual requests.

Structured input should eventually include:

- Symbol and market type.
- Price and timeframe.
- Multi-timeframe indicators.
- RSI direction.
- MACD and histogram.
- SMA distance and slope.
- ATR.
- Relative volume.
- Returns.
- Structure.
- BTC and market context.
- Funding and open interest.
- News analysis.
- Portfolio context.
- Baseline candidate.

Allowed output:

```text
APPROVE
WATCH
REJECT
INSUFFICIENT_DATA
```

Include:

- Direction.
- Confidence.
- Horizon.
- Bull case.
- Bear case.
- Invalidation.
- Support.
- Contradictions.
- Missing data.
- Reason codes.

### Risk analyst

AI may classify:

- Risk regime.
- Event risk.
- Risk profile.
- Reduce size.
- Block trade.
- Bounded ATR multiplier.
- Minimum risk/reward.

AI must not calculate unrestricted final levels.

### Post-trade reviewer

Review:

- Technical validity.
- News accuracy.
- AI decision quality.
- SL and TP suitability.
- Regime classification.
- Confidence calibration.
- Luck versus process.

Profit does not automatically mean a good decision.

Loss does not automatically mean a bad decision.

---

## 16. AI Modes

Planned modes:

```text
DISABLED
SHADOW
VETO_ONLY
ASSISTED
ENFORCED
```

Initially implement only:

```text
DISABLED
SHADOW
```

### Shadow mode

- Baseline system operates unchanged.
- AI output is recorded.
- AI cannot alter trades or levels.
- Latency, tokens, cache and cost are recorded.
- Errors are persisted and visible.
- Outcomes are linked later.

Correct timing:

```text
1. Detect confirmed candle.
2. Build immutable snapshot.
3. Record baseline decision.
4. Run shadow AI on same snapshot.
5. Execute baseline behavior unchanged.
6. Persist both records.
7. Link outcomes later.
```

---

## 17. AI Provider Architecture

Initial future package:

```text
trade_tool/ai/
├── schemas.py
├── provider.py
├── prompts.py
├── service.py
├── mock_provider.py
└── deepseek_provider.py
```

Do not create empty adapters for other providers.

Required properties:

- Typed.
- Provider-independent.
- Mockable.
- Offline-testable.
- Structured-output validation.
- Timeouts and retries.
- Token, cache, latency and cost metadata.
- Environment-based secrets.

DeepSeek is the first planned real provider.

---

## 18. Structured AI Output

AI output must include:

- Validated structured data.
- Human-readable explanation.
- Safe raw response only when needed.

Validate:

- Required fields.
- Enum values.
- Confidence 0–1.
- Numeric bounds.
- Direction.
- Time.
- Risk ranges.
- Contradictions.
- Missing data.
- Schema version.

Invalid output:

- Is recorded.
- Is visible.
- Never influences trading.
- May trigger future cooldown/circuit-breaker behavior.

---

## 19. Deterministic Risk Engine

Future risk engine inputs:

- Maximum risk per trade.
- Total exposure.
- Daily loss limit.
- Drawdown kill switch.
- Long/short exposure.
- Correlated exposure.
- Min/max stop distance.
- Minimum risk/reward.
- Data freshness.
- Event cooldown.
- Fees/slippage reserve.
- ATR and structure stops.
- Risk-distance position sizing.
- Portfolio equity.

Risk must not import AI.

Initially all new risk calculations run in shadow mode.

---

## 20. Persistence Roadmap

Current `trades.json` schema remains stable during refactor.

Future AI analysis should use a separate SQLite store with:

- WAL.
- Schema version.
- Transactions.
- Indexes.
- No secrets.
- Input snapshots.
- Validated output.
- Errors.
- Cost and latency.
- Outcome links.
- Retention policy.

Do not introduce SQLite until AI persistence is implemented.

---

## 21. Backtesting and Historical Replay

Mandatory before AI authority.

Replay must:

- Be candle-by-candle.
- Prevent look-ahead.
- Reproduce confirmed-candle behavior.
- Reproduce portfolio accounting.
- Respect news publication time.
- Store baseline and AI decisions.
- Record model and prompt versions.

Compare:

- Technical baseline.
- Baseline plus heuristic sentiment.
- Baseline plus AI news.
- Baseline plus AI market analysis.
- Full AI-assisted risk.

Metrics:

- Candidate and trade counts.
- Return.
- Drawdown.
- Win rate.
- Profit factor.
- Average win/loss.
- Realized risk/reward.
- Sharpe/Sortino when meaningful.
- False veto/approval.
- Confidence calibration.
- Latency.
- AI cost per candidate/trade.
- Failure and invalid-output rates.

AI value requires comparative evidence.

---

## 22. UI Goals

Future Streamlit views must distinguish:

- Rule-based signal.
- AI news opinion.
- AI market opinion.
- Deterministic risk result.
- Final policy decision.
- Actual paper action.

Display:

- Mode.
- Provider/model.
- Provider health.
- Freshness.
- Missing data.
- Confidence and reason codes.
- Cost, tokens and latency.
- Shadow performance.
- Post-trade reviews.

Never show an AI opinion as an executed trade.

---

## 23. Testing Contract

Core tests must not require:

- Live Binance.
- Live news.
- AI availability.
- API keys.
- Streamlit server.
- Real `trades.json`.

Required future test groups:

- Existing trading and accounting.
- Deterministic features.
- AI schema validation.
- Provider failure modes.
- Shadow non-interference.
- Persistence and outcome linking.
- Secret safety.

---

## 24. Full Roadmap

```text
Phase 0     Characterization baseline — complete
Phase 1A    Config/models extraction — complete
Phase 1B    Indicators/signals extraction — complete
Phase 1C    Execution extraction — complete
Phase 1D    Remaining modularization — pending
Phase 2     Correctness fixes
Phase 3     Deterministic features and typed snapshots
Phase 4     AI infrastructure and mock provider
Phase 5     DeepSeek news analyst in shadow mode
Phase 6     Market analyst in shadow mode
Phase 7     Deterministic risk engine + bounded AI risk classification
Phase 8     Post-trade review
Phase 9     Historical replay and evaluation
Phase 10    Controlled VETO_ONLY/ASSISTED experiments
```

Real-money trading remains out of scope.

---

## 25. Development Workflow

Every mini-phase:

```text
1. Confirm clean Git state.
2. Run baseline tests.
3. Implement one bounded scope.
4. Run full tests.
5. Run coverage.
6. Run compile/import checks.
7. Review diff.
8. Confirm trades.json unchanged where relevant.
9. Commit one logical change.
10. Push.
```

Coding agents should not commit or push unless explicitly told.

---

## 26. Agent Instructions

Before editing:

- Read `ARCHITECTURE.md`.
- Read `BUGS.md`.
- Inspect repository and Git.
- Run tests.
- State exact files to change.
- Stop on scope discrepancy.

Classify findings as:

- Verified bug.
- Current behavior.
- Design limitation.
- Intentional simplification.
- Future feature.
- Product decision.

Never assume cleaner behavior is approved behavior.

---

## 27. Immediate Next Step

The next recommended task is:

### Phase 1D1 — Market Data and Sentiment Extraction

Create only:

```text
trade_tool/market_data.py
trade_tool/sentiment.py
```

Move only:

- `DataFetcher`
- `SentimentAnalyzer`
- `gather_sentiment`

Preserve every current behavior.

Do not move reporting, pipeline, CLI or Streamlit in the same step.

---

## 28. Final Principle

The project should become modular without becoming architectural theatre.

Prefer:

- Small cohesive modules.
- Explicit data.
- Deterministic arithmetic.
- One-directional dependencies.
- Auditability.
- Measured AI value.
- Conservative permissions.

Avoid:

- Premature microservices.
- Empty provider scaffolding.
- Unnecessary vector databases.
- Hidden behavior changes.
- AI certainty.
- An unrestricted language-model trader.

**Target:** A deterministic paper-trading and risk platform enhanced by structured, auditable AI analysis, promoted only after historical replay and shadow-mode evidence.
