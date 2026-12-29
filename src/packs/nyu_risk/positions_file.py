"""Every portfolio a person reaches as ``.agents/user/profile/positions.json``.

The rows are ``nyu_positions``, by book (``nyu_books``), and the books belong
to funds people share (``funds.py``). Every save is checked by the positions
schema the refresh script reads them with (``positions.py`` in the
risk-dashboard skill, loaded here by its path: only a skill's folder reaches
the computer, so the schema lives there and the server borrows it), then
compared book by book (``book_files.py``).
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
from collections.abc import Mapping
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType, ModuleType
from typing import Any

from harness.agent.parts import CallContext
from src.packs.nyu_risk import funds
from src.packs.nyu_risk.book_files import BookFile, Changes, Parsed
from src.server.pack_api.user_data import (
    DbJsonFile,
    UserDataValidationError,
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
    SELECT book_id::text, symbol, instrument_type, quantity, strike, expiry,
           option_right, underlying, multiplier, strategy, theme, proxy,
           mark_price, currency, duration, notes
    FROM nyu_positions
    WHERE book_id = ANY(%s::uuid[])
    ORDER BY position_order
"""

_README = """\
## positions.json

Every portfolio (book) the user reaches: their own, and the books of the funds
they belong to (see funds.json). A book marked `"access": "read"` is someone
else's to change; leave it as it is. A new portfolio goes to the user's
personal fund, or to the fund its `fund` names (made, with the user as admin,
if no fund has that name). Write it to import or change positions (the
import-portfolio skill says how); the server checks every save and keeps
nothing until all of it passes.

```json
{"portfolios": [{"name": "pm_equity", "fund": "stern_fund", "pm": "Alice Chen", "benchmark": "SPY", "positions": [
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


def _num(v: Any) -> float | None:
    return None if v is None else float(v)


def _position(name: str, row: dict[str, Any]) -> Any:
    """A stored row as the schema's position, unchecked: the save checked it."""
    return schema().Position(
        portfolio=name,
        symbol=row["symbol"],
        instrument_type=row["instrument_type"],
        quantity=float(row["quantity"]),
        strike=_num(row["strike"]),
        expiry=row["expiry"],
        right=row["option_right"],
        underlying=row["underlying"],
        multiplier=float(row["multiplier"]),
        strategy=row["strategy"],
        theme=row["theme"],
        proxy=row["proxy"],
        mark_price=_num(row["mark_price"]),
        currency=row["currency"],
        notes=row["notes"],
        duration=_num(row["duration"]),
    )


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


class PositionsFile(BookFile):
    readme = _README
    file = POSITIONS_FILE
    meta_fields = ("pm", "benchmark", "description")

    async def fetch_items(
        self, conn: Any, books: dict[str, str]
    ) -> dict[str, list[Any]]:
        out: dict[str, list[Any]] = {}
        for row in await funds.rows(conn, _SELECT, list(books)):
            name = books[row["book_id"]]
            out.setdefault(name, []).append(_position(name, row))
        return out

    async def fetch_aggregate(self, conn: Any, book: funds.Book) -> list[Any]:
        """Every book of the fund netted by instrument; a tag the books
        disagree on reads "multiple", except a theme, which is left empty
        (``_same_theme``)."""
        names = dict(book.nets)
        merged: dict[str, Any] = {}
        for row in await funds.rows(conn, _SELECT, list(names)):
            p = _position(book.name, row)
            q = merged.get(p.key)
            if q is None:
                merged[p.key] = dataclasses.replace(p, notes="")
                continue
            merged[p.key] = dataclasses.replace(
                q,
                quantity=q.quantity + p.quantity,
                strategy=q.strategy if q.strategy == p.strategy else "multiple",
                theme=_same_theme(q.theme, p.theme),
                notes="",
            )
        return [
            dataclasses.replace(p, theme="") if p.theme == _CONFLICT else p
            for p in merged.values()
            if abs(p.quantity) > 1e-9
        ]

    def render_items(
        self, scope: funds.Scope, items: dict[str, list[Any]]
    ) -> tuple[str, str]:
        meta = {name: scope.books[name].meta() for name in items}
        return render_payload(stamp_version(schema().book_payload(items, meta)))

    def key(self, item: Any) -> Any:
        return item.to_row()

    def label(self, name: str, item: Any) -> str:
        return f"{name}: {item.key}"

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
        return Parsed(books, rules.book_meta(payload), expired)

    async def write_book(self, conn: Any, book_id: str, items: list[Any]) -> None:
        values = [
            (
                book_id,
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
            for order, p in enumerate(items)
        ]
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM nyu_positions WHERE book_id = %s", (book_id,)
            )
            if values:
                await cur.executemany(
                    """
                    INSERT INTO nyu_positions (
                        book_id, position_order, symbol, instrument_type,
                        quantity, strike, expiry, option_right, underlying, multiplier,
                        strategy, theme, proxy, mark_price, currency, duration, notes
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    values,
                )

    async def update_meta(self, conn: Any, book_id: str, meta: dict[str, str]) -> None:
        async with conn.cursor() as cur:
            await cur.execute(
                "UPDATE nyu_books SET pm = %s, benchmark = %s, description = %s WHERE book_id = %s",
                (
                    meta.get("pm", ""),
                    meta.get("benchmark", ""),
                    meta.get("description", ""),
                    book_id,
                ),
            )

    def report(self, changes: Changes) -> str:
        new = {b.name for b in changes.new}
        parts = []
        for name, items in changes.books.items():
            tag = " (new)" if name in new else " (cleared)" if not items else ""
            parts.append(f"{name} {len(items)}{tag}")
        report = "saved positions: " + ", ".join(parts)
        expired = [e for e in changes.notes if e.split(":", 1)[0] in changes.books]
        if expired:
            report += "; expired, which the refresh leaves out: " + "; ".join(expired)
        return report


def _files() -> Mapping[str, DbJsonFile[Any, Any, Any]]:
    from src.packs.nyu_risk.funds_file import FUNDS_FILE, FundsFile
    from src.packs.nyu_risk.history_files import (
        PNL_FILE,
        TRADES_FILE,
        PnlFile,
        TradesFile,
    )

    return MappingProxyType(
        {
            POSITIONS_FILE: PositionsFile(),
            TRADES_FILE: TradesFile(),
            PNL_FILE: PnlFile(),
            FUNDS_FILE: FundsFile(),
        }
    )


FILES: Mapping[str, DbJsonFile[Any, Any, Any]] = _files()


class NyuRiskUserData:
    async def holds_any(self, user_id: str) -> bool:
        from src.server.pack_api.db import get_db_connection

        async with get_db_connection() as conn:
            found = await funds.rows(
                conn,
                """
                SELECT 1 FROM nyu_positions p
                JOIN nyu_books b ON b.book_id = p.book_id
                JOIN nyu_fund_members m ON m.fund_id = b.fund_id
                WHERE m.user_id = %s AND (m.role <> 'pm' OR b.pm_user_id = %s)
                LIMIT 1
                """,
                user_id,
                user_id,
            )
        return bool(found)

    async def activity(self, user_id: str) -> str:
        return ""

    def profile_files(self) -> Mapping[str, DbJsonFile[Any, Any, Any]]:
        return FILES
