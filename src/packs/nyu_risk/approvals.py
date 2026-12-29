"""A person's approval of one simulated fill, asked in the chat.

``approve_simulated_fill`` is a server-side tool on the main agent only (no
subagent and no workflow child is offered it). It puts the fill to the person
as a question the chat shows; the run stops until the person answers, and
only that answer resumes it, so the agent can't answer for them. On
"Approve" it writes an approval (``nyu_fill_approvals``) and hands back its
id, ``sim-...``, which the fill is recorded under. ``trades.json`` refuses a
new ``sim-`` fill that matches no unused approval (``check_sim_fills``), so a
simulated fill nobody approved is never saved. Nothing reaches a broker.

Before asking, the server prices the book with and without the fill and
judges it against the book's limits itself (``portfolio_view.check_trade``),
whatever ``risk_decision`` the agent passed: a fill past a block limit, or
one that can't be checked (no prices, pricing timed out), is refused unasked.
The question shows the server's verdict, and the person's answer acts on
that same verdict: the tool runs again from the start when they answer, and
the verdict is kept rather than priced a second time (``check_trade_once``).
"""

from __future__ import annotations

import json
import math
import uuid
from typing import Any

from src.packs.nyu_risk import funds

TOOL_NAME = "approve_simulated_fill"
APPROVE = "Approve simulated fill"
REJECT = "Reject"
#: A recorded price may differ from the approved one by this share at most.
PRICE_TOLERANCE = 1e-6

_INSERT = """
    INSERT INTO nyu_fill_approvals (
        approval_id, book_id, approved_by, symbol, instrument_type, quantity, price, summary
    ) VALUES (%s, %s::uuid, %s, %s, %s, %s, %s, %s::jsonb)
"""

_UNUSED = """
    SELECT approval_id, book_id::text, symbol, instrument_type, quantity, price
    FROM nyu_fill_approvals
    WHERE approval_id = ANY(%s) AND used_at IS NULL
    FOR UPDATE
"""

_USE = "UPDATE nyu_fill_approvals SET used_at = now() WHERE approval_id = ANY(%s)"


def new_approval_id() -> str:
    return "sim-" + uuid.uuid4().hex[:16]


def question(
    portfolio: str,
    symbol: str,
    quantity: float,
    price: float,
    instrument_type: str,
    risk_decision: str,
    summary: str,
) -> str:
    side = "BUY" if quantity > 0 else "SELL"
    text = (
        f"Approve this SIMULATED fill? {side} {abs(quantity):g} {symbol}"
        f" ({instrument_type}) at {price:g} in {portfolio}."
        f" Risk check: {risk_decision}."
    )
    if summary.strip():
        text += " " + summary.strip()[:600]
    return text + " Nothing is sent to a broker."


def answer_of(response: Any) -> tuple[bool, str]:
    """Whether the person approved, and what they answered. Only the exact
    approve option approves; a typed answer or a skip does not."""
    if isinstance(response, dict):
        decisions = response.get("decisions") or []
        if not decisions:
            return False, ""
        decision = decisions[0]
        message = str(decision.get("message") or "")
        if decision.get("type") == "reject":
            return False, message
        return message.strip() == APPROVE, message
    if isinstance(response, str):
        return response.strip() == APPROVE, response
    return False, ""


def problems_of(
    scope: funds.Scope,
    portfolio: str,
    symbol: str,
    quantity: float,
    price: float,
    risk_decision: str,
) -> list[str]:
    out = []
    book = scope.books.get(portfolio)
    if book is None:
        out.append(f"no book {portfolio!r} you reach")
    elif not book.writable or not book.book_id:
        out.append(f"{portfolio} is read-only for you: {book.why_read_only()}")
    if not symbol.strip():
        out.append("symbol is empty")
    if not math.isfinite(quantity) or quantity == 0:
        out.append("quantity must be signed and non-zero (buy +, sell -)")
    if not math.isfinite(price) or price <= 0:
        out.append("price must be positive")
    if risk_decision not in ("ok", "warn"):
        out.append(
            f"risk check {risk_decision!r}: only a fill check_limits passes"
            " (ok or warn) can be put to the person"
        )
    return out


def trade_row(
    symbol: str,
    quantity: float,
    price: float,
    instrument_type: str,
    *,
    strike: float | None = None,
    expiry: str = "",
    right: str = "",
    underlying: str = "",
    multiplier: float | None = None,
) -> dict[str, Any]:
    """The fill as a trades.json row, less portfolio and date."""
    row: dict[str, Any] = {
        "symbol": symbol,
        "instrument_type": instrument_type,
        "quantity": quantity,
        "price": price,
    }
    for key, value in (
        ("strike", strike),
        ("expiry", expiry),
        ("right", right),
        ("underlying", underlying.strip().upper()),
        ("multiplier", multiplier),
    ):
        if value not in (None, ""):
            row[key] = value
    return row


def refusal_of(verdict: dict[str, Any]) -> list[str] | None:
    """What stops the fill from being put to the person, or None."""
    if verdict["decision"] == "block":
        return ["the server's limit check blocks this fill: " + "; ".join(verdict["reasons"])]
    if verdict["decision"] == "unverified":
        return [
            "the server could not check this fill against the limits, so it is"
            " not put to the person: " + "; ".join(verdict["reasons"])
        ]
    return None


async def server_check(
    user_id: str, portfolio: str, row: dict[str, Any], theme: str
) -> dict[str, Any]:
    from src.packs.nyu_risk import portfolio_view
    from src.server.pack_api.db import get_db_connection

    async with get_db_connection() as conn:
        data = await portfolio_view.fetch_book(conn, user_id, portfolio)
    return await portfolio_view.check_trade_once(data, row, theme, user_id=user_id)


def make_tool(user_id: str | None) -> Any:
    from langchain_core.tools import tool
    from langgraph.types import interrupt

    @tool(TOOL_NAME)
    async def approve_simulated_fill(
        portfolio: str,
        symbol: str,
        quantity: float,
        price: float,
        risk_decision: str,
        instrument_type: str = "equity",
        summary: str = "",
        theme: str = "",
        strike: float | None = None,
        expiry: str = "",
        right: str = "",
        underlying: str = "",
        multiplier: float | None = None,
    ) -> str:
        """Ask the person to approve one SIMULATED fill, and wait for them.

        Call it only after check_limits passed the fill (risk_decision "ok"
        or "warn"; a "block" is refused unasked). The server then checks the
        limits again itself and refuses a fill past a block, or one it can't
        price, without asking. The chat shows the person
        the fill and two options; the run waits for their answer, which no
        agent can give. On approval the reply carries the fill's id: record
        the fill with ledger.record_fill under exactly that fill_id,
        portfolio, symbol, signed quantity and price, or the save is
        refused. Nothing is sent to a broker. Never call it for an order
        meant for a real account.

        Args:
            portfolio: The book (one the person may write).
            symbol: The symbol traded.
            quantity: Signed quantity, buy + sell -.
            price: The simulated fill price.
            risk_decision: check_limits' verdict on this fill: ok or warn.
            instrument_type: equity, etf, option, future...
            summary: One or two sentences for the person: the thesis, the
                stop and the risk-manager's view, with any warning.
            theme: The theme of a name the book doesn't hold yet.
            strike, expiry, right, underlying, multiplier: an option's terms,
                as for check_limits.
        """
        if not user_id:
            return json.dumps(
                {"approved": False, "error": "no signed-in person to ask"}
            )
        from src.server.pack_api.db import get_db_connection

        name = portfolio.strip().lower()
        symbol_ = symbol.strip().upper()
        async with get_db_connection() as conn:
            scope = await funds.fetch_scope(conn, user_id)
        problems = problems_of(scope, name, symbol_, quantity, price, risk_decision)
        if problems:
            return json.dumps({"approved": False, "refused": problems})
        row = trade_row(
            symbol_, quantity, price, instrument_type,
            strike=strike, expiry=expiry, right=right,
            underlying=underlying, multiplier=multiplier,
        )
        verdict = await server_check(user_id, name, row, theme.strip())
        refused = refusal_of(verdict)
        if refused:
            return json.dumps({"approved": False, "refused": refused, "verdict": verdict})
        checked = verdict["decision"]
        if verdict["warnings"]:
            checked += " (" + "; ".join(verdict["warnings"]) + ")"
        if (verdict.get("nav_source") or "").startswith("assumed"):
            checked += "; no NAV set, gross exposure stands in"
        response = interrupt(
            {
                "action_requests": [
                    {
                        "type": "ask_user_question",
                        "question": question(
                            name,
                            symbol_,
                            quantity,
                            price,
                            instrument_type,
                            "server " + checked,
                            summary,
                        ),
                        "options": [APPROVE, REJECT],
                        "allow_multiple": False,
                    }
                ]
            }
        )
        approved, said = answer_of(response)
        if not approved:
            return json.dumps(
                {
                    "approved": False,
                    "answer": said,
                    "next": "Record nothing. Tell the person it was not recorded.",
                }
            )
        approval_id = new_approval_id()
        async with get_db_connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    _INSERT,
                    (
                        approval_id,
                        scope.books[name].book_id,
                        user_id,
                        symbol_,
                        instrument_type,
                        quantity,
                        price,
                        json.dumps(
                            {
                                "risk_decision": risk_decision,
                                "server_decision": verdict["decision"],
                                "server_warnings": verdict["warnings"],
                                "summary": summary[:600],
                            }
                        ),
                    ),
                )
        return json.dumps(
            {
                "approved": True,
                "fill_id": approval_id,
                "fill": {
                    "portfolio": name,
                    "symbol": symbol_,
                    "instrument_type": instrument_type,
                    "quantity": quantity,
                    "price": price,
                    "fill_id": approval_id,
                },
                "next": "Record it now with ledger.record_fill(fill, check=None)"
                " using exactly these fields; the save refuses any other. The"
                " limits were checked before the person was asked: don't check again.",
            }
        )

    return approve_simulated_fill


async def check_sim_fills(
    conn: Any, file: str, new: list[tuple[str, str, Any]]
) -> None:
    """Refuse the save unless every new simulated fill (``(book name, book
    id, trade)`` whose fill id starts ``sim-``) matches an unused approval of
    its book, symbol, type, quantity and price; mark those approvals used."""
    if not new:
        return
    ids = [t.fill_id for _, _, t in new]
    found = {r["approval_id"]: r for r in await funds.rows(conn, _UNUSED, ids)}
    problems: list[tuple[str, str]] = []
    for name, book_id, t in new:
        a = found.get(t.fill_id)
        where = f"{name}.{t.fill_id}"
        if a is None:
            problems.append(
                (
                    where,
                    "no unused approval with this id: a simulated fill is recorded only"
                    " after the person approves it (approve_simulated_fill)",
                )
            )
            continue
        price = float(a["price"])
        same = (
            a["book_id"] == book_id
            and a["symbol"] == t.symbol.upper()
            and a["instrument_type"] == t.instrument_type
            and float(a["quantity"]) == t.quantity
            and abs(t.price - price) <= PRICE_TOLERANCE * price
        )
        if not same:
            problems.append(
                (
                    where,
                    f"differs from what the person approved ({a['symbol']}"
                    f" {float(a['quantity']):g} at {price:g})",
                )
            )
    if problems:
        raise funds.forbidden(file, problems)
    async with conn.cursor() as cur:
        await cur.execute(_USE, (ids,))
