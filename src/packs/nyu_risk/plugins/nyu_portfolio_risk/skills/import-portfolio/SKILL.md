---
name: import-portfolio
description: "Import or change the user's portfolios for the risk skills: turn any holdings file they attach (broker CSV or Excel export, PDF statement, screenshot) into positions saved in their profile, import a trade blotter or daily P&L history, load the example portfolios or a simulated four-PM fund with two years of trades and P&L, edit, rename or remove positions and portfolios, or share a fund with others by role. Use when the user attaches a holdings, trades or P&L file, even with no message. Triggers on import portfolio, upload my positions, here are my holdings, here are my trades, P&L history, update my book, load the example portfolios, simulated fund, demo data, add, cut or close a position, remove a portfolio, add a member, share my fund."
---

# Import portfolio

The portfolios the user reaches live in `.agents/user/profile/positions.json`: database rows shown as one file, the same in every workspace. Their own books are theirs alone; a shared fund's books are shown to its members by role (`funds.json`, and the conventions' "Funds and access"). Leave a book marked `"access": "read"` as it is: the server refuses a change to it. Every risk skill reads it. This skill is the only way positions get in: read what the user gave, map it to the file's fields, confirm, then write.

Read `.agents/skills/risk-dashboard/references/conventions.md` first: every field's rule.

## When to use

- The user attaches a file of holdings, with or without words; a file sent alone counts as asking to import it.
- The user asks to import, replace, add to, edit or remove positions or a portfolio, or to try the examples.
- Another risk skill finds `positions.json` empty or missing a portfolio the user names.

## Import

1. **Read `positions.json`** in full with the Read tool: you rewrite the whole file, and the server refuses a write that drops rows you were not shown.
2. **Read the source.** Attachments are saved under `work/uploads/`, at the paths the turn names. CSV or Excel: pandas in ExecuteCode (`openpyxl`, `xlrd` are installed). PDF statement: `pdfplumber` tables, then text. Screenshot: read the image. Skip totals, subtotals, headers repeated per page and lines with no quantity.
3. **Map each line to the fields.** Columns by meaning, not by name:

   | Field | Usual source columns |
   |---|---|
   | `symbol` | Symbol, Ticker, Security ID, Instrument, Contract |
   | `quantity` | Quantity, Qty, Position, Shares, Units, Face, Nominal; a separate Long/Short or Side column signs it |
   | `instrument_type` | Asset class, Security type, Product; otherwise from the symbol |
   | `mark_price` | Price, Mark, Last, Close: only for a line Yahoo cannot price (bonds, private, OTC) |
   | `strategy`, `theme` | Strategy, Book, Sleeve, Sector, Tag |

   An option symbol in OCC form (`SPY   270319P00700000`: root, YYMMDD, C/P, strike × 1000) or as words (`SPY Mar 19 2027 700 Put`) splits into `underlying`, `expiry`, `right`, `strike`. A bond is `bond` with a `proxy` (a Treasury ETF matching its maturity: `SHY`, `IEF`, `TLT`; `LQD`, `HYG`, `EMB` for credit) or its `mark_price`. Cash balances are `cash` in their currency. Market value, cost and P&L columns are not positions: leave them out, the refresh prices everything.
4. **Name the portfolio** from the user's words, else the file name, lower-cased to `a-z 0-9 _ -`. Ask, in one message, only what the file cannot tell: the portfolio's name when nothing gives it, a futures multiplier, a proxy for an instrument with no obvious one.
5. **Confirm before writing.** Show: portfolio name, whether it is new or replaces one, counts by `instrument_type`, and for a replacement the positions added, removed and resized; then every assumption (each proxy, each guessed type, each line skipped and why). Wait for a yes.
6. **Write** the whole file with the Write tool: the other portfolios as they were, this one new or replaced. The server checks every position and saves nothing until all pass; a refusal lists every problem. Fix them from the source or ask the user; never drop a line to get past one.
7. **Refresh.** If `dashboard/refresh.py` exists, run it (risk-dashboard, step 3) and report the new totals; otherwise offer to build the dashboard.

## Trades and P&L history

A trade blotter or a daily P&L history goes to `trades.json` or `pnl.json` (shapes in conventions, "Trades and daily P&L"). Read the file with code, map columns by meaning (trade date, side or signed quantity, price, fees; date, P&L, strategy), confirm the counts and date range with the user, then write the whole file with code, keeping the other portfolios' rows. The server checks every save and refuses one over 240 KB: keep the most recent history and say what was left out. Never derive trades or P&L the user did not give.

## Simulated fund

For teaching and demos: four PMs of one fund (`pm_equity`, `pm_macro`, `pm_vol`, `pm_quant`), each with today's positions, the trades that built them over two years and the daily P&L those trades made at real closes. Confirm first, naming the four portfolios and that each replaces one of the same name. Then run this skill's `scripts/simulate.py` in ExecuteCode (it reads the risk-dashboard scripts from `dashboard/` or the installed skill, and needs market data access; about a minute):

```python
import runpy, sys
sys.argv = ["simulate.py", "--write-profile"]
runpy.run_path(".agents/skills/import-portfolio/scripts/simulate.py", run_name="__main__")
```

It puts the four books in the fund `stern_fund` (made, with the user as admin, if no one has it; if it is someone else's, add `"--fund", "<another_name>"` to `sys.argv`), merges with the user's other portfolios, runs the server's checks first, and prints each book's counts and P&L. Say the data is made up, priced at real market prices, and offer to refresh the dashboard.

## Other changes

- **Examples** (positions only, no history): add the portfolios of this skill's `examples/positions.json` (`pm_equity`: US equities, options, cash; `pm_macro`: futures, bonds, gold, index options) to the file, and say they are made-up positions priced at real market prices. If the user already has one by that name, ask before replacing it.
- **Edit** ("cut TSLA to 500", "close the SPY puts", "move NVDA to ai_semis"): Edit the file in place and say what changed.
- **Remove or rename a portfolio:** confirm first, naming the portfolio and its position count.
- **Share a fund** ("add ben@nyu.edu as PM of pm_macro", "let the risk team see the fund"): edit `funds.json`. Only the fund's admin can; the person needs an account (signed in once). Confirm first, naming the person, the role and what it lets them read and change.
- An option past its expiry may stay in the file; the refresh leaves it out and says so. Offer to remove it.

## Rules

- Quantities and contract terms come from the user's file or words, never from a guess. A line you cannot read is listed back, not invented.
- Never read the built-in holdings (`portfolio.json`) as a source unless the user asks: they hold no options terms or tags.
- Keep the uploaded file where it was saved; say its path in the summary.
