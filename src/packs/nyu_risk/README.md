# nyu_risk

Portfolio risk for PMs and risk managers, as one pack:

- the `nyu-portfolio-risk` bundle in `plugins/` here: ten skills, the refresh script and positions schema, a dashboard page and example portfolios;
- the agent part that registers the skills and two subagents (`subagents.py`): `risk-manager` (reads a book against its limits, suggests adjustments, reviews a trade) and `trader` (researches one symbol, returns a sized trade proposal). Each preloads its skill; neither reaches a brokerage connection, and nothing here places an order. The `trade-desk` skill chains them with a workflow it ships (`skills/trade-desk/workflow.js`, run with `RunWorkflow`): the trader proposes, the risk manager reviews against the limits (approve, resize down or reject), fixed checks in the script follow, and the main agent puts the simulated fill to the person;
- the approval of each simulated fill (`approvals.py`): `approve_simulated_fill`, a server-side tool on the main agent only, first prices the book with and without the fill on the server (`portfolio_view.check_trade`, same measure and verdict as the engine's `check_limits`) and refuses unasked a fill past a block limit or one it can't check (no price, pricing timed out), whatever verdict the agent passed; otherwise it asks the person in the chat, showing the server's verdict (kept, so their answer acts on what they read and is not priced again: `check_trade_once`), and waits for their answer, which no agent can give; on "Approve" it writes the approval to `nyu_fill_approvals` and returns its id (`sim-...`). A `trades.json` save that adds a fill whose id starts `sim-` must match an unused approval of that book, symbol, quantity and price, which it then marks used, so a simulated fill nobody approved is refused (a fill without a `sim-` id, such as an import, is not gated);
- funds that people share (`nyu_funds`), each person's membership and role in them (`nyu_fund_members`: admin, risk, pm, viewer, management; management reads only a fund's total, every book netted into one read-only `<fund>-aggregate` book with its P&L by book) and the books (portfolios) each fund holds (`nyu_books`), with everyone's personal fund for books no one else sees (`funds.py`, its own chain in `migrations/versions`). Each person's files show every book they reach, a read-only one marked `"access": "read"`; a save rewrites only the books it changed, refuses one the writer may only read, and is serialized against the fund's other writers by a lock per fund (`book_files.py`). `funds.json` lists the funds, members and roles, and a fund's admin changes them by editing it (`funds_file.py`). It also holds each fund's risk `limits`, a book's own on top, and each book's `nav`, which admins and the risk role set (checked by `skills/risk-dashboard/scripts/limits.py`);
- the books' positions in `nyu_positions`, shown to the agent as `.agents/user/profile/positions.json` (`positions_file.py`). A save is checked by `skills/risk-dashboard/scripts/positions.py`, the same schema `refresh.py` reads with, which the server loads by its path because only a skill's folder reaches the computer;
- the books' trades and daily P&L by strategy in `nyu_trades` and `nyu_pnl_daily`, shown as `trades.json` and `pnl.json` (`history_files.py`, checked by `skills/risk-dashboard/scripts/history.py`). A trade may carry a `fill_id`, unique per book, so one fill is never counted twice. They pass the computer's file mount, which holds 256 KB a file, so each is capped at 240 KB as saved (about two years of a few books); a longer history needs another channel than the profile folder;
- the risk engine as an MCP server, `nyu_risk_engine` (`risk_engine_mcp_server.py`, declared in the bundle's `mcp.json`): ten read-only tools (`list_portfolios`, `get_risk`, `get_stress`, `run_scenario`, `get_factor_exposure`, `get_performance`, `get_fund_risk`, `get_ledger`, `check_limits`, `optimize_book`) that run on the computer and call `refresh.py` and `quantkit.py` from the installed risk-dashboard skill, so a tool's figure and the dashboard's agree. Only the server's own file reaches the computer's server folder, which is why it finds the engine through the skill; positions come from the profile folder, so each person's engine sees the books they reach;
- `skills/risk-dashboard/scripts/quantkit.py`, the analysis functions the skills call (Black-Litterman, HRP, minimum CVaR, regimes, performance with the risk-free rate from `^IRX`, beta split, Fama-French factor exposure, trade sizing), so two runs give one answer;
- `skills/risk-dashboard/scripts/ledger.py`: positions, average cost, realised and unrealised P&L from the recorded fills, reconciled against `positions.json`; `record_fill` writes an approved simulated fill to both files (the limits were checked before the person was asked, not again here; `check=` stays for other callers);
- `skills/risk-dashboard/scripts/limits.py`: the risk limits (shares of NAV, warn and block; the defaults are provisional) and trade sizing, and whether a trade may go through (`check_limits` in the engine): single-name and theme limits are judged on the names and themes a trade touches, not only on the book's largest. Without a book's `nav`, gross exposure stands in for it and the gross limit reads unknown. A stock without a written `theme` takes Yahoo's sector (`refresh.fetch_sectors`), so the sector limit sees it;
- `skills/import-portfolio/scripts/simulate.py`, a simulated four-PM fund whose trades end at today's positions and whose daily P&L is what they made at real closes.
- the dashboard's portfolio widget (`web/src/packs/nyu_risk/`) and the two read-only routes it asks, `GET /api/v1/nyu-risk/portfolios` and `/{name}` (`routes.py`, `portfolio_view.py`), described below.

The quant packages are in the base sandbox image (`DEFAULT_DEPENDENCIES`, `Dockerfile.sandbox`). Positions, trades and P&L get in through the `import-portfolio` skill (any file the user attaches, the examples or the simulated fund).

## What you can ask

| Skill | Example questions |
|---|---|
| `import-portfolio` | "Here are my holdings" (attach a CSV, Excel, PDF or screenshot); "here is my trade blotter / P&L history"; "load the simulated fund"; "change AAPL to 2,000 shares"; "delete pm_macro" |
| `risk-dashboard` | "Build / refresh my risk page"; "refresh it every day after the close"; "use 95% VaR" |
| `sod-eod-review` | "Start-of-day risk check"; "end-of-day review: what needs attention?" (limit breaches, biggest P&L movers, data gaps) |
| `scenario-regime` | "What if 2008 happened again?"; "rates +100bp"; "oil +30%"; "are we in a high-volatility regime?" |
| `portfolio-construction` | "Optimise pm_equity"; "Black-Litterman with NVDA at 15% a year"; "what are the HRP weights?" (`optimize_book`: fixed methods inside the book's limits, never loosened; draft orders, never placed) |
| `performance-attribution` | "How has this book done?"; "Sharpe and max drawdown?"; "was it beta or alpha?"; "which strategy made the most?" |
| `risk-manager` | "How risky is pm_equity?"; "which limits are we near?"; "can this book take 5,000 NVDA?"; "what has this book made since the first fill?" |
| `trade-proposal` | "Give me a trade on AMD"; "should I short XLE, and how much?" (a proposal with size and stop, never an order; recorded as a simulated fill only after you approve it) |
| `trade-desk` | "Run the desk on NVDA for pm_equity"; "propose and risk-review a trade in XLE" (trader proposes, risk manager reviews, you approve or reject in the chat, then the simulated fill is recorded; never a broker order) |
| `fund-oversight` | "Which PM carries the fund's risk?"; "how much do the books diversify each other?"; "how could we split capital?"; management: "how is the fund doing?" |

The dashboard shows risk only (exposure, concentration, correlation, VaR/ES, Greeks, stress, data gaps); return analysis is asked for through `performance-attribution`.

## The dashboard widget

"Fund portfolio" shows one portfolio, picked from a menu of the ones the person's role lets them see: net market value, unrealised P&L, the risk limits and the holdings. It changes nothing. In a build with this pack it takes the built-in holdings card's place in the default layout, with the watchlist in a card of its own under it; the built-in card is still in the gallery and the other presets. A person who has saved a layout keeps it until they choose Edit layout, then Reset, or add the widget from the gallery.

- **Who sees what** is `funds.fetch_scope`, as in the profile files. Management gets each fund's netted total, with unrealised P&L as one sum; any other name answers 404.
- **What is missing is said, never shown as 0.** A holding with no price is listed as such and left out of the total, which says so. Unrealised P&L needs recorded trades that add up to the holding. Without a NAV (`nav` in `funds.json`) the status is "can't confirm", with a rough estimate on gross exposure. "Within limits" needs every limit measured on every holding.
- **Prices** come from `refresh.py`, run by `valuation.py` in a process of its own (10 to 20 seconds) and kept in Redis for 15 minutes. They are daily closes; the card shows their date.

## Turning it on

The committed `config.yaml` stays the upstream default (finance alone), so a deployment turns this pack on with its `APP_ENV` overlay, which replaces the list:

```yaml
# config.<APP_ENV>.yaml beside config.yaml (gitignored)
packs:
  - finance
  - nyu_risk
```

and `APP_ENV=<name>` in `.env`. The web app picks its packs when it is built or its dev server starts: `VITE_PACKS=finance,nyu_risk`. It needs finance: its skills read finance's market data tools and `dashboard-page`. Create its tables with `python -m src.packs.migrate upgrade` (`make migrate`; the Docker entrypoint runs it). A computer made before the image gained the quant packages keeps its old image until it is recreated.

## Without an API key

- **Risk figures need none.** `refresh.py` prices from Yahoo Finance and takes factors from the Kenneth French library, so exposure, VaR/ES, Greeks, stress and factor exposure run without a key:

  ```bash
  uv run python src/packs/nyu_risk/plugins/nyu_portfolio_risk/skills/risk-dashboard/scripts/refresh.py \
    --positions src/packs/nyu_risk/plugins/nyu_portfolio_risk/skills/import-portfolio/examples/positions.json \
    --out /tmp/nyu-risk
  ```

- **Talking to the agent needs a model**, and with it the skills and both subagents: a Claude or ChatGPT subscription sign-in, a coding plan, an API key or a local model (the root `README.md`).
- **The trade desk needs a model too** (both subagents answer in it). Its order and checks are tested without one: `tests/unit/nyu_portfolio_risk/test_trade_desk.py` runs the workflow with scripted subagent answers, the approval tool with a scripted answer, and the `trades.json` gate. The approval question in the chat window has not been tried by hand.
- **The macro calendar and indicators need the FMP key**, and FRED series `FRED_API_KEY`. Without them the reviews say the macro calendar is unavailable.

## Tests

```bash
uv run pytest tests/unit/nyu_portfolio_risk                                  # scripts, schema, profile file, manifest
LANGALPHA_TEST_PACKS=finance,nyu_risk uv run pytest tests/unit/nyu_portfolio_risk   # plus registration
```

In a `finance,nyu_risk` session, upstream tests that pin the deployment to finance alone fail by design (`tests/unit/packs/test_agent_parts.py`, `test_own_data_skills.py`, `test_features_endpoint.py`).
