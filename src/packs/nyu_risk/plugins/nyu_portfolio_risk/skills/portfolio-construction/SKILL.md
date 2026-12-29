---
name: portfolio-construction
description: "Portfolio construction for the user's books: Black-Litterman with their views, hierarchical risk parity, and constrained mean-variance or minimum-risk optimisation with riskfolio-lib or PyPortfolioOpt, compared with the current weights as suggestions. Triggers on optimise my portfolio, rebalance, target weights, Black-Litterman, HRP, risk parity, efficient frontier, minimum variance, what should my weights be."
---

# Portfolio construction

Target weights for one book from fixed methods, kept inside the book's risk limits, compared with what it holds now, with the draft orders that would get there. The output is a suggestion with its assumptions; the drafts are never sent anywhere.

Read `.agents/skills/risk-dashboard/references/conventions.md` first.

## The tool does the work

Call the risk engine's `optimize_book`. Do not write your own optimiser: the tool gives the same weights for the same inputs and keeps every method inside the limits.

```
optimize_book(portfolio="pm_equity")                                   # all three methods
optimize_book(portfolio="pm_equity", methods=["black_litterman"],
              views={"NVDA": 0.15}, confidences=[0.6])                 # with the user's views
```

- `portfolio`: one book, never "total". Pass `rf` only when the user gives a rate; otherwise the tool reads `^IRX` and errors rather than use 0%.
- Views: only the user's, absolute annual returns. Ask before adding names the book does not hold.
- A view with no number ("I like NVDA", "看好 NVDA"): ask what return they expect before running Black-Litterman ("+10% over a year?"). Never invent one, or take it from a forecast or price target they did not give. If they'd rather not say, offer a run without views: HRP, minimum CVaR, or Black-Litterman on the market prior alone.
- Confidence: 0-1 for each view (Idzorek). If the user gives none, don't ask: leave it out (`null` for that view when others have one) and the tool uses 0.5.
- If the engine is not connected, say so; do not rebuild it by hand.

## What it fixes (print these with the result)

| Setting | Value |
|---|---|
| Universe | the book's long stock and ETF lines with 400+ days of prices; options, futures, shorts, cash and the rest stay as they are (`excluded` lists the ones left out) |
| Returns | daily simple returns, 2-year lookback |
| Covariance | Ledoit-Wolf shrinkage |
| BL prior | Yahoo market caps; if any is missing, the book's own exposures (`prior_source` says which) |
| Views | `views_used`: each symbol, expected return and confidence. Where `confidence_default` is true, say the default 50% confidence was used and that they can change it |
| Risk aversion, τ | δ = 2.5, τ = 0.05 |
| Long-only | yes |
| Name cap | the book's `single_name` block (check_limits), turned into a share of the stock sleeve (`caps.max_weight`) |
| Theme cap | the book's `sector_net` block, the same way (`caps.theme_cap`); an untagged stock takes its Yahoo sector; one with neither has none |
| Risk-free | latest `^IRX`, or the rate the user gave (`rf_source`) |
| Orders | whole shares at the last close, target minus held |

A method that can't meet the caps comes back as `{"error": ...}`. Report that; never loosen the caps yourself. If the user asks for looser caps, those are the book's limits: an admin or risk member changes them in funds.json.

## Compare

For each method: `metrics` (annualised return and volatility, Sharpe, 99% 1-day VaR as a share of the sleeve, top-5 weight, effective N, beta to SPY, turnover against `current`), `orders`, and `verdict`, the check_limits decision on all the orders together, with `limits_after`.

## Write it

- Headline: which method changes the book's risk the most, in one number (VaR or vol), and whether its orders pass the limits (`verdict.decision`).
- One table: method by metric. One table: largest weight changes (target minus `current`). The draft orders of the method the user prefers, marked "DRAFT — not placed".
- Assumptions: the fixed settings above and anything the user changed; past returns are not forecasts.
- Next: "stress the proposed weights with `scenario-regime`", or hand the drafts to the `trade-proposal` skill or the trade desk, where a person approves each fill.
- Save the tool's reply to `construction/<YYYY-MM-DD>-<portfolio>.json`.
