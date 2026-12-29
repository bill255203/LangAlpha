"""A portfolio as the dashboard's widget shows it: holdings, market value,
unrealised P&L and where it stands against its risk limits. Reads only.

What a person sees is ``funds.fetch_scope``'s answer, as in their profile
files: a management reader gets each fund's netted total and no book.

A figure that can't be known is null with the reason beside it, never 0, and a
book is ``ok`` only when every limit was measured on every holding:

- no price: the holding stays listed, and the totals say how many they miss;
- no cost: a holding the trades don't reach, or disagree on, has no
  unrealised P&L;
- no NAV: every limit is a share of NAV, so the status is ``no_nav``; the
  figures shown use gross exposure in its place and are marked estimated.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from src.packs.nyu_risk import funds
from src.packs.nyu_risk.funds_file import limits_schema
from src.packs.nyu_risk.history_files import PnlFile, TradesFile
from src.packs.nyu_risk.history_files import schema as history_schema
from src.packs.nyu_risk.positions_file import PositionsFile
from src.packs.nyu_risk.positions_file import schema as positions_schema

logger = logging.getLogger(__name__)

_SCRIPT = Path(__file__).resolve().parent / "valuation.py"
#: Past this the price source is not answering; most books take 10 to 20 s.
TIMEOUT_S = 75
#: Daily closes and a few option quotes: a quarter of an hour is fresh enough.
PRICED_TTL_S = 15 * 60
#: A failure is kept just long enough that open dashboards don't pile on.
FAILED_TTL_S = 60
#: What the pricing process gets of the server's environment: no credential.
_ENV = (
    "PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
)
_EPS = 1e-6


class NoSuchPortfolio(LookupError):
    """No portfolio of this name that the reader may see."""


# ---- what is stored


@dataclass(frozen=True)
class BookData:
    book: funds.Book
    positions: list[Any]
    trades: list[Any]
    #: Each recorded day's P&L, oldest first; None when none is recorded.
    pnl: list[float] | None
    nav: float | None
    fund_limits: dict[str, Any]
    book_limits: dict[str, Any]


async def list_books(conn: Any, user_id: str) -> list[funds.Book]:
    """Every book the reader may see, the shared funds' before their own."""
    books = (await funds.fetch_scope(conn, user_id)).books.values()
    return sorted(books, key=lambda b: (b.fund.personal, b.fund.name, b.name))


async def fetch_book(conn: Any, user_id: str, name: str) -> BookData:
    book = (await funds.fetch_scope(conn, user_id)).books.get(name)
    if book is None:
        raise NoSuchPortfolio(name)
    # A fund's total is made of its books' rows, which leave here only summed.
    ids = dict(book.nets) or {book.book_id: book.name}
    if book.nets:
        positions = await PositionsFile().fetch_aggregate(conn, book)
        pnl = await PnlFile().fetch_aggregate(conn, book)
    else:
        positions = (await PositionsFile().fetch_items(conn, ids)).get(name, [])
        pnl = (await PnlFile().fetch_items(conn, ids)).get(name, [])
    trades = [t for ts in (await TradesFile().fetch_items(conn, ids)).values() for t in ts]
    risk = await funds.rows(
        conn,
        "SELECT b.nav, b.limits, f.limits AS fund_limits"
        " FROM nyu_books b JOIN nyu_funds f ON f.fund_id = b.fund_id"
        " WHERE b.book_id = ANY(%s::uuid[])",
        list(ids),
    )
    navs = [r["nav"] for r in risk]
    return BookData(
        book=book,
        positions=positions,
        trades=trades,
        pnl=[sum(v for v in values if v is not None) for _, _, values in pnl[0].rows]
        if pnl
        else None,
        # The fund's NAV is its books' sum, known only when each is.
        nav=float(sum(navs)) if navs and None not in navs else None,
        fund_limits=(risk[0]["fund_limits"] or {}) if risk else {},
        book_limits=(risk[0]["limits"] or {}) if risk and not book.nets else {},
    )


# ---- pricing it


def _request(data: BookData) -> str:
    name = data.book.name
    return json.dumps(
        {
            "name": name,
            "positions": positions_schema().book_payload({name: data.positions}),
            "trades": history_schema().trades_text(
                sorted(data.trades, key=lambda t: t.date)
            ),
        }
    )


async def _run_valuation(request: str) -> dict[str, Any] | None:
    """The pricing program's answer, or None when it failed or took too long."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", str(_SCRIPT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={k: os.environ[k] for k in _ENV if k in os.environ},
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(request.encode()), TIMEOUT_S)
    except TimeoutError:
        logger.warning("nyu_risk valuation took over %ss", TIMEOUT_S)
        return None
    finally:
        # Also when the reader left: nobody waits for the answer any more.
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        logger.warning("nyu_risk valuation failed: %s", err.decode(errors="replace")[-2000:])
        return None
    return json.loads(out)


async def value_book(data: BookData) -> dict[str, Any]:
    """{"as_of", "result"}: the book priced, from the cache every worker shares
    or by one run that others asking for the same book wait on."""
    from src.server.pack_api.cache import get_cache_client

    request = _request(data)
    # By content, so a changed position or trade is priced at once, and by day,
    # since an option's value depends on it.
    digest = hashlib.sha256(f"{date.today()}|{request}".encode()).hexdigest()
    key = f"nyu_risk:valuation:{digest}"
    lock, token = f"{key}:lock", uuid.uuid4().hex
    cache = get_cache_client()
    while True:
        cached = await cache.get(key)
        if cached is not None:
            return cached
        # False: another reader is pricing it. None: no Redis, so price it here.
        if await cache.acquire_lock(lock, token, (TIMEOUT_S + 10) * 1000) is not False:
            break
        await asyncio.sleep(0.5)
    try:
        result = await _run_valuation(request)
        answer = {"as_of": datetime.now(timezone.utc).isoformat(), "result": result}
        figures = (result or {}).get("figures")
        priced = bool(figures and figures["summary"]["n_priced"])
        await cache.set(key, answer, PRICED_TTL_S if priced else FAILED_TTL_S)
        return answer
    finally:
        await cache.release_lock(lock, token)


# ---- what the widget shows


def _unrealized(holding: dict[str, Any], lots: list[dict[str, Any]]) -> tuple[float | None, str | None]:
    """A holding's unrealised P&L from its lots, or why there is none."""
    if holding["price"] is None:
        return None, "no_price"
    if not lots:
        return None, "no_cost"
    if abs(sum(x["quantity"] for x in lots) - holding["quantity"]) > _EPS:
        return None, "trades_differ"
    # A trade's price is in its own currency, and a stand-in's price is not
    # the instrument's: neither can be set against the cost.
    if holding["currency"] != "USD" or (holding["price_source"] or "").startswith("proxy"):
        return None, "not_comparable"
    return sum(x["unrealized"] for x in lots), None


def _left_out(figures: dict[str, Any]) -> list[str]:
    """Holdings the risk figures miss, wholly or in part."""
    names = {h["key"] for h in figures["holdings"] if h["price"] is None}
    names |= {
        g["symbol"]
        for g in figures["gaps"]
        if "excluded" in g["issue"] or "out of VaR" in g["issue"]
    }
    for s in figures["stress"]:
        names |= set(s["excluded"] or [])
    return sorted(names)


def _limits(data: BookData, figures: dict[str, Any] | None) -> dict[str, Any]:
    lim = limits_schema()
    levels = lim.effective(data.fund_limits, data.book_limits)
    measured = lim.measure(figures, data.nav, data.pnl) if figures else {}
    no_nav = data.nav is None
    if no_nav and measured:
        # Gross over itself says nothing.
        measured["values"].pop("gross", None)
    if figures and set(figures["by_theme"]) <= {"(none)"}:
        # The engine reads an untagged book as 0% in any theme.
        measured["values"].pop("sector_net", None)
    rows = [
        {k: r[k] for k in ("limit", "value", "warn", "block", "status", "on")}
        for r in lim.check(measured, levels)
    ]
    left_out = _left_out(figures) if figures else []
    worst = {r["status"] for r in rows}
    if figures is None:
        status = "no_prices"
    elif no_nav:
        status = "no_nav"
    elif "block" in worst:
        status = "block"
    elif "warn" in worst:
        status = "warn"
    elif "unknown" in worst or left_out:
        status = "incomplete"
    else:
        status = "ok"
    return {
        "status": status,
        "nav": data.nav,
        "estimated": no_nav and figures is not None,
        "left_out": left_out,
        "rows": rows,
    }


def build_view(data: BookData, valued: dict[str, Any]) -> dict[str, Any]:
    result = valued["result"]
    figures = (result or {}).get("figures")
    if figures and not figures["summary"]["n_priced"]:
        figures = None
    expired = set((result or {}).get("expired", []))
    priced = {h["key"]: h for h in figures["holdings"]} if figures else {}
    lots: dict[str, list[dict[str, Any]]] = {}
    for lot in (result or {}).get("lots", []):
        lots.setdefault(lot["key"], []).append(lot)

    holdings = []
    for p in data.positions:
        if p.key in expired:
            continue
        h = priced.get(p.key) or {
            "key": p.key,
            "quantity": p.quantity,
            "currency": p.currency,
            "price": None,
            "price_source": None,
            "market_value": None,
            "exposure": None,
        }
        pnl, why = _unrealized(h, lots.get(p.key, []))
        if p.instrument_type == "cash":
            pnl, why = None, "cash"
        holdings.append(
            {
                "key": p.key,
                "instrument_type": p.instrument_type,
                "quantity": p.quantity,
                "price": h["price"],
                "price_source": h["price_source"],
                "market_value": h["market_value"],
                "exposure": h["exposure"],
                # A fund's total gives the sum below, not what its books paid.
                "unrealized": None if data.book.nets else pnl,
                "unrealized_missing": why,
                "_pnl": pnl,
            }
        )
    holdings.sort(key=lambda h: (h["exposure"] is None, -abs(h["exposure"] or 0), h["key"]))

    counted = [h for h in holdings if h["unrealized_missing"] != "cash"]
    known = [h.pop("_pnl") for h in holdings]
    known = [x for x in known if x is not None]
    # Lots the positions no longer show: closed outside the trades, or books of
    # one fund that offset. Their P&L is missing from the sum.
    shown = {h["key"] for h in holdings}
    unseen = len([k for k in lots if k not in shown])
    n_priced = len([h for h in holdings if h["price"] is not None])
    summary = (figures or {}).get("summary", {})
    return {
        "prices_as_of": summary.get("prices_as_of"),
        "computed_at": valued["as_of"],
        "market_value": summary.get("market_value"),
        "n_holdings": len(holdings),
        "n_priced": n_priced,
        "unrealized": sum(known) if known else None,
        "n_unrealized": len(known),
        "n_unrealized_of": len(counted) + unseen,
        "has_trades": bool(data.trades),
        "expired": sorted(expired),
        "holdings": holdings,
        "limits": _limits(data, figures),
    }


# ---- a trade checked on the server


async def check_trade(data: BookData, trade: dict[str, Any], theme: str = "") -> dict[str, Any]:
    """The book's limits after one trade, computed here and not taken from
    the agent: the same measure and verdict as the risk engine's
    ``check_limits``, the traded name and theme included.

    {"decision": ok|warn|block|unverified, "reasons", "warnings", "after":
    [rows], "nav", "nav_source"}. ``unverified`` (no price for the book or
    the trade, pricing failed or timed out, a trade that doesn't parse) is
    treated as a block by the caller: a fill nobody could check is never
    put to the person."""
    name = data.book.name
    request = json.loads(_request(data))
    request["trade"] = {"portfolio": name, "date": date.today().isoformat(), **trade}
    request["theme"] = theme
    result = await _run_valuation(json.dumps(request))

    def unverified(why: str) -> dict[str, Any]:
        return {"decision": "unverified", "reasons": [why], "warnings": [], "after": [],
                "nav": data.nav, "nav_source": None}

    if result is None:
        return unverified("the prices could not be fetched in time; try again later")
    if result.get("problems"):
        return unverified("the fill does not parse: " + "; ".join(result["problems"]))
    after = result.get("after")
    if after is None:
        # The trade closes the book: nothing is left at risk.
        return {"decision": "ok", "reasons": [], "warnings": [], "after": [],
                "nav": data.nav, "nav_source": "funds.json" if data.nav else None}
    symbol = str(trade.get("symbol", "")).upper()
    mine = [h for h in after["holdings"] if (h.get("symbol") or "").upper() == symbol]
    if any(h["price"] is None for h in mine) or not after["summary"].get("n_priced"):
        return unverified(f"no price for {symbol}: its size against the limits is unknown")
    before = result.get("figures")
    if before is not None and not before["summary"].get("n_priced"):
        return unverified("no price for the book: its limits are unknown")

    lim = limits_schema()
    levels = lim.effective(data.fund_limits, data.book_limits)
    empty = {"summary": {}, "holdings": [], "by_theme": {}}
    m_before = lim.measure(before or empty, data.nav, data.pnl)
    m_after = lim.measure(after, data.nav, data.pnl)
    rows_before, rows_after = lim.check(m_before, levels), lim.check(m_after, levels)
    traded = lim.traded_rows(
        m_before, m_after, levels,
        {str(trade.get("underlying") or symbol).upper()},
        {theme} if theme else set(),
    )
    gross_before = ((before or empty)["summary"].get("gross_exposure")) or 0.0
    gross_after = after["summary"].get("gross_exposure") or 0.0
    verdict = lim.pre_trade(
        rows_before, rows_after, adds_risk=gross_after > gross_before + _EPS, traded=traded
    )
    return {
        **verdict,
        "after": [{k: r[k] for k in ("limit", "value", "warn", "block", "status", "on")} for r in rows_after],
        "nav": m_after["nav"],
        "nav_source": m_after["nav_source"],
    }


#: How long the verdict a person was shown stays the one their answer acts on.
VERDICT_TTL_S = 2 * 60 * 60


async def check_trade_once(
    data: BookData, trade: dict[str, Any], theme: str = "", *, user_id: str = ""
) -> dict[str, Any]:
    """``check_trade``, kept for the same person, book, trade and day.

    The approval tool runs twice: once to ask, and again from the start when
    the person answers (the graph resumes a node by re-running it). Pricing
    again then could refuse a fill the person just approved, or record a
    verdict other than the one they read. So the verdict is kept by what it
    was computed from; a changed position or trade, or a new day, computes
    a new one. An ``unverified`` verdict is never kept: it asks no one. The
    fill is still checked again when it is recorded (``ledger.record_fill``).
    Without Redis nothing is kept and the answer prices again."""
    from src.server.pack_api.cache import get_cache_client

    asked = json.dumps(
        {"user": user_id, "book": _request(data), "trade": trade, "theme": theme,
         "nav": data.nav, "limits": [data.fund_limits, data.book_limits], "pnl": data.pnl},
        sort_keys=True, default=str,
    )
    key = "nyu_risk:fill_check:" + hashlib.sha256(f"{date.today()}|{asked}".encode()).hexdigest()
    cache = get_cache_client()
    kept = await cache.get(key)
    if kept is not None:
        return kept
    verdict = await check_trade(data, trade, theme)
    if verdict["decision"] != "unverified":
        await cache.set(key, verdict, VERDICT_TTL_S)
    return verdict
