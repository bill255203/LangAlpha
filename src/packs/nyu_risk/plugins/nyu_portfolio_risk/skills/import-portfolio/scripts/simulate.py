"""Simulated fund for teaching: four PMs' books, their trades and daily P&L.

Made-up positions, priced at real market prices. Each book's trades end at
its positions today, and its daily P&L is what those trades would have made
over real closes (options at Black-Scholes, with each underlying's realised
volatility as the implied), so the history agrees with the market and with
``positions.json``.

    python simulate.py [--years 2] [--seed 7] [--out work/simulated] [--write-profile]

Writes ``positions.json``, ``trades.json`` and ``pnl.json`` to ``--out``,
merged with the user's own portfolios of the same files (a book of the same
name is replaced). ``--write-profile`` also saves them to
``.agents/user/profile/``, which the server checks before keeping anything.
Run from the workspace root; it reads the risk-dashboard skill's scripts from
``dashboard/`` or from the installed skill.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
for candidate in (
    Path("dashboard"),
    HERE.parents[1] / "risk-dashboard" / "scripts",
):
    if (candidate / "history.py").is_file():
        sys.path.insert(0, str(candidate.resolve()))
        break

import history  # noqa: E402
import positions as schema  # noqa: E402
import refresh  # noqa: E402

FUND = "stern_fund"
RATE = 0.04
FEE_BP = 0.5
SLIP_BP = 2.0
#: Strategy columns a book's P&L keeps; the rest are summed as "other".
MAX_COLUMNS = 5
PROFILE = Path(".agents/user/profile")

BOOKS = {
    "pm_equity": {
        "pm": "Alice Chen",
        "benchmark": "SPY",
        "description": "US equity long/short with option overlays",
    },
    "pm_macro": {
        "pm": "Ben Okafor",
        "benchmark": "SPY",
        "description": "Global macro: rates, credit, commodities, FX",
    },
    "pm_vol": {
        "pm": "Carla Ruiz",
        "benchmark": "SPY",
        "description": "Index and single-name volatility",
    },
    "pm_quant": {
        "pm": "Dev Patel",
        "benchmark": "SPY",
        "description": "Sector-balanced factor long/short",
    },
}
#: Names each book traded and closed before today, for a history with exits.
CLOSED = {
    "pm_equity": ["ORCL", "ADBE", "QCOM", "PYPL"],
    "pm_macro": ["DBC", "EWJ", "FXI", "TIP"],
    "pm_vol": ["SVXY", "XLK", "SMH"],
    "pm_quant": ["KO", "PEP", "IBM", "CSCO", "WFC"],
}


@dataclass
class Line:
    """One instrument of a book: today's position and the path that led to it."""

    pos: schema.Position
    trades: list[tuple[pd.Timestamp, float]] = field(default_factory=list)


# ---- the two books built from today's prices


def _round_lot(dollars: float, price: float, lot: int = 100) -> int:
    return max(lot, int(round(dollars / price / lot)) * lot)


def _strike(spot: float, moneyness: float, step: float = 5.0) -> float:
    return float(round(spot * moneyness / step) * step)


def built_books(last: dict[str, float], today: date) -> dict[str, list[dict]]:
    """pm_vol and pm_quant, sized from today's closes."""
    exp1 = _third_friday(today, 6)
    exp2 = _third_friday(today, 9)

    def opt(und, months_exp, m, right, qty, strategy, theme):
        k = _strike(last[und], m, 5.0 if last[und] > 100 else 1.0)
        return {
            "symbol": f"{und} {months_exp.isoformat()} {k:g}{right}",
            "instrument_type": "option",
            "quantity": qty,
            "strike": k,
            "expiry": months_exp.isoformat(),
            "right": right,
            "underlying": und,
            "strategy": strategy,
            "theme": theme,
        }

    vol = [
        opt("SPY", exp2, 1.00, "P", 40, "long_vol", "us_large_cap"),
        opt("SPY", exp2, 1.00, "C", 40, "long_vol", "us_large_cap"),
        opt("QQQ", exp1, 1.10, "C", -30, "short_vol", "us_growth"),
        opt("IWM", exp1, 0.90, "P", -40, "short_vol", "small_caps"),
        opt("NVDA", exp1, 1.00, "C", 30, "dispersion", "ai_semis"),
        opt("AAPL", exp1, 1.00, "C", 30, "dispersion", "mega_cap_tech"),
        opt("JPM", exp1, 1.00, "C", 30, "dispersion", "financials"),
        opt("SPY", exp1, 1.02, "C", -40, "dispersion", "us_large_cap"),
        {
            "symbol": "VIXY",
            "instrument_type": "etf",
            "quantity": _round_lot(400_000, last["VIXY"]),
            "strategy": "long_vol",
            "theme": "volatility",
        },
        {
            "symbol": "SPY",
            "instrument_type": "etf",
            "quantity": -_round_lot(1_500_000, last["SPY"]),
            "strategy": "delta_hedge",
            "theme": "us_large_cap",
        },
        {
            "symbol": "USD CASH",
            "instrument_type": "cash",
            "quantity": 3_000_000,
            "strategy": "cash_management",
        },
    ]
    longs = {
        "META": "momentum",
        "WMT": "low_vol",
        "ORCL": "momentum",
        "GE": "momentum",
        "CAT": "value",
        "MCD": "low_vol",
        "PG": "low_vol",
        "CVX": "value",
    }
    shorts = {
        "BA": "momentum",
        "PFE": "value",
        "DIS": "momentum",
        "NKE": "momentum",
        "F": "value",
        "T": "low_vol",
    }
    themes = {
        "META": "consumer_platforms",
        "WMT": "consumer_staples",
        "ORCL": "software",
        "GE": "industrials",
        "CAT": "industrials",
        "MCD": "consumer_discretionary",
        "PG": "consumer_staples",
        "CVX": "energy",
        "BA": "industrials",
        "PFE": "healthcare",
        "DIS": "consumer_platforms",
        "NKE": "consumer_discretionary",
        "F": "ev_autos",
        "T": "telecom",
    }
    quant = (
        [
            {
                "symbol": s,
                "instrument_type": "equity",
                "quantity": _round_lot(450_000, last[s]),
                "strategy": st,
                "theme": themes[s],
            }
            for s, st in longs.items()
        ]
        + [
            {
                "symbol": s,
                "instrument_type": "equity",
                "quantity": -_round_lot(500_000, last[s]),
                "strategy": st,
                "theme": themes[s],
            }
            for s, st in shorts.items()
        ]
        + [
            {
                "symbol": "SPY",
                "instrument_type": "etf",
                "quantity": -_round_lot(300_000, last["SPY"]),
                "strategy": "index_hedge",
                "theme": "us_large_cap",
            },
            {
                "symbol": "USD CASH",
                "instrument_type": "cash",
                "quantity": 1_000_000,
                "strategy": "cash_management",
            },
        ]
    )
    return {"pm_vol": vol, "pm_quant": quant}


def _third_friday(today: date, months_ahead: int) -> date:
    y, m = today.year, today.month + months_ahead
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    d = date(y, m, 15)
    return d + timedelta(days=(4 - d.weekday()) % 7)


# ---- trade paths


def _path(
    rng: np.random.Generator,
    days: pd.DatetimeIndex,
    final: float,
    earliest: int,
    whole: bool,
) -> list[tuple[pd.Timestamp, float]]:
    """Trades that build to ``final``: one to three entries, then a few adds
    and trims, the last of which lands on it."""
    n = len(days)
    start = int(rng.integers(earliest, max(earliest + 1, int(n * 0.85))))
    picks = sorted(
        set(int(x) for x in rng.integers(start, n - 2, size=int(rng.integers(1, 5))))
    )
    when = [start] + [p for p in picks if p > start]
    sizes = rng.dirichlet(np.ones(len(when))) * final
    # Some steps are trims: overshoot, then come back.
    if len(when) > 2 and rng.random() < 0.6:
        sizes[1] += abs(final) * 0.3 * np.sign(final)
        sizes[-1] -= abs(final) * 0.3 * np.sign(final)
    rounded = [_round_qty(q, whole) for q in sizes[:-1]]
    rounded.append(final - sum(rounded))
    return [(days[i], q) for i, q in zip(when, rounded) if q]


def _round_qty(q: float, whole: bool) -> float:
    if not whole:
        return round(q, -3) if abs(q) >= 10_000 else round(q)
    return float(int(round(q / 100.0)) * 100) if abs(q) >= 1000 else float(round(q))


def _round_trip(
    rng, days: pd.DatetimeIndex, dollars: float, price: pd.Series
) -> list[tuple[pd.Timestamp, float]]:
    n = len(days)
    a = int(rng.integers(5, int(n * 0.6)))
    b = int(rng.integers(a + 15, min(n - 5, a + 180)))
    p = float(price.iloc[a])
    q = float(max(100, round(dollars / p / 100) * 100)) * (
        1 if rng.random() < 0.7 else -1
    )
    half = float(round(q / 200) * 100)
    mid = int(rng.integers(a + 1, b)) if b - a > 2 else b
    out = [(days[a], q)]
    if half and mid < b:
        out += [(days[mid], -half), (days[b], -(q - half))]
    else:
        out += [(days[b], -q)]
    return out


# ---- pricing


def _realised_vol(closes: pd.Series) -> float:
    r = np.log(closes).diff().dropna().iloc[-252:]
    return float(max(0.12, min(1.2, r.std() * math.sqrt(252) * 1.1)))


def price_path(
    p: schema.Position, closes: dict[str, pd.Series], days: pd.DatetimeIndex
) -> tuple[pd.Series, pd.Series]:
    """Daily price and exposure per unit of quantity (exposure: delta for
    options, notional for futures, market value otherwise)."""
    if p.instrument_type == "cash":
        one = pd.Series(1.0, index=days)
        return one, one * 0.0
    sym = p.price_symbol
    base = closes.get(sym) if sym else None
    if base is not None:
        base = base.reindex(days).ffill().bfill()
    if p.instrument_type == "option":
        sigma = _realised_vol(closes[p.underlying])
        t = np.array([max((p.expiry - d.date()).days, 0) / 365.0 for d in days])
        price, delta = [], []
        for s, tt in zip(base.values, t):
            g = refresh.bs_greeks(
                float(s), p.strike, max(tt, 1e-6), RATE, sigma, p.right
            )
            price.append(g["price"])
            delta.append(g["delta"] * float(s))
        mult = p.multiplier
        return pd.Series(price, index=days), pd.Series(delta, index=days) * mult
    if p.mark_price is not None and base is not None:
        level = base / float(base.iloc[-1]) * p.mark_price
    elif p.mark_price is not None:
        level = pd.Series(p.mark_price, index=days)
    elif base is not None:
        level = base
    else:
        raise LookupError(f"no price for {p.key}")
    return level, level * p.multiplier


# ---- one book


def simulate_book(
    name: str,
    rows: list[dict],
    closes: dict[str, pd.Series],
    days: pd.DatetimeIndex,
    rng,
    today: date,
):
    books, _ = schema.parse_book(
        {"portfolios": [{"name": name, "positions": rows}]}, today=today
    )
    lines = [Line(p) for p in books[name]]
    trades: list[history.Trade] = []
    pnl = pd.DataFrame(0.0, index=days, columns=[])
    gross = pd.Series(0.0, index=days)
    missing = []
    for line in lines:
        p = line.pos
        try:
            px, unit_expo = price_path(p, closes, days)
        except (LookupError, KeyError):
            missing.append(p.key)
            continue
        if p.instrument_type == "cash":
            continue
        earliest = len(days) - 130 if p.instrument_type == "option" else 0
        whole = p.instrument_type in ("equity", "etf")
        path = _path(rng, days, p.quantity, max(0, earliest), whole)
        qty = pd.Series(0.0, index=days)
        day_pnl = pd.Series(0.0, index=days)
        for when, q in path:
            qty.loc[when:] += q
            fill = float(px.loc[when]) * (1 + np.sign(q) * SLIP_BP / 1e4)
            fees = abs(q * fill * p.multiplier) * FEE_BP / 1e4
            day_pnl.loc[when] += q * (float(px.loc[when]) - fill) * p.multiplier - fees
            trades.append(_trade(name, when, p, q, fill, fees))
        held = qty.shift(1).fillna(0.0)
        day_pnl += held * px.diff().fillna(0.0) * p.multiplier
        col = p.strategy or "other"
        pnl[col] = pnl.get(col, 0.0) + day_pnl
        gross += (qty * unit_expo).abs()
        assert abs(qty.iloc[-1] - p.quantity) < 1e-6, (p.key, qty.iloc[-1], p.quantity)
    for sym in CLOSED.get(name, []):
        if sym not in closes:
            continue
        px = closes[sym].reindex(days).ffill().bfill()
        path = _round_trip(rng, days, float(rng.uniform(300_000, 800_000)), px)
        stub = schema.Position(
            portfolio=name,
            symbol=sym,
            instrument_type="equity"
            if sym not in ("DBC", "EWJ", "FXI", "TIP", "SVXY", "XLK", "SMH")
            else "etf",
            quantity=1.0,
            strategy="closed_trades",
        )
        qty = pd.Series(0.0, index=days)
        day_pnl = pd.Series(0.0, index=days)
        for when, q in path:
            qty.loc[when:] += q
            fill = float(px.loc[when]) * (1 + np.sign(q) * SLIP_BP / 1e4)
            fees = abs(q * fill) * FEE_BP / 1e4
            day_pnl.loc[when] += q * (float(px.loc[when]) - fill) - fees
            trades.append(_trade(name, when, stub, q, fill, fees))
        day_pnl += qty.shift(1).fillna(0.0) * px.diff().fillna(0.0)
        pnl["closed_trades"] = pnl.get("closed_trades", 0.0) + day_pnl
        gross += (qty * px).abs()
    # The largest strategies by gross P&L activity keep a column; the rest are "other".
    order = pnl.abs().sum().sort_values(ascending=False).index.tolist()
    keep = order[: MAX_COLUMNS - 1] if len(order) > MAX_COLUMNS else order
    rest = [c for c in order if c not in keep]
    if rest:
        pnl["other" if "other" not in keep else "other_strategies"] = pnl[rest].sum(
            axis=1
        )
        pnl = pnl.drop(columns=[c for c in rest if c != "other" or "other" in keep])
    first = min(t.date for t in trades)
    live = pnl.index[pnl.index >= pd.Timestamp(first)]
    book = history.PnlBook(
        name,
        tuple(pnl.columns),
        tuple(
            (
                d.date(),
                round(float(gross.loc[d]), 0),
                tuple(round(float(v), 2) for v in pnl.loc[d].values),
            )
            for d in live
        ),
    )
    return books[name], sorted(trades, key=lambda t: t.date), book, missing


def _trade(name, when, p: schema.Position, q, fill, fees) -> history.Trade:
    return history.Trade(
        portfolio=name,
        date=when.date(),
        symbol=p.symbol,
        instrument_type=p.instrument_type,
        quantity=float(q),
        price=round(fill, 4),
        strike=p.strike,
        expiry=p.expiry,
        right=p.right,
        underlying=p.underlying,
        multiplier=p.multiplier,
        fees=round(fees, 2),
        strategy=p.strategy,
    )


# ---- the fund


def _load(path: Path, key: str) -> dict:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {key: []}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--years", type=float, default=2.0)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", type=Path, default=Path("work/simulated"))
    ap.add_argument("--write-profile", action="store_true")
    ap.add_argument(
        "--fund",
        default=FUND,
        help="the fund the four books go to; made, with you as admin, if new",
    )
    args = ap.parse_args(argv)
    rng = np.random.default_rng(args.seed)
    today = date.today()
    start = today - timedelta(days=int(365 * args.years) + 10)

    examples = json.loads(
        (HERE.parent / "examples" / "positions.json").read_text(encoding="utf-8")
    )
    template = {p["name"]: p["positions"] for p in examples["portfolios"]}
    extra = [
        "SPY",
        "QQQ",
        "IWM",
        "NVDA",
        "AAPL",
        "JPM",
        "VIXY",
        "META",
        "WMT",
        "ORCL",
        "GE",
        "CAT",
        "MCD",
        "PG",
        "CVX",
        "BA",
        "PFE",
        "DIS",
        "NKE",
        "F",
        "T",
    ]
    first = refresh.fetch_history(
        extra,
        (today - timedelta(days=10)).isoformat(),
        (today + timedelta(days=1)).isoformat(),
        tools_first=False,
    )
    last = {
        s: float(v.dropna().iloc[-1]) for s, v in first.items() if not v.dropna().empty
    }
    template.update(built_books(last, today))

    symbols: set[str] = set()
    for name, rows in template.items():
        books, _ = schema.parse_book(
            {"portfolios": [{"name": name, "positions": rows}]}, today=today
        )
        for p in books[name]:
            if p.price_symbol:
                symbols.add(p.price_symbol)
    for names in CLOSED.values():
        symbols.update(names)
    closes = refresh.fetch_history(
        sorted(symbols),
        start.isoformat(),
        (today + timedelta(days=1)).isoformat(),
        tools_first=False,
    )
    days = closes["SPY"].index
    days = days[days >= pd.Timestamp(start)]

    out_books, out_trades, out_pnl, notes = {}, [], [], []
    for name, rows in template.items():
        positions, trades, pnl, missing = simulate_book(
            name, rows, closes, days, rng, today
        )
        out_books[name] = positions
        out_trades += trades
        out_pnl.append(pnl)
        total = sum(sum(v for v in r[2] if v is not None) for r in pnl.rows)
        notes.append(
            f"{name}: {len(positions)} positions, {len(trades)} trades, {len(pnl.rows)} days, P&L {total:,.0f}"
            + (f"; no prices for {missing}" if missing else "")
        )

    # Merge with the user's own books of the same files.
    own_pos = _load(PROFILE / "positions.json", "portfolios")
    own_books, _ = (
        schema.parse_book(own_pos, today=today, keep_expired=True)
        if own_pos["portfolios"]
        else ({}, [])
    )
    meta = schema.book_meta(own_pos) if own_pos["portfolios"] else {}
    merged_books = {
        k: v for k, v in own_books.items() if k not in out_books
    } | out_books
    for name in out_books:
        meta[name] = {"fund": args.fund, **BOOKS[name]}
    own_trades = history.parse_trades(_load(PROFILE / "trades.json", "trades"))
    merged_trades = sorted(
        [t for t in own_trades if t.portfolio not in out_books] + out_trades,
        key=lambda t: (t.date, t.portfolio),
    )
    own_pnl = history.parse_pnl(_load(PROFILE / "pnl.json", "portfolios"))
    merged_pnl = [b for b in own_pnl if b.name not in out_books] + out_pnl

    pos_text = (
        json.dumps(
            schema.book_payload(merged_books, meta), indent=2, ensure_ascii=False
        )
        + "\n"
    )
    trades_text = history.trades_text(merged_trades)
    pnl_text = history.pnl_text(merged_pnl)
    # The server's checks, run here first.
    schema.parse_book(json.loads(pos_text), today=today, keep_expired=True)
    history.parse_trades(json.loads(trades_text), today=today)
    history.parse_pnl(json.loads(pnl_text), today=today)

    args.out.mkdir(parents=True, exist_ok=True)
    files = {
        "positions.json": pos_text,
        "trades.json": trades_text,
        "pnl.json": pnl_text,
    }
    for fname, text in files.items():
        (args.out / fname).write_text(text, encoding="utf-8")
    print("\n".join(notes))
    print(
        "sizes: "
        + ", ".join(f"{k} {len(v.encode()) // 1000} KB" for k, v in files.items())
    )
    if args.write_profile:
        for fname in ("positions.json", "trades.json", "pnl.json"):
            (PROFILE / fname).write_text(files[fname], encoding="utf-8")
        print(f"saved to {PROFILE}/")
    else:
        print(f"written to {args.out}/; --write-profile saves them")


if __name__ == "__main__":
    main()
