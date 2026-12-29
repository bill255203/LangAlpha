"""The history schema: a user's trades and daily P&L, checked in one place.

Two files of ``.agents/user/profile/``, each the user's database rows:

``trades.json``, one trade a line, quantity signed (buy +, sell -)::

    {"trades": [
     {"portfolio": "pm_equity", "date": "2026-03-02", "symbol": "NVDA", "instrument_type": "equity",
      "quantity": 2000, "price": 118.4, "strategy": "core_long"}
    ]}

``pnl.json``, one row a portfolio-day: the gross exposure, then each strategy's
dollar P&L (a book with no strategy split has the one column ``pnl``)::

    {"portfolios": [
     {"name": "pm_equity", "columns": ["date", "gross_exposure", "core_long", "index_hedge"],
      "rows": [
       ["2026-03-02", 21500000, 41250.5, -8120.0]
      ]}
    ]}

The server checks every save with these rules (``history_files.py`` in the pack
loads this file by its path) and the skills read the files through them.
Standard library only: the server imports it without the sandbox's packages.
Both files pass through the computer's file mount, which holds at most 256 KB
a file, so each is capped below that as written.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any


def _positions_schema():
    """``positions.py`` beside this file: imported by name where the folder is
    on the path (the skills), by its path where it is not (the server)."""
    try:
        import positions
    except ImportError:
        import importlib.util
        import sys

        name = "nyu_risk_positions_schema"
        if name not in sys.modules:
            spec = importlib.util.spec_from_file_location(
                name, Path(__file__).with_name("positions.py")
            )
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
        return sys.modules[name]
    return positions


_schema = _positions_schema()
INSTRUMENT_TYPES = _schema.INSTRUMENT_TYPES
NAME_RE = _schema.NAME_RE
PortfolioValidationError = _schema.PortfolioValidationError

#: The most a file may hold as the server writes it: under the mount's 256 KB.
MAX_BYTES = 240_000
MAX_STRATEGIES = 12
TRADE_FIELDS = (
    "portfolio",
    "date",
    "symbol",
    "instrument_type",
    "quantity",
    "price",
    "strike",
    "expiry",
    "right",
    "underlying",
    "multiplier",
    "fees",
    "strategy",
    "notes",
    "fill_id",
)
#: A fill's own id (from the broker, the simulator or ``ledger.record_fill``),
#: unique within its book, so one fill is never counted twice.
_FILL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_STRATEGY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _./&-]{0,99}$")
_TEXT_MAX = {"symbol": 50, "underlying": 50, "strategy": 100, "notes": 300}


@dataclass(frozen=True)
class Trade:
    portfolio: str
    date: date
    symbol: str
    instrument_type: str
    quantity: float
    price: float
    strike: float | None = None
    expiry: date | None = None
    right: str | None = None
    underlying: str | None = None
    multiplier: float = 1.0
    fees: float = 0.0
    strategy: str = ""
    notes: str = ""
    fill_id: str = ""

    @property
    def key(self) -> str:
        """The instrument, as ``positions.json`` labels it."""
        if self.instrument_type == "option":
            return f"{self.underlying} {self.expiry.isoformat()} {self.strike:g}{self.right}"
        return self.symbol

    @property
    def notional(self) -> float:
        return self.quantity * self.price * self.multiplier

    def to_row(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            "portfolio": self.portfolio,
            "date": self.date.isoformat(),
            "symbol": self.symbol,
            "instrument_type": self.instrument_type,
            "quantity": _plain(self.quantity),
            "price": _plain(self.price),
        }
        if self.instrument_type == "option":
            row.update(
                strike=_plain(self.strike),
                expiry=self.expiry.isoformat(),
                right=self.right,
                underlying=self.underlying,
            )
        if self.multiplier != 1.0 or self.instrument_type in ("option", "future"):
            row["multiplier"] = _plain(self.multiplier)
        if self.fees:
            row["fees"] = _plain(self.fees)
        if self.strategy:
            row["strategy"] = self.strategy
        if self.notes:
            row["notes"] = self.notes
        if self.fill_id:
            row["fill_id"] = self.fill_id
        return row


@dataclass(frozen=True)
class PnlBook:
    """One portfolio's daily P&L: ``rows`` are (date, gross exposure or None,
    one dollar P&L per strategy, None where it has no figure)."""

    name: str
    strategies: tuple[str, ...]
    rows: tuple[tuple[date, float | None, tuple[float | None, ...]], ...]

    def to_entry(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "columns": ["date", "gross_exposure", *self.strategies],
            "rows": [
                [d.isoformat(), _plain(g), *(_plain(v) for v in values)]
                for d, g, values in self.rows
            ],
        }


def _plain(value: float | None) -> float | int | None:
    if value is None:
        return None
    value = round(float(value), 6)
    return int(value) if value.is_integer() else value


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("true/false is not a number")
    if isinstance(value, (int, float)):
        out = float(value)
    else:
        out = float(str(value).strip().replace(",", ""))
    if not math.isfinite(out):
        raise ValueError("not a finite number")
    return out


def _day(value: Any) -> date:
    return date.fromisoformat(str(value).strip()[:10])


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ValueError("true/false is not text")
    return str(value).strip()


def _check_size(text: str, what: str, problems: list[tuple[str, str]]) -> None:
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        problems.append(
            (
                "",
                f"{what} is {size // 1000} KB as saved; the most is {MAX_BYTES // 1000} KB. "
                "Keep the most recent history and leave older rows out",
            )
        )


# ---- trades


def parse_trade(
    row: Any, where: str, *, today: date
) -> tuple[Trade | None, list[tuple[str, str]]]:
    if not isinstance(row, dict):
        return None, [(where, "each trade is an object of fields")]
    problems: list[tuple[str, str]] = []
    unknown = sorted(set(row) - set(TRADE_FIELDS))
    if unknown:
        problems.append(
            (
                where,
                f"unknown field(s) {', '.join(unknown)}; the fields are {', '.join(TRADE_FIELDS)}",
            )
        )
    try:
        text = {
            f: _text(row.get(f))
            for f in (
                "portfolio",
                "symbol",
                "instrument_type",
                "right",
                "underlying",
                "strategy",
                "notes",
                "fill_id",
            )
        }
    except ValueError as e:
        return None, problems + [(where, str(e))]
    portfolio = text["portfolio"].lower()
    symbol = text["symbol"]
    itype = text["instrument_type"].lower()
    if symbol:
        where = f"{where} ({symbol})"
    if not NAME_RE.match(portfolio):
        problems.append(
            (where, f"portfolio {portfolio!r}: lower-case letters, digits, '-' or '_'")
        )
    if not symbol:
        problems.append((where, "symbol is empty"))
    if itype not in INSTRUMENT_TYPES:
        problems.append(
            (
                where,
                f"instrument_type {itype!r} is not one of {', '.join(sorted(INSTRUMENT_TYPES))}",
            )
        )
    for name, limit in _TEXT_MAX.items():
        if len(text[name]) > limit:
            problems.append((where, f"{name} is longer than {limit} characters"))
    try:
        day = _day(row.get("date"))
    except ValueError:
        problems.append((where, f"date {row.get('date')!r} is not YYYY-MM-DD"))
        day = None
    if day is not None and day > today:
        problems.append((where, f"date {day} is in the future"))
    try:
        quantity = _num(row.get("quantity"))
        price = _num(row.get("price"))
        strike = _num(row.get("strike"))
        multiplier = _num(row.get("multiplier"))
        fees = _num(row.get("fees")) or 0.0
    except ValueError as e:
        return None, problems + [(where, f"a numeric field does not parse ({e})")]
    if not quantity:
        problems.append((where, "quantity must be a non-zero number (buy +, sell -)"))
    if price is None or price < 0:
        problems.append((where, "price must be a number, zero or more"))
    if multiplier is not None and multiplier <= 0:
        problems.append((where, "multiplier must be positive"))
    if fees < 0:
        problems.append((where, "fees must not be negative"))
    expiry = right = None
    underlying = text["underlying"].upper() or None
    if itype == "option":
        try:
            expiry = _day(row.get("expiry"))
        except ValueError:
            problems.append(
                (where, f"option expiry {row.get('expiry')!r} is not YYYY-MM-DD")
            )
        right = {"C": "C", "CALL": "C", "P": "P", "PUT": "P"}.get(text["right"].upper())
        if right is None:
            problems.append((where, "option right must be C or P"))
        if strike is None or strike <= 0:
            problems.append((where, "an option needs a positive strike"))
        if not underlying:
            problems.append((where, "an option needs an underlying"))
        if multiplier is None:
            multiplier = 100.0
    elif strike is not None or row.get("expiry") or text["right"]:
        problems.append((where, "strike, expiry and right are for options only"))
    if itype == "future" and multiplier is None:
        problems.append((where, "a future needs its contract multiplier"))
    if text["fill_id"] and not _FILL_ID_RE.match(text["fill_id"]):
        problems.append(
            (where, "fill_id: letters, digits, '_', '.', ':' or '-', up to 64")
        )
    if problems:
        return None, problems
    return (
        Trade(
            portfolio=portfolio,
            date=day,
            symbol=symbol if itype == "option" else symbol.upper(),
            instrument_type=itype,
            quantity=quantity,
            price=price,
            strike=strike,
            expiry=expiry,
            right=right,
            underlying=underlying,
            multiplier=multiplier if multiplier is not None else 1.0,
            fees=fees,
            strategy=text["strategy"],
            notes=text["notes"],
            fill_id=text["fill_id"],
        ),
        [],
    )


def trades_text(trades: list[Trade]) -> str:
    """``trades.json`` as the server writes it: one trade a line."""
    lines = [
        json.dumps(t.to_row(), ensure_ascii=False, separators=(", ", ": "))
        for t in trades
    ]
    return '{"trades": [\n' + ",\n".join(lines) + ("\n" if lines else "") + "]}\n"


def parse_trades(payload: Any, *, today: date | None = None) -> list[Trade]:
    """Every trade checked, in date order (a day's trades as written).
    Raises ``PortfolioValidationError`` with every problem."""
    today = today or date.today()
    if not isinstance(payload, dict) or not isinstance(payload.get("trades"), list):
        raise PortfolioValidationError(
            [("", 'the file is {"trades": [{"portfolio": ..., "date": ..., ...}]}')]
        )
    problems: list[tuple[str, str]] = []
    extra = sorted(set(payload) - {"trades"})
    if extra:
        problems.append(
            ("", f'unknown key(s) {", ".join(extra)}; the file holds only "trades"')
        )
    trades: list[Trade] = []
    fills: dict[tuple[str, str], int] = {}
    for i, row in enumerate(payload["trades"]):
        trade, found = parse_trade(row, f"trades[{i}]", today=today)
        problems += found
        if trade is not None:
            if trade.fill_id:
                ident = (trade.portfolio, trade.fill_id)
                if ident in fills:
                    problems.append(
                        (
                            f"trades[{i}]",
                            f"fill_id {trade.fill_id} is already in {trade.portfolio}"
                            f" (trades[{fills[ident]}]): one fill is recorded once",
                        )
                    )
                    continue
                fills[ident] = i
            trades.append(trade)
    trades.sort(key=lambda t: (t.date, t.portfolio))
    if not problems:
        _check_size(trades_text(trades), "trades.json", problems)
    if problems:
        raise PortfolioValidationError(problems)
    return trades


# ---- daily P&L


def pnl_text(books: list[PnlBook]) -> str:
    """``pnl.json`` as the server writes it: one portfolio-day a line."""
    parts = []
    for book in books:
        entry = book.to_entry()
        head = json.dumps(
            {"name": entry["name"], "columns": entry["columns"]}, ensure_ascii=False
        )[:-1]
        rows = ",\n".join(
            "  " + json.dumps(r, separators=(", ", ": ")) for r in entry["rows"]
        )
        parts.append(" " + head + ', "rows": [\n' + rows + "\n ]}")
    return '{"portfolios": [\n' + ",\n".join(parts) + ("\n" if parts else "") + "]}\n"


def parse_pnl(payload: Any, *, today: date | None = None) -> list[PnlBook]:
    """Every portfolio's daily P&L checked, rows in date order.
    Raises ``PortfolioValidationError`` with every problem."""
    today = today or date.today()
    shape = '{"portfolios": [{"name": ..., "columns": ["date", "gross_exposure", <strategy>...], "rows": [[...]]}]}'
    if not isinstance(payload, dict) or not isinstance(payload.get("portfolios"), list):
        raise PortfolioValidationError([("", f"the file is {shape}")])
    problems: list[tuple[str, str]] = []
    extra = sorted(set(payload) - {"portfolios"})
    if extra:
        problems.append(
            ("", f'unknown key(s) {", ".join(extra)}; the file holds only "portfolios"')
        )
    books: list[PnlBook] = []
    names: set[str] = set()
    for i, entry in enumerate(payload["portfolios"]):
        at = f"portfolios[{i}]"
        if not isinstance(entry, dict):
            problems.append((at, f"each portfolio is {shape[16:-2]}"))
            continue
        unknown = sorted(set(entry) - {"name", "columns", "rows"})
        if unknown:
            problems.append(
                (
                    at,
                    f"unknown key(s) {', '.join(unknown)}; a portfolio holds name, columns and rows",
                )
            )
        name = _text(entry.get("name")).lower()
        if not NAME_RE.match(name):
            problems.append(
                (
                    f"{at}.name",
                    f"{name!r}: lower-case letters, digits, '-' or '_', up to 64",
                )
            )
        elif name in names:
            problems.append((f"{at}.name", f"a second entry for {name!r}; merge them"))
        names.add(name)
        label = name or at
        columns = entry.get("columns")
        if (
            not isinstance(columns, list)
            or len(columns) < 3
            or columns[:2] != ["date", "gross_exposure"]
        ):
            problems.append(
                (
                    f"{label}.columns",
                    'start with "date", "gross_exposure", then one or more strategies (or "pnl")',
                )
            )
            continue
        strategies = [_text(c) for c in columns[2:]]
        if len(strategies) > MAX_STRATEGIES:
            problems.append(
                (f"{label}.columns", f"at most {MAX_STRATEGIES} strategy columns")
            )
        bad = [s for s in strategies if not _STRATEGY_RE.match(s)]
        if bad:
            problems.append(
                (
                    f"{label}.columns",
                    f"strategy name(s) {bad} must start with a letter or digit, up to 100",
                )
            )
        if len(set(strategies)) != len(strategies):
            problems.append((f"{label}.columns", "a strategy column appears twice"))
        rows = entry.get("rows")
        if not isinstance(rows, list) or not rows:
            problems.append((f"{label}.rows", "at least one day"))
            continue
        kept: dict[date, tuple[date, float | None, tuple[float | None, ...]]] = {}
        for j, row in enumerate(rows):
            where = f"{label}.rows[{j}]"
            if not isinstance(row, list) or len(row) != len(columns):
                problems.append(
                    (
                        where,
                        f"each row has {len(columns)} values, in the columns' order",
                    )
                )
                continue
            try:
                day = _day(row[0])
            except ValueError:
                problems.append((where, f"date {row[0]!r} is not YYYY-MM-DD"))
                continue
            if day > today:
                problems.append((where, f"date {day} is in the future"))
            if day in kept:
                problems.append((where, f"a second row for {day}; one row a day"))
                continue
            try:
                gross = _num(row[1])
                values = tuple(_num(v) for v in row[2:])
            except ValueError as e:
                problems.append((where, f"a value does not parse ({e})"))
                continue
            if gross is not None and gross < 0:
                problems.append((where, "gross_exposure must not be negative"))
            if all(v is None for v in values):
                problems.append((where, "a day needs at least one P&L figure"))
            kept[day] = (day, gross, values)
        books.append(
            PnlBook(name, tuple(strategies), tuple(kept[d] for d in sorted(kept)))
        )
    if not problems:
        _check_size(pnl_text(books), "pnl.json", problems)
    if problems:
        raise PortfolioValidationError(problems)
    return books


# ---- reading, for the skills


def _profile(workspace: Path, name: str) -> Path:
    return workspace / ".agents" / "user" / "profile" / name


def load_trades(workspace: Path = Path(".")) -> list[Trade]:
    """The user's trades, oldest first; empty when they have none."""
    path = _profile(workspace, "trades.json")
    if not path.is_file():
        return []
    return parse_trades(json.loads(path.read_text(encoding="utf-8")))


def load_pnl(workspace: Path = Path(".")) -> list[PnlBook]:
    """The user's daily P&L, one entry a portfolio; empty when they have none."""
    path = _profile(workspace, "pnl.json")
    if not path.is_file():
        return []
    return parse_pnl(json.loads(path.read_text(encoding="utf-8")))
