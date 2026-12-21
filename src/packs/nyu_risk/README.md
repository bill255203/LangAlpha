# nyu_risk

Portfolio risk for PMs and risk managers, as one pack:

- the `nyu-portfolio-risk` bundle in `plugins/` here: six skills, the refresh script and positions schema, a dashboard page and example portfolios;
- the agent part that registers the skills;
- funds that people share (`nyu_funds`), each person's membership and role in them (`nyu_fund_members`: admin, risk, pm, viewer, management; management reads only a fund's total, every book netted into one read-only `<fund>-aggregate` book with its P&L by book) and the books (portfolios) each fund holds (`nyu_books`), with everyone's personal fund for books no one else sees (`funds.py`, its own chain in `migrations/versions`). Each person's files show every book they reach, a read-only one marked `"access": "read"`; a save rewrites only the books it changed, refuses one the writer may only read, and is serialized against the fund's other writers by a lock per fund (`book_files.py`). `funds.json` lists the funds, members and roles, and a fund's admin changes them by editing it (`funds_file.py`);
- the books' positions in `nyu_positions`, shown to the agent as `.agents/user/profile/positions.json` (`positions_file.py`). A save is checked by `skills/risk-dashboard/scripts/positions.py`, the same schema `refresh.py` reads with, which the server loads by its path because only a skill's folder reaches the computer;
- the books' trades and daily P&L by strategy in `nyu_trades` and `nyu_pnl_daily`, shown as `trades.json` and `pnl.json` (`history_files.py`, checked by `skills/risk-dashboard/scripts/history.py`). They pass the computer's file mount, which holds 256 KB a file, so each is capped at 240 KB as saved (about two years of a few books); a longer history needs another channel than the profile folder;
- the risk engine as an MCP server, `nyu_risk_engine` (`risk_engine_mcp_server.py`, declared in the bundle's `mcp.json`): seven read-only tools (`list_portfolios`, `get_risk`, `get_stress`, `run_scenario`, `get_factor_exposure`, `get_performance`, `get_fund_risk`) that run on the computer and call `refresh.py` and `quantkit.py` from the installed risk-dashboard skill, so a tool's figure and the dashboard's agree. Only the server's own file reaches the computer's server folder, which is why it finds the engine through the skill; positions come from the profile folder, so each person's engine sees the books they reach;
- `skills/risk-dashboard/scripts/quantkit.py`, the analysis functions the skills call (Black-Litterman, HRP, minimum CVaR, regimes, performance, beta split, Fama-French factor exposure), so two runs give one answer;
- `skills/import-portfolio/scripts/simulate.py`, a simulated four-PM fund whose trades end at today's positions and whose daily P&L is what they made at real closes.

No MCP server and no routes; the quant packages are in the base sandbox image (`DEFAULT_DEPENDENCIES`, `Dockerfile.sandbox`). Positions, trades and P&L get in through the `import-portfolio` skill (any file the user attaches, the examples or the simulated fund).

## What you can ask

| Skill | Example questions |
|---|---|
| `import-portfolio` | "Here are my holdings" (attach a CSV, Excel, PDF or screenshot); "here is my trade blotter / P&L history"; "load the simulated fund"; "change AAPL to 2,000 shares"; "delete pm_macro" |
| `risk-dashboard` | "Build / refresh my risk page"; "refresh it every day after the close"; "use 95% VaR" |
| `sod-eod-review` | "Start-of-day risk check"; "end-of-day review: what needs attention?" (limit breaches, biggest P&L movers, data gaps) |
| `scenario-regime` | "What if 2008 happened again?"; "rates +100bp"; "oil +30%"; "are we in a high-volatility regime?" |
| `portfolio-construction` | "Optimise pm_equity"; "Black-Litterman with NVDA at 15% a year"; "what are the HRP weights?" (suggestions only, never orders) |
| `performance-attribution` | "How has this book done?"; "Sharpe and max drawdown?"; "was it beta or alpha?"; "which strategy made the most?" |
| `fund-oversight` | "Which PM carries the fund's risk?"; "how much do the books diversify each other?"; "how could we split capital?"; management: "how is the fund doing?" |

The dashboard shows risk only (exposure, concentration, correlation, VaR/ES, Greeks, stress, data gaps); return analysis is asked for through `performance-attribution`.

## Turning it on

The committed `config.yaml` stays the upstream default (finance alone), so a deployment turns this pack on with its `APP_ENV` overlay, which replaces the list:

```yaml
# config.<APP_ENV>.yaml beside config.yaml (gitignored)
packs:
  - finance
  - nyu_risk
```

and `APP_ENV=<name>` in `.env`. It needs finance: its skills read finance's market data tools and `dashboard-page`. Create its table with `python -m src.packs.migrate upgrade` (`make migrate`; the Docker entrypoint runs it). A computer made before the image gained the quant packages keeps its old image until it is recreated.

## Tests

```bash
uv run pytest tests/unit/nyu_portfolio_risk                                  # scripts, schema, profile file, manifest
LANGALPHA_TEST_PACKS=finance,nyu_risk uv run pytest tests/unit/nyu_portfolio_risk   # plus registration
```

In a `finance,nyu_risk` session, upstream tests that pin the deployment to finance alone fail by design (`tests/unit/packs/test_agent_parts.py`, `test_own_data_skills.py`, `test_features_endpoint.py`).
