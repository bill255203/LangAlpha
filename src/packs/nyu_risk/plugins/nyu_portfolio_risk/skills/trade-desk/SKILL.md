---
name: trade-desk
description: "Trade desk for one stock or ETF in a book: the trader subagent proposes a sized trade, the risk-manager subagent reviews it against the book's limits (approve, resize or reject), fixed checks follow, then the person approves or rejects the simulated fill in the chat, and only then is it recorded to positions and P&L. Simulated fills only, never a broker order. Triggers on trade desk, run the desk on, propose and review a trade, trade with risk review, put a trade through, simulate a trade in my book."
---

# Trade desk

One name and one book in; out comes a simulated fill the person approved, recorded in the book, or a clear reason why not. Five steps in a fixed order:

1. **Trader proposes** (subagent `trader`): side, whole shares, entry, stop, thesis, sized from the book's limits.
2. **Risk manager reviews** (subagent `risk-manager`): `check_limits` before and after; approve, resize down, or reject.
3. **Fixed checks** (the workflow's own code): the review can't raise the size, approve must keep it, nothing at block goes on.
4. **The person approves** (`approve_simulated_fill`, main agent only): the chat shows them the fill and waits. Only their answer counts; you never answer for them, and a subagent can't ask.
5. **Recorded** (`ledger.record_fill`): checks the limits again in code, then writes `trades.json` and `positions.json`. The server refuses a simulated fill no one approved.

Never place, stage or draft a real order, even if asked: this desk only simulates.

Read `.agents/skills/risk-dashboard/references/conventions.md` first ("Fills, positions and P&L", "Risk limits").

## 1. Inputs

- **Book**: one the person may write (`list_portfolios`, access `write`). Not "total", not a management aggregate.
- **Symbol**: one US stock or ETF. Options, futures and other lines: say the desk takes stocks and ETFs only.
- **Idea and horizon**: optional, passed to the trader as given.

## 2. Run the desk

Read the `run-workflow` skill once (it turns on `RunWorkflow`), then run the workflow shipped with this skill:

```
RunWorkflow(script_path=".agents/skills/trade-desk/workflow.js",
            params={"portfolio": "pm_equity", "symbol": "NVDA", "idea": "...", "horizon": "2-8 weeks"})
```

Do not rewrite the script or run the two subagents yourself: its order and checks are the point. Tell the person the desk is running; you are told when it ends.

## 3. Read the result

`status` is one of:

| status | What to do |
|---|---|
| `no_trade` | Report the trader's reason. Nothing to approve. |
| `rejected` | Report the risk manager's reasons. Nothing to approve. |
| `failed`, `failed_checks` | Say which stage failed and why (`problems`). Nothing to approve; offer to run it again. |
| `awaiting_approval` | Go on to step 4. |

## 4. Ask the person

Check the fill once more yourself, in code, on the latest prices:

```python
from tools.nyu_risk_engine import check_limits
fill = result["fill"]
v = check_limits(portfolio=fill["portfolio"], symbol=fill["symbol"], quantity=fill["quantity"],
                 price=fill["price"], instrument_type=fill["instrument_type"], theme=result["theme"])
decision = v["data"]["verdict"]["decision"]
```

If `decision` is `block`, stop and say so. Otherwise call `approve_simulated_fill` with the fill's portfolio, symbol, signed quantity, price, `risk_decision=decision`, its instrument type (an option's `strike`, `expiry`, `right`, `underlying`, `multiplier`; a new name's `theme`), and a `summary` of two sentences: the thesis and stop, the risk manager's view and any warning (and that it was resized, if `resized`). The server then prices the book itself and checks the limits again; it refuses a fill past a block, or one it can't price, without asking, and the question shows its verdict. Report a refusal as it came. Then wait: the person answers in the chat.

## 5. Record it (only on approval)

Approved: the reply carries `fill_id` and `fill`. Record exactly that fill, with the conventions' "Risk limits" check (`limits_check`):

```python
import sys; sys.path.insert(0, "dashboard")
import ledger
out = ledger.record_fill(approval["fill"], check=limits_check, theme=result["theme"])
```

`recorded: false` means the limits blocked it at recording: say so. A refused save means the fill differs from what was approved: never change the fill to make it pass, and never ask for approval again without telling the person why.

Rejected (or any other answer): record nothing and say it was not recorded.

## Write it

- Lead with the outcome: recorded (fill id, position and average cost after it, from `out["lot"]`), or not recorded and why.
- The proposal block from the trade-proposal skill, then the risk review: verdict, limits at warn or block before and after (from `review.before` / `review.after`), resized from what to what.
- Mark everything "SIMULATED — no broker order". Every VaR and stress figure is provisional.
- Save the workflow result and the approval reply to `trades/desk/<YYYY-MM-DD>-<symbol>.json`.
