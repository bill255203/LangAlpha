---
name: risk-dashboard
description: "Portfolio risk dashboard built from the user's saved portfolios: holdings, gross and net exposure, daily P&L, concentration, correlation heatmap, provisional VaR/ES, fixed stress scenarios and Fama-French factor exposure, one selector across every portfolio, refreshed on a schedule. Also refreshes the risk numbers the other portfolio-risk skills read. Triggers on risk dashboard, portfolio dashboard, refresh my risk, update the risk numbers, show my books, VaR dashboard."
---

# Risk dashboard

The user's Dashboard (the page they see when they open the app), made into a risk page for their books. The numbers come from one script, `refresh.py`, that reads the user's positions (`.agents/user/profile/positions.json`) and writes JSON; the page only draws that JSON. The other skills in this plugin read the same JSON, so this is also how the risk numbers get refreshed.

Read `references/conventions.md` first: where positions live, their fields and the fixed parameters.

## When to use

- The user asks for a risk or portfolio dashboard, or to change the one they have.
- The user asks to refresh or recompute risk numbers, or another skill finds `dashboard/data/` missing or older than the last close.
- Not for one stock's chart or a one-off question about a number already in the JSON: answer from the JSON.

## Build

1. **Portfolios.** Read `.agents/user/profile/positions.json`. No portfolios yet: follow `.agents/skills/import-portfolio/SKILL.md` first (the user's file, or the examples). Never read the built-in holdings.
2. **Folder**, in this workspace, as `dashboard-page` lays it out (read `.agents/skills/dashboard-page/SKILL.md` before writing the page):
   - `dashboard/refresh.py`, `dashboard/positions.py`, `dashboard/history.py`, `dashboard/quantkit.py`, `dashboard/ledger.py` and `dashboard/limits.py`: copy all six from this skill's `scripts/` unchanged (`positions.py`, `history.py` and `limits.py` are the schemas the server checks saves with; `quantkit.py` holds the analysis functions the other skills call; `ledger.py` turns fills into positions and P&L).
   - `dashboard/kit.js`: copy `.agents/skills/dashboard-page/references/kit.js`.
   - `dashboard/index.html`: copy `assets/index.html` from this skill, then adapt it to what the user asked.
3. **Run it** with ExecuteCode, not Bash (Bash cannot import the data tools):

   ```python
   import runpy; runpy.run_path("dashboard/refresh.py", run_name="__main__")
   ```

   A validation error lists every bad position: fix it through import-portfolio with the user. Don't edit `refresh.py` to get past it. If code cannot read `.agents/user/profile/` (the file mount is not served on this computer), Read `positions.json` with the Read tool, write it to `dashboard/positions.json`, and run again; the scheduled run does the same.
4. **Check** with Playwright against `python -m http.server` in `dashboard/`: no script errors, `data/risk.json` loads, the selector lists every portfolio plus Total.
5. **Hand over.** Tell the user to open `dashboard/index.html` in the file panel and click the house icon, unless it is already their Dashboard.
6. **Offer the schedule** (confirm first), following `.agents/user/automations/README.md`: `"cron_expression": "30 8,16 * * 1-5"`, `"timezone": "America/New_York"`, `"thread": "persistent"`, `"delivery": []`, instruction "Run dashboard/refresh.py with ExecuteCode. Reply with one line: done, or what failed." Say a run is missed while the computer is off.

## What the page shows

One section per panel, all from `data/risk.json` (`books.<name>` for each portfolio, `books.total` for all):

| Panel | Field |
|---|---|
| Header: prices as of, positions, market value | `summary.prices_as_of`, `summary.n_positions`, `summary.market_value` |
| Exposure: gross, net, long, short, beta-adjusted | `summary.*_exposure`, `summary.beta_adjusted_exposure` |
| Daily P&L | `summary.pnl_1d` (incomplete when `summary.pnl_1d_complete` is false) |
| Concentration: top-5 weight, effective N, by strategy and theme | `summary.top5_weight`, `summary.effective_n`, `by_strategy`, `by_theme` |
| Holdings | `holdings[]`: key, type, quantity, price and its source, exposure, weight, P&L, beta, delta |
| Option Greeks | `greeks`, and per option `delta`, `gamma`, `vega`, `theta`, `iv`, `iv_source` |
| Correlation heatmap | `correlation.symbols`, `correlation.matrix` (the 15 price series with the most exposure; an option counts under its underlying, a proxied line under its proxy) |
| VaR / ES, labelled 暫定 / provisional | `var.value`, `var.es`, `var.observations`, `var.method` |
| Stress scenarios, labelled provisional | `stress[]`: name, `pnl`, `worst_positions`, `beta_proxied`, `excluded` |
| Factor exposure | `factors`: Fama-French 5 + momentum `betas`, `dollar_exposure`, `t_stats`, `r2`, `alpha_annual`, `start`/`end` (null when the factor library was unreachable) |
| Data gaps | `gaps[]` |

Keep every number from the JSON; the page computes nothing but formatting and colour. The portfolio selector switches every panel at once. Every panel carries `<la-updated src="data/risk.json" due="30 8,16 * * 1-5" timezone="America/New_York">`.

## Changing it

- New panel: add the figure to `compute_portfolio` in `refresh.py` as a pure function with a test-sized input, then draw it. Keep `dashboard/refresh.py` and this skill's script the same file unless the user wants a local variant, and say which.
- Different VaR parameters or scenarios: change `PARAMS` / `SCENARIOS` only when the user asks, and note it in the page's footer; the methodology is not agreed yet.
- Keep `dashboard/` small (the copy holds at most 200 files and 25 MB): `risk.json` plus the per-portfolio files is enough.

## Files this writes

`dashboard/data/<portfolio>.json`, `total.json` and `risk.json`, each with `as_of`. `sod-eod-review`, `scenario-regime`, `portfolio-construction` and `performance-attribution` read them.
