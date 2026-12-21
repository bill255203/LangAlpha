"""The user's portfolios as ``.agents/user/profile/positions.json``.

The rows are ``nyu_positions``; the agent reads and writes them as one file,
and every save is checked by the positions schema the refresh script reads
them with (``positions.py`` in the risk-dashboard skill, loaded here by its
path: only a skill's folder reaches the computer, so the schema lives there
and the server borrows it). A save replaces the user's rows in one
transaction.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Mapping
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType, ModuleType
from typing import Any, NamedTuple

from harness.agent.parts import CallContext
from src.server.pack_api.user_data import (
    DbJsonFile,
    Plan,
    ProfileFile,
    Rows,
    UserDataValidationError,
    fetch_rows,
    parse_json,
    render_payload,
    stamp_version,
)

POSITIONS_FILE = "positions.json"

_SCHEMA = (
    Path(__file__).resolve().parent
    / "plugins/nyu_portfolio_risk/skills/risk-dashboard/scripts/positions.py"
)

_SELECT = """
    SELECT portfolio, symbol, instrument_type, quantity, strike, expiry,
           option_right, underlying, multiplier, strategy, theme, proxy,
           mark_price, currency, duration, notes
    FROM nyu_positions
    WHERE user_id = %s
    ORDER BY position_order
"""

_README = """\
## positions.json

The user's portfolios for the risk skills, kept in the database and private to
them. Write it to import or change positions (the import-portfolio skill says
how); the server checks every save and keeps nothing until all of it passes.

```json
{"portfolios": [{"name": "pm_equity", "positions": [
  {"symbol": "NVDA", "instrument_type": "equity", "quantity": 9000, "strategy": "core_long", "theme": "ai_semis"},
  {"symbol": "SPY 270319P700", "instrument_type": "option", "quantity": -50, "strike": 700, "expiry": "2027-03-19", "right": "P", "underlying": "SPY"}
]}]}
```

Field rules: `.agents/skills/risk-dashboard/references/conventions.md`.

"""


@lru_cache(maxsize=1)
def schema() -> ModuleType:
    """The positions schema module, loaded once."""
    name = "nyu_risk_positions_schema"
    spec = importlib.util.spec_from_file_location(name, _SCHEMA)
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve their annotations through sys.modules.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Parsed(NamedTuple):
    books: dict[str, list[Any]]
    expired: list[str]


def _position(row: dict[str, Any]) -> Any:
    """A stored row as the schema's position, unchecked: the save checked it."""
    num = lambda v: None if v is None else float(v)  # noqa: E731
    return schema().Position(
        portfolio=row["portfolio"],
        symbol=row["symbol"],
        instrument_type=row["instrument_type"],
        quantity=float(row["quantity"]),
        strike=num(row["strike"]),
        expiry=row["expiry"],
        right=row["option_right"],
        underlying=row["underlying"],
        multiplier=float(row["multiplier"]),
        strategy=row["strategy"],
        theme=row["theme"],
        proxy=row["proxy"],
        mark_price=num(row["mark_price"]),
        currency=row["currency"],
        notes=row["notes"],
        duration=num(row["duration"]),
    )


def _books(rows: Rows) -> dict[str, list[Any]]:
    books: dict[str, list[Any]] = {}
    for row in rows:
        books.setdefault(row["portfolio"], []).append(_position(row))
    return books


def _labels(books: dict[str, list[Any]]) -> set[str]:
    return {f"{name}: {p.key}" for name, ps in books.items() for p in ps}


class PositionsFile(ProfileFile[Rows, Parsed, Parsed | None]):
    readme = _README

    async def fetch(self, user_id: str, conn: Any = None) -> Rows:
        if conn is None:
            from src.server.pack_api.db import get_db_connection

            async with get_db_connection() as own:
                return await fetch_rows(own, _SELECT, user_id)
        return await fetch_rows(conn, _SELECT, user_id)

    def render(self, rows: Rows) -> tuple[str, str]:
        return render_payload(stamp_version(schema().book_payload(_books(rows))))

    async def parse(
        self, user_id: str, call: CallContext, content: str, served: str | None
    ) -> Parsed:
        payload = parse_json(content, POSITIONS_FILE)
        rules = schema()
        try:
            books, expired = rules.parse_book(
                payload, today=date.today(), keep_expired=True
            )
        except rules.PortfolioValidationError as e:
            where, what = e.problems[0]
            raise UserDataValidationError(
                error_type="schema_error",
                file=POSITIONS_FILE,
                field_path=where,
                hint=what,
                problems=list(e.problems),
            ) from None
        return Parsed(books, expired)

    def plan(
        self, call: CallContext, parsed: Parsed, rows: Rows
    ) -> Plan[Parsed | None]:
        rules = schema()
        old = _books(rows)
        if rules.book_payload(parsed.books) == rules.book_payload(old):
            return Plan(None)
        gone = sorted(_labels(old) - _labels(parsed.books))
        return Plan(parsed, gone)

    async def commit(
        self, user_id: str, changes: Parsed | None, conn: Any
    ) -> str | None:
        if changes is None:
            return None
        values = [
            (
                user_id,
                name,
                order,
                p.symbol,
                p.instrument_type,
                p.quantity,
                p.strike,
                p.expiry,
                p.right,
                p.underlying,
                p.multiplier,
                p.strategy,
                p.theme,
                p.proxy,
                p.mark_price,
                p.currency,
                p.duration,
                p.notes,
            )
            for order, (name, p) in enumerate(
                (name, p) for name, ps in changes.books.items() for p in ps
            )
        ]
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM nyu_positions WHERE user_id = %s", (user_id,)
            )
            if values:
                await cur.executemany(
                    """
                    INSERT INTO nyu_positions (
                        user_id, portfolio, position_order, symbol, instrument_type,
                        quantity, strike, expiry, option_right, underlying, multiplier,
                        strategy, theme, proxy, mark_price, currency, duration, notes
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    values,
                )
        counts = ", ".join(f"{name} {len(ps)}" for name, ps in changes.books.items())
        report = f"saved {len(values)} positions ({counts or 'none'})"
        if changes.expired:
            report += "; expired, which the refresh leaves out: " + "; ".join(
                changes.expired
            )
        return report


FILES: Mapping[str, DbJsonFile[Any, Any, Any]] = MappingProxyType(
    {POSITIONS_FILE: PositionsFile()}
)


class NyuRiskUserData:
    async def holds_any(self, user_id: str) -> bool:
        from src.server.pack_api.db import get_db_connection

        async with get_db_connection() as conn:
            found = await fetch_rows(
                conn,
                "SELECT 1 AS held FROM nyu_positions WHERE user_id = %s LIMIT 1",
                user_id,
            )
        return bool(found)

    async def activity(self, user_id: str) -> str:
        return ""

    def profile_files(self) -> Mapping[str, DbJsonFile[Any, Any, Any]]:
        return FILES
