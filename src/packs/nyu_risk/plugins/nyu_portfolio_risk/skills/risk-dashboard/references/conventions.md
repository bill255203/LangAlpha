# Portfolio risk conventions

Every skill in this plugin follows these. They exist so the same question gets the same number from every skill.

## Where portfolios live

- Every portfolio the user reaches is in `.agents/user/profile/positions.json`: rows in the server's database, the same in every workspace, their own books and those of the funds they belong to. Write it only through the import-portfolio skill; the server checks every save against `scripts/positions.py` and keeps nothing until all of it passes.
- Positions come only from this file. Never from the built-in holdings (`portfolio.json`, `<la-portfolio>`, `portfolio.holdings`), which have no options terms or strategy tags.
- Empty: import first (`.agents/skills/import-portfolio/SKILL.md`), from the user's file, the examples or the simulated fund.

## The fund hierarchy

Fund, then PM (book), then the positions' `strategy` tags. A portfolio carries `fund` (absent for one in the user's personal fund), `pm`, `benchmark` (a Yahoo symbol; `SPY` when absent) and `description` beside its `name`. Group by `fund` and `pm` when the user asks about a fund or a PM; a portfolio without them stands alone.

## Funds and access

Books belong to funds that several people share; `funds.json` lists the user's funds, members and roles:

| Role | Reads | Writes |
|---|---|---|
| `admin` | every book of the fund | every book; members, roles, each book's `pm` |
| `risk` | every book | every book |
| `pm` | the books whose `pm` is them | those books |
| `viewer` | every book | nothing |
| `management` | the fund's total only: one book `<fund>-aggregate` with every book's positions netted, and its daily P&L by book; no book's own positions, no trades | nothing |

A book the user may only read carries `"access": "read"` in `positions.json`: report on it, never change it (the server refuses). For a management reader, the aggregate book is the fund: report its risk and the P&L by book, and say that positions of a single book are not shown to them rather than inferring them. Everyone has a personal fund for books no one else sees; a new portfolio goes there unless it names a `fund`. Book names stay distinct across everything a person belongs to, so a name is enough to find a book.

## Trades and daily P&L

Two more files of the profile folder, written only through import-portfolio and checked by `scripts/history.py`:

- `trades.json`: one trade a line, quantity signed (buy +, sell -), at its price, with `fees`. A record, not the book: `positions.json` stays what is held. Use it for what was traded since a date, holding periods, entries and exits.
- `pnl.json`: recorded daily P&L, one row a portfolio-day: `gross_exposure`, then one dollar column per strategy (or `pnl`). The book's P&L is the sum of its columns. Performance figures use it when it covers the period, else a replay of today's holdings, labelled hypothetical.

Read both with code, never whole into the conversation (each up to 240 KB): `sys.path.insert(0, "dashboard")`, `import history`, then `history.load_trades()` and `history.load_pnl()` (each `PnlBook` has `strategies` and `rows` of `(date, gross, values)`).

## Fills, positions and P&L

`trades.json` is the record of fills; `ledger.py` turns it into what each book holds at average cost, with realised P&L (net of fees) and unrealised P&L at the last close. Read it through the engine's `get_ledger(book)`, which also lists `reconcile` (where `positions.json` is not the fills' sum: report it, never fix it by editing either file) and `duplicates` (alike trades without a `fill_id`: likely one fill entered twice; ask). A `fill_id` may appear once per book; the server refuses a second.

A new fill is recorded only as a simulated fill in the person's own files, never an order, and only after the person approves it in the chat with `approve_simulated_fill` (main agent only; see the trade-desk skill): record it under the `fill_id` that returns, with the symbol, quantity and price approved, or the server refuses the save. The limits are checked once, before the person is asked (the approval tool refuses a blocked fill unasked); after approval, record it with `ledger.record_fill(fill, check=None)`, which writes `trades.json` and `positions.json` together (a refused positions save puts the trades back). Don't check the limits again at recording. Daily P&L (`pnl.json`) stays imported history; the ledger's P&L is since the first fill.

## Risk limits

Limits are shares of a book's NAV with a warn and a block level: `var_99_1d`, `single_name` (a stock with its options), `sector_net` (by `theme`), `gross`, `net`, `stress_loss`, `drawdown`. A fund sets them, and a book its own on top, in `funds.json` (`limits` and the book's `nav`; admins and the risk role write them). Unset, `limits.py`'s defaults stand and are provisional (暫定); without a `nav`, gross exposure stands in and the engine says so. Quote `check_limits(book)` from the engine, never your own thresholds. Given a trade, it returns the limits after it and `verdict.decision`: `block` (a limit past block got worse, or new risk past the drawdown block), `warn`, or `ok`. A line's theme is the one written on the position, else Yahoo's sector (a stock's own, an option's underlying's); themes compare without case or spacing; a stock with neither is listed in `gaps`, and an ETF has no sector. Without a `nav` the gross limit is `unknown`, not passed. A traded name with no price is blocked when the trade adds risk. `single_name` and `sector_net` are judged on the traded name (with its options) and its themes too, not only on the book's largest, so a book already past a limit in one name can't grow another past it. A trade that reduces a breach is allowed. A limit that can't be measured (no VaR; no recorded daily P&L for the drawdown) shows `unknown` and gives a warning on a trade that adds risk: say so, never read it as fine. `limits.sizing` is how the trader sizes a proposal (risk per trade, stop in daily standard deviations, window); its position cap is the single-name block level.

## Position fields

`{"portfolios": [{"name": ..., "fund": ..., "pm": ..., "positions": [{field: value, ...}]}]}`. A portfolio's `name` is lower-case `a-z 0-9 _ -`; `total` is reserved. Leave out a field that does not apply.

| Field | Rule |
|---|---|
| `symbol`, `instrument_type`, `quantity` | Required. Type is `equity`, `etf`, `option`, `future`, `bond`, `fx`, `crypto`, `cash`, `other`. Quantity non-zero, negative short; bonds face value, cash the amount |
| `strike`, `expiry` (YYYY-MM-DD), `right` (C/P), `underlying` | Options only, all four required |
| `multiplier` | Options default 100; futures required (ES 50, ZN 1000, GC 100); bonds 0.01 when quantity is face and the price is per 100 |
| `proxy` | A Yahoo symbol whose returns stand in for an instrument Yahoo cannot price (a bond via `IEF`, a private fund via an index ETF) |
| `mark_price` | The price to value it at, when Yahoo has none or the user's mark wins. With a proxy: value from the mark, moves from the proxy. Without one: valued, but out of VaR, correlation and stress, and listed under `gaps` |
| `duration` | Years, for a bond; rates stress uses it |
| `strategy`, `theme` | Free tags; the dashboard and reviews group by them |
| `currency` | 3 letters, default USD; non-USD lines convert through Yahoo's `<CCY>USD=X` |
| `notes` | Free text |

An option past its expiry may stay saved; `refresh.py` leaves it out and lists it under `expired` in `risk.json`.

## Which book

- Use the book the user named, else the one this conversation, or the workspace's `agent.md`, is about. Several books and still unclear: ask which. `"total"` (every book netted) only when they ask about all of them together.
- A subagent can't see the conversation: name the book in its task. When it returns, check that the book its figures name (the engine's `portfolio`) is the one asked about; if not, run it again with the right one before you answer.
- Open every answer with risk figures with `Book: <name>`, in the user's language.

## Shared functions and data

- **Risk figures come from the risk engine** (the `nyu_risk_engine` server; in code `from tools.nyu_risk_engine import get_risk, get_stress, run_scenario, get_factor_exposure, get_performance, get_fund_risk, list_portfolios`): exposure, VaR/ES, Greeks, the fixed stress scenarios, an ad-hoc equity, rates or historical-window scenario, factor exposure, performance of recorded P&L, for one book or `"total"`, and a fund's risk split by book (component ES) with a capital allocation comparison. It runs `refresh.py` and `quantkit.py`, so its figures are the dashboard's; quote them, never recompute them. Read the dashboard's JSON instead only when it is current and the engine is not offered.
- Analysis the engine lacks goes through `dashboard/quantkit.py` (construction, regimes, performance, beta split, factor exposure), never a fresh implementation, so two runs give one answer. A method it lacks: write it there as a function, then use it.
- Factor exposure: Fama-French five factors and momentum, daily, from the Kenneth French data library (no key; about two months behind). `refresh.py` writes each book's betas, dollar exposure and t-stats under `factors`.
- Macro: the platform's macro tool (`tools.macro`: economic calendar, indicators, Treasury rates; needs the FMP key). FRED through `qk.fred` only with `FRED_API_KEY`; FRED refuses automated CSV downloads.

## Fixed risk parameters (provisional, 暫定)

Set in `PARAMS` and `SCENARIOS` at the top of `scripts/refresh.py`; quote them, don't restate different ones.

- VaR and ES: historical simulation, 99%, 1-day, 2-year lookback, today's book replayed over past daily returns; options revalued in full with Black-Scholes at today's implied vol.
- Beta: daily returns against `SPY` over the lookback. Exposure is delta-adjusted notional (options delta × spot × contracts × multiplier, futures notional, cash none). Weights are exposure over gross.
- Greeks: implied vol from the Yahoo chain when the market is two-sided, else implied from the last trade, else 1-year realized vol (named in `iv_source`). QuantLib analytic European Black-Scholes when installed, closed form otherwise; American exercise is ignored. Vega per vol point, theta per calendar day, gamma as dollar delta change per 1% move.
- Stress: the five scenarios in `SCENARIOS` (2008 Lehman, 2020 COVID, 2022 rates, rates +100bp, equities -20%). A name with no data in a historical window moves by beta × SPY's move and is listed in `beta_proxied`. Rates +100bp uses the `duration` column, else the empirical rate beta to the 10Y yield (`^TNX`), which is noisy for equities.
- Label every VaR, ES and stress number provisional (暫定) until the methodology is agreed.

## Numbers

- Numbers come from `refresh.py` output or from code you run; never from memory or estimation. A figure you cannot compute is "n/a" with the reason, never a guess.
- Read the `gaps` list of every file you use and say what it leaves out.
- Prices are as of `summary.prices_as_of` (the last SPY close); say so when the market is open.
- Suggestions, never trades or orders.
