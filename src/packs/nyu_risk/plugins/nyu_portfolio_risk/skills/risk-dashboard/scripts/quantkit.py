"""The analysis functions every risk skill calls, so one question gets one answer.

Construction (Black-Litterman, HRP, minimum CVaR), regimes (volatility bands,
HMM, GARCH), performance and attribution (on recorded or replayed P&L) and
factor exposure, on top of ``refresh.py``'s data and pricing. Import it from
the dashboard folder::

    import sys; sys.path.insert(0, "dashboard")
    import quantkit as qk

Each function takes plain pandas objects and returns plain dicts or frames,
with its defaults written in its signature. The packages it uses are in the
sandbox image; a missing one raises ImportError naming it.
"""

from __future__ import annotations

import math
import sys
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

import history  # noqa: E402
import limits  # noqa: E402
import refresh  # noqa: E402

# Re-exported: the data and pricing every skill shares.
fetch_history = refresh.fetch_history
fetch_french_factors = refresh.fetch_french_factors
factor_regression = refresh.factor_regression
regression_beta = refresh.regression_beta
bs_price = refresh.bs_price
load_book = refresh.load_book
find_positions_file = refresh.find_positions_file
SCENARIOS = refresh.SCENARIOS
load_trades = history.load_trades
load_pnl = history.load_pnl

TRADING_DAYS = 252


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


def closes(symbols: list[str], start: str, end: str | None = None) -> pd.DataFrame:
    """Daily closes, one column per symbol that has data, rows with every column."""
    end = end or (pd.Timestamp.today() + pd.Timedelta(days=1)).date().isoformat()
    got = fetch_history(list(symbols), start, end, tools_first=False)
    return pd.DataFrame(got).sort_index().ffill(limit=5)


def returns(prices: pd.DataFrame, min_days: int = 400) -> pd.DataFrame:
    """Daily simple returns of the columns with at least ``min_days`` prices."""
    keep = prices.dropna(axis=1, thresh=min_days)
    return keep.pct_change().dropna(how="all").dropna()


def economic_calendar(
    start: str, end: str, country: str = "US", impact: tuple[str, ...] = ("High",)
) -> pd.DataFrame:
    """Economic events (Fed, CPI, payrolls...) from the platform's macro data
    tool, as a frame of date, event, actual, estimate, previous. Works inside
    an ExecuteCode run, where the data tools are connected."""
    import importlib

    # By name: the sandbox's generated wrapper package, not the server's src/tools.
    macro = importlib.import_module("tools.macro")

    reply = macro.get_economic_calendar(from_date=start, to_date=end) or {}
    if reply.get("error"):
        raise RuntimeError(
            f"economic calendar: {reply.get('error')}: {reply.get('detail')}"
        )
    rows = [
        e
        for e in reply.get("data") or []
        if (not country or e.get("country") == country)
        and (not impact or e.get("impact") in impact)
    ]
    cols = ["date", "event", "impact", "actual", "estimate", "previous", "unit"]
    return pd.DataFrame(rows, columns=cols)


def fred(series: list[str], start: str, api_key: str | None = None) -> pd.DataFrame:
    """FRED series through its API, which needs a key (free at fred.stlouisfed.org;
    ``FRED_API_KEY`` in the environment or the vault). Without one, use the
    macro data tool (``tools.macro.get_economic_indicator``,
    ``get_treasury_rates``): FRED refuses automated downloads of its CSVs."""
    import json
    import os
    import urllib.parse
    import urllib.request

    key = api_key or os.environ.get("FRED_API_KEY")
    if not key:
        raise RuntimeError(
            "FRED needs FRED_API_KEY; use tools.macro for rates and indicators"
        )
    out = {}
    for sid in series:
        q = urllib.parse.urlencode(
            {
                "series_id": sid,
                "api_key": key,
                "file_type": "json",
                "observation_start": start,
            }
        )
        with urllib.request.urlopen(
            f"https://api.stlouisfed.org/fred/series/observations?{q}", timeout=30
        ) as r:
            obs = json.load(r)["observations"]
        out[sid] = pd.Series(
            {
                pd.Timestamp(o["date"]): float(o["value"])
                for o in obs
                if o["value"] not in (".", "")
            }
        )
    return pd.DataFrame(out).sort_index()


# ---------------------------------------------------------------------------
# Portfolio metrics
# ---------------------------------------------------------------------------


def weight_metrics(
    weights: pd.Series,
    rets: pd.DataFrame,
    benchmark: pd.Series | None = None,
    current: pd.Series | None = None,
    rf: float = 0.0,
) -> dict[str, float]:
    """Annualised return, volatility and Sharpe, 99% 1-day historical VaR (as a
    share of the book), top-5 weight, effective N, beta and one-way turnover."""
    w = weights.reindex(rets.columns).fillna(0.0)
    port = rets @ w
    out = {
        "ann_return": float(port.mean() * TRADING_DAYS),
        "ann_vol": float(port.std() * math.sqrt(TRADING_DAYS)),
        "sharpe": float(
            (port.mean() * TRADING_DAYS - rf) / (port.std() * math.sqrt(TRADING_DAYS))
        )
        if port.std() > 0
        else float("nan"),
        "var99_1d": float(-np.quantile(port, 0.01)),
        "top5_weight": float(w.abs().nlargest(5).sum()),
        "effective_n": float(1 / (w**2).sum()) if (w**2).sum() > 0 else float("nan"),
    }
    if benchmark is not None:
        b = benchmark.reindex(port.index)
        out["beta"] = float(np.cov(port, b)[0, 1] / b.var())
    if current is not None:
        out["turnover"] = float(
            (w - current.reindex(rets.columns).fillna(0.0)).abs().sum() / 2
        )
    return out


def compare(
    weights: dict[str, pd.Series],
    rets: pd.DataFrame,
    benchmark: pd.Series,
    current: pd.Series,
    rf: float = 0.0,
) -> pd.DataFrame:
    """One row a method (``current`` first), the ``weight_metrics`` columns."""
    rows = {"current": weight_metrics(current, rets, benchmark, current, rf)}
    for name, w in weights.items():
        rows[name] = weight_metrics(w, rets, benchmark, current, rf)
    return pd.DataFrame(rows).T


def largest_changes(
    weights: pd.Series, current: pd.Series, n: int = 10
) -> pd.DataFrame:
    df = pd.DataFrame({"current": current, "proposed": weights}).fillna(0.0)
    df["change"] = df["proposed"] - df["current"]
    return df.reindex(df["change"].abs().sort_values(ascending=False).index).head(n)


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------


def _theme_caps(
    themes: dict[str, str], cap: float
) -> tuple[dict[str, str], dict[str, float], dict[str, float]]:
    groups = sorted(set(themes.values()))
    return themes, {g: 0.0 for g in groups}, {g: cap for g in groups}


def black_litterman(
    prices: pd.DataFrame,
    market_caps: dict[str, float],
    views: dict[str, float] | None = None,
    confidences: list[float] | None = None,
    *,
    themes: dict[str, str] | None = None,
    theme_cap: float = 0.30,
    bounds: tuple[float, float] = (0.0, 0.10),
    risk_aversion: float = 2.5,
    tau: float = 0.05,
    rf: float = 0.0,
    loosen: bool = True,
) -> dict[str, Any]:
    """Black-Litterman posterior (market-implied prior from ``market_caps``,
    absolute views with Idzorek confidences), then max Sharpe under the bounds
    and theme caps. Ledoit-Wolf covariance. If the solver fails, retries once
    with bounds and caps loosened by 5 points and says so in ``note``; with
    ``loosen=False`` it raises instead, so the caps are never broken."""
    from pypfopt import EfficientFrontier, black_litterman as bl_mod, risk_models
    from pypfopt.black_litterman import BlackLittermanModel

    cov = risk_models.CovarianceShrinkage(prices, frequency=TRADING_DAYS).ledoit_wolf()
    prior = bl_mod.market_implied_prior_returns(market_caps, risk_aversion, cov)
    if views:
        model = BlackLittermanModel(
            cov,
            pi=prior,
            absolute_views=views,
            omega="idzorek",
            view_confidences=confidences or [0.5] * len(views),
            tau=tau,
        )
        mu, sigma = model.bl_returns(), model.bl_cov()
    else:
        mu, sigma = prior, cov

    def solve(lo_hi, cap):
        ef = EfficientFrontier(mu, sigma, weight_bounds=lo_hi)
        if themes:
            ef.add_sector_constraints(
                *_theme_caps({k: themes.get(k, "other") for k in prices.columns}, cap)
            )
        return pd.Series(ef.max_sharpe(risk_free_rate=rf))

    note = "max Sharpe"
    try:
        w = solve(bounds, theme_cap)
    except Exception as e:  # noqa: BLE001 - one retry, said aloud
        if not loosen:
            raise ValueError(
                f"Black-Litterman found no portfolio within {bounds[1]:.0%} a name"
                f" and {theme_cap:.0%} a theme ({type(e).__name__})"
            ) from None
        w = solve((bounds[0], bounds[1] + 0.05), theme_cap + 0.05)
        note = f"retried with bounds and theme caps +5 points after {type(e).__name__}"
    return {"weights": w[w.abs() > 1e-6], "expected_returns": mu, "note": note}


def hrp(
    rets: pd.DataFrame,
    linkage: str = "ward",
    *,
    max_weight: float | None = None,
    themes: dict[str, str] | None = None,
    theme_cap: float | None = None,
) -> pd.Series:
    """Hierarchical risk parity (riskfolio; pearson codependence, variance as
    the risk measure). Ignores expected returns. With ``max_weight`` or
    ``theme_cap``, the weights are capped afterwards (``cap_weights``)."""
    import riskfolio as rp

    port = rp.HCPortfolio(returns=rets)
    w = port.optimization(
        model="HRP", codependence="pearson", rm="MV", linkage=linkage
    )["weights"]
    if max_weight is not None or theme_cap is not None:
        w = cap_weights(w, max_weight or 1.0, themes, theme_cap)
    return w[w.abs() > 1e-6]


def cap_weights(
    w: pd.Series,
    max_weight: float,
    themes: dict[str, str] | None = None,
    theme_cap: float | None = None,
    iters: int = 200,
) -> pd.Series:
    """Long-only weights summing to 1, capped at ``max_weight`` a name and
    ``theme_cap`` a theme: what a cap cuts goes to the names still under
    theirs, in proportion. Raises ``ValueError`` when the caps cannot hold
    (too few names or themes to reach 100%)."""
    w = w.clip(lower=0.0)
    w = w / w.sum()
    themes = {k: (themes or {}).get(k, "other") for k in w.index}
    groups = pd.Series(themes)
    if max_weight * len(w) < 1 - 1e-9:
        raise ValueError(f"{len(w)} names can't reach 100% at {max_weight:.0%} each")
    if theme_cap is not None:
        room = sum(min(theme_cap, max_weight * (groups == g).sum()) for g in set(themes.values()))
        if room < 1 - 1e-9:
            raise ValueError(f"the themes can't reach 100% at {theme_cap:.0%} each")
    for _ in range(iters):
        name_cap = pd.Series(max_weight, index=w.index)
        if theme_cap is not None:
            tot = w.groupby(groups).sum()
            for g, t in tot.items():
                if t > theme_cap + 1e-12:
                    scale = theme_cap / t
                    idx = groups[groups == g].index
                    name_cap[idx] = np.minimum(name_cap[idx], w[idx] * scale)
        over = w > name_cap + 1e-12
        if not over.any():
            break
        excess = (w[over] - name_cap[over]).sum()
        w[over] = name_cap[over]
        free = ~over & (w < name_cap - 1e-12)
        if theme_cap is not None:
            tot = w.groupby(groups).sum()
            full = set(tot[tot >= theme_cap - 1e-12].index)
            free &= ~groups.isin(full)
        if not free.any() or w[free].sum() <= 0:
            raise ValueError("the caps can't hold: nothing left to take the excess")
        w[free] += excess * w[free] / w[free].sum()
    return w


def min_cvar(
    rets: pd.DataFrame,
    *,
    themes: dict[str, str] | None = None,
    theme_cap: float = 0.30,
    max_weight: float = 0.10,
    alpha: float = 0.01,
    rf: float = 0.0,
) -> pd.Series:
    """Minimum historical CVaR at ``alpha`` (0.01 = 99%), long only, with a cap
    per name and per theme (riskfolio, solved by cvxpy)."""
    import riskfolio as rp

    port = rp.Portfolio(returns=rets)
    port.assets_stats(method_mu="hist", method_cov="ledoit")
    port.alpha = alpha
    blank = {"Type Relative": "", "Relative Set": "", "Relative": "", "Factor": ""}
    cons = [
        {
            "Disabled": False,
            "Type": "All Assets",
            "Set": "",
            "Position": "",
            "Sign": "<=",
            "Weight": max_weight,
            **blank,
        }
    ]
    classes = pd.DataFrame(
        {
            "Assets": list(rets.columns),
            "Theme": [(themes or {}).get(a, "other") for a in rets.columns],
        }
    )
    if themes:
        for t in sorted(set(classes["Theme"])):
            cons.append(
                {
                    "Disabled": False,
                    "Type": "Classes",
                    "Set": "Theme",
                    "Position": t,
                    "Sign": "<=",
                    "Weight": theme_cap,
                    **blank,
                }
            )
    A, B = rp.assets_constraints(pd.DataFrame(cons), classes)
    port.ainequality, port.binequality = A, B
    w = port.optimization(
        model="Classic", rm="CVaR", obj="MinRisk", rf=rf / TRADING_DAYS, l=0, hist=True
    )
    if w is None:
        raise RuntimeError("min CVaR: the solver found no portfolio under these caps")
    w = w["weights"]
    return w[w.abs() > 1e-6]


# ---------------------------------------------------------------------------
# Regimes
# ---------------------------------------------------------------------------


def vol_regime(spy_returns: pd.Series, window: int = 21) -> dict[str, Any]:
    """21-day realised volatility, annualised, in bands: low < 12%, normal to
    20%, high to 30%, crisis above; its percentile and the date it entered the band."""
    vol = (spy_returns.rolling(window).std() * math.sqrt(TRADING_DAYS)).dropna()

    def band(v):
        return (
            "low"
            if v < 0.12
            else "normal"
            if v < 0.20
            else "high"
            if v < 0.30
            else "crisis"
        )

    bands = vol.map(band)
    now = bands.iloc[-1]
    changed = bands[bands != now]
    since = (
        (
            bands.index[bands.index > changed.index[-1]][0]
            if len(changed)
            else bands.index[0]
        )
        .date()
        .isoformat()
    )
    return {
        "vol": float(vol.iloc[-1]),
        "band": now,
        "percentile": float((vol < vol.iloc[-1]).mean()),
        "since": since,
    }


def hmm_regime(
    spy_returns: pd.Series, window: int = 21, seed: int = 7
) -> dict[str, Any]:
    """Two-state Gaussian HMM on daily return and 21-day vol (hmmlearn; else
    statsmodels' Markov switching on returns). States named by mean vol."""
    vol = spy_returns.rolling(window).std() * math.sqrt(TRADING_DAYS)
    X = pd.concat([spy_returns, vol], axis=1).dropna()
    try:
        from hmmlearn.hmm import GaussianHMM

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            m = GaussianHMM(
                n_components=2, covariance_type="full", n_iter=200, random_state=seed
            ).fit(X.values)
        states = m.predict(X.values)
        prob = m.predict_proba(X.values)[-1]
        calm = int(np.argmin(m.means_[:, 1]))
        method = "hmmlearn GaussianHMM"
    except ImportError:
        from statsmodels.tsa.regime_switching.markov_regression import MarkovRegression

        res = MarkovRegression(X.iloc[:, 0], k_regimes=2, switching_variance=True).fit(
            disp=False
        )
        probs = res.smoothed_marginal_probabilities.values
        states = probs.argmax(axis=1)
        prob = probs[-1]
        calm = int(np.argmin([X.iloc[:, 1][states == k].mean() for k in (0, 1)]))
        method = "statsmodels MarkovRegression"
    s = pd.Series(states, index=X.index)
    runs = s.groupby((s != s.shift()).cumsum()).agg(["first", "size"])
    name = {calm: "calm", 1 - calm: "stressed"}
    return {
        "method": method,
        "state": name[int(states[-1])],
        "probability": float(prob[int(states[-1])]),
        "avg_days": {
            name[int(k)]: float(v)
            for k, v in runs.groupby("first")["size"].mean().items()
        },
        "states": s.map(name),
    }


def garch_vol(rets: pd.Series) -> dict[str, float]:
    """GARCH(1,1) with t errors (arch): next-day volatility, annualised, and persistence."""
    from arch import arch_model

    res = arch_model(rets.dropna() * 100, vol="GARCH", p=1, q=1, dist="t").fit(
        disp="off"
    )
    var = float(res.forecast(horizon=1).variance.values[-1, 0])
    return {
        "next_day_vol_annual": math.sqrt(var) * math.sqrt(TRADING_DAYS) / 100,
        "persistence": float(res.params["alpha[1]"] + res.params["beta[1]"]),
    }


# ---------------------------------------------------------------------------
# Performance and attribution
# ---------------------------------------------------------------------------


def pnl_frame(book: history.PnlBook) -> pd.DataFrame:
    """A recorded P&L book as a frame: one column a strategy, ``pnl`` (their
    sum), ``gross`` and ``ret`` (P&L over the previous day's gross)."""
    df = pd.DataFrame(
        [[d, g, *v] for d, g, v in book.rows],
        columns=["date", "gross", *book.strategies],
    )
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date")
    df["pnl"] = df[list(book.strategies)].sum(axis=1, min_count=1)
    prev = df["gross"].shift(1)
    df["ret"] = (df["pnl"] / prev).where(prev > 0)
    return df


def performance(
    ret: pd.Series, benchmark: pd.Series | None = None, rf: float = 0.0
) -> dict[str, Any]:
    """quantstats on a daily return series: CAGR, vol, Sharpe, Sortino, max
    drawdown, hit rate, payoff, profit factor, alpha and beta, the five worst
    drawdowns. ``rf`` is annual (0.04 = 4%): quantstats turns it into a daily
    rate itself, so it is passed as it is, with the periods a year."""
    import quantstats as qs

    ret = ret.dropna()
    dd = qs.stats.drawdown_details(qs.stats.to_drawdown_series(ret))
    worst = (
        dd.sort_values("max drawdown").head(5)[
            ["start", "valley", "end", "max drawdown", "days"]
        ]
        if len(dd)
        else pd.DataFrame()
    )
    out = {
        "days": int(len(ret)),
        "cagr": float(qs.stats.cagr(ret)),
        "volatility": float(qs.stats.volatility(ret)),
        "sharpe": float(qs.stats.sharpe(ret, rf=rf, periods=TRADING_DAYS)),
        "sortino": float(qs.stats.sortino(ret, rf=rf, periods=TRADING_DAYS)),
        "rf": rf,
        "max_drawdown": float(qs.stats.max_drawdown(ret)),
        "win_rate": float(qs.stats.win_rate(ret)),
        "payoff_ratio": float(qs.stats.payoff_ratio(ret)),
        "profit_factor": float(qs.stats.profit_factor(ret)),
        "worst_drawdowns": worst.astype(str).to_dict("records"),
    }
    if benchmark is not None:
        g = qs.stats.greeks(ret, benchmark.reindex(ret.index).fillna(0.0))
        out.update(alpha=float(g["alpha"]), beta=float(g["beta"]))
    return out


def risk_free_rate(lookback_days: int = 14) -> tuple[float, str]:
    """The latest 13-week T-bill yield (Yahoo ``^IRX``) as an annual decimal,
    and its date. Raises ``LookupError`` when there is none, so a caller never
    takes 0% for a rate it could not read."""
    start = (pd.Timestamp.today() - pd.Timedelta(days=lookback_days)).date().isoformat()
    try:
        s = closes(["^IRX"], start)["^IRX"].dropna()
    except Exception as e:  # noqa: BLE001
        raise LookupError(f"^IRX could not be read: {e}") from None
    if s.empty or not math.isfinite(float(s.iloc[-1])):
        raise LookupError(f"no ^IRX close since {start}")
    return float(s.iloc[-1]) / 100.0, s.index[-1].date().isoformat()


def beta_split(
    pnl: pd.DataFrame, gross: pd.Series, benchmark: pd.Series
) -> pd.DataFrame:
    """Each column of daily dollar P&L split into benchmark beta and residual:
    regress the P&L on the benchmark's return times the previous day's gross.
    Columns: pnl, beta_pnl, residual, residual_t, beta, pnl_per_risk (total P&L
    over daily P&L volatility)."""
    x = (benchmark.reindex(pnl.index) * gross.shift(1)).fillna(0.0)
    rows = {}
    for col in pnl.columns:
        y = pnl[col].fillna(0.0)
        b = float((x * y).sum() / (x * x).sum()) if (x * x).sum() > 0 else 0.0
        beta_pnl = b * x
        resid = y - beta_pnl
        se = (
            resid.std(ddof=1) / math.sqrt(len(resid))
            if len(resid) > 1
            else float("nan")
        )
        rows[col] = {
            "pnl": float(y.sum()),
            "beta_pnl": float(beta_pnl.sum()),
            "residual": float(resid.sum()),
            "residual_t": float(resid.mean() / se) if se and se > 0 else float("nan"),
            "beta": b,
            "pnl_per_risk": float(y.sum() / y.std()) if y.std() > 0 else float("nan"),
        }
    return pd.DataFrame(rows).T


def risk_contribution(pnl: pd.DataFrame, confidence: float = 0.99) -> dict[str, Any]:
    """How much of a fund's tail each book carries: one column of daily dollar
    P&L a book, summed into the fund. Euler allocation of historical ES: a
    book's component ES is minus its mean P&L on the fund's tail days (at or
    below the fund's VaR), so the components add up to the fund's ES.

    Returns {fund: {var, es, observations, tail_days}, books: {name:
    {standalone_var, standalone_es, component_es, share_of_es, volatility}},
    diversification}; losses positive, USD. ``diversification`` is the sum of
    standalone ES less the fund's: what holding the books together saves. At
    99% on two years the tail is five days or so: a coarse figure."""
    pnl = pnl.fillna(0.0)
    total = pnl.sum(axis=1)
    cut = float(np.quantile(total.values, 1 - confidence))
    tail = total <= cut
    fund_es = float(-total[tail].mean())
    books = {}
    for col in pnl.columns:
        x = pnl[col]
        q = float(np.quantile(x.values, 1 - confidence))
        comp = float(-x[tail].mean())
        books[col] = {
            "standalone_var": -q,
            "standalone_es": float(-x[x <= q].mean()),
            "component_es": comp,
            "share_of_es": comp / fund_es if fund_es else float("nan"),
            "volatility": float(x.std()),
        }
    return {
        "fund": {
            "var": -cut,
            "es": fund_es,
            "observations": int(len(total)),
            "tail_days": int(tail.sum()),
        },
        "books": books,
        "diversification": sum(b["standalone_es"] for b in books.values()) - fund_es,
    }


def allocation(rets: pd.DataFrame, gross: pd.Series | None = None) -> pd.DataFrame:
    """Capital across books from their recorded daily returns (P&L over the
    book's previous gross): the current share of gross when ``gross`` is given,
    inverse volatility, equal risk contribution (riskfolio, variance) and HRP.
    Weights sum to one per column. A comparison for the user to judge, not a
    recommendation: it ignores mandates, capacity and expected returns."""
    import riskfolio as rp

    rets = rets.dropna(how="all").fillna(0.0)
    out = pd.DataFrame(index=rets.columns)
    if gross is not None:
        out["current"] = gross.reindex(rets.columns) / gross.reindex(rets.columns).sum()
    inv = 1 / rets.std()
    out["inverse_vol"] = inv / inv.sum()
    port = rp.Portfolio(returns=rets)
    port.assets_stats(method_mu="hist", method_cov="ledoit")
    erc = port.rp_optimization(model="Classic", rm="MV", hist=True)
    if erc is not None:
        out["equal_risk"] = erc["weights"]
    if len(rets.columns) > 2:
        out["hrp"] = hrp(rets).reindex(rets.columns).fillna(0.0)
    return out


def holding_periods(trades: list[history.Trade]) -> pd.DataFrame:
    """Per portfolio and instrument: first trade, last trade, number of trades,
    net quantity, and whether it is closed (net zero), from ``trades.json``."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for t in trades:
        r = rows.setdefault(
            (t.portfolio, t.key),
            {
                "first": t.date,
                "last": t.date,
                "trades": 0,
                "net": 0.0,
                "strategy": t.strategy,
            },
        )
        r["last"] = t.date
        r["trades"] += 1
        r["net"] += t.quantity
    df = pd.DataFrame.from_dict(rows, orient="index")
    if df.empty:
        return df
    df.index.names = ["portfolio", "instrument"]
    df["closed"] = df["net"].abs() < 1e-9
    df["days"] = (pd.to_datetime(df["last"]) - pd.to_datetime(df["first"])).dt.days
    return df


def factor_exposure(ret: pd.Series, start: str | None = None) -> dict[str, Any] | None:
    """Fama-French five factors and momentum regressed on a daily return series."""
    start = start or ret.dropna().index[0].date().isoformat()
    factors = fetch_french_factors(start)
    if factors is None:
        raise RuntimeError("the Kenneth French data library could not be reached")
    return factor_regression(ret.dropna(), factors)


# ---------------------------------------------------------------------------
# Trade proposals
# ---------------------------------------------------------------------------


def trade_plan(
    prices: pd.Series,
    side: str,
    capital: float,
    *,
    risk_pct: float | None = None,
    stop_mult: float | None = None,
    window: int | None = None,
    max_weight: float | None = None,
    lot: int = 1,
    sizing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Size one trade so that hitting its stop loses ``risk_pct`` of ``capital``.

    The stop sits ``stop_mult`` daily standard deviations of the last
    ``window`` closes' returns away from the last close (below for a buy, above
    for a sell). Quantity is the risk budget over the stop distance, rounded
    down to ``lot``, then capped so the position is at most ``max_weight`` of
    ``capital``; ``capped`` says when the cap bound. A proposal's arithmetic,
    not an order.

    Defaults come from ``sizing`` (``check_limits``' ``limits.sizing`` for the
    book: the fund's numbers), else ``limits.effective()["sizing"]``; an
    argument given wins over both.
    """
    s = {**limits.effective()["sizing"], **(sizing or {})}
    risk_pct = s["risk_per_trade"] if risk_pct is None else risk_pct
    stop_mult = s["stop_vol_mult"] if stop_mult is None else stop_mult
    window = int(s["vol_window"] if window is None else window)
    max_weight = s["max_weight"] if max_weight is None else max_weight
    side = side.lower()
    if side not in ("buy", "sell"):
        raise ValueError("side is 'buy' or 'sell'")
    if capital <= 0:
        raise ValueError("capital must be positive")
    px = prices.dropna()
    if len(px) < window + 1:
        raise ValueError(f"need at least {window + 1} closes, got {len(px)}")
    entry = float(px.iloc[-1])
    daily_vol = float(px.pct_change().iloc[-window:].std())
    distance = stop_mult * daily_vol * entry
    if not distance > 0:
        raise ValueError("no price movement in the window; cannot set a stop")
    stop = entry - distance if side == "buy" else entry + distance
    budget = risk_pct * capital
    by_risk = int(budget / distance // lot * lot)
    by_cap = int(max_weight * capital / entry // lot * lot)
    qty = min(by_risk, by_cap)
    return {
        "side": side,
        "entry": round(entry, 4),
        "stop": round(stop, 4),
        "stop_pct": round(distance / entry, 4),
        "quantity": qty,
        "signed_quantity": qty if side == "buy" else -qty,
        "notional": round(qty * entry, 2),
        "weight": round(qty * entry / capital, 4),
        "risk_at_stop": round(qty * distance, 2),
        "risk_budget": round(budget, 2),
        "daily_vol": round(daily_vol, 5),
        "capped": by_cap < by_risk,
        "params": {
            "risk_pct": risk_pct,
            "stop_mult": stop_mult,
            "window": window,
            "max_weight": max_weight,
            "lot": lot,
            "as_of": px.index[-1].date().isoformat() if hasattr(px.index[-1], "date") else str(px.index[-1]),
        },
    }
