---
name: scenario-regime
description: "Scenario and regime analysis of the user's portfolios: the fixed historical and hypothetical stress scenarios, ad-hoc crisis windows the user asks about, correlation shifts in stress, and market regime detection by volatility threshold and hidden Markov model. Triggers on stress test, scenario analysis, what if rates rise, replay 2008, crisis scenario, regime, risk-on risk-off, volatility regime, correlation breakdown."
---

# Scenarios and regimes

How today's book would have done in named past crises and hypothetical shocks, and which market regime we are in now. The fixed scenarios are the ones every skill shares; anything else is labelled ad hoc.

Read `.agents/skills/risk-dashboard/references/conventions.md` first.

## Inputs

- `dashboard/data/<portfolio>.json` and `total.json` (`stress[]`, `holdings[]`, `correlation`). Refresh them first, as `risk-dashboard` says, when missing or older than the last close.
- For anything beyond the fixed results, import the same functions so the method matches:

```python
import runpy
from pathlib import Path
rf = runpy.run_path("dashboard/refresh.py")            # run_name is not __main__: nothing runs
books, expired = rf["load_book"](rf["find_positions_file"](Path(".")))  # {name: [Position]}
# rf["SCENARIOS"], rf["window_return"], rf["fetch_history"], rf["bs_price"], rf["regression_beta"]
```

## 1. Fixed scenarios

Report `stress[]` as written: name, P&L, P&L over gross, the five worst positions, and what was beta-proxied or excluded. Label them provisional (暫定). Do not change `SCENARIOS` here; that is a methodology change for the user to ask for in `risk-dashboard`.

## 2. Ad-hoc scenarios

When the user names a crisis or period (1987, LTCM 1998, dot-com, 2011 US downgrade, 2015 CNY devaluation, Volmageddon Feb 2018, SVB March 2023), you may find its dates yourself, from what you know or a web search; state the dates you used and their source, and label the result ad hoc.

- An equity shock, a parallel rates shock or a historical window: `run_scenario(portfolio, equity_shock_pct=..., rates_shock_bp=..., or start=..., end=..., label=...)` from the risk engine, which applies the fixed scenarios' method below. Use the code below only for what it does not take.
- Historical: `fetch_history` of every `price_symbol` over the window, `window_return` per position; a name with no data moves by its beta to SPY times SPY's move, listed as proxied. Options: revalue with `bs_price` at the moved spot and today's `iv`.
- Hypothetical: a shock the user states (oil +30%, USD +5%, credit spreads +150bp). Map it to a factor with a clear series (oil `CL=F`, dollar `UUP`, credit `HYG` vs `IEF`), regress each position's daily returns on that factor over the 2-year lookback, and apply beta × shock. Print the betas you used.
- Correlation shift: compare the correlation of the largest positions in the window with `correlation` in the JSON; name the pairs that moved more than 0.3.

## 3. Regime

In one `execute_code` call on SPY daily returns (10 years), with `dashboard/quantkit.py`: `qk.vol_regime(spy)`, `qk.hmm_regime(spy)` and, for the next day's volatility, `qk.garch_vol(spy)`. They implement:

- **Volatility threshold**: 21-day realized vol, annualised. Low under 12%, normal 12 to 20%, high 20 to 30%, crisis over 30%. Report the current reading, its percentile over 10 years, and the date it entered this band.
- **HMM**: `hmmlearn.hmm.GaussianHMM(n_components=2, covariance_type="full", n_iter=200, random_state=7)` on daily returns and 21-day vol. Name the states by their mean vol (calm / stressed), and report today's state, its probability, and the average length of each state. If hmmlearn is missing, use `statsmodels.tsa.regime_switching.markov_regression.MarkovRegression(returns, k_regimes=2, switching_variance=True)`.
- Per regime: the book's daily P&L volatility and its beta to SPY, from today's holdings replayed over the days in each state.

The two methods can disagree; say so rather than picking one. Regimes describe the past; never present the HMM state as a forecast.

## Write it

- Headline: the worst fixed scenario's P&L and what drives it.
- A table of scenarios: name, kind (fixed / ad hoc), P&L, % gross, worst position.
- Regime: one paragraph with both readings and what the book's risk looks like in each state.
- Two follow-ups: a hedge to look at with `portfolio-construction`, or a scenario to add to the fixed list.
- Save ad-hoc results to `scenarios/<YYYY-MM-DD>-<name>.json` with the dates, sources and betas used.
