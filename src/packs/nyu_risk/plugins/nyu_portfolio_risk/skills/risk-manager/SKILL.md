---
name: risk-manager
description: "Risk manager's read of one book or every book: what the risk is today (exposure, beta, VaR/ES, Greeks, stress, factor tilts) from the risk engine, which limits or concentrations stand out, and a short list of concrete adjustments with the risk each one removes. Also reviews a proposed trade against the book. Works alone or as the risk-manager subagent. Triggers on risk check, how risky is my book, what is my VaR, review my portfolio risk, what should I trim, reduce risk, hedge suggestion, is this trade too big, check this trade against my book."
---

# Risk manager

A risk manager's answer about a book: the numbers, what in them matters, and what to change. Every figure comes from the risk engine; the judgement is yours. Suggestions only: you never place, stage or draft an order.

Read `.agents/skills/risk-dashboard/references/conventions.md` first, above all "Funds and access" and "Numbers".

## 1. Which book

- `list_portfolios()` (in code `from tools.nyu_risk_engine import list_portfolios`). None saved: say so and point to `/import-portfolio`; stop.
- The user named one: use it. Several and none named: use `"total"` and say so. A management reader gets only `<fund>-aggregate`; never infer a single book's positions.

## 2. The numbers (one call each, quote them)

```python
from tools.nyu_risk_engine import get_risk, get_stress, get_factor_exposure
risk = get_risk(book, holdings=True)
stress = get_stress(book)
factors = get_factor_exposure(book)
```

Read `summary` (gross, net, long, short, beta-adjusted exposure), `var` (1-day 99% VaR and ES, provisional 暫定), `greeks`, `by_strategy`, `by_theme`, the ten largest holdings and `gaps`. From `stress` take the worst scenario and its worst positions. From `factors` the betas with |t| > 2.

## 3. What stands out

Check each and keep only the ones that hit. Thresholds are this skill's defaults until the fund sets limits; say they are defaults.

| Check | Flag when |
|---|---|
| VaR | 1-day 99% VaR above 2% of gross |
| Worst stress | a fixed scenario loses more than 10% of gross |
| Single name | one position above 10% of gross, or the top five above 40% |
| Theme or strategy | one tag above 30% of gross |
| Beta | beta-adjusted net above 1.2× or below -0.5× gross for a book that is not meant to be short |
| Factor tilt | a factor beta with |t| > 2 and |beta| > 0.5 |
| Options | vega or gamma that the worst scenario turns into a loss above 5% of gross |
| Gaps | lines out of VaR (`gaps`): name them; the VaR understates by their size |

## 4. Adjustments

At most five, ordered by the risk they remove. Each one: the action in a line ("cut NVDA from 14% to 8% of gross"), why (the check it answers), and its effect measured with the engine, never guessed:

- Cutting or adding a position: the engine prices only the saved book, so give the position's share of the worst scenario loss (`worst_positions` in `stress`) and of gross and beta-adjusted exposure (`holdings` in `risk`) as what the change removes.
- Rebalancing toward target weights: hand off to `portfolio-construction` and report its VaR change; do not optimise here.
- Hedges: an index or sector ETF short sized to the beta or theme exposure to remove, with its cost of carry named but not estimated.

## 5. Reviewing a proposed trade

Given a trade (symbol, side, quantity, price, stop), say whether the book can take it: its notional as a share of gross after the trade, whether it breaches a single-name or theme check above, the loss at its stop as a share of today's VaR, and whether it adds to or offsets the book's largest exposure (same theme or high correlation with a top-five holding, from `qk.closes` 1-year correlation). Verdict: **fits**, **fits if resized to N**, or **does not fit**, with the one reason.

## Write it

- Headline: the book, its VaR and the one thing that matters most, in two lines.
- A table of the checks that hit, then the adjustments.
- Every VaR, ES and stress number labelled provisional (暫定), with `summary.prices_as_of`.
- Working as a subagent: return the same, plus the raw figures you quoted as a short JSON block, so the main agent can pass them on.
