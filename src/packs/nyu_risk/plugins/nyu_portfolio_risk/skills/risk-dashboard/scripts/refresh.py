"""Portfolio risk refresh: read the user's positions, price them, write the risk JSON.

The positions are ``.agents/user/profile/positions.json`` (the server's
database, shown as a file; ``positions.py`` beside this script is its schema).
Run with ExecuteCode, which can import the data tools (``tools.*``):

    import runpy; runpy.run_path("dashboard/refresh.py", run_name="__main__")

Outside the sandbox it falls back to the ``yfinance`` package:

    python refresh.py --positions path/to/positions.json --out path/to/dashboard/data

Writes ``<out>/<portfolio>.json`` for each portfolio, ``<out>/total.json`` for
all of them together, and ``<out>/risk.json`` (every portfolio and the total in
one file, which the dashboard page reads). Each carries ``as_of``.

Every risk figure here is PROVISIONAL (暫定): historical simulation, 99%,
1-day, two-year lookback, today's holdings replayed over past returns. The
parameters sit in ``PARAMS``; change them there, not in the skills.

The calculations are pure functions of the parsed positions and a
``MarketData`` object, so they can be tested without a network. Only the
``fetch_*`` functions touch one.
"""

from __future__ import annotations

import argparse
import importlib
import json
import math
import os
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# The positions schema sits beside this script, wherever it was copied.
sys.path.insert(
    0, str(Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd())
)
from positions import (  # noqa: E402
    NEEDS_PROXY_OR_MARK,  # noqa: F401  (the tests read it from here)
    PortfolioValidationError,
    Position,
    load_book,
)

# ---------------------------------------------------------------------------
# Fixed parameters. The skills quote these; change them here only.
# ---------------------------------------------------------------------------

PARAMS: dict[str, Any] = {
    "var_method": "historical simulation (full revaluation for options)",
    "confidence": 0.99,
    "horizon_days": 1,
    "lookback": "2y",
    "benchmark": "SPY",
    "rates_series": "^TNX",  # 10Y Treasury yield, in percent
    "risk_free_series": "^IRX",  # 13-week T-bill yield, in percent
    "min_history_days": 60,
    "correlation_max_symbols": 15,
    "label": "暫定 / provisional",
    "factor_model": "Fama-French 5 + momentum (daily, Kenneth French data library)",
}

#: Daily factor returns from the Kenneth French data library, in percent.
FRENCH_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/{}_CSV.zip"
FRENCH_FILES = ("F-F_Research_Data_5_Factors_2x3_daily", "F-F_Momentum_Factor_daily")
FACTORS = ("Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom")

#: The fixed stress scenarios every skill reads. Historical windows replay the
#: close-to-close move of each instrument; a hypothetical shock is applied
#: through beta (equity) or duration (rates).
SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "gfc_2008",
        "name": "2008 Lehman / GFC",
        "kind": "historical",
        "start": "2008-09-12",
        "end": "2008-11-20",
    },
    {
        "id": "covid_2020",
        "name": "2020 COVID crash",
        "kind": "historical",
        "start": "2020-02-19",
        "end": "2020-03-23",
    },
    {
        "id": "rates_2022",
        "name": "2022 rates selloff",
        "kind": "historical",
        "start": "2022-01-03",
        "end": "2022-06-16",
    },
    {
        "id": "rates_up_100bp",
        "name": "Rates +100bp (hypothetical)",
        "kind": "rates_shock",
        "shock_bp": 100,
    },
    {
        "id": "equity_down_20",
        "name": "Equities -20% (hypothetical)",
        "kind": "equity_shock",
        "shock": -0.20,
    },
]

#: Where the user's positions live: the server keeps them in its database
#: and shows them to the computer as this file.
POSITIONS_FILE = ".agents/user/profile/positions.json"


def find_positions_file(workspace: Path) -> Path:
    """``positions.json`` in the profile folder, or a copy beside this script
    where the file mount is not served (the skill writes one there)."""
    env = os.environ.get("NYU_POSITIONS_FILE")
    candidates = [Path(env)] if env else []
    candidates += [
        workspace / POSITIONS_FILE,
        workspace / "dashboard" / "positions.json",
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise PortfolioValidationError(
        [
            (
                "",
                "no positions: import a portfolio first (the import-portfolio skill); looked in "
                + ", ".join(str(c) for c in candidates),
            )
        ]
    )


# ---------------------------------------------------------------------------
# Pure calculations
# ---------------------------------------------------------------------------


def _norm_cdf(x):
    from scipy.special import ndtr

    return ndtr(x)


def _norm_pdf(x):
    return np.exp(-0.5 * np.square(x)) / math.sqrt(2 * math.pi)


def bs_price(spot, strike, t, r, sigma, right, q=0.0):
    """Black-Scholes price; ``spot`` may be an array (for revaluation)."""
    spot = np.asarray(spot, dtype=float)
    if t <= 0 or sigma <= 0:
        intrinsic = (
            np.maximum(spot - strike, 0.0)
            if right == "C"
            else np.maximum(strike - spot, 0.0)
        )
        return intrinsic
    vol_t = sigma * math.sqrt(t)
    d1 = (np.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / vol_t
    d2 = d1 - vol_t
    if right == "C":
        return spot * math.exp(-q * t) * _norm_cdf(d1) - strike * math.exp(
            -r * t
        ) * _norm_cdf(d2)
    return strike * math.exp(-r * t) * _norm_cdf(-d2) - spot * math.exp(
        -q * t
    ) * _norm_cdf(-d1)


def bs_greeks(
    spot: float,
    strike: float,
    t: float,
    r: float,
    sigma: float,
    right: str,
    q: float = 0.0,
) -> dict[str, float]:
    """Price and Greeks per one unit of the underlying.

    vega is per 1.00 of volatility, theta per year (both raw, as in the model);
    ``option_greeks`` scales them to per vol point and per day.
    """
    if t <= 0 or sigma <= 0:
        price = float(bs_price(spot, strike, t, r, sigma, right))
        itm = (spot > strike) if right == "C" else (spot < strike)
        delta = (1.0 if right == "C" else -1.0) if itm else 0.0
        return {"price": price, "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0}
    vol_t = sigma * math.sqrt(t)
    d1 = (math.log(spot / strike) + (r - q + 0.5 * sigma * sigma) * t) / vol_t
    d2 = d1 - vol_t
    nd1 = float(_norm_pdf(d1))
    disc_q, disc_r = math.exp(-q * t), math.exp(-r * t)
    gamma = disc_q * nd1 / (spot * vol_t)
    vega = spot * disc_q * nd1 * math.sqrt(t)
    if right == "C":
        delta = disc_q * float(_norm_cdf(d1))
        theta = (
            -spot * disc_q * nd1 * sigma / (2 * math.sqrt(t))
            - r * strike * disc_r * float(_norm_cdf(d2))
            + q * spot * disc_q * float(_norm_cdf(d1))
        )
    else:
        delta = -disc_q * float(_norm_cdf(-d1))
        theta = (
            -spot * disc_q * nd1 * sigma / (2 * math.sqrt(t))
            + r * strike * disc_r * float(_norm_cdf(-d2))
            - q * spot * disc_q * float(_norm_cdf(-d1))
        )
    price = float(bs_price(spot, strike, t, r, sigma, right, q))
    return {
        "price": price,
        "delta": delta,
        "gamma": gamma,
        "vega": vega,
        "theta": theta,
    }


def quantlib_greeks(
    spot: float,
    strike: float,
    t: float,
    r: float,
    sigma: float,
    right: str,
    q: float = 0.0,
    *,
    today: date | None = None,
) -> dict[str, float] | None:
    """The same European Black-Scholes figures from QuantLib, or None without it."""
    try:
        import QuantLib as ql
    except ImportError:
        return None
    if t <= 0 or sigma <= 0:
        return None
    today = today or date.today()
    ql_today = ql.Date(today.day, today.month, today.year)
    ql.Settings.instance().evaluationDate = ql_today
    days = max(1, round(t * 365))
    maturity = ql_today + days
    dc = ql.Actual365Fixed()
    payoff = ql.PlainVanillaPayoff(
        ql.Option.Call if right == "C" else ql.Option.Put, strike
    )
    option = ql.VanillaOption(payoff, ql.EuropeanExercise(maturity))
    process = ql.BlackScholesMertonProcess(
        ql.QuoteHandle(ql.SimpleQuote(spot)),
        ql.YieldTermStructureHandle(ql.FlatForward(ql_today, q, dc)),
        ql.YieldTermStructureHandle(ql.FlatForward(ql_today, r, dc)),
        ql.BlackVolTermStructureHandle(
            ql.BlackConstantVol(ql_today, ql.NullCalendar(), sigma, dc)
        ),
    )
    option.setPricingEngine(ql.AnalyticEuropeanEngine(process))
    return {
        "price": option.NPV(),
        "delta": option.delta(),
        "gamma": option.gamma(),
        "vega": option.vega(),
        "theta": option.theta(),
    }


def option_greeks(
    spot: float,
    strike: float,
    t: float,
    r: float,
    sigma: float,
    right: str,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Greeks for one contract unit, QuantLib when installed, else closed form.

    Returned vega is per vol point (0.01) and theta per calendar day.
    """
    g = quantlib_greeks(spot, strike, t, r, sigma, right, today=today)
    engine = "QuantLib AnalyticEuropean"
    if g is None:
        g = bs_greeks(spot, strike, t, r, sigma, right)
        engine = "closed-form Black-Scholes"
    return {
        "price": g["price"],
        "delta": g["delta"],
        "gamma": g["gamma"],
        "vega": g["vega"] / 100.0,
        "theta": g["theta"] / 365.0,
        "engine": engine,
    }


def implied_vol(
    price: float, spot: float, strike: float, t: float, r: float, right: str
) -> float | None:
    """The Black-Scholes volatility that reproduces *price*, or None when no
    volatility in (0.01%, 500%) does (a stale or sub-intrinsic print)."""
    from scipy.optimize import brentq

    if not price or price <= 0 or t <= 0 or spot <= 0:
        return None

    def gap(sigma: float) -> float:
        return float(bs_price(spot, strike, t, r, sigma, right)) - price

    lo, hi = 1e-4, 5.0
    if gap(lo) > 0 or gap(hi) < 0:
        return None
    return float(brentq(gap, lo, hi, xtol=1e-6))


def historical_var_es(pnl: np.ndarray, confidence: float = 0.99) -> tuple[float, float]:
    """Loss-positive VaR and expected shortfall from a P&L sample."""
    pnl = np.asarray(pnl, dtype=float)
    pnl = pnl[np.isfinite(pnl)]
    if pnl.size == 0:
        return float("nan"), float("nan")
    cutoff = np.quantile(pnl, 1.0 - confidence)
    var = -float(cutoff)
    tail = pnl[pnl <= cutoff]
    es = -float(tail.mean()) if tail.size else var
    return var, es


def concentration(exposures: dict[str, float]) -> dict[str, float]:
    """Top-5 share and effective N on absolute exposure."""
    gross = sum(abs(v) for v in exposures.values())
    if gross == 0:
        return {"top5_weight": float("nan"), "effective_n": float("nan")}
    weights = sorted((abs(v) / gross for v in exposures.values()), reverse=True)
    return {
        "top5_weight": float(sum(weights[:5])),
        "effective_n": float(1.0 / sum(w * w for w in weights)),
    }


def regression_beta(y: pd.Series, x: pd.Series) -> float | None:
    joined = pd.concat([y, x], axis=1).dropna()
    if len(joined) < 20:
        return None
    var = joined.iloc[:, 1].var()
    if not var or not np.isfinite(var):
        return None
    return float(joined.iloc[:, 0].cov(joined.iloc[:, 1]) / var)


def factor_regression(
    y: pd.Series, factors: pd.DataFrame, min_obs: int = 60
) -> dict[str, Any] | None:
    """OLS of daily returns on factor returns, with an intercept: betas,
    t-stats, R² and the annualised alpha. None with too few common days."""
    df = pd.concat([y.rename("_y"), factors], axis=1, join="inner").dropna()
    if len(df) < min_obs:
        return None
    X = np.column_stack([np.ones(len(df)), df[factors.columns].values])
    yv = df["_y"].values
    coef, *_ = np.linalg.lstsq(X, yv, rcond=None)
    resid = yv - X @ coef
    dof = max(len(df) - X.shape[1], 1)
    sigma2 = float(resid @ resid) / dof
    cov = sigma2 * np.linalg.pinv(X.T @ X)
    se = np.sqrt(np.clip(np.diag(cov), 0, None))
    tss = float(((yv - yv.mean()) ** 2).sum())
    names = list(factors.columns)
    return {
        "betas": {n: float(b) for n, b in zip(names, coef[1:])},
        "t_stats": {
            n: (float(b / e) if e > 0 else None)
            for n, b, e in zip(names, coef[1:], se[1:])
        },
        "alpha_annual": float(coef[0] * 252),
        "alpha_t": float(coef[0] / se[0]) if se[0] > 0 else None,
        "r2": (1 - float(resid @ resid) / tss) if tss > 0 else None,
        "observations": int(len(df)),
        "start": df.index[0].date().isoformat(),
        "end": df.index[-1].date().isoformat(),
    }


def parse_french_csv(text: str) -> pd.DataFrame:
    """The daily table of a Kenneth French CSV (``YYYYMMDD, v1, v2...`` under a
    header line), as decimals; the annual tables and notes around it are left out."""
    rows, columns = [], None
    for line in text.splitlines():
        cells = [c.strip() for c in line.split(",")]
        if columns is None:
            if len(cells) > 1 and cells[0] == "" and all(cells[1:]):
                columns = cells[1:]
            continue
        if len(cells) != len(columns) + 1 or not (
            len(cells[0]) == 8 and cells[0].isdigit()
        ):
            if rows:
                break
            continue
        rows.append([pd.Timestamp(cells[0])] + [float(c) / 100.0 for c in cells[1:]])
    frame = pd.DataFrame(rows, columns=["date", *(columns or [])]).set_index("date")
    return frame.rename(columns={"MOM": "Mom", "Mom   ": "Mom"})


def fetch_french_factors(start: str) -> pd.DataFrame | None:
    """Fama-French five factors and momentum, daily, from ``start``; None when
    the library cannot be reached (the refresh goes on without factors)."""
    import io
    import urllib.request
    import zipfile

    frames = []
    try:
        for name in FRENCH_FILES:
            req = urllib.request.Request(
                FRENCH_URL.format(name), headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                archive = zipfile.ZipFile(io.BytesIO(resp.read()))
            frames.append(
                parse_french_csv(archive.read(archive.namelist()[0]).decode("latin1"))
            )
    except Exception:  # noqa: BLE001 - factors are optional
        return None
    out = pd.concat(frames, axis=1, join="inner")
    keep = [c for c in FACTORS if c in out.columns]
    return out.loc[out.index >= pd.Timestamp(start), keep]


def empirical_duration(returns: pd.Series, yield_pct: pd.Series) -> float | None:
    """-d(return)/d(yield), with yield changes in decimal (1bp = 0.0001)."""
    dy = yield_pct.diff() / 100.0
    beta = regression_beta(returns, dy)
    return None if beta is None else -beta


def window_return(closes: pd.Series | None) -> float | None:
    """Close-to-close return across a scenario window."""
    if closes is None:
        return None
    s = closes.dropna()
    if len(s) < 2 or s.iloc[0] <= 0:
        return None
    return float(s.iloc[-1] / s.iloc[0] - 1.0)


def year_fraction(expiry: date, as_of: date) -> float:
    return max((expiry - as_of).days, 0) / 365.0


# ---------------------------------------------------------------------------
# Market data container and the portfolio computation
# ---------------------------------------------------------------------------


@dataclass
class OptionQuote:
    last: float | None = None
    bid: float | None = None
    ask: float | None = None
    change: float | None = None
    iv: float | None = None

    @property
    def mid(self) -> float | None:
        if self.bid and self.ask and self.ask >= self.bid > 0:
            return (self.bid + self.ask) / 2.0
        return self.last if self.last and self.last > 0 else None


@dataclass
class MarketData:
    """Everything the computation reads. Built by ``fetch_market_data`` or a test."""

    as_of: date
    #: Daily closes over the lookback, one column per symbol, in each
    #: symbol's own currency (FX pairs as ``EURUSD=X``).
    closes: pd.DataFrame
    #: Per historical scenario id: closes over its window.
    windows: dict[str, pd.DataFrame] = field(default_factory=dict)
    #: Option quotes keyed by ``Position.key``.
    options: dict[str, OptionQuote] = field(default_factory=dict)
    #: Annualised risk-free rate (decimal), or None when unavailable.
    risk_free: float | None = None
    #: Daily factor returns (decimal), one column per ``FACTORS`` name, or None.
    factors: pd.DataFrame | None = None
    #: Yahoo's sector of each untagged stock (an option's underlying), or
    #: None where Yahoo gives none (an ETF, a fund, an unknown symbol).
    sectors: dict[str, str | None] = field(default_factory=dict)


def _theme_key(theme: str) -> str:
    """Themes compare without case or extra spaces: "Tech" and " tech" are one."""
    return " ".join(theme.split()).casefold()


def _sector_symbol(p: Position) -> str | None:
    """The symbol whose sector a line takes: a stock's own, an option's
    underlying. Other instruments (ETFs, futures, cash) take none."""
    if p.instrument_type == "equity":
        return p.symbol.upper()
    if p.instrument_type == "option" and p.underlying:
        return p.underlying.upper()
    return None


def themes_of(positions: list[Position], md: MarketData) -> dict[str, tuple[str, str]]:
    """Each line's theme and where it came from, by key: the one written on the
    position ("manual"), else Yahoo's sector ("yahoo sector"). A line with
    neither is left out. Spellings that differ only in case or spacing are
    one theme, written as the first one seen."""
    spelled: dict[str, str] = {}
    out: dict[str, tuple[str, str]] = {}
    for p in positions:
        if p.theme.strip():
            theme, source = p.theme.strip(), "manual"
        else:
            sym = _sector_symbol(p)
            sector = md.sectors.get(sym) if sym else None
            if not sector:
                continue
            theme, source = sector, "yahoo sector"
        theme = spelled.setdefault(_theme_key(theme), theme)
        out[p.key] = (theme, source)
    return out


def _fx_symbol(currency: str) -> str:
    return f"{currency}USD=X"


def _usd_series(md: MarketData, symbol: str, currency: str) -> pd.Series | None:
    if symbol not in md.closes:
        return None
    s = md.closes[symbol]
    if currency == "USD":
        return s
    fx = md.closes.get(_fx_symbol(currency))
    if fx is None:
        return None
    return s * fx.ffill()


def _last_two(s: pd.Series) -> tuple[float | None, float | None]:
    s = s.dropna()
    if s.empty:
        return None, None
    last = float(s.iloc[-1])
    prev = float(s.iloc[-2]) if len(s) > 1 else None
    return last, prev


def compute_portfolio(
    name: str,
    positions: list[Position],
    md: MarketData,
    params: dict[str, Any] = PARAMS,
    scenarios: list[dict[str, Any]] = SCENARIOS,
    samples: dict[str, pd.Series] | None = None,
) -> dict[str, Any]:
    """Every figure the dashboard and the review skills read, for one book.
    ``samples``, when given, receives the book's daily P&L replay under its
    name: the sample VaR and ES are read from, for risk contribution."""
    bench_sym = params["benchmark"]
    conf = params["confidence"]
    min_hist = params["min_history_days"]
    gaps: list[dict[str, str]] = []
    r = md.risk_free
    if r is None:
        r = 0.0
        if any(p.instrument_type == "option" for p in positions):
            gaps.append(
                {
                    "symbol": params["risk_free_series"],
                    "issue": "risk-free rate unavailable; options priced with r = 0",
                }
            )

    bench = md.closes.get(bench_sym)
    bench_ret = bench.pct_change() if bench is not None else None
    rates = md.closes.get(params["rates_series"])

    holdings: list[dict[str, Any]] = []
    # Correlation is between price series, not positions: an option and its
    # underlying, or two books' lines on one name, are one series.
    series_returns: dict[str, pd.Series] = {}  # price symbol -> USD returns
    series_exposure: dict[str, float] = {}  # price symbol -> summed |exposure|
    exposure_by_key: dict[str, float] = {}
    pnl_vectors: list[pd.Series] = []
    option_book: list[
        tuple[Position, dict[str, Any], float, float]
    ] = []  # pos, greeks, spot, sigma

    themes = themes_of(positions, md)
    no_theme = sorted(
        {_sector_symbol(p) for p in positions if _sector_symbol(p) and p.key not in themes}
    )
    if no_theme:
        gaps.append(
            {
                "symbol": ", ".join(no_theme),
                "issue": "no theme written and no Yahoo sector found:"
                " left out of the sector (theme) limit; write a theme on the position",
            }
        )

    for p in positions:
        theme, theme_source = themes.get(p.key, ("", None))
        h: dict[str, Any] = {
            "key": p.key,
            "symbol": p.symbol,
            "instrument_type": p.instrument_type,
            "quantity": p.quantity,
            "multiplier": p.multiplier,
            "strategy": p.strategy,
            "theme": theme,
            "theme_source": theme_source,
            "currency": p.currency,
            "price": None,
            "price_source": None,
            "market_value": None,
            "exposure": None,
            "pnl_1d": None,
            "beta": None,
        }
        series = _usd_series(md, p.price_symbol, p.currency) if p.price_symbol else None
        returns = series.pct_change() if series is not None else None
        n_hist = int(returns.notna().sum()) if returns is not None else 0

        if p.instrument_type == "option":
            spot, spot_prev = _last_two(series) if series is not None else (None, None)
            quote = md.options.get(p.key)
            t = year_fraction(p.expiry, md.as_of)
            sigma, iv_source = None, None
            # The chain's own IV is only meaningful with a live two-sided
            # market; outside hours Yahoo reports bid = ask = 0 and a
            # placeholder IV, so imply it from the last trade instead.
            two_sided = bool(
                quote and quote.bid and quote.ask and quote.ask >= quote.bid > 0
            )
            if two_sided and quote.iv and 0.03 <= quote.iv <= 5.0:
                sigma, iv_source = quote.iv, "yfinance chain IV"
            elif (
                quote
                and quote.last
                and spot
                and (iv := implied_vol(quote.last, spot, p.strike, t, r, p.right))
                is not None
            ):
                sigma, iv_source = iv, "implied from last trade (yfinance)"
            elif returns is not None and n_hist >= min_hist:
                sigma, iv_source = (
                    float(returns.tail(252).std() * math.sqrt(252)),
                    "realized 1y (no IV quote)",
                )
                gaps.append(
                    {
                        "symbol": p.key,
                        "issue": "no implied vol quote; realized vol used for Greeks",
                    }
                )
            if spot is None or sigma is None:
                gaps.append(
                    {
                        "symbol": p.key,
                        "issue": "underlying price or volatility missing; excluded",
                    }
                )
                h["price_source"] = "missing"
                holdings.append(h)
                continue
            g = option_greeks(spot, p.strike, t, r, sigma, p.right, today=md.as_of)
            if p.mark_price is not None:
                price, src = p.mark_price, "mark_price"
            elif quote and quote.mid:
                price, src = quote.mid, "yfinance chain"
            else:
                price, src = g["price"], "model (Black-Scholes)"
            units = p.quantity * p.multiplier
            h.update(
                {
                    "price": price,
                    "price_source": src,
                    "underlying_price": spot,
                    "market_value": units * price,
                    "exposure": g["delta"] * spot * units,
                    "iv": sigma,
                    "iv_source": iv_source,
                    "greeks_engine": g["engine"],
                    "delta": g["delta"],
                    "gamma": g["gamma"],
                    "vega": g["vega"],
                    "theta": g["theta"],
                    "delta_dollars": g["delta"] * spot * units,
                    "gamma_dollars_1pct": g["gamma"] * spot * spot * 0.01 * units,
                    "vega_per_vol_pt": g["vega"] * units,
                    "theta_per_day": g["theta"] * units,
                    "strike": p.strike,
                    "expiry": p.expiry.isoformat(),
                    "right": p.right,
                    "underlying": p.underlying,
                }
            )
            if two_sided and quote.change is not None and src == "yfinance chain":
                h["pnl_1d"] = units * quote.change
            elif spot_prev is not None:
                prev_val = float(
                    bs_price(spot_prev, p.strike, t + 1 / 365, r, sigma, p.right)
                )
                h["pnl_1d"] = units * (g["price"] - prev_val)
            beta_u = (
                regression_beta(returns, bench_ret) if bench_ret is not None else None
            )
            h["beta"] = beta_u
            if returns is not None and n_hist >= min_hist:
                rets = returns.dropna()
                shocked = bs_price(
                    spot * (1 + rets.values), p.strike, t, r, sigma, p.right
                )
                pnl_vectors.append(
                    pd.Series(units * (shocked - g["price"]), index=rets.index)
                )
                series_returns[p.price_symbol] = returns
                series_exposure[p.price_symbol] = series_exposure.get(
                    p.price_symbol, 0.0
                ) + abs(h["exposure"])
            else:
                gaps.append(
                    {"symbol": p.key, "issue": "under minimum history; out of VaR"}
                )
            exposure_by_key[p.key] = h["exposure"]
            option_book.append((p, g, spot, sigma))
            holdings.append(h)
            continue

        # Linear instruments.
        last, prev = _last_two(series) if series is not None else (None, None)
        units = p.quantity * p.multiplier
        if p.mark_price is not None:
            fx_last = 1.0
            if p.currency != "USD":
                fx = md.closes.get(_fx_symbol(p.currency))
                fx_last = _last_two(fx)[0] if fx is not None else None
            if fx_last is None:
                gaps.append(
                    {"symbol": p.key, "issue": f"no {p.currency}/USD rate; excluded"}
                )
                holdings.append(h)
                continue
            price, src = p.mark_price * fx_last, "mark_price"
        elif last is not None:
            price, src = last, ("proxy " + p.proxy) if p.proxy else "yfinance"
        else:
            gaps.append(
                {
                    "symbol": p.key,
                    "issue": "no price from yfinance and no proxy/mark_price; excluded",
                }
            )
            h["price_source"] = "missing"
            holdings.append(h)
            continue
        notional = units * price
        h["price"], h["price_source"] = price, src
        # A future is margined (no value of its own, its notional is exposure);
        # cash is value with no market exposure.
        h["market_value"] = 0.0 if p.instrument_type == "future" else notional
        h["exposure"] = 0.0 if p.instrument_type == "cash" else notional
        if p.instrument_type == "future":
            h["notional"] = notional
        if returns is not None and prev is not None and last:
            h["pnl_1d"] = notional * (last / prev - 1.0)
        elif p.instrument_type == "cash":
            h["pnl_1d"] = 0.0
        if returns is not None and bench_ret is not None:
            h["beta"] = regression_beta(returns, bench_ret)
        if p.instrument_type == "cash":
            h["beta"] = 0.0
        if returns is not None and n_hist >= min_hist:
            series_returns[p.price_symbol] = returns
            series_exposure[p.price_symbol] = series_exposure.get(
                p.price_symbol, 0.0
            ) + abs(notional)
            pnl_vectors.append(notional * returns.dropna())
        elif p.instrument_type != "cash":
            gaps.append(
                {
                    "symbol": p.key,
                    "issue": "no return history (mark only or short history); out of VaR, correlation and stress",
                }
            )
        exposure_by_key[p.key] = h["exposure"]
        holdings.append(h)

    # Weights, exposure, concentration.
    priced = [h for h in holdings if h["exposure"] is not None]
    gross = sum(abs(h["exposure"]) for h in priced)
    net = sum(h["exposure"] for h in priced)
    for h in holdings:
        h["weight"] = (
            (h["exposure"] / gross) if (gross and h["exposure"] is not None) else None
        )
    conc = concentration({k: v for k, v in exposure_by_key.items() if v})
    pnl_known = [h["pnl_1d"] for h in holdings if h["pnl_1d"] is not None]
    beta_adj = sum(h["exposure"] * h["beta"] for h in priced if h["beta"] is not None)

    # VaR / ES on the aligned P&L sample.
    var = es = float("nan")
    n_obs = 0
    factor_exposure = None
    if pnl_vectors:
        sample = pd.concat(pnl_vectors, axis=1).fillna(0.0).sum(axis=1)
        n_obs = int(len(sample))
        var, es = historical_var_es(sample.values, conf)
        if samples is not None:
            samples[name] = sample
        gross_now = sum(
            abs(h["exposure"]) for h in holdings if h["exposure"] is not None
        )
        if md.factors is not None and gross_now:
            # Today's book replayed, as a return on today's gross.
            fit = factor_regression(sample / gross_now, md.factors)
            if fit:
                fit["dollar_exposure"] = {
                    k: b * gross_now for k, b in fit["betas"].items()
                }
                fit["model"] = params["factor_model"]
                factor_exposure = fit

    # Correlation over the largest positions.
    top = sorted(series_returns, key=lambda k: -series_exposure[k])
    top = top[: params["correlation_max_symbols"]]
    corr = {"symbols": top, "matrix": []}
    if len(top) >= 2:
        m = pd.DataFrame({k: series_returns[k] for k in top}).corr(min_periods=min_hist)
        corr["matrix"] = [
            [None if not np.isfinite(v) else round(float(v), 3) for v in row]
            for row in m.values
        ]

    stress = [
        _scenario(s, positions, holdings, md, option_book, bench_sym, rates, r)
        for s in scenarios
    ]

    def _group(field_name: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for h in priced:
            out[h[field_name] or "(none)"] = (
                out.get(h[field_name] or "(none)", 0.0) + h["exposure"]
            )
        return out

    greeks = {
        "delta_dollars": sum(h.get("delta_dollars", 0.0) for h in holdings),
        "gamma_dollars_1pct": sum(h.get("gamma_dollars_1pct", 0.0) for h in holdings),
        "vega_per_vol_pt": sum(h.get("vega_per_vol_pt", 0.0) for h in holdings),
        "theta_per_day": sum(h.get("theta_per_day", 0.0) for h in holdings),
    }
    mv = sum(h["market_value"] for h in holdings if h["market_value"] is not None)
    summary = {
        "prices_as_of": md.closes.index[-1].date().isoformat()
        if len(md.closes.index)
        else None,
        "n_positions": len(positions),
        "n_priced": len(priced),
        "market_value": mv,
        "gross_exposure": gross,
        "net_exposure": net,
        "long_exposure": sum(h["exposure"] for h in priced if h["exposure"] > 0),
        "short_exposure": sum(h["exposure"] for h in priced if h["exposure"] < 0),
        "pnl_1d": sum(pnl_known) if pnl_known else None,
        "pnl_1d_complete": len(pnl_known) == len(positions),
        "top5_weight": conc["top5_weight"],
        "effective_n": conc["effective_n"],
        "beta_adjusted_exposure": beta_adj,
        "beta_to_gross": (beta_adj / gross) if gross else None,
        f"var_{int(conf * 100)}_1d": var,
        f"es_{int(conf * 100)}_1d": es,
    }
    return _clean(
        {
            "portfolio": name,
            "base_currency": "USD",
            "provisional": True,
            "label": params["label"],
            "params": {
                k: params[k]
                for k in (
                    "var_method",
                    "confidence",
                    "horizon_days",
                    "lookback",
                    "benchmark",
                )
            },
            "summary": summary,
            "holdings": holdings,
            "by_strategy": _group("strategy"),
            "by_theme": _group("theme"),
            "greeks": greeks,
            "var": {
                "value": var,
                "es": es,
                "confidence": conf,
                "horizon_days": 1,
                "observations": n_obs,
                "method": params["var_method"],
                "label": params["label"],
            },
            "correlation": corr,
            "factors": factor_exposure,
            "stress": stress,
            "gaps": gaps,
        }
    )


def _scenario(
    s: dict[str, Any],
    positions: list[Position],
    holdings: list[dict[str, Any]],
    md: MarketData,
    option_book,
    bench_sym: str,
    rates: pd.Series | None,
    r: float,
) -> dict[str, Any]:
    """P&L of today's book under one fixed scenario."""
    by_key = {h["key"]: h for h in holdings}
    options = {p.key: (g, spot, sigma) for p, g, spot, sigma in option_book}
    window = md.windows.get(s["id"]) if s["kind"] == "historical" else None
    bench_move = None
    if s["kind"] == "historical" and window is not None:
        bench_move = window_return(window.get(bench_sym))
    total = 0.0
    proxied, excluded, rows = [], [], []
    for p in positions:
        h = by_key.get(p.key)
        if h is None or h["exposure"] is None or p.instrument_type == "cash":
            continue
        move, how = None, None
        if s["kind"] == "historical":
            sym = p.price_symbol
            if window is not None and sym:
                move = window_return(window.get(sym))
                how = "replayed"
            if move is None and bench_move is not None and h["beta"] is not None:
                move, how = h["beta"] * bench_move, "beta x " + bench_sym
                proxied.append(p.key)
        elif s["kind"] == "equity_shock":
            if h["beta"] is not None:
                move, how = h["beta"] * s["shock"], "beta x shock"
        elif s["kind"] == "rates_shock":
            dy = s["shock_bp"] / 10000.0
            if p.duration is not None:
                move, how = -p.duration * dy, "duration column"
            elif rates is not None and p.price_symbol and p.price_symbol in md.closes:
                series = _usd_series(md, p.price_symbol, p.currency)
                d = (
                    empirical_duration(series.pct_change(), rates)
                    if series is not None
                    else None
                )
                if d is not None:
                    move, how = -d * dy, "empirical rate beta vs 10Y"
        if move is None:
            excluded.append(p.key)
            continue
        if p.instrument_type == "option" and p.key in options:
            g, spot, sigma = options[p.key]
            t = year_fraction(p.expiry, md.as_of)
            new = float(bs_price(spot * (1 + move), p.strike, t, r, sigma, p.right))
            pnl = p.quantity * p.multiplier * (new - g["price"])
        else:
            pnl = h["exposure"] * move
        total += pnl
        rows.append({"key": p.key, "move": move, "pnl": pnl, "method": how})
    rows.sort(key=lambda x: x["pnl"])
    out = {k: v for k, v in s.items()}
    out.update(
        {
            "pnl": total,
            "worst_positions": rows[:5],
            "beta_proxied": proxied,
            "excluded": excluded,
        }
    )
    if bench_move is not None:
        out["benchmark_move"] = bench_move
    return out


def _clean(obj: Any) -> Any:
    """JSON-safe: NaN and inf become null, numpy scalars plain floats."""
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if not math.isfinite(f) else round(f, 6)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    return obj


# ---------------------------------------------------------------------------
# Fetching (network)
# ---------------------------------------------------------------------------


def _closes_from_bars(bars: list[dict]) -> pd.Series:
    s = pd.Series(
        {pd.Timestamp(str(b["date"])[:10]): b.get("close") for b in bars}, dtype=float
    )
    return s.sort_index()


def _sandbox_tools():
    """The computer's generated ``tools.yf_price`` wrapper module.

    Imported by name: ``tools`` here is the package the sandbox generates
    from the MCP servers, not the server's ``src/tools``, and this file sits
    in the server's tree only to ship with its skill.
    """
    return importlib.import_module("tools.yf_price")


def _history_tools(symbol: str, start: str, end: str) -> pd.Series | None:
    reply = _sandbox_tools().get_multiple_stocks_history([symbol], start=start, end=end)
    data = (reply or {}).get("data") or {}
    if len(data) != 1:
        return None
    entry = next(iter(data.values()))
    bars = entry.get("data") if isinstance(entry, dict) else None
    return _closes_from_bars(bars) if bars else None


def _history_yf(symbols: list[str], start: str, end: str) -> dict[str, pd.Series]:
    import yfinance as yf

    out: dict[str, pd.Series] = {}
    if not symbols:
        return out
    frame = yf.download(
        symbols,
        start=start,
        end=end,
        auto_adjust=True,
        progress=False,
        group_by="ticker",
        threads=True,
    )
    # group_by="ticker" keeps the ticker level even for one symbol in current
    # yfinance; older releases dropped it.
    by_ticker = isinstance(frame.columns, pd.MultiIndex)
    for sym in symbols:
        try:
            s = frame[sym]["Close"] if by_ticker else frame["Close"]
            if isinstance(s, pd.DataFrame):
                s = s.iloc[:, 0]
        except KeyError:
            continue
        s = s.dropna()
        if not s.empty:
            s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
            out[sym] = s.astype(float)
    return out


def fetch_history(
    symbols: list[str], start: str, end: str, *, tools_first: bool = True
) -> dict[str, pd.Series]:
    """Daily closes, through the sandbox data tools when importable, else yfinance.

    The tools take one call per symbol; ``tools_first=False`` goes straight to
    one batched yfinance download, for the scenario windows, which would
    otherwise cost a call per symbol per window.
    """
    out: dict[str, pd.Series] = {}
    rest = list(dict.fromkeys(symbols))
    if not tools_first:
        return _history_yf(rest, start, end)
    try:
        _sandbox_tools()
        missing = []
        for sym in rest:
            try:
                s = _history_tools(sym, start, end)
            except Exception:  # noqa: BLE001 - one symbol's failure leaves the rest
                s = None
            if s is not None and not s.dropna().empty:
                out[sym] = s
            else:
                missing.append(sym)
        rest = missing
    except ImportError:
        pass
    if rest:
        out.update(_history_yf(rest, start, end))
    return out


def fetch_option_quotes(positions: list[Position]) -> dict[str, OptionQuote]:
    """Last, bid/ask, change and implied vol from the yfinance option chain."""
    import yfinance as yf

    quotes: dict[str, OptionQuote] = {}
    wanted: dict[tuple[str, str], list[Position]] = {}
    for p in positions:
        if p.instrument_type == "option":
            wanted.setdefault((p.underlying, p.expiry.isoformat()), []).append(p)
    for (underlying, expiry), group in wanted.items():
        try:
            ticker = yf.Ticker(underlying)
            if expiry not in ticker.options:
                continue
            chain = ticker.option_chain(expiry)
        except Exception:  # noqa: BLE001
            continue
        for p in group:
            table = chain.calls if p.right == "C" else chain.puts
            row = table[np.isclose(table["strike"], p.strike)]
            if row.empty:
                continue
            row = row.iloc[0]

            def f(col):
                v = row.get(col)
                return float(v) if v is not None and pd.notna(v) else None

            quotes[p.key] = OptionQuote(
                last=f("lastPrice"),
                bid=f("bid"),
                ask=f("ask"),
                change=f("change"),
                iv=f("impliedVolatility"),
            )
    return quotes


def fetch_market_data(
    positions: list[Position],
    params: dict[str, Any] = PARAMS,
    scenarios: list[dict[str, Any]] = SCENARIOS,
    today: date | None = None,
    *,
    factors: bool = True,
) -> MarketData:
    """Everything ``compute_portfolio`` reads. ``factors=False`` skips the
    Fama-French download, for a reader that shows no factor exposure."""
    today = today or date.today()
    symbols = {params["benchmark"], params["rates_series"], params["risk_free_series"]}
    for p in positions:
        if p.price_symbol:
            symbols.add(p.price_symbol)
        if p.currency != "USD":
            symbols.add(_fx_symbol(p.currency))
    years = int(params["lookback"].rstrip("y"))
    start = (today - timedelta(days=365 * years + 7)).isoformat()
    end = (today + timedelta(days=1)).isoformat()
    history = fetch_history(sorted(symbols), start, end)
    closes = pd.DataFrame(history).sort_index()
    bench = params["benchmark"]
    if bench in closes:
        closes = closes.loc[closes[bench].notna()].ffill(limit=5)
    windows = {}
    for s in scenarios:
        if s["kind"] == "historical":
            w_end = (date.fromisoformat(s["end"]) + timedelta(days=1)).isoformat()
            wsyms = sorted(
                {p.price_symbol for p in positions if p.price_symbol} | {bench}
            )
            windows[s["id"]] = pd.DataFrame(
                fetch_history(wsyms, s["start"], w_end, tools_first=False)
            ).sort_index()
    rf = closes.get(params["risk_free_series"])
    risk_free = None
    if rf is not None and rf.dropna().size:
        risk_free = float(rf.dropna().iloc[-1]) / 100.0
    return MarketData(
        as_of=today,
        closes=closes,
        windows=windows,
        options=fetch_option_quotes(positions),
        risk_free=risk_free,
        factors=fetch_french_factors(start) if factors else None,
        sectors=fetch_sectors(
            sorted({s for p in positions if not p.theme.strip() and (s := _sector_symbol(p))})
        ),
    )


def _sector_tools(symbol: str) -> str | None:
    reply = importlib.import_module("tools.yf_fundamentals").get_company_info(symbol)
    data = (reply or {}).get("data") or {}
    return data.get("sector") or None


def _sector_yf(symbol: str) -> str | None:
    import yfinance as yf

    return (yf.Ticker(symbol).info or {}).get("sector") or None


def fetch_sectors(symbols: list[str]) -> dict[str, str | None]:
    """Yahoo's sector of each symbol, through the computer's data tools when
    importable, else yfinance. None where Yahoo has none (ETFs, funds) or
    the lookup failed: the line is then left out of the theme limit, and
    ``compute_portfolio`` lists it among the gaps."""
    out: dict[str, str | None] = {}
    for sym in symbols:
        sector = None
        for lookup in (_sector_tools, _sector_yf):
            try:
                sector = lookup(sym)
            except Exception:  # noqa: BLE001 - try the next source, then none
                sector = None
            if sector:
                break
        out[sym] = sector
    return out


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def write_json(out: Path, name: str, payload: dict[str, Any], as_of: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    payload = {"as_of": as_of, **payload}
    tmp = out / f".{name}.json.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False))
    tmp.replace(out / f"{name}.json")


def run(
    positions_file: Path, out_dir: Path, *, today: date | None = None
) -> dict[str, Any]:
    books, expired = load_book(positions_file, today=today)
    books = {name: ps for name, ps in books.items() if ps}
    if not books:
        raise PortfolioValidationError([("", "every position has expired")])
    everything = [p for ps in books.values() for p in ps]
    md = fetch_market_data(everything, today=today)
    as_of = datetime.now(timezone.utc).isoformat()
    results = {name: compute_portfolio(name, ps, md) for name, ps in books.items()}
    total = compute_portfolio("total", _distinct(everything), md)
    for name, payload in results.items():
        write_json(out_dir, name, payload, as_of)
    write_json(out_dir, "total", total, as_of)
    write_json(
        out_dir,
        "risk",
        {
            "portfolios": sorted(results),
            "source": str(positions_file),
            "expired": expired,
            "books": {**results, "total": total},
        },
        as_of,
    )
    return {
        "as_of": as_of,
        "portfolios": sorted(results),
        "expired": expired,
        "total": total["summary"],
    }


#: A merged theme the books disagree on, until the merge ends (then empty).
#: It has to outlast the next book, or the answer depends on their order.
_CONFLICT = "\x00"


def _same_theme(a: str, b: str) -> str:
    """One contract held in two books: their theme if they agree (in any case
    or spacing) or only one has one; ``_CONFLICT`` if they differ, which the
    merge turns into none, so the sector is looked up rather than a made-up
    theme "multiple" counted as an industry."""
    if _CONFLICT in (a, b):
        return _CONFLICT
    a, b = a.strip(), b.strip()
    if not a or not b:
        return a or b
    return a if " ".join(a.split()).casefold() == " ".join(b.split()).casefold() else _CONFLICT


def _distinct(positions: list[Position]) -> list[Position]:
    """Positions across books, the same contract in two books summed into one row."""
    merged: dict[str, Position] = {}
    for p in positions:
        if p.key in merged:
            q = merged[p.key]
            merged[p.key] = Position(
                **{
                    **q.__dict__,
                    "quantity": q.quantity + p.quantity,
                    "portfolio": "total",
                    "strategy": q.strategy if q.strategy == p.strategy else "multiple",
                    "theme": _same_theme(q.theme, p.theme),
                }
            )
        else:
            merged[p.key] = Position(**{**p.__dict__, "portfolio": "total"})
    return [
        Position(**{**p.__dict__, "theme": ""}) if p.theme == _CONFLICT else p
        for p in merged.values()
        if p.quantity != 0
    ]


def main(argv: list[str] | None = None) -> None:
    here = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
    workspace = here.parent if here.name == "dashboard" else Path.cwd()
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--positions", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    # parse_known_args: under ExecuteCode, sys.argv carries the kernel's own flags.
    args, _ = parser.parse_known_args(argv if argv is not None else [])
    source = args.positions or find_positions_file(workspace)
    out = args.out or (
        here / "data" if here.name == "dashboard" else workspace / "dashboard" / "data"
    )
    summary = run(source, out)
    t = summary["total"]
    print(
        f"refresh ok: {len(summary['portfolios'])} portfolio(s) from {source} -> {out}"
    )
    for line in summary["expired"]:
        print(f"left out: {line}")
    print(
        f"total gross {t['gross_exposure']:,.0f}  net {t['net_exposure']:,.0f}  "
        f"VaR99 {t.get('var_99_1d') or float('nan'):,.0f}  ES99 {t.get('es_99_1d') or float('nan'):,.0f} (provisional)"
    )


if __name__ == "__main__":
    main(sys.argv[1:])
