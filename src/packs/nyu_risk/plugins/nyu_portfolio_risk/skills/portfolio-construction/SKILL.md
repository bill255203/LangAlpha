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

Run what the user asked; with no preference, run all three and compare. Use the shared functions in `dashboard/quantkit.py` (copied by risk-dashboard), which carry the defaults above, so every run gives the same weights:

```python
import sys; sys.path.insert(0, "dashboard")
import quantkit as qk
px = qk.closes(symbols + ["SPY"], start)            # 2y daily closes
R = qk.returns(px); spy = R.pop("SPY")
bl = qk.black_litterman(px[R.columns], mcaps, views={"NVDA": 0.15}, confidences=[0.6], themes=theme_map, rf=rf)
w = {"black_litterman": bl["weights"], "hrp": qk.hrp(R), "min_cvar": qk.min_cvar(R, themes=theme_map, rf=rf)}
table = qk.compare(w, R, spy, current_weights, rf=rf)  # return, vol, Sharpe, VaR99, top-5, eff. N, beta, turnover
moves = qk.largest_changes(w["hrp"], current_weights)
```

- **Black-Litterman → max Sharpe**: no views means the market-implied prior. If the solver fails it retries once with bounds and caps 5 points looser and says so in `bl["note"]`: report it.
- **HRP** ignores expected returns; say so.
- **Minimum CVaR** at 99% (the VaR convention). If it raises, name the constraint set and retry once with `max_weight` and `theme_cap` 5 points higher, saying you did.

## Compare

`table` has, for current weights and each method: annualised return and volatility, Sharpe, 99% 1-day historical VaR as a share of the book, top-5 weight, effective N, beta to SPY and turnover. Show the ten largest weight changes (`largest_changes`).

## Write it

- Headline: which method changes the book's risk the most, in one number (VaR or vol).
- One table: method by metric. One table: largest weight changes.
- Assumptions: the defaults used and any the user changed; past returns are not forecasts.
- Next: "stress the proposed weights with `scenario-regime`" or "test the proposal against last year with `performance-attribution`". Suggestions only; never place or draft orders.
- Save weights and metrics to `construction/<YYYY-MM-DD>-<portfolio>.json`.
