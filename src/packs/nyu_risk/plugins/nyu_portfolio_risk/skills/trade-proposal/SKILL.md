---
name: trade-proposal
description: "Trade proposal for one stock or ETF: researches the name (price trend, valuation, analyst view, news and upcoming catalysts), decides buy, sell or no trade, and sizes it with a volatility stop from the fund's sizing settings, checked against its risk limits. Returns symbol, side, quantity, entry, stop loss, rationale and what would invalidate it. A proposal only: never places, stages or drafts an order. Works alone or as the trader subagent. Triggers on trade idea, should I buy, should I short, give me a trade on, propose a trade, position size, where should my stop be, trade plan."
---

# Trade proposal

One name in, one trade plan out: what to do, how much, where it is wrong, and why. You propose; a person decides. Never call a brokerage tool, place, stage or draft an order, even if asked: say the proposal is ready for the user to act on themselves.

Read `.agents/skills/risk-dashboard/references/conventions.md` first ("Numbers": figures come from code, never memory).

## 1. Inputs

- **Symbol**: required. Not a stock or ETF Yahoo prices: say so and stop.
- **Book and capital**: with a book named, `check_limits(book)` (from `tools.nyu_risk_engine`) gives its `nav` (the capital to size against) and `limits.sizing`. Without a book, use an amount the user gives; else ask, or with no answer use $1,000,000 and the default sizing (`limits.effective()["sizing"]` from `dashboard/limits.py`), and say both are assumptions.
- **Horizon**: default swing, 2 to 8 weeks. A user's horizon changes the research weight, not the sizing defaults.

## 2. Research (short, sourced)

- Price: 1 year of closes with `qk.closes([symbol, "SPY"], start)` (`import sys; sys.path.insert(0, "dashboard"); import quantkit as qk`; run `/risk-dashboard` once if `dashboard/` is missing). Report the 1-, 3- and 12-month return against SPY, distance from the 200-day average, and 20-day realised volatility.
- Fundamentals and the street: `tools.yf_fundamentals` (valuation multiples against the sector), `tools.yf_analysis` (`get_analyst_price_targets`, `get_analyst_recommendations`, `get_earnings_estimates`, `get_news`).
- News: `web_search` for the last two weeks; keep only items that move the thesis, each with its link and date.
- Catalysts in the horizon: earnings, product events, macro releases (`tools.macro` if the FMP key is set).

## 3. Decide

Pick **buy**, **sell** (short) or **no trade**. Write the thesis in at most three sentences, then the one fact that would prove it wrong. No trade is a valid answer when evidence is mixed, earnings fall inside the first week, or the stop would sit inside normal noise; say which.

## 4. Size it (fixed arithmetic)

```python
plan = qk.trade_plan(px[symbol], side, nav, sizing=limits_reply["data"]["limits"]["sizing"])
```

The sizing numbers are the fund's, read from its limits (`funds.json`, else the provisional defaults in `limits.py`): `risk_per_trade` (share of capital lost at the stop), `stop_vol_mult` × the `vol_window`-day daily standard deviation from the last close, and `max_weight`, the single-name block level. Never write your own numbers; print the ones used and where they came from. `capped: true` means the cap, not the risk budget, set the size: say so.

## 5. Check it against the limits (when a book is named)

`check_limits(book, symbol=..., quantity=<signed>, price=entry, theme=...)` and quote `verdict`. **block**: the proposal is not tradeable as sized; resize to the largest quantity that is **ok** and say which limit set it. **warn**: keep it, name the limits. Without a book, say the trade was sized on capital alone and not checked against limits. As a subagent, the `risk-manager` subagent can do this review.

## 6. Recording it (only on the user's word)

The proposal is never an order. If the user wants it recorded as a simulated fill, the person approves it first with `approve_simulated_fill` (main agent only; as the trader subagent, hand the proposal back and say it awaits approval), then `ledger.record_fill(approval["fill"], check=limits_check)` with the conventions' "Risk limits" check, under the `fill_id` the approval returned: it refuses a blocked fill and writes nothing, and the server refuses a simulated fill nobody approved. Report the fill id and the position and average cost after it. For the whole chain (proposal, risk review, approval, record) use the trade-desk skill.

## Write it

Lead with the proposal block, exactly these fields:

```
Symbol:     NVDA
Side:       BUY
Quantity:   632 shares   (≈ $78,400, 7.8% of capital)
Entry:      ~$124.10 (last close, YYYY-MM-DD)
Stop loss:  $116.20 (-6.4%)   risk at stop $4,990 = 0.50% of capital
Limits:     ok (fund limits, or provisional defaults)
Horizon:    2–8 weeks
Rationale:  three sentences at most
Invalidated if: one line
Status:     PROPOSAL ONLY — not placed
```

Then the research in short bullets with links, the sizing parameters, and the risk check. Save the plan to `trades/proposals/<YYYY-MM-DD>-<symbol>.json` (the `plan` dict plus side, rationale and sources).
