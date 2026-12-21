"""Who may change which book: the plan of a save against the reader's scope."""

from __future__ import annotations

import json

import pytest

from src.packs.nyu_risk import positions_file as pf
from src.packs.nyu_risk.book_files import Stored
from src.server.pack_api.user_data import UserDataValidationError
from tests.unit.nyu_portfolio_risk.conftest import make_scope

pytestmark = pytest.mark.asyncio


def _book(name, n=1, **meta):
    return {
        "name": name,
        **meta,
        "positions": [
            {"symbol": f"S{i}", "instrument_type": "equity", "quantity": 10}
            for i in range(n)
        ],
    }


async def _stored(scope, books):
    file = pf.PositionsFile()
    parsed = await file.parse("u1", None, json.dumps({"portfolios": books}), None)
    return file, Stored(scope, parsed.items)


async def _plan(file, stored, books):
    return file.plan(
        None,
        await file.parse("u1", None, json.dumps({"portfolios": books}), None),
        stored,
    )


async def test_a_viewer_reads_but_cannot_change():
    scope = make_scope({"eq": ("fund", "viewer", None, {})})
    file, stored = await _stored(scope, [_book("eq", fund="fund")])
    content, _ = file.render(stored)
    assert json.loads(content)["portfolios"][0]["access"] == "read"
    # Written back with the marker: nothing to save.
    assert not await _plan(file, stored, json.loads(content)["portfolios"])
    with pytest.raises(UserDataValidationError) as err:
        await _plan(file, stored, [_book("eq", 2, fund="fund")])
    assert (
        err.value.error_type == "forbidden" and "viewer of fund fund" in err.value.hint
    )
    with pytest.raises(UserDataValidationError):
        await _plan(file, stored, [])
    with pytest.raises(UserDataValidationError) as err:
        await _plan(
            file, stored, [_book("eq", fund="fund"), _book("mine2", fund="fund")]
        )
    assert "ask its admin" in err.value.hint


async def test_a_pm_changes_only_their_book():
    scope = make_scope(
        {"mine": ("fund", "pm", "u1", {}), "theirs": ("fund", "pm", "u2", {})}
    )
    file, stored = await _stored(
        scope, [_book("mine", fund="fund"), _book("theirs", fund="fund")]
    )
    plan = await _plan(
        file, stored, [_book("mine", 3, fund="fund"), _book("theirs", fund="fund")]
    )
    assert list(plan.changes.books) == ["mine"], "an unchanged book is not rewritten"
    with pytest.raises(UserDataValidationError) as err:
        await _plan(
            file, stored, [_book("mine", fund="fund"), _book("theirs", 2, fund="fund")]
        )
    assert "another PM's book" in err.value.hint


async def test_new_books_and_fund_moves():
    scope = make_scope({"eq": ("fund", "admin", None, {})})
    file, stored = await _stored(scope, [_book("eq", fund="fund")])
    plan = await _plan(
        file,
        stored,
        [_book("eq", fund="fund"), _book("solo"), _book("new_fund_book", fund="other")],
    )
    assert [(b.name, b.fund) for b in plan.changes.new] == [
        ("solo", ""),
        ("new_fund_book", "other"),
    ]
    with pytest.raises(UserDataValidationError) as err:
        await _plan(file, stored, [_book("eq", fund="other")])
    assert "can't move" in err.value.hint


async def test_management_reads_the_fund_netted(monkeypatch):
    from datetime import date

    from src.packs.nyu_risk import funds
    from src.packs.nyu_risk import history_files as hf

    fund = funds.Fund("f1", "fund", "Fund", False, "management")
    total = funds.Book(
        "",
        funds.aggregate_name("fund"),
        fund,
        None,
        "",
        "",
        "",
        False,
        (("b1", "eq"), ("b2", "macro")),
    )
    scope = funds.Scope("u1", {"fund": fund}, {total.name: total})
    held = {
        "b1": [("SPY", 100, "beta"), ("AAPL", 10, "tech")],
        "b2": [("SPY", -100, "hedge"), ("TLT", 50, "rates")],
    }

    async def positions(conn, sql, ids):
        assert sorted(ids) == ["b1", "b2"]
        return [
            {"book_id": b, "s": s, "q": q, "st": st}
            for b in ids
            for s, q, st in held[b]
        ]

    monkeypatch.setattr(funds, "rows", positions)
    monkeypatch.setattr(
        pf,
        "_position",
        lambda name, r: pf.schema().Position(
            name, r["s"], "equity", r["q"], strategy=r["st"]
        ),
    )
    netted = await pf.PositionsFile().fetch_aggregate(None, total)
    # SPY nets to zero and drops out; nothing says which book held what.
    assert {(p.symbol, p.quantity, p.strategy) for p in netted} == {
        ("AAPL", 10, "tech"),
        ("TLT", 50, "rates"),
    }

    stored = Stored(scope, {total.name: netted})
    file = pf.PositionsFile()
    content, _ = file.render(stored)
    assert json.loads(content)["portfolios"][0]["access"] == "read"
    with pytest.raises(UserDataValidationError) as err:
        await _plan(file, stored, [_book(total.name, fund="fund")])
    assert "management reads only" in err.value.hint
    with pytest.raises(UserDataValidationError):
        await _plan(
            file, stored, [*json.loads(content)["portfolios"], _book("x", fund="fund")]
        )

    async def pnl(conn, sql, ids):
        d = date(2026, 1, 2)
        return [
            {"book_id": "b1", "pnl_date": d, "gross_exposure": 100, "pnl": 5},
            {"book_id": "b1", "pnl_date": d, "gross_exposure": 100, "pnl": 1},
            {"book_id": "b2", "pnl_date": d, "gross_exposure": 50, "pnl": -2},
        ]

    monkeypatch.setattr(funds, "rows", pnl)
    (book,) = await hf.PnlFile().fetch_aggregate(None, total)
    assert book.strategies == ("eq", "macro") and book.rows == (
        (date(2026, 1, 2), 150.0, (6.0, -2.0)),
    )
