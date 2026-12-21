---
name: sod-eod-review
description: "Start-of-day or end-of-day review of the user's portfolios from the risk dashboard's numbers: P&L and exposure changes first, then the news, earnings and macro events behind them, then a few suggestions. Triggers on start of day, end of day, SoD, EoD, morning risk review, close review, what moved my book, daily portfolio summary."
---

# Start / end of day review

A two-minute read for a PM before the open or after the close. Numbers first, events second, suggestions last. It reads the risk numbers `refresh.py` wrote, or the risk engine's tools (`get_risk`, `get_stress`), which compute the same ones; it never recomputes them.

Read `.agents/skills/risk-dashboard/references/conventions.md` for the parameters and the rules on numbers.

## 1. Numbers

- Read `dashboard/data/total.json` and each `dashboard/data/<portfolio>.json`.
- Missing, or `as_of` older than the last US close (start of day) or than today's close (end of day): run the refresh first, as the `risk-dashboard` skill says (ExecuteCode, `runpy.run_path("dashboard/refresh.py", run_name="__main__")`). If it fails, report what failed and stop; don't compute your own figures.
- Earlier reviews are in `reviews/<YYYY-MM-DD>-<sod|eod>.json` in this workspace. Compare with the latest one for the change since.
- Trades and recorded P&L, when the user keeps them (`history.load_trades()`, `history.load_pnl()`, as conventions says): the trades since the last review, and the recorded P&L for the day beside the dashboard's `pnl_1d`. A gap between them larger than 10% of the day's move is worth a line (trades, fees, a price the refresh lacks).

Report, per portfolio and for the total:

- 1-day P&L (`summary.pnl_1d`) and its largest five contributors (`holdings[].pnl_1d`). Say "partial" when `summary.pnl_1d_complete` is false.
- Gross, net and beta-adjusted exposure, and their change since the last review.
- Top-5 weight and effective N; any position whose weight moved more than 2 points.
- VaR and ES 99% 1-day, labelled provisional (暫定), and their change.
- The 3 to 5 fixed stress scenarios from `stress[]`, each P&L as a share of gross. Use the scenarios in the file; never invent others here.
- Option book Greeks (`greeks`) and any option within 10 trading days of expiry.
- The `gaps` that matter.

## 2. Events

In one `execute_code` call, for the 10 largest positions by absolute exposure (underlyings for options):

```python
from tools.yf_analysis import get_news                 # get_news(ticker, count=5)
from tools.yf_fundamentals import get_earnings_dates   # upcoming and recent earnings
from tools.macro import get_economic_calendar          # Fed, CPI, payrolls; needs the FMP key
```

- News: headlines from the last 24 hours (start of day) or today (end of day), with the ticker, source and time. Link a headline only to a move you can see in the numbers; otherwise list it as background.
- Earnings: any holding reporting in the next 5 trading days.
- Macro: today's and tomorrow's high-impact US events from `get_economic_calendar`. When the `macro` server is missing or answers with an error, say "macro calendar unavailable (no FMP key)" and go on.

## 3. Suggestions

Two or three, each tied to a number above: "SPY puts are 60% of the hedge's delta and expire in 8 days; consider rolling" or "Tech theme is 41% of gross after today's move." Offer analyses (`scenario-regime`, `portfolio-construction`, `performance-attribution`) as next steps. Never a trade instruction.

## Write it

- Headline: one sentence with the total P&L and the biggest driver. With a hierarchy, lead with the fund, then a line per PM.
- A small table per portfolio: P&L, gross, net, VaR (prov.), worst stress.
- Events, then suggestions. About 300 words.
- Save the figures you reported, with `as_of`, to `reviews/<YYYY-MM-DD>-<sod|eod>.json` so the next review can show the change.

## Schedule

Offer an automation (confirm first, following `.agents/user/automations/README.md`): start of day `"30 8 * * 1-5"`, end of day `"30 16 * * 1-5"`, `"timezone": "America/New_York"`, `"thread": "persistent"`. Its instruction runs the refresh and then this review, so the numbers are never stale. When the dashboard's refresh automation already runs at those times, schedule the review a few minutes after it instead.
