---
name: portfolio-construction
description: "Portfolio construction for the user's books: Black-Litterman with their views, hierarchical risk parity, and constrained mean-variance or minimum-risk optimisation with riskfolio-lib or PyPortfolioOpt, compared with the current weights as suggestions. Triggers on optimise my portfolio, rebalance, target weights, Black-Litterman, HRP, risk parity, efficient frontier, minimum variance, what should my weights be."
---

# Portfolio construction

Target weights for one book from a stated method, compared with what it holds now. The output is a suggestion with its assumptions, never an order.

Read `.agents/skills/risk-dashboard/references/conventions.md` first.

## Inputs

- The book: its positions from `positions.json` through `refresh.py` (see `scenario-regime` for importing it), current weights from `dashboard/data/<portfolio>.json` `holdings[].weight`.
- Universe: the book's equity and ETF lines (options, futures, bonds by proxy, cash and mark-only lines stay at their current exposure and are reported apart). Ask before adding names it does not hold.
- Prices: 2 years of daily closes with `fetch_history`, the benchmark `SPY`.

## Fixed defaults

Use these unless the user gives others, and print them with the result.

| Setting | Default |
|---|---|
| Returns | daily simple returns, 2-year lookback |
| Covariance | Ledoit-Wolf shrinkage (`pypfopt.risk_models.CovarianceShrinkage(...).ledoit_wolf()`) |
| Expected returns | Black-Litterman posterior; with no views, the market-implied prior |
| Risk aversion | δ = 2.5 |
| BL prior | market caps from `tools.yf_fundamentals.get_company_info` (`marketCap`); ETFs at current weight × gross |
| τ | 0.05 |
| Views | only the user's, as absolute ("NVDA returns 15% a year") or relative ("XOM beats CVX by 3%"), confidence 0 to 1 (Idzorek) |
| Long-only | yes, unless the book already runs shorts and the user wants them kept |
| Weight bounds | 0 to 10% per name (shorts: -5% to 10%) |
| Sector / theme cap | 30% of gross per `theme` tag |
| Risk-free | `^IRX` latest, as `refresh.py` reads it |
| Turnover note | report one-way turnover against current weights |

## Methods

Run what the user asked; with no preference, run all three and compare.

1. **Black-Litterman → max Sharpe**: `black_litterman.market_implied_prior_returns(mcaps, 2.5, cov)`, `BlackLittermanModel(cov, pi=prior, absolute_views=..., omega="idzorek", view_confidences=[...])`, then `EfficientFrontier(bl.bl_returns(), bl.bl_cov(), weight_bounds=...)` with `add_sector_constraints(theme_map, lower, upper)` and `max_sharpe(risk_free_rate=rf)`.
2. **HRP**: `riskfolio.HCPortfolio(returns=...)`, `.optimization(model="HRP", codependence="pearson", rm="MV", linkage="ward")`. Not `pypfopt.HRPOpt`, which fails on the image's SciPy. HRP ignores expected returns; say so.
3. **Constrained minimum CVaR**: `port = riskfolio.Portfolio(returns=...)`, `port.assets_stats(method_mu="hist", method_cov="ledoit")`, `port.alpha = 0.01` (99%, the VaR convention), bounds and theme caps through `A, B = riskfolio.assets_constraints(constraints, asset_classes)` set on `port.ainequality`, `port.binequality`, then `port.optimization(model="Classic", rm="CVaR", obj="MinRisk", rf=rf, l=0, hist=True)`.

If cvxpy fails to solve, say which constraint set failed and retry once with the caps loosened by 5 points, stating that you did.

## Compare

For current weights and each method's: expected return and volatility (annualised), Sharpe, 99% 1-day historical VaR of the book replayed over the lookback (same convention as `refresh.py`), top-5 weight, effective N, beta to SPY, and turnover. Show the ten largest weight changes.

## Write it

- Headline: which method changes the book's risk the most, in one number (VaR or vol).
- One table: method by metric. One table: largest weight changes.
- Assumptions: the defaults used and any the user changed; past returns are not forecasts.
- Next: "stress the proposed weights with `scenario-regime`" or "test the proposal against last year with `performance-attribution`". Suggestions only; never place or draft orders.
- Save weights and metrics to `construction/<YYYY-MM-DD>-<portfolio>.json`.
