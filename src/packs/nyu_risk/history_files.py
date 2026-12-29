"""Trades and daily P&L of every book a person reaches, as ``trades.json``
and ``pnl.json``.

The rows are ``nyu_trades`` and ``nyu_pnl_daily``, by book; every save is
checked by the history schema the skills read with (``history.py`` in the
risk-dashboard skill, loaded here by its path, as ``positions_file`` loads
its schema), then compared book by book (``book_files.py``): only the books a
save changed are rewritten, and only by someone who may write them. The files
are written one row a line rather than through the profile folder's indented
JSON: both pass the computer's file mount, which holds 256 KB a file.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any

from harness.agent.parts import CallContext
from src.packs.nyu_risk import approvals, funds
from src.packs.nyu_risk.book_files import BookFile, Changes, Parsed, Stored
from src.server.pack_api.user_data import (
    Plan,
    UserDataValidationError,
    parse_json,
    stamp_version,
)

TRADES_FILE = "trades.json"
PNL_FILE = "pnl.json"

_SCHEMA = (
    Path(__file__).resolve().parent
    / "plugins/nyu_portfolio_risk/skills/risk-dashboard/scripts/history.py"
)


@lru_cache(maxsize=1)
def schema() -> ModuleType:
    """The history schema module, loaded once."""
    name = "nyu_risk_history_schema"
    spec = importlib.util.spec_from_file_location(name, _SCHEMA)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _num(value: Any) -> float | None:
    return None if value is None else float(value)


def _refused(file: str, e: Any) -> UserDataValidationError:
    where, what = e.problems[0]
    return UserDataValidationError(
        error_type="schema_error",
        file=file,
        field_path=where,
        hint=what,
        problems=list(e.problems),
    )


def _version(text: str) -> str:
    return stamp_version({"text": text})["__version__"]


# ---- trades

_SELECT_TRADES = """
    SELECT book_id::text, trade_date, symbol, instrument_type, quantity, price, strike,
           expiry, option_right, underlying, multiplier, fees, strategy, notes, fill_id
    FROM nyu_trades
    WHERE book_id = ANY(%s::uuid[])
    ORDER BY trade_order
"""

_TRADES_README = """\
## trades.json

The trades of every book the user reaches (see positions.json), one a line,
oldest first. Quantity is signed: buy +, sell -. Add a trade blotter or a
single trade through the import-portfolio skill, a new fill through
`ledger.record_fill` (after the approval, which checked the limits). `fill_id`, optional,
is the fill's own id and may appear once per book. A new fill whose id starts
`sim-` (a simulated fill) is saved only under the id the person's approval
gave (`approve_simulated_fill`), with the symbol, quantity and price they
approved. A trade's portfolio names
its book (a new name is a new book in the user's personal fund). Leave the
trades of a read-only book as they are. The server checks every save and
keeps nothing until all of it passes. At most 240 KB as saved (about 1,500
trades): keep the most recent. Read it with code (`history.load_trades`),
not whole into the conversation.

```json
{"trades": [
{"portfolio": "pm_equity", "date": "2026-03-02", "symbol": "NVDA", "instrument_type": "equity", "quantity": 2000, "price": 118.4, "strategy": "core_long"}
]}
```

"""


def _trade(name: str, row: dict[str, Any]) -> Any:
    return schema().Trade(
        portfolio=name,
        date=row["trade_date"],
        symbol=row["symbol"],
        instrument_type=row["instrument_type"],
        quantity=float(row["quantity"]),
        price=float(row["price"]),
        strike=_num(row["strike"]),
        expiry=row["expiry"],
        right=row["option_right"],
        underlying=row["underlying"],
        multiplier=float(row["multiplier"]),
        fees=float(row["fees"]),
        strategy=row["strategy"],
        notes=row["notes"],
        fill_id=row["fill_id"],
    )


class TradesFile(BookFile):
    readme = _TRADES_README
    file = TRADES_FILE

    async def fetch_items(
        self, conn: Any, books: dict[str, str]
    ) -> dict[str, list[Any]]:
        out: dict[str, list[Any]] = {}
        for row in await funds.rows(conn, _SELECT_TRADES, list(books)):
            name = books[row["book_id"]]
            out.setdefault(name, []).append(_trade(name, row))
        return out

    def render_items(
        self, scope: funds.Scope, items: dict[str, list[Any]]
    ) -> tuple[str, str]:
        # The order the schema keeps: date, then portfolio, each book's own
        # order within a day.
        trades = sorted(
            (t for ts in items.values() for t in ts),
            key=lambda t: (t.date, t.portfolio),
        )
        text = schema().trades_text(trades)
        return text, _version(text)

    def key(self, item: Any) -> Any:
        return item.to_row()

    def label(self, name: str, item: Any) -> str:
        return f"{name}: {item.date} {item.key} {item.quantity:g}"

    async def parse(
        self, user_id: str, call: CallContext, content: str, served: str | None
    ) -> Parsed:
        rules = schema()
        try:
            trades = rules.parse_trades(
                parse_json(content, TRADES_FILE), today=date.today()
            )
        except rules.PortfolioValidationError as e:
            raise _refused(TRADES_FILE, e) from None
        by_book: dict[str, list[Any]] = {}
        for t in trades:
            by_book.setdefault(t.portfolio, []).append(t)
        return Parsed(by_book)

    def plan(
        self, call: CallContext, parsed: Parsed, stored: Stored
    ) -> Plan[Changes | None]:
        plan = super().plan(call, parsed, stored)
        changes = plan.changes
        if changes:
            new = []
            for name, items in changes.books.items():
                had = {t.fill_id for t in stored.items.get(name, [])}
                book = changes.scope.books.get(name)
                new += [
                    (name, book.book_id if book else "", t)
                    for t in items
                    if t.fill_id.startswith("sim-") and t.fill_id not in had
                ]
            changes.sim_fills = new  # type: ignore[attr-defined]
        return plan

    async def commit(
        self, user_id: str, changes: Changes | None, conn: Any
    ) -> str | None:
        if changes:
            await approvals.check_sim_fills(
                conn, TRADES_FILE, getattr(changes, "sim_fills", [])
            )
        return await super().commit(user_id, changes, conn)

    async def write_book(self, conn: Any, book_id: str, items: list[Any]) -> None:
        values = [
            (
                book_id,
                order,
                t.date,
                t.symbol,
                t.instrument_type,
                t.quantity,
                t.price,
                t.strike,
                t.expiry,
                t.right,
                t.underlying,
                t.multiplier,
                t.fees,
                t.strategy,
                t.notes,
                t.fill_id,
            )
            for order, t in enumerate(items)
        ]
        async with conn.cursor() as cur:
            await cur.execute("DELETE FROM nyu_trades WHERE book_id = %s", (book_id,))
            if values:
                await cur.executemany(
                    """
                    INSERT INTO nyu_trades (
                        book_id, trade_order, trade_date, symbol,
                        instrument_type, quantity, price, strike, expiry,
                        option_right, underlying, multiplier, fees, strategy, notes,
                        fill_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    values,
                )

    def report(self, changes: Changes) -> str:
        parts = []
        for name, ts in changes.books.items():
            span = f", {ts[0].date} to {ts[-1].date}" if ts else " (cleared)"
            parts.append(f"{name} {len(ts)}{span}")
        return "saved trades: " + "; ".join(parts)


# ---- daily P&L

_SELECT_PNL = """
    SELECT book_id::text, pnl_date, strategy, column_order, pnl, gross_exposure
    FROM nyu_pnl_daily
    WHERE book_id = ANY(%s::uuid[])
    ORDER BY pnl_date, column_order
"""

_PNL_README = """\
## pnl.json

The recorded daily P&L of every book the user reaches, one row a
portfolio-day, portfolios in name order: the gross exposure, then each
strategy's dollar P&L (one column `pnl` when the book has no split). Add a
P&L history through the import-portfolio skill; leave a read-only book's
rows as they are. The performance skills use it in place of a replay of
today's holdings. At most 240 KB as saved (about 2,000 portfolio-days with
four strategies). Read it with code (`history.load_pnl`).

```json
{"portfolios": [
 {"name": "pm_equity", "columns": ["date", "gross_exposure", "core_long", "index_hedge"], "rows": [
  ["2026-03-02", 21500000, 41250.5, -8120.0]
 ]}
]}
```

"""


def _pnl_book(name: str, rows: list[dict[str, Any]]) -> Any:
    cols: dict[int, str] = {}
    days: dict[Any, dict[str, Any]] = {}
    for row in rows:
        cols.setdefault(row["column_order"], row["strategy"])
        day = days.setdefault(row["pnl_date"], {"gross": None, "values": {}})
        if row["gross_exposure"] is not None:
            day["gross"] = float(row["gross_exposure"])
        day["values"][row["strategy"]] = _num(row["pnl"])
    strategies = tuple(cols[k] for k in sorted(cols))
    return schema().PnlBook(
        name,
        strategies,
        tuple(
            (d, v["gross"], tuple(v["values"].get(s) for s in strategies))
            for d, v in sorted(days.items())
        ),
    )


class PnlFile(BookFile):
    readme = _PNL_README
    file = PNL_FILE

    async def fetch_items(
        self, conn: Any, books: dict[str, str]
    ) -> dict[str, list[Any]]:
        by_book: dict[str, list[dict[str, Any]]] = {}
        for row in await funds.rows(conn, _SELECT_PNL, list(books)):
            by_book.setdefault(books[row["book_id"]], []).append(row)
        return {name: [_pnl_book(name, rows)] for name, rows in by_book.items()}

    async def fetch_aggregate(self, conn: Any, book: funds.Book) -> list[Any]:
        """The fund's daily P&L with one column per book (each book's
        strategies summed) and the books' gross exposure summed."""
        names = dict(book.nets)
        days: dict[Any, dict[str, Any]] = {}
        for row in await funds.rows(conn, _SELECT_PNL, list(names)):
            day = days.setdefault(row["pnl_date"], {"gross": {}, "pnl": {}})
            b = names[row["book_id"]]
            if row["gross_exposure"] is not None:
                day["gross"][b] = float(row["gross_exposure"])
            if row["pnl"] is not None:
                day["pnl"][b] = day["pnl"].get(b, 0.0) + float(row["pnl"])
        if not days:
            return []
        cols = tuple(sorted({b for d in days.values() for b in d["pnl"]}))
        rows = tuple(
            (
                d,
                sum(v["gross"].values()) if v["gross"] else None,
                tuple(v["pnl"].get(c) for c in cols),
            )
            for d, v in sorted(days.items())
        )
        return [schema().PnlBook(book.name, cols, rows)]

    def render_items(
        self, scope: funds.Scope, items: dict[str, list[Any]]
    ) -> tuple[str, str]:
        text = schema().pnl_text([b for name in sorted(items) for b in items[name]])
        return text, _version(text)

    def key(self, item: Any) -> Any:
        entry = item.to_entry()
        return (entry["columns"], entry["rows"])

    def label(self, name: str, item: Any) -> str:
        if not item.rows:
            return f"{name}: no days"
        return (
            f"{name}: {len(item.rows)} day(s), {item.rows[0][0]} to {item.rows[-1][0]}"
        )

    async def parse(
        self, user_id: str, call: CallContext, content: str, served: str | None
    ) -> Parsed:
        rules = schema()
        try:
            books = rules.parse_pnl(parse_json(content, PNL_FILE), today=date.today())
        except rules.PortfolioValidationError as e:
            raise _refused(PNL_FILE, e) from None
        return Parsed({b.name: [b] for b in books})

    async def write_book(self, conn: Any, book_id: str, items: list[Any]) -> None:
        values = [
            (book_id, d, s, i, v, gross)
            for b in items
            for d, gross, row in b.rows
            for i, (s, v) in enumerate(zip(b.strategies, row))
        ]
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM nyu_pnl_daily WHERE book_id = %s", (book_id,)
            )
            if values:
                await cur.executemany(
                    """
                    INSERT INTO nyu_pnl_daily (
                        book_id, pnl_date, strategy, column_order, pnl, gross_exposure
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    values,
                )

    def report(self, changes: Changes) -> str:
        parts = []
        for name, books in changes.books.items():
            parts += [self.label(name, b) for b in books] or [f"{name}: cleared"]
        return "saved daily P&L: " + "; ".join(parts)
