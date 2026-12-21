"""The user's trades and daily P&L as ``trades.json`` and ``pnl.json``.

The rows are ``nyu_trades`` and ``nyu_pnl_daily``; every save is checked by
the history schema the skills read with (``history.py`` in the risk-dashboard
skill, loaded here by its path, as ``positions_file`` loads its schema). A
save replaces the user's rows of that file in one transaction. The files are
written one row a line rather than through the profile folder's indented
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
from src.server.pack_api.user_data import (
    Plan,
    ProfileFile,
    Rows,
    UserDataValidationError,
    fetch_rows,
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


async def _fetch(conn: Any, query: str, user_id: str) -> Rows:
    if conn is None:
        from src.server.pack_api.db import get_db_connection

        async with get_db_connection() as own:
            return await fetch_rows(own, query, user_id)
    return await fetch_rows(conn, query, user_id)


# ---- trades

_SELECT_TRADES = """
    SELECT portfolio, trade_date, symbol, instrument_type, quantity, price, strike,
           expiry, option_right, underlying, multiplier, fees, strategy, notes
    FROM nyu_trades
    WHERE user_id = %s
    ORDER BY trade_order
"""

_TRADES_README = """\
## trades.json

The user's trades, one a line, oldest first, kept in the database and private
to them. Quantity is signed: buy +, sell -. Add a trade blotter or a single
trade through the import-portfolio skill; the server checks every save and
keeps nothing until all of it passes. At most 240 KB as saved (about 1,500
trades): keep the most recent. Read it with code (`history.load_trades`),
not whole into the conversation.

```json
{"trades": [
{"portfolio": "pm_equity", "date": "2026-03-02", "symbol": "NVDA", "instrument_type": "equity", "quantity": 2000, "price": 118.4, "strategy": "core_long"}
]}
```

"""


def _trade(row: dict[str, Any]) -> Any:
    return schema().Trade(
        portfolio=row["portfolio"],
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
    )


class TradesFile(ProfileFile[Rows, list[Any], list[Any] | None]):
    readme = _TRADES_README

    async def fetch(self, user_id: str, conn: Any = None) -> Rows:
        return await _fetch(conn, _SELECT_TRADES, user_id)

    def render(self, rows: Rows) -> tuple[str, str]:
        text = schema().trades_text([_trade(r) for r in rows])
        return text, _version(text)

    async def parse(
        self, user_id: str, call: CallContext, content: str, served: str | None
    ) -> list[Any]:
        rules = schema()
        try:
            return rules.parse_trades(
                parse_json(content, TRADES_FILE), today=date.today()
            )
        except rules.PortfolioValidationError as e:
            raise _refused(TRADES_FILE, e) from None

    def plan(
        self, call: CallContext, parsed: list[Any], rows: Rows
    ) -> Plan[list[Any] | None]:
        old = [_trade(r) for r in rows]
        if [t.to_row() for t in parsed] == [t.to_row() for t in old]:
            return Plan(None)
        kept = {repr(t.to_row()) for t in parsed}
        gone = [
            f"{t.portfolio}: {t.date} {t.key} {t.quantity:g}"
            for t in old
            if repr(t.to_row()) not in kept
        ]
        return Plan(parsed, gone)

    async def commit(
        self, user_id: str, changes: list[Any] | None, conn: Any
    ) -> str | None:
        if changes is None:
            return None
        values = [
            (
                user_id,
                order,
                t.portfolio,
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
            )
            for order, t in enumerate(changes)
        ]
        async with conn.cursor() as cur:
            await cur.execute("DELETE FROM nyu_trades WHERE user_id = %s", (user_id,))
            if values:
                await cur.executemany(
                    """
                    INSERT INTO nyu_trades (
                        user_id, trade_order, portfolio, trade_date, symbol,
                        instrument_type, quantity, price, strike, expiry,
                        option_right, underlying, multiplier, fees, strategy, notes
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    values,
                )
        counts: dict[str, int] = {}
        for t in changes:
            counts[t.portfolio] = counts.get(t.portfolio, 0) + 1
        span = f", {changes[0].date} to {changes[-1].date}" if changes else ""
        by = ", ".join(f"{k} {v}" for k, v in counts.items()) or "none"
        return f"saved {len(changes)} trades ({by}){span}"


# ---- daily P&L

_SELECT_PNL = """
    SELECT portfolio, pnl_date, strategy, column_order, pnl, gross_exposure
    FROM nyu_pnl_daily
    WHERE user_id = %s
    ORDER BY portfolio, pnl_date, column_order
"""

_PNL_README = """\
## pnl.json

The user's recorded daily P&L, one row a portfolio-day, portfolios in name order: the gross exposure,
then each strategy's dollar P&L (one column `pnl` when the book has no split).
Kept in the database and private to them; add a P&L history through the
import-portfolio skill. The performance skills use it in place of a replay of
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


def _pnl_books(rows: Rows) -> list[Any]:
    rules = schema()
    by_book: dict[str, dict[str, Any]] = {}
    for row in rows:
        book = by_book.setdefault(row["portfolio"], {"cols": {}, "days": {}})
        book["cols"].setdefault(row["column_order"], row["strategy"])
        day = book["days"].setdefault(row["pnl_date"], {"gross": None, "values": {}})
        if row["gross_exposure"] is not None:
            day["gross"] = float(row["gross_exposure"])
        day["values"][row["strategy"]] = _num(row["pnl"])
    out = []
    for name, book in sorted(by_book.items()):
        strategies = tuple(book["cols"][k] for k in sorted(book["cols"]))
        out.append(
            rules.PnlBook(
                name,
                strategies,
                tuple(
                    (d, v["gross"], tuple(v["values"].get(s) for s in strategies))
                    for d, v in sorted(book["days"].items())
                ),
            )
        )
    return out


class PnlFile(ProfileFile[Rows, list[Any], list[Any] | None]):
    readme = _PNL_README

    async def fetch(self, user_id: str, conn: Any = None) -> Rows:
        return await _fetch(conn, _SELECT_PNL, user_id)

    def render(self, rows: Rows) -> tuple[str, str]:
        text = schema().pnl_text(_pnl_books(rows))
        return text, _version(text)

    async def parse(
        self, user_id: str, call: CallContext, content: str, served: str | None
    ) -> list[Any]:
        rules = schema()
        try:
            return rules.parse_pnl(parse_json(content, PNL_FILE), today=date.today())
        except rules.PortfolioValidationError as e:
            raise _refused(PNL_FILE, e) from None

    def plan(
        self, call: CallContext, parsed: list[Any], rows: Rows
    ) -> Plan[list[Any] | None]:
        old = _pnl_books(rows)
        # Kept in name order, so a rewrite in another order changes nothing.
        if sorted(
            (b.name, b.to_entry()["columns"], b.to_entry()["rows"]) for b in parsed
        ) == sorted(
            (b.name, b.to_entry()["columns"], b.to_entry()["rows"]) for b in old
        ):
            return Plan(None)
        new_days = {(b.name, d) for b in parsed for d, _, _ in b.rows}
        gone: list[str] = []
        for b in old:
            lost = [d for d, _, _ in b.rows if (b.name, d) not in new_days]
            if lost:
                gone.append(f"{b.name}: {len(lost)} day(s), {lost[0]} to {lost[-1]}")
        return Plan(parsed, gone)

    async def commit(
        self, user_id: str, changes: list[Any] | None, conn: Any
    ) -> str | None:
        if changes is None:
            return None
        values = [
            (user_id, b.name, d, s, i, v, gross)
            for b in changes
            for d, gross, row in b.rows
            for i, (s, v) in enumerate(zip(b.strategies, row))
        ]
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM nyu_pnl_daily WHERE user_id = %s", (user_id,)
            )
            if values:
                await cur.executemany(
                    """
                    INSERT INTO nyu_pnl_daily (
                        user_id, portfolio, pnl_date, strategy, column_order, pnl, gross_exposure
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    values,
                )
        parts = [
            f"{b.name} {len(b.rows)} days ({b.rows[0][0]} to {b.rows[-1][0]})"
            for b in changes
            if b.rows
        ]
        return "saved daily P&L: " + ("; ".join(parts) or "none")
