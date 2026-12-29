---
name: trade-proposal
description: "Trade proposal for one stock or ETF: researches the name (price trend, valuation, analyst view, news and upcoming catalysts), decides buy, sell or no trade, and sizes it with a volatility stop so a stopped-out trade loses a fixed share of capital. Returns symbol, side, quantity, entry, stop loss, rationale and what would invalidate it. A proposal only: never places, stages or drafts an order. Works alone or as the trader subagent. Triggers on trade idea, should I buy, should I short, give me a trade on, propose a trade, position size, where should my stop be, trade plan."
---

# Trade proposal

One name in, one trade plan out: what to do, how much, where it is wrong, and why. You propose; a person decides. Never call a brokerage tool, place, stage or draft an order, even if asked: say the proposal is ready for the user to act on themselves.

Read `.agents/skills/risk-dashboard/references/conventions.md` first ("Numbers": figures come from code, never memory).

## 1. Inputs

- **Symbol**: required. Not a stock or ETF Yahoo prices: say so and stop.
- **Capital**: what the trade is sized against. Use, in order: an amount the user gives; the gross exposure of the book they name (`get_risk(book)["data"]["summary"]["gross"]` from `tools.nyu_risk_engine`); else ask, or with no answer use $1,000,000 and say it is an assumption.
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
plan = qk.trade_plan(px[symbol], side, capital)   # defaults below
```

| Setting | Default |
|---|---|
| Risk per trade | 0.5% of capital lost if the stop is hit |
| Stop | 2 × the 20-day daily standard deviation of returns, from the last close |
| Position cap | 10% of capital |
| Lot | 1 share |

Quote `plan` as it comes back; change a default only when the user asks, and print the ones used. `capped: true` means the cap, not the risk budget, set the size: say so.

## 5. Check it against the book (when a book is named)

Hand the plan to the `risk-manager` skill's "Reviewing a proposed trade" (as a subagent: the `risk-manager` subagent) and include its verdict. Without a book, say the trade was sized on capital alone.

## Write it

Lead with the proposal block, exactly these fields:

```
Symbol:     NVDA
Side:       BUY
Quantity:   420 shares   (≈ $52,000, 5.2% of capital)
Entry:      ~$124.10 (last close, YYYY-MM-DD)
Stop loss:  $116.20 (-6.4%)   risk at stop $3,300 = 0.33% of capital
Horizon:    2–8 weeks
Rationale:  three sentences at most
Invalidated if: one line
Status:     PROPOSAL ONLY — not placed
```

Then the research in short bullets with links, the sizing parameters, and the risk check. Save the plan to `trades/proposals/<YYYY-MM-DD>-<symbol>.json` (the `plan` dict plus side, rationale and sources).
