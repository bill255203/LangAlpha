"""Fills to positions to P&L: the book as its trades make it.

``trades.json`` is the record of fills. This module turns it into what each
book holds, at what average cost, with realised and unrealised P&L, checks it
against ``positions.json``, and records a new (simulated) fill in both files
after the risk limits allow it.

    import ledger, history
    lots = ledger.build(history.load_trades())          # (book, instrument) -> Lot
    rows = ledger.mark(lots, {"NVDA": 124.1})            # with unrealised P&L
    diffs = ledger.reconcile(lots, books)                # trades vs positions.json
    ledger.record_fill({...}, check=None)                # approved fill: both files, or nothing

Cost is average cost: buys add at their price, a sale realises against the
average, a trade through zero opens the rest at its own price. Fees are kept
apart from the price and taken off realised P&L. Options and futures use
their multiplier; a short's P&L is the mirror of a long's.

Never records a fill the user did not give or approve, and never places an
order: a fill here is a line in the user's own files.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Callable

import history

PROFILE = Path(".agents/user/profile")
_EPS = 1e-9


@dataclass(frozen=True)
class Lot:
    portfolio: str
    key: str
    symbol: str
    instrument_type: str
    multiplier: float
    quantity: float = 0.0
    avg_cost: float = 0.0
    realized: float = 0.0  # before fees
    fees: float = 0.0
    n_fills: int = 0
    first_date: date | None = None
    last_date: date | None = None
    strategy: str = ""

    @property
    def realized_net(self) -> float:
        return self.realized - self.fees

    @property
    def cost_basis(self) -> float:
        return self.quantity * self.avg_cost * self.multiplier


def apply(lot: Lot, t: history.Trade) -> Lot:
    """The lot after one fill."""
    q, p, m = t.quantity, t.price, lot.multiplier
    qty, avg, realized = lot.quantity, lot.avg_cost, lot.realized
    if abs(qty) < _EPS or (qty > 0) == (q > 0):
        new = qty + q
        avg = (avg * abs(qty) + p * abs(q)) / abs(new)
        qty = new
    else:
        closed = min(abs(q), abs(qty))
        realized += closed * (p - avg) * (1 if qty > 0 else -1) * m
        new = qty + q
        if abs(new) < _EPS:
            qty, avg = 0.0, 0.0
        elif (new > 0) != (qty > 0):  # through zero: the rest opens at p
            qty, avg = new, p
        else:
            qty = new
    return replace(
        lot,
        quantity=qty,
        avg_cost=avg,
        realized=realized,
        fees=lot.fees + t.fees,
        n_fills=lot.n_fills + 1,
        first_date=lot.first_date or t.date,
        last_date=t.date,
        strategy=lot.strategy or t.strategy,
    )


def build(trades: list[history.Trade]) -> dict[tuple[str, str], Lot]:
    """Every (book, instrument) the trades touch, oldest fill first."""
    lots: dict[tuple[str, str], Lot] = {}
    for t in sorted(trades, key=lambda t: t.date):  # stable: a day keeps its order
        k = (t.portfolio, t.key)
        lot = lots.get(k) or Lot(t.portfolio, t.key, t.symbol, t.instrument_type, t.multiplier)
        lots[k] = apply(lot, t)
    return lots


def mark(lots: dict[tuple[str, str], Lot], prices: dict[str, float]) -> list[dict[str, Any]]:
    """One row a lot with its unrealised P&L at ``prices`` (instrument key ->
    price); a lot without a price has unrealised None."""
    rows = []
    for (book, key), lot in sorted(lots.items()):
        price = prices.get(key)
        unreal = None
        if price is not None and math.isfinite(price):
            unreal = lot.quantity * (price - lot.avg_cost) * lot.multiplier
        rows.append(
            {
                "portfolio": book,
                "key": key,
                "instrument_type": lot.instrument_type,
                "quantity": lot.quantity,
                "avg_cost": lot.avg_cost,
                "price": price,
                "cost_basis": lot.cost_basis,
                "realized": lot.realized,
                "fees": lot.fees,
                "realized_net": lot.realized_net,
                "unrealized": unreal,
                "total_pnl": None if unreal is None else lot.realized_net + unreal,
                "n_fills": lot.n_fills,
                "first_date": lot.first_date,
                "last_date": lot.last_date,
                "strategy": lot.strategy,
            }
        )
    return rows


def totals(rows: list[dict[str, Any]]) -> dict[str, dict[str, float | None]]:
    """Realised, unrealised and total P&L by book."""
    out: dict[str, dict[str, float | None]] = {}
    for r in rows:
        b = out.setdefault(r["portfolio"], {"realized_net": 0.0, "unrealized": 0.0, "fees": 0.0, "unpriced": 0})
        b["realized_net"] += r["realized_net"]
        b["fees"] += r["fees"]
        if r["unrealized"] is None:
            if abs(r["quantity"]) > _EPS:
                b["unpriced"] += 1
        else:
            b["unrealized"] += r["unrealized"]
    for b in out.values():
        b["total_pnl"] = b["realized_net"] + b["unrealized"]
    return out


def reconcile(
    lots: dict[tuple[str, str], Lot], books: dict[str, list[Any]]
) -> list[dict[str, Any]]:
    """Where the trades and ``positions.json`` disagree, for the books that
    have trades: a held quantity the trades don't reach, or the reverse.
    An empty list means every traded book's positions are its trades' sum."""
    traded = {b for b, _ in lots}
    out = []
    for book in sorted(traded):
        held: dict[str, float] = {}
        for p in books.get(book, []):
            if p.instrument_type == "cash":
                continue
            held[p.key] = held.get(p.key, 0.0) + p.quantity
        keys = {k for b, k in lots if b == book} | set(held)
        for key in sorted(keys):
            from_trades = lots[(book, key)].quantity if (book, key) in lots else 0.0
            in_file = held.get(key, 0.0)
            if abs(from_trades - in_file) > 1e-6:
                out.append(
                    {
                        "portfolio": book,
                        "key": key,
                        "from_trades": from_trades,
                        "in_positions": in_file,
                        "difference": in_file - from_trades,
                    }
                )
    return out


def duplicates(trades: list[history.Trade]) -> list[list[int]]:
    """Groups of trades without a ``fill_id`` that are alike in every field:
    likely one fill entered twice. Indexes into ``trades``."""
    seen: dict[Any, list[int]] = {}
    for i, t in enumerate(trades):
        if t.fill_id:
            continue
        seen.setdefault((t.portfolio, t.date, t.key, t.quantity, t.price, t.fees), []).append(i)
    return [ix for ix in seen.values() if len(ix) > 1]


# ---- recording a fill


def _position_key(row: dict[str, Any]) -> str:
    if str(row.get("instrument_type", "")).lower() == "option":
        return f"{str(row.get('underlying', '')).upper()} {row.get('expiry')} {float(row.get('strike')):g}{str(row.get('right', '')).upper()[:1]}"
    return str(row.get("symbol", "")).upper()


def apply_to_positions(payload: dict[str, Any], t: history.Trade, theme: str = "") -> dict[str, Any]:
    """``positions.json`` after the fill: the line's quantity moved, a new
    line added, a line that reaches zero removed. Other books untouched."""
    out = json.loads(json.dumps(payload))
    book = next((b for b in out["portfolios"] if b.get("name") == t.portfolio), None)
    if book is None:
        book = {"name": t.portfolio, "positions": []}
        out["portfolios"].append(book)
    if book.get("access") == "read":
        raise PermissionError(f"{t.portfolio} is read-only for you")
    rows = book.setdefault("positions", [])
    for i, row in enumerate(rows):
        if _position_key(row) == t.key:
            q = float(row["quantity"]) + t.quantity
            if abs(q) < 1e-9:
                rows.pop(i)
            else:
                row["quantity"] = int(q) if float(q).is_integer() else q
            return out
    new = {k: v for k, v in t.to_row().items() if k not in ("portfolio", "date", "price", "fees", "notes", "fill_id")}
    if theme:
        new["theme"] = theme
    rows.append(new)
    return out


def new_fill_id() -> str:
    import uuid

    return "sim-" + uuid.uuid4().hex[:16]


def record_fill(
    fill: dict[str, Any],
    *,
    check: Callable[[history.Trade, str], dict[str, Any]] | None,
    workspace: Path = Path("."),
    theme: str = "",
    override_warn: bool = True,
) -> dict[str, Any]:
    """Record one simulated fill: the limits first (``check(trade, theme)``
    returns ``limits.pre_trade``'s verdict), then ``trades.json``, then
    ``positions.json``. A blocked fill writes nothing. If the positions save is
    refused, the trades file is put back as it was.

    ``fill`` has the fields of a trade (portfolio, symbol, instrument_type,
    quantity signed, price, and fees, strategy, option terms...); ``date``
    defaults to today and ``fill_id`` to a new id. Returns the trade, the
    verdict and the book's lot after it."""
    row = {"date": date.today().isoformat(), **fill}
    trade, problems = history.parse_trade(row, "fill", today=date.today())
    if problems:
        raise history.PortfolioValidationError(problems)
    if not trade.fill_id:
        trade = replace(trade, fill_id=new_fill_id())
    verdict = check(trade, theme) if check is not None else {"decision": "unchecked", "reasons": [], "warnings": []}
    if verdict["decision"] == "block" or (verdict["decision"] == "warn" and not override_warn):
        return {"recorded": False, "trade": trade.to_row(), "verdict": verdict}
    tpath = workspace / PROFILE / "trades.json"
    ppath = workspace / PROFILE / "positions.json"
    trades_before = tpath.read_text(encoding="utf-8") if tpath.is_file() else '{"trades": []}'
    positions = json.loads(ppath.read_text(encoding="utf-8")) if ppath.is_file() else {"portfolios": []}
    trades = history.parse_trades(json.loads(trades_before))
    if any(t.portfolio == trade.portfolio and t.fill_id == trade.fill_id for t in trades):
        raise ValueError(f"fill {trade.fill_id} is already recorded in {trade.portfolio}")
    new_positions = apply_to_positions(positions, trade, theme)
    tpath.write_text(history.trades_text([*trades, trade]), encoding="utf-8")
    try:
        ppath.write_text(json.dumps(new_positions, indent=1, ensure_ascii=False), encoding="utf-8")
    except Exception:
        tpath.write_text(trades_before, encoding="utf-8")
        raise
    lot = build([t for t in [*trades, trade] if t.portfolio == trade.portfolio]).get((trade.portfolio, trade.key))
    return {
        "recorded": True,
        "trade": trade.to_row(),
        "verdict": verdict,
        "lot": None if lot is None else {"quantity": lot.quantity, "avg_cost": lot.avg_cost, "realized_net": lot.realized_net},
    }
