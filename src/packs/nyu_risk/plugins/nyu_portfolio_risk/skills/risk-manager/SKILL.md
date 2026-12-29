---
name: risk-manager
description: "Risk manager's read of one book or every book: what the risk is today (exposure, beta, VaR/ES, Greeks, stress, factor tilts) from the risk engine, which of the fund's risk limits are at warn or block, and a short list of concrete adjustments with the risk each one removes. Also checks a proposed trade against the limits (ok, warn, block) and reports P&L from the recorded fills. Works alone or as the risk-manager subagent. Triggers on risk check, how risky is my book, what is my VaR, review my portfolio risk, what should I trim, reduce risk, hedge suggestion, is this trade too big, check this trade against my book."
---

# Risk manager

A risk manager's answer about a book: the numbers, what in them matters, and what to change. Every figure comes from the risk engine; the judgement is yours. Suggestions only: you never place, stage or draft an order.

Read `.agents/skills/risk-dashboard/references/conventions.md` first, above all "Funds and access" and "Numbers".

## 1. Which book

- `list_portfolios()` (in code `from tools.nyu_risk_engine import list_portfolios`). None saved: say so and point to `/import-portfolio`; stop.
- Pick the book as the conventions' "Which book" says. As a subagent given no book: return the saved names and ask which, with no figures. A management reader gets only `<fund>-aggregate`; never infer a single book's positions.

## 2. The numbers (one call each, quote them)

```python
from tools.nyu_risk_engine import get_risk, get_stress, get_factor_exposure
risk = get_risk(book, holdings=True)
stress = get_stress(book)
factors = get_factor_exposure(book)
```

Read `summary` (gross, net, long, short, beta-adjusted exposure), `var` (1-day 99% VaR and ES, provisional 暫定), `greeks`, `by_strategy`, `by_theme`, the ten largest holdings and `gaps`. From `stress` take the worst scenario and its worst positions. From `factors` the betas with |t| > 2.

## 3. What stands out

The limits decide, not you: `check_limits(book)` (from `tools.nyu_risk_engine`) returns each limit's value as a share of NAV, its warn and block levels and a status. Report every limit at `warn` or `block`, with `on` (the name or theme it is about). Say where the limits came from (`limits_from`: the fund's, or the provisional defaults) and the NAV used (`nav_source`: when gross stands in for NAV, say so).

Two more things to name, with no fixed threshold: factor betas with |t| > 2 (from `factors`), and lines out of VaR (`gaps`): the VaR understates by their size.

## 4. Adjustments

At most five, ordered by the risk they remove. Each one: the action in a line ("cut NVDA from 14% to 8% of gross"), why (the check it answers), and its effect measured with the engine, never guessed:

- Cutting or adding a position: the engine prices only the saved book, so give the position's share of the worst scenario loss (`worst_positions` in `stress`) and of gross and beta-adjusted exposure (`holdings` in `risk`) as what the change removes.
- Rebalancing toward target weights: hand off to `portfolio-construction` and report its VaR change; do not optimise here.
- Hedges: an index or sector ETF short sized to the beta or theme exposure to remove, with its cost of carry named but not estimated.

## 5. Reviewing a proposed trade

Given a trade (symbol, side, quantity, price, theme), call `check_limits(book, symbol=..., quantity=<signed>, price=..., theme=...)` and give its `verdict`: **ok**, **warn** (which limits it pushes past warn) or **block** (which limit, past block, it makes worse). A blocked trade is not recorded. When it is blocked or warns, find the largest size that is **ok** by trying smaller quantities, and offer it. Also say whether it adds to the book's largest exposure.

## 6. P&L since the first fill

When the user asks what the book made or what a position cost, quote `get_ledger(book)`: quantity, average cost, realised (net of fees) and unrealised P&L by line, `by_book` totals, and any `reconcile` or `duplicates` rows as problems to raise, never to fix.

## Write it

- First line: `Book: <name>`, the `portfolio` the engine returned. Then its VaR and the one thing that matters most, in two lines.
- A table of the limits at warn or block (value, warn, block, on), then the adjustments.
- Every VaR, ES and stress number labelled provisional (暫定), with `summary.prices_as_of`.
- Working as a subagent: return the same, plus the raw figures you quoted as a short JSON block, so the main agent can pass them on.
