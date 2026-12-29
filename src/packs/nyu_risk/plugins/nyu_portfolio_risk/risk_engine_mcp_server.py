"""NYU risk engine MCP server: the risk figures of the user's saved portfolios.

One engine: the tools call the risk-dashboard skill's ``refresh.py`` (VaR/ES,
exposure, Greeks, stress, factor exposure) and ``quantkit.py`` (performance on
recorded P&L), the same code the dashboard and the other risk skills run, so
a figure from a tool and the same figure on the dashboard agree.

Only this file reaches the computer's server folder, so the engine is read
from where the skill is installed: ``NYU_RISK_ENGINE_DIR``, else
``.agents/skills/risk-dashboard/scripts`` of the current or any workspace on
the computer, else the skill beside this file (the server's own tree). The
positions, trades and P&L are the profile folder's files, the same for every
workspace of the computer's owner.

Tools:
- list_portfolios: the saved books with their fund, PM and size
- get_risk: exposure, VaR/ES, concentration, Greeks and data gaps of one book or all
- get_stress: the fixed stress scenarios
- run_scenario: one ad-hoc scenario (equity shock, rates shock or a historical window)
- get_factor_exposure: Fama-French five factors and momentum
- get_performance: return, Sharpe, drawdowns and beta/alpha split of recorded P&L
- get_ledger: positions, average cost, realised and unrealised P&L built from
  the trades (fills), and where they disagree with positions.json
- check_limits: a book against its risk limits, and whether a proposed trade
  may go through (block / warn / ok)
- optimize_book: fixed target weights for a book's stocks and ETFs (Black-
  Litterman, HRP, minimum CVaR) within its limits, the draft orders to get
  there, and the limits after them
"""

from __future__ import annotations

try:
    from _bootstrap import MCPServer  # script launch: mcp_servers/ is sys.path[0]
except ModuleNotFoundError:  # imported as a package module (tests)
    from mcp_servers._bootstrap import MCPServer

import dataclasses
import hashlib
import importlib
import json
import math
import os
import sys
import threading
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Optional

from pydantic import Field

from mcp_servers._envelope import make_error, make_response
from mcp_servers._inputs import READ_ONLY
from mcp_servers._schemas import (
    OBJECT,
    RECORDS,
    STR,
    described,
    envelope_schema,
    output_model,
)

SOURCE = "nyu-risk-engine"
PROFILE = ".agents/user/profile"
SKILL_SCRIPTS = ".agents/skills/risk-dashboard/scripts"
ENGINE_FILES = (
    "refresh.py",
    "positions.py",
    "history.py",
    "quantkit.py",
    "ledger.py",
    "limits.py",
)

mcp = MCPServer("NyuRiskEngineMCP")

_ECHO = {
    "portfolio": described(STR, "The book the figures are for; total is every book.")
}
_OUT_LIST = output_model("NyuListPortfoliosOutput", envelope_schema(RECORDS))
_OUT_RISK = output_model("NyuGetRiskOutput", envelope_schema(OBJECT, echo=_ECHO))
_OUT_STRESS = output_model("NyuGetStressOutput", envelope_schema(RECORDS, echo=_ECHO))
_OUT_SCENARIO = output_model(
    "NyuRunScenarioOutput", envelope_schema(OBJECT, echo=_ECHO)
)
_OUT_FACTORS = output_model(
    "NyuGetFactorExposureOutput", envelope_schema(OBJECT, echo=_ECHO)
)
_OUT_FUND = output_model(
    "NyuGetFundRiskOutput",
    envelope_schema(
        OBJECT, echo={"fund": described(STR, "The fund's slug; empty is every book.")}
    ),
)
_OUT_PERF = output_model("NyuGetPerformanceOutput", envelope_schema(OBJECT, echo=_ECHO))
_OUT_LEDGER = output_model("NyuGetLedgerOutput", envelope_schema(OBJECT, echo=_ECHO))
_OUT_LIMITS = output_model("NyuCheckLimitsOutput", envelope_schema(OBJECT, echo=_ECHO))
_OUT_OPT = output_model("NyuOptimizeBookOutput", envelope_schema(OBJECT, echo=_ECHO))

Portfolio = Annotated[str, Field(examples=["pm_equity", "total"])]


# ---------------------------------------------------------------------------
# Finding the engine and the data
# ---------------------------------------------------------------------------


def _roots() -> list[Path]:
    """The current workspace first, then every workspace on the computer."""
    out = [Path.cwd()]
    computer = Path(__file__).resolve().parent.parent  # <root>/mcp_servers/this.py
    try:
        out += sorted(
            p
            for p in computer.iterdir()
            if p.is_dir() and not p.name.startswith(("_", "."))
        )
    except OSError:
        pass
    return out


def _engine_dir() -> Path | None:
    env = os.environ.get("NYU_RISK_ENGINE_DIR")
    candidates = [Path(env)] if env else []
    candidates += [r / SKILL_SCRIPTS for r in _roots()]
    candidates.append(Path(__file__).resolve().parent / "skills/risk-dashboard/scripts")
    for c in candidates:
        if all((c / f).is_file() for f in ENGINE_FILES):
            return c
    return None


def _profile_file(name: str) -> Path | None:
    for r in _roots():
        p = r / PROFILE / name
        try:
            if p.is_file():
                return p
        except OSError:  # a mount that is not served answers EIO
            continue
    return None


_lock = threading.Lock()
_engine: dict[str, Any] = {}
_cache: dict[str, Any] = {}


def _modules() -> tuple[Any, Any]:
    """``refresh`` and ``quantkit``, imported once from the engine folder."""
    with _lock:
        if not _engine:
            where = _engine_dir()
            if where is None:
                raise LookupError(
                    "the risk engine scripts are not on this computer: install the "
                    "nyu-portfolio-risk plugin's risk-dashboard skill"
                )
            sys.path.insert(0, str(where))
            _engine["refresh"] = importlib.import_module("refresh")
            _engine["quantkit"] = importlib.import_module("quantkit")
            _engine["positions"] = importlib.import_module("positions")
            _engine["ledger"] = importlib.import_module("ledger")
            _engine["limits"] = importlib.import_module("limits")
            _engine["dir"] = str(where)
        return _engine["refresh"], _engine["quantkit"]


def _clean(obj: Any) -> Any:
    """JSON-safe: NaN and infinity as null, dates as ISO strings, numpy as float."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, date):
        return obj.isoformat()
    if hasattr(obj, "item"):  # numpy scalar
        return _clean(obj.item())
    return obj


class _NoData(Exception):
    pass


def _book() -> dict[str, Any]:
    """The saved positions, their market data and every book's figures,
    computed once per version of the file and day."""
    refresh, _ = _modules()
    path = _profile_file("positions.json")
    if path is None:
        raise _NoData(
            "no saved portfolios: import one first (the import-portfolio skill)"
        )
    text = path.read_text(encoding="utf-8")
    key = hashlib.sha256(text.encode()).hexdigest() + date.today().isoformat()
    with _lock:
        if _cache.get("key") == key:
            return _cache
    payload = json.loads(text)
    books, expired = _engine["positions"].parse_book(payload, today=date.today())
    books = {n: ps for n, ps in books.items() if ps}
    if not books:
        raise _NoData("every saved position has expired")
    everything = [p for ps in books.values() for p in ps]
    md = refresh.fetch_market_data(everything)
    meta = _engine["positions"].book_meta(payload)
    access = {e.get("name"): e.get("access", "write") for e in payload["portfolios"]}
    with _lock:
        _cache.clear()
        _cache.update(
            key=key,
            books=books,
            expired=expired,
            md=md,
            meta=meta,
            access=access,
            results={},
        )
    return _cache


class _NoName(ValueError):
    """No book named. Never read as "total": every book's figures would pass
    for one book's."""


def _target(portfolio: str) -> str:
    name = portfolio.strip().lower()
    if not name:
        raise _NoName('name the book (list_portfolios), or "total" for every book netted')
    return name


def _figures(portfolio: str) -> dict[str, Any]:
    refresh, _ = _modules()
    state = _book()
    name = _target(portfolio)
    if name not in state["results"]:
        if name == "total":
            positions = refresh._distinct(
                [p for ps in state["books"].values() for p in ps]
            )
        elif name in state["books"]:
            positions = state["books"][name]
        else:
            raise KeyError(name)
        state["results"][name] = refresh.compute_portfolio(
            name, positions, state["md"], samples=state.setdefault("samples", {})
        )
    return state["results"][name]


def _failed(
    e: Exception, portfolio: str | None = None, echo: str = "portfolio"
) -> dict[str, Any]:
    extra = {echo: portfolio} if portfolio else {}
    if isinstance(e, _NoName):
        return make_error("invalid_argument", str(e), **extra)
    if isinstance(e, KeyError):
        names = sorted(_cache.get("books", {}))
        return make_error(
            "not_found",
            f"no portfolio {e.args[0]!r}; saved: {', '.join(names)} or total",
            **extra,
        )
    if isinstance(e, (_NoData, LookupError)):
        return make_error("not_found", str(e), **extra)
    problems = getattr(e, "problems", None)
    if problems:
        return make_error(
            "invalid_argument",
            "positions.json: " + "; ".join(f"{w}: {m}" for w, m in problems[:5]),
            **extra,
        )
    return make_error("upstream_error", f"{type(e).__name__}: {str(e)[:300]}", **extra)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ_ONLY)
def list_portfolios() -> _OUT_LIST:
    """The user's saved portfolios (books), read from their profile; no market data.

    Returns:
        dict: {count, data, source, expired}.
        data: list of {name, fund, pm, benchmark, access, positions, by_type}
        in name order; access is "read" for a book the user may only read;
        by_type counts positions per instrument type. expired lists expired
        options left out of every figure. On error: {error, detail}.
    """
    try:
        refresh, _ = _modules()
        path = _profile_file("positions.json")
        if path is None:
            raise _NoData(
                "no saved portfolios: import one first (the import-portfolio skill)"
            )
        payload = json.loads(path.read_text(encoding="utf-8"))
        books, expired = _engine["positions"].parse_book(payload, today=date.today())
        meta = _engine["positions"].book_meta(payload)
        access = {
            e.get("name"): e.get("access", "write") for e in payload["portfolios"]
        }
        rows = []
        for name in sorted(books):
            by_type: dict[str, int] = {}
            for p in books[name]:
                by_type[p.instrument_type] = by_type.get(p.instrument_type, 0) + 1
            m = meta.get(name, {})
            rows.append(
                {
                    "name": name,
                    "fund": m.get("fund"),
                    "pm": m.get("pm"),
                    "benchmark": m.get("benchmark", "SPY"),
                    "access": access.get(name, "write"),
                    "positions": len(books[name]),
                    "by_type": by_type,
                }
            )
        return make_response(rows, source=SOURCE, expired=expired)
    except Exception as e:  # noqa: BLE001
        return _failed(e)


@mcp.tool(annotations=READ_ONLY)
def get_risk(portfolio: Portfolio, holdings: bool = False) -> _OUT_RISK:
    """Risk of one saved book, or "total" for every book netted: exposure, VaR/ES,
    concentration, Greeks and data gaps, at the last close. Provisional parameters.

    Args:
        portfolio: Required. A book name from list_portfolios, or "total" for
            every book netted.
        holdings: True adds every position's row; else the 10 largest by |exposure|.

    Returns:
        dict: {portfolio, count, data, source}.
        data: {summary, var, greeks, by_strategy, by_theme, holdings, params, gaps}.
        summary: gross/net/long/short/beta-adjusted exposure, market value,
        top-5 weight, effective N, 1-day P&L, prices_as_of; USD. var: 99% 1-day
        historical VaR and ES of today's book replayed over 2y, positive = loss.
        holdings rows: key, exposure, weight, beta, pnl_1d, Greeks for options.
        On error: {error, detail, portfolio}.
    """
    try:
        f = _figures(portfolio)
        rows = f["holdings"]
        if not holdings:
            rows = sorted(rows, key=lambda h: -abs(h.get("exposure") or 0))[:10]
        data = {
            k: f[k]
            for k in (
                "summary",
                "var",
                "greeks",
                "by_strategy",
                "by_theme",
                "params",
                "gaps",
            )
        }
        data["holdings"] = rows
        return make_response(
            _clean(data), source=SOURCE, portfolio=f["portfolio"], count=len(rows)
        )
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


@mcp.tool(annotations=READ_ONLY)
def get_stress(portfolio: Portfolio) -> _OUT_STRESS:
    """The fixed stress scenarios on today's book: 2008, 2020, 2022 replayed at
    each holding's own returns, rates +100bp and equities -20%. Provisional.

    Args:
        portfolio: Required. A book name from list_portfolios, or "total" for
            every book netted.

    Returns:
        dict: {portfolio, count, data, source}.
        data: list of {id, name, kind, pnl, worst_positions, beta_proxied,
        excluded, benchmark_move?} in the fixed order; pnl in USD, negative =
        loss; worst_positions: up to 5 {key, move, pnl, method}.
        On error: {error, detail, portfolio}.
    """
    try:
        f = _figures(portfolio)
        return make_response(
            _clean(f["stress"]), source=SOURCE, portfolio=f["portfolio"]
        )
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


@mcp.tool(annotations=READ_ONLY)
def run_scenario(
    portfolio: Portfolio,
    equity_shock_pct: Optional[float] = None,
    rates_shock_bp: Optional[float] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    label: Optional[str] = None,
) -> _OUT_SCENARIO:
    """P&L of today's book under one ad-hoc scenario. Give exactly one of:
    equity_shock_pct (each holding moves beta x shock), rates_shock_bp (duration),
    or start and end (a historical window replayed at each holding's returns).

    Args:
        portfolio: Required. A book name from list_portfolios, or "total" for
            every book netted.
        equity_shock_pct: Equity move in percent, e.g. -10 for a 10% fall.
        rates_shock_bp: Parallel rates move in basis points, e.g. 50.
        start: Window start YYYY-MM-DD, with end.
        end: Window end YYYY-MM-DD.
        label: Name for the scenario.

    Returns:
        dict: {portfolio, count, data, source}.
        data: {name, kind, pnl, worst_positions, beta_proxied, excluded,
        benchmark_move?}; pnl in USD, negative = loss. On error: {error, detail, portfolio}.
    """
    given = [
        equity_shock_pct is not None,
        rates_shock_bp is not None,
        bool(start or end),
    ]
    if sum(given) != 1 or (given[2] and not (start and end)):
        return make_error(
            "invalid_argument",
            "give exactly one of equity_shock_pct, rates_shock_bp, or start and end",
            portfolio=portfolio,
        )
    try:
        refresh, _ = _modules()
        state = _book()
        if equity_shock_pct is not None:
            s = {
                "id": "custom",
                "kind": "equity_shock",
                "shock": equity_shock_pct / 100.0,
            }
            s["name"] = label or f"Equities {equity_shock_pct:+g}%"
        elif rates_shock_bp is not None:
            s = {"id": "custom", "kind": "rates_shock", "shock_bp": rates_shock_bp}
            s["name"] = label or f"Rates {rates_shock_bp:+g}bp"
        else:
            date.fromisoformat(start), date.fromisoformat(end)
            s = {"id": "custom", "kind": "historical", "start": start, "end": end}
            s["name"] = label or f"{start} to {end}"
        target = _target(portfolio)
        if target == "total":
            positions = refresh._distinct(
                [p for ps in state["books"].values() for p in ps]
            )
        elif target in state["books"]:
            positions = state["books"][target]
        else:
            raise KeyError(target)
        md = state["md"]
        if s["kind"] == "historical":
            from datetime import timedelta

            bench = refresh.PARAMS["benchmark"]
            syms = sorted(
                {p.price_symbol for p in positions if p.price_symbol} | {bench}
            )
            w_end = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
            window = refresh.pd.DataFrame(
                refresh.fetch_history(syms, start, w_end, tools_first=False)
            ).sort_index()
            md = refresh.MarketData(
                **{**md.__dict__, "windows": {**md.windows, "custom": window}}
            )
        out = refresh.compute_portfolio(target, positions, md, scenarios=[s])
        return make_response(_clean(out["stress"][0]), source=SOURCE, portfolio=target)
    except ValueError as e:
        return make_error("invalid_argument", str(e)[:300], portfolio=portfolio)
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


@mcp.tool(annotations=READ_ONLY)
def get_factor_exposure(portfolio: Portfolio) -> _OUT_FACTORS:
    """Fama-French five factors and momentum regressed on today's book replayed
    over 2y: betas, dollar exposure, t-stats, R² and alpha. The factor library
    runs about two months behind; end says through when.

    Args:
        portfolio: Required. A book name from list_portfolios, or "total" for
            every book netted.

    Returns:
        dict: {portfolio, count, data, source}.
        data: {betas, dollar_exposure, t_stats, alpha_annual, alpha_t, r2,
        observations, start, end, model}; keys of betas: Mkt-RF, SMB, HML, RMW,
        CMA, Mom. |t| under 2 is noise. On error: {error, detail, portfolio}.
    """
    try:
        f = _figures(portfolio)
        if not f.get("factors"):
            return make_error(
                "upstream_error",
                "the factor library could not be reached, or too little history",
                portfolio=portfolio,
            )
        return make_response(
            _clean(f["factors"]), source=SOURCE, portfolio=f["portfolio"]
        )
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


@mcp.tool(annotations=READ_ONLY)
def get_performance(
    portfolio: Portfolio, rf: Optional[float] = None
) -> _OUT_PERF:
    """Performance of recorded daily P&L (pnl.json), not a replay: return,
    volatility, Sharpe, Sortino, drawdowns, hit rate, alpha and beta to the
    benchmark, and each strategy's P&L split into beta and residual.

    Args:
        portfolio: Required. A book with recorded P&L, or "total" for all of
            them summed.
        rf: Annual risk-free rate as a decimal, e.g. 0.04. Left out, the
            latest 13-week T-bill yield (^IRX); if that can't be read, an
            error asks for rf rather than taking 0%.

    Returns:
        dict: {portfolio, count, data, source}.
        data: {days, start, end, pnl, rf, rf_source, stats, by_strategy}.
        stats: cagr,
        volatility, sharpe, sortino, max_drawdown, win_rate, payoff_ratio,
        profit_factor, alpha, beta, worst_drawdowns. by_strategy: {name: {pnl,
        beta_pnl, residual, residual_t, beta, pnl_per_risk}}; USD. Returns are
        P&L over the previous day's gross. On error: {error, detail, portfolio}.
    """
    try:
        _, qk = _modules()
        path = _profile_file("pnl.json")
        if path is None:
            raise _NoData(
                "no recorded P&L: import a P&L history (the import-portfolio skill)"
            )
        hist = sys.modules["history"]
        books = hist.parse_pnl(json.loads(path.read_text(encoding="utf-8")))
        target = _target(portfolio)
        frames = {b.name: qk.pnl_frame(b) for b in books}
        if not frames:
            raise _NoData("no recorded P&L")
        if target == "total":
            pd = qk.pd
            pnl = pd.concat({n: f["pnl"] for n, f in frames.items()}, axis=1).sum(
                axis=1, min_count=1
            )
            gross = pd.concat({n: f["gross"] for n, f in frames.items()}, axis=1).sum(
                axis=1, min_count=1
            )
            strat = pd.DataFrame({n: f["pnl"] for n, f in frames.items()})
            f = pd.DataFrame({"pnl": pnl, "gross": gross})
            prev = f["gross"].shift(1)
            f["ret"] = (f["pnl"] / prev).where(prev > 0)
        elif target in frames:
            f = frames[target]
            strat = f[[c for c in f.columns if c not in ("gross", "pnl", "ret")]]
        else:
            raise _NoData(
                f"no recorded P&L for {target!r}; recorded: {', '.join(sorted(frames))} or total"
            )
        if rf is None:
            try:
                rf, as_of = qk.risk_free_rate()
            except LookupError as e:
                return make_error(
                    "upstream_error",
                    f"{e}; pass rf (annual decimal, e.g. 0.04) to compute Sharpe and Sortino",
                    portfolio=portfolio,
                )
            rf_source = f"^IRX close {as_of}"
        else:
            rf_source = "given"
        f = f[f["gross"].shift(1) > 0]
        strat = strat.loc[f.index]
        bench = qk.closes(["SPY"], f.index[0].date().isoformat())["SPY"].pct_change()
        data = {
            "days": int(len(f)),
            "start": f.index[0].date().isoformat(),
            "end": f.index[-1].date().isoformat(),
            "pnl": float(f["pnl"].sum()),
            "rf": rf,
            "rf_source": rf_source,
            "stats": qk.performance(f["ret"], bench, rf=rf),
            "by_strategy": qk.beta_split(strat, f["gross"], bench).to_dict("index"),
        }
        return make_response(_clean(data), source=SOURCE, portfolio=target)
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


def _fund_books(state: dict[str, Any], fund: str) -> tuple[list[str], str | None]:
    """The books of ``fund`` whose positions the reader sees, and the fund's
    aggregate book when the reader sees only its total (management)."""
    names, aggregate = [], None
    for name in sorted(state["books"]):
        of = state["meta"].get(name, {}).get("fund", "")
        if fund and of != fund:
            continue
        if of and name == f"{of}-aggregate":
            aggregate = name
        else:
            names.append(name)
    return names, aggregate


@mcp.tool(annotations=READ_ONLY)
def get_fund_risk(fund: str = "") -> _OUT_FUND:
    """How a fund's risk splits across its books, and how capital could be
    split: each book's standalone and component ES (Euler, adds up to the
    fund's ES), the diversification the fund gets, and capital weights by
    current gross, inverse volatility, equal risk contribution and HRP.

    Two bases. Positions: today's books replayed over the lookback, for books
    whose positions the reader sees. Recorded: the books' daily P&L from
    pnl.json; a reader who sees only a fund's total (management) gets this
    one, with the P&L by book, and no allocation (no gross per book).

    Args:
        fund: A fund's slug as positions.json names it; "" for every book the
            reader sees.

    Returns:
        dict: {fund, count, data, source}.
        data: {books, positions, recorded}. positions and recorded each:
        {fund: {var, es, observations, tail_days}, books: {name:
        {standalone_var, standalone_es, component_es, share_of_es,
        volatility}}, diversification} or null with ``why``; recorded also
        has allocation: {name: {current, inverse_vol, equal_risk, hrp}} or
        null. Losses positive, USD, 1 day at the dashboard's confidence;
        provisional. On error: {error, detail, fund}.
    """
    try:
        refresh, qk = _modules()
        state = _book()
        fund = fund.strip().lower()
        names, aggregate = _fund_books(state, fund)
        if not names and not aggregate:
            raise _NoData(f"no books in fund {fund!r}" if fund else "no books")
        conf = refresh.PARAMS["confidence"]
        pd = qk.pd
        data: dict[str, Any] = {"books": names or [aggregate]}

        if len(names) > 1:
            for n in names:
                _figures(n)
            samples = state["samples"]
            frame = pd.DataFrame({n: samples[n] for n in names if n in samples})
            data["positions"] = qk.risk_contribution(frame, conf)
        else:
            data["positions"] = None
            data["why_no_positions"] = (
                "you see this fund's total only, not its books' positions"
                if aggregate and not names
                else "one book: nothing to split"
            )

        data["recorded"] = None
        path = _profile_file("pnl.json")
        if path is not None:
            hist = sys.modules["history"]
            frames = {
                b.name: qk.pnl_frame(b)
                for b in hist.parse_pnl(json.loads(path.read_text(encoding="utf-8")))
            }
            own = [n for n in names if n in frames]
            if len(own) > 1:
                pnl = pd.DataFrame({n: frames[n]["pnl"] for n in own}).dropna(how="all")
                rets = pd.DataFrame({n: frames[n]["ret"] for n in own})
                gross = pd.Series(
                    {n: frames[n]["gross"].dropna().iloc[-1] for n in own}
                )
                rec = qk.risk_contribution(pnl, conf)
                rec["allocation"] = qk.allocation(rets, gross).to_dict("index")
                data["recorded"] = rec
            elif aggregate in frames:
                f = frames[aggregate]
                cols = [c for c in f.columns if c not in ("gross", "pnl", "ret")]
                if len(cols) > 1:
                    rec = qk.risk_contribution(f[cols].dropna(how="all"), conf)
                    rec["allocation"] = None
                    data["recorded"] = rec
        return make_response(_clean(data), source=SOURCE, fund=fund)
    except Exception as e:  # noqa: BLE001
        return _failed(e, fund, "fund")


# ---------------------------------------------------------------------------
# Fills, positions and P&L; risk limits
# ---------------------------------------------------------------------------


def _trades() -> list[Any]:
    path = _profile_file("trades.json")
    if path is None:
        return []
    return sys.modules["history"].parse_trades(
        json.loads(path.read_text(encoding="utf-8"))
    )


@mcp.tool(annotations=READ_ONLY)
def get_ledger(portfolio: Portfolio) -> _OUT_LEDGER:
    """Positions as the recorded fills (trades.json) make them: quantity,
    average cost, realised P&L net of fees, unrealised P&L at the last close,
    and where the fills and positions.json disagree.

    Args:
        portfolio: Required. A book name, or "total" for every book with trades.

    Returns:
        dict: {portfolio, count, data, source}.
        data: {lots, by_book, reconcile, duplicates, prices_as_of}. lots rows:
        portfolio, key, quantity, avg_cost, price, cost_basis, realized,
        fees, realized_net, unrealized, total_pnl, n_fills, first_date,
        last_date. by_book: {name: {realized_net, unrealized, fees,
        total_pnl, unpriced}}. reconcile rows: portfolio, key, from_trades,
        in_positions, difference (empty: positions are the fills' sum).
        duplicates: groups of alike trades without a fill_id. USD; average
        cost. On error: {error, detail, portfolio}.
    """
    try:
        _modules()
        led = _engine["ledger"]
        trades = _trades()
        if not trades:
            raise _NoData("no recorded trades: record a fill or import a blotter")
        target = _target(portfolio)
        if target != "total":
            trades = [t for t in trades if t.portfolio == target]
            if not trades:
                raise _NoData(f"no recorded trades for {target!r}")
        lots = led.build(trades)
        state = _book()
        prices: dict[str, float] = {}
        for book in {b for b, _ in lots}:
            if book in state["books"]:
                for h in _figures(book)["holdings"]:
                    if h.get("price") is not None:
                        prices[h["key"]] = h["price"]
        rows = led.mark(lots, prices)
        data = {
            "lots": rows,
            "by_book": led.totals(rows),
            "reconcile": led.reconcile(lots, state["books"]),
            "duplicates": [
                [trades[i].to_row() for i in group] for group in led.duplicates(trades)
            ],
            "prices_as_of": state["md"].closes.index[-1].date().isoformat()
            if len(state["md"].closes.index)
            else None,
        }
        return make_response(
            _clean(data), source=SOURCE, portfolio=target, count=len(rows)
        )
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


def _book_limits(name: str) -> tuple[dict[str, Any], float | None, str]:
    """The book's limits (defaults, then its fund's, then its own), its NAV,
    and where the limits came from."""
    lim = _engine["limits"]
    path = _profile_file("funds.json")
    if path is not None:
        for f in json.loads(path.read_text(encoding="utf-8")).get("funds", []):
            for b in f.get("books", []):
                if b.get("name") == name:
                    return (
                        lim.effective(f.get("limits"), b.get("limits")),
                        b.get("nav"),
                        f"fund {f.get('fund')}",
                    )
    return lim.effective(), None, "defaults (provisional)"


def _pnl_series(name: str) -> list[float] | None:
    path = _profile_file("pnl.json")
    if path is None:
        return None
    for b in sys.modules["history"].parse_pnl(
        json.loads(path.read_text(encoding="utf-8"))
    ):
        if b.name == name:
            return [sum(v for v in vals if v is not None) for _, _, vals in b.rows]
    return None


def _limit_rows(figures, nav, pnl, limits) -> tuple[dict[str, Any], list[dict]]:
    lim = _engine["limits"]
    measured = lim.measure(figures, nav, pnl)
    return measured, lim.check(measured, limits)


def _after_trades(
    name: str,
    rows: list[dict[str, Any]],
    theme: str,
    before: dict[str, Any],
    now: list[dict],
    nav: float | None,
    pnl: list[float] | None,
    limits: dict[str, Any],
) -> tuple[list[dict], dict[str, Any]]:
    """The book's limit rows after ``rows`` (trades without portfolio and
    date) and the verdict on them all together."""
    refresh, _ = _modules()
    lim, led = _engine["limits"], _engine["ledger"]
    hist = sys.modules["history"]
    state = _book()
    payload = json.loads(_profile_file("positions.json").read_text(encoding="utf-8"))
    payload = {"portfolios": [e for e in payload["portfolios"] if e.get("name") == name]}
    for i, r in enumerate(rows):
        trade, problems = hist.parse_trade(
            {"portfolio": name, "date": date.today().isoformat(), **r},
            f"trade[{i}]",
            today=date.today(),
        )
        if problems:
            raise hist.PortfolioValidationError(problems)
        payload = led.apply_to_positions(payload, trade, theme)
    books, _ = _engine["positions"].parse_book(payload, today=date.today())
    after_positions = books.get(name, [])
    md = state["md"]
    needed = {p.price_symbol for p in after_positions if p.price_symbol}
    if not needed <= set(md.closes.columns):
        md = refresh.fetch_market_data(
            [p for ps in state["books"].values() for p in ps] + after_positions
        )
    # A new untagged name takes its Yahoo sector, as the book's own lines do.
    unseen = sorted(
        {s for p in after_positions if not p.theme.strip() and (s := refresh._sector_symbol(p))}
        - set(md.sectors)
    )
    if unseen:
        md = dataclasses.replace(md, sectors={**md.sectors, **refresh.fetch_sectors(unseen)})
    after = refresh.compute_portfolio(name + "+trades", after_positions, md)
    measured_after, after_rows = _limit_rows(after, nav, pnl, limits)
    # The names and themes the trades touch, not only the book's largest.
    traded = lim.traded_rows(
        lim.measure(before, nav, pnl),
        measured_after,
        limits,
        {(r.get("underlying") or r["symbol"]).upper() for r in rows},
        {theme} if theme else set(),
    )
    gross_before = before["summary"].get("gross_exposure") or 0.0
    gross_after = after["summary"].get("gross_exposure") or 0.0
    return after_rows, lim.pre_trade(
        now, after_rows, adds_risk=gross_after > gross_before + 1e-6, traded=traded
    )


@mcp.tool(annotations=READ_ONLY)
def check_limits(
    portfolio: Portfolio,
    symbol: str = "",
    quantity: float = 0.0,
    price: Optional[float] = None,
    instrument_type: str = "equity",
    theme: str = "",
    strike: Optional[float] = None,
    expiry: str = "",
    right: str = "",
    underlying: str = "",
    multiplier: Optional[float] = None,
) -> _OUT_LIMITS:
    """A book against its risk limits (shares of NAV: VaR, single name,
    theme, gross, net, worst stress, drawdown), and, given a trade, the
    limits after it and whether it may go through. Limits and NAV come from
    funds.json (the fund's, then the book's own); without them the
    provisional defaults, with gross exposure standing in for NAV.

    Args:
        portfolio: A book name (not "total").
        symbol: The traded symbol; empty checks the book as it is.
        quantity: Signed quantity, buy + sell -.
        price: The fill price; the last close when empty.
        instrument_type: equity, etf, option, future...
        theme: The theme tag a new line gets (its sector), for the theme limit.
        strike, expiry, right, underlying, multiplier: an option's terms.

    Returns:
        dict: {portfolio, data, source}.
        data: {nav, nav_source, limits_from, limits, now: [rows], after:
        [rows] or null, verdict: {decision, reasons, warnings} or null}.
        limits: every limit's warn/block and sizing (risk_per_trade,
        stop_vol_mult, vol_window, max_weight) for quantkit.trade_plan. rows: limit,
        what, value, warn, block, status (ok/warn/block/unknown), on.
        decision: block (refuse: a limit past block got worse, or no new risk
        past the drawdown block), warn, or ok. Single-name and theme limits
        are judged on the traded name (stock with its options) and its
        themes too, not only the book's largest. Provisional figures.
        On error: {error, detail, portfolio}.
    """
    try:
        refresh, _ = _modules()
        name = portfolio.strip().lower()
        state = _book()
        if name == "total" or name not in state["books"]:
            raise KeyError(name)
        limits, nav, source = _book_limits(name)
        pnl = _pnl_series(name)
        before = _figures(name)
        measured, now = _limit_rows(before, nav, pnl, limits)
        data: dict[str, Any] = {
            "nav": measured["nav"],
            "nav_source": measured["nav_source"],
            "limits_from": source,
            "limits": limits,
            "now": now,
            "after": None,
            "verdict": None,
        }
        if symbol and quantity:
            row = {
                "symbol": symbol,
                "instrument_type": instrument_type,
                "quantity": quantity,
                "price": price if price is not None else 0.0,
                **({"strike": strike, "expiry": expiry, "right": right,
                    "underlying": underlying} if instrument_type == "option" else {}),
                **({"multiplier": multiplier} if multiplier else {}),
            }
            after_rows, verdict = _after_trades(name, [row], theme, before, now, nav, pnl, limits)
            data["after"] = after_rows
            data["verdict"] = verdict
        return make_response(_clean(data), source=SOURCE, portfolio=name)
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


METHODS = ("black_litterman", "hrp", "min_cvar")
DEFAULT_CONFIDENCE = 0.5


def _views_used(
    views: dict[str, float] | None, confidences: list[float | None] | None
) -> list[dict[str, Any]]:
    """Each view with the confidence it runs at, and whether that is the default."""
    views = views or {}
    given = confidences or [None] * len(views)
    if views and len(given) != len(views):
        raise ValueError(f"{len(given)} confidences for {len(views)} views: one each, null for the default")
    return [
        {
            "symbol": s,
            "expected_return": r,
            "confidence": DEFAULT_CONFIDENCE if c is None else c,
            "confidence_default": c is None,
        }
        for (s, r), c in zip(views.items(), given)
    ]


def _market_caps(symbols: list[str], fallback: dict[str, float]) -> tuple[dict[str, float], str]:
    """Market caps for the Black-Litterman prior from Yahoo; the book's own
    exposures when any is missing."""
    try:
        import yfinance as yf

        caps = {s: float(yf.Ticker(s).fast_info["market_cap"]) for s in symbols}
        if all(v and math.isfinite(v) and v > 0 for v in caps.values()):
            return caps, "Yahoo market caps"
    except Exception:  # noqa: BLE001
        pass
    return fallback, "the book's current exposures (market caps unavailable)"


@mcp.tool(annotations=READ_ONLY)
def optimize_book(
    portfolio: Portfolio,
    methods: list[str] = list(METHODS),
    views: Optional[dict[str, float]] = None,
    confidences: Optional[list[Optional[float]]] = None,
    rf: Optional[float] = None,
) -> _OUT_OPT:
    """Target weights for a book's stocks and ETFs by fixed methods, kept
    within the book's limits, with the draft orders that reach them and the
    limits after those orders. Same inputs, same weights. Suggestions only:
    the drafts are never sent anywhere.

    The universe is the book's long equity and ETF lines with 400+ days of
    prices; other lines stay as they are. The weights split today's value of
    that sleeve. Caps from check_limits: single_name block and sector_net
    block, as shares of NAV, turned into shares of the sleeve. A method that
    can't meet them is reported as failed, never loosened.

    Args:
        portfolio: A book name (not "total").
        methods: Any of black_litterman, hrp, min_cvar.
        views: Black-Litterman absolute views, annual returns, e.g. {"NVDA": 0.15}.
            Only returns the user gave: ask for a missing one, never invent it.
        confidences: One 0-1 confidence a view (Idzorek), in the views' order;
            null, or the list left out, is the default 0.5.
        rf: Annual risk-free rate; left out, the latest ^IRX (error if unreadable).

    Returns:
        dict: {portfolio, data, source}.
        data: {universe, excluded, sleeve_value, nav, nav_source, caps:
        {max_weight, theme_cap}, rf, rf_source, prior_source, views_used:
        [{symbol, expected_return, confidence, confidence_default}], current:
        {symbol: weight}, methods: {name: {weights, metrics, orders,
        verdict, limits_after, note} or {error}}}. metrics: ann_return,
        ann_vol, sharpe, var99_1d, top5_weight, effective_n, beta,
        turnover. views_used: the views black_litterman ran with, empty when
        none; confidence_default true means the user gave no confidence, so
        say the default was used. orders: {symbol, side, quantity, price, notional}, whole
        shares at the last close. verdict: check_limits' decision on all the
        orders together. On error: {error, detail, portfolio}.
    """
    try:
        refresh, qk = _modules()
        name = portfolio.strip().lower()
        state = _book()
        if name == "total" or name not in state["books"]:
            raise KeyError(name)
        unknown = [m for m in methods if m not in METHODS]
        if unknown or not methods:
            return make_error("invalid_argument", f"methods are {', '.join(METHODS)}", portfolio=portfolio)
        limits, nav, source = _book_limits(name)
        pnl = _pnl_series(name)
        before = _figures(name)
        measured, now = _limit_rows(before, nav, pnl, limits)
        nav_used = measured["nav"]
        theme_of: dict[str, str] = {}
        kind: dict[str, str] = {}
        value: dict[str, float] = {}
        price: dict[str, float] = {}
        for h in before["holdings"]:
            if (
                h["instrument_type"] in ("equity", "etf")
                and h["quantity"] > 0
                and h.get("price")
                and h.get("currency", "USD") == "USD"
            ):
                sym = h["symbol"]
                value[sym] = value.get(sym, 0.0) + h["quantity"] * h["price"]
                price[sym] = h["price"]
                kind[sym] = h["instrument_type"]
                # Untagged names have no theme limit (as in check_limits).
                theme_of[sym] = h.get("theme") or f"(none) {sym}"
        closes = state["md"].closes
        cols = [s for s in value if s in closes.columns]
        rets = qk.returns(closes[cols]) if cols else qk.pd.DataFrame()
        universe = list(rets.columns)
        excluded = sorted(set(value) - set(universe))
        if len(universe) < 2:
            raise _NoData("fewer than two stocks or ETFs with 400 days of prices: nothing to optimise")
        sleeve = sum(value[s] for s in universe)
        current = qk.pd.Series({s: value[s] / sleeve for s in universe})
        max_w = min(1.0, limits["single_name"]["block"] * nav_used / sleeve)
        theme_cap = min(1.0, limits["sector_net"]["block"] * nav_used / sleeve)
        themes = {s: theme_of[s] for s in universe}
        if rf is None:
            try:
                rf, as_of = qk.risk_free_rate()
            except LookupError as e:
                return make_error("upstream_error", f"{e}; pass rf", portfolio=portfolio)
            rf_source = f"^IRX close {as_of}"
        else:
            rf_source = "given"
        bench = closes["SPY"].pct_change().reindex(rets.index) if "SPY" in closes else None
        caps, prior_source = (None, None)
        views_used: list[dict[str, Any]] = []
        out: dict[str, Any] = {}
        for m in methods:
            try:
                if m == "black_litterman":
                    used = _views_used(views, confidences)
                    caps, prior_source = _market_caps(universe, {s: value[s] for s in universe})
                    r = qk.black_litterman(
                        closes[universe].loc[rets.index], caps, views or None, [v["confidence"] for v in used],
                        themes=themes, theme_cap=theme_cap, bounds=(0.0, max_w), rf=rf, loosen=False,
                    )
                    w, note = r["weights"], r["note"]
                    views_used = used
                elif m == "hrp":
                    w, note = qk.hrp(rets, max_weight=max_w, themes=themes, theme_cap=theme_cap), "HRP, then capped"
                else:
                    w, note = qk.min_cvar(rets, themes=themes, theme_cap=theme_cap, max_weight=max_w, rf=rf), "minimum CVaR 99%"
                w = w.reindex(universe).fillna(0.0)
                w = w / w.sum()
                orders = []
                for s_ in universe:
                    target = round(w[s_] * sleeve / price[s_])
                    held = round(value[s_] / price[s_])
                    q = target - held
                    if q:
                        orders.append({"symbol": s_, "side": "buy" if q > 0 else "sell", "quantity": abs(int(q)),
                                       "price": price[s_], "notional": abs(q) * price[s_]})
                rows = [{"symbol": o["symbol"], "instrument_type": kind[o["symbol"]],
                         "quantity": o["quantity"] if o["side"] == "buy" else -o["quantity"],
                         "price": o["price"]} for o in orders]
                after_rows, verdict = (now, {"decision": "ok", "reasons": [], "warnings": []}) if not rows else \
                    _after_trades(name, rows, "", before, now, nav, pnl, limits)
                out[m] = {
                    "weights": {k: round(float(v), 6) for k, v in w.items() if v > 1e-6},
                    "metrics": qk.weight_metrics(w, rets, bench, current, rf),
                    "orders": orders,
                    "verdict": verdict,
                    "limits_after": after_rows,
                    "note": note,
                }
            except Exception as e:  # noqa: BLE001 - one method's failure is a result
                out[m] = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
        data = {
            "universe": universe,
            "excluded": excluded,
            "sleeve_value": sleeve,
            "nav": nav_used,
            "nav_source": measured["nav_source"],
            "limits_from": source,
            "caps": {"max_weight": max_w, "theme_cap": theme_cap},
            "rf": rf,
            "rf_source": rf_source,
            "prior_source": prior_source,
            "views_used": views_used,
            "current": {k: round(float(v), 6) for k, v in current.items()},
            "methods": out,
        }
        return make_response(_clean(data), source=SOURCE, portfolio=name)
    except Exception as e:  # noqa: BLE001
        return _failed(e, portfolio)


if __name__ == "__main__":
    mcp.run(transport="stdio")
