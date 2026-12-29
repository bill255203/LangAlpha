---
name: performance-attribution
description: "Performance and attribution of the user's portfolios: return, Sharpe, Sortino, hit rate, payoff ratio and drawdowns with quantstats, dollar against risk-normalised P&L, and a split of P&L into benchmark beta and residual alpha, by position, strategy and theme. Triggers on performance, attribution, Sharpe ratio, Sortino, drawdown, hit rate, how did my book do, alpha vs beta, which strategy made money."
---

# Performance and attribution

How a book has done and where the money came from: market beta or what is left once beta is taken out.

Read `.agents/skills/risk-dashboard/references/conventions.md` first.

## Which P&L

Say in the first line which one you used.

1. **Recorded P&L**, when the user keeps it: `.agents/user/profile/pnl.json`, read with `history.load_pnl()` (conventions, "Trades and daily P&L"): per portfolio-day a gross exposure and a dollar P&L per strategy. Use it as written; daily return = the day's P&L over the previous day's gross. A P&L history the user attaches instead goes in through import-portfolio first. `trades.json` adds per-trade hit rate and holding periods (entry to exit per symbol).
2. **Replayed P&L** otherwise: today's holdings over the past year of daily returns, as `refresh.py` replays them for VaR (import it as `scenario-regime` shows; options revalued at today's IV). This is what the current book would have made, not what the PM made; it carries no trading. Label it "replayed, hypothetical".

## Compute, in one `execute_code` call

For a book with recorded P&L, or `"total"`, the risk engine's `get_performance(portfolio)` (or `rf=` to set the rate) returns the stats and the beta/residual split by strategy below in one call; quote it. For anything more (by position, per regime, factor regression on the P&L, holding periods), use `dashboard/quantkit.py`, so the figures match every other run:

```python
import sys; sys.path.insert(0, "dashboard")
import quantkit as qk
book = {b.name: b for b in qk.load_pnl()}["pm_equity"]
f = qk.pnl_frame(book)                              # strategy columns, pnl, gross, ret
spy = qk.closes(["SPY"], str(f.index[0].date()))["SPY"].pct_change()
stats = qk.performance(f["ret"], spy, rf=rf)        # quantstats: Sharpe, Sortino, drawdowns, hit rate, alpha, beta
split = qk.beta_split(f[list(book.strategies)], f["gross"], spy)   # beta P&L, residual, t-stat, P&L per risk
factors = qk.factor_exposure(f["ret"])              # Fama-French 5 + momentum betas, alpha, R²
periods = qk.holding_periods(qk.load_trades())      # entries, exits, closed positions
```

What each figure means and how to report it:

- Daily P&L in dollars, per position and for the book; daily return = P&L over the day's gross exposure (replayed: today's gross).
- Benchmark `SPY` from `fetch_history`; risk-free `rf, as_of = qk.risk_free_rate()` (latest `^IRX`, annual decimal); `get_performance` reads it itself when `rf` is left out. If it can't be read, ask for a rate; never use 0% silently.
- **quantstats** on the daily return series: `qs.stats.cagr`, `sharpe`, `sortino`, `volatility`, `max_drawdown`, `qs.stats.drawdown_details(qs.stats.to_drawdown_series(returns))` (the five worst: start, trough, recovery, depth, days), `win_rate`, `payoff_ratio`, `profit_factor`, `qs.stats.greeks(returns, benchmark)` for alpha and beta. Pass `rf` as the annual rate with `periods=252`; quantstats makes it daily itself.
- **Hit rate and payoff** per position and per strategy: share of days with positive P&L, and average win over average loss.
- **Factor exposure**: the Fama-French five factors and momentum (`qk.factor_exposure`); a factor with |t| over 2 explains part of the P&L, and the alpha left after them is the stricter measure of skill than alpha to SPY alone. The factor library lags about two months; say through which date.
- **Dollar vs risk-normalised**: each position's and strategy's total P&L, and the same divided by its average daily P&L volatility (P&L per unit of risk) and by its share of the book's VaR. A big dollar winner with a worse risk-normalised rank is the finding.
- **Beta / residual split**: replayed P&L: for each position, regress its daily return on SPY's over the period; beta P&L = beta × SPY return × exposure, residual = P&L − beta P&L; sum by strategy, by theme and for the book. Recorded P&L: regress each strategy's daily P&L on SPY's return times the book's previous-day gross; the fitted part is beta P&L. Report the residual's t-stat (mean over standard error); under 2 is indistinguishable from noise.
- **By PM and fund**, when portfolios carry `pm` and `fund`: the same table one level up.

Print only what the write-up needs.

## Write it

- Headline: the period's P&L, Sharpe, and how much of it was beta.
- Table 1, the book: return, volatility, Sharpe, Sortino, max drawdown and its dates, hit rate, payoff ratio, alpha, beta.
- Table 2, by strategy (or theme): dollar P&L, beta P&L, residual P&L, residual t-stat, P&L per unit of risk.
- The five worst drawdowns, one line each.
- Two follow-ups, tied to numbers ("Convexity strategy: +$120k but all beta; check whether the options add anything beyond SPY delta").
- Optionally a quantstats tearsheet: `qs.reports.html(returns, benchmark, output="attribution/<portfolio>-tearsheet.html")`, offered, not by default.
- Save the figures to `attribution/<YYYY-MM-DD>-<portfolio>.json`.

No P&L history and fewer than 60 days of returns for the book: say attribution needs more history, and report what replay can show.
