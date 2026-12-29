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


@pytest.mark.parametrize(
    ("themes", "merged"),
    [
        (["Tech", "tech", " TECH "], "Tech"),
        (["", "Tech", ""], "Tech"),
        (["Tech", "Energy", "Tech"], ""),
        (["Tech", "Tech", "Energy"], ""),
        (["Tech", "Energy", "Health"], ""),
    ],
)
async def test_a_netted_theme_does_not_depend_on_book_order(monkeypatch, themes, merged):
    from src.packs.nyu_risk import funds

    fund = funds.Fund("f1", "fund", "Fund", False, "management")
    nets = tuple((f"b{i}", f"book{i}") for i in range(len(themes)))
    total = funds.Book("", funds.aggregate_name("fund"), fund, None, "", "", "", False, nets)

    async def rows(conn, sql, ids):
        return [{"theme": t} for t in themes]

    monkeypatch.setattr(funds, "rows", rows)
    monkeypatch.setattr(
        pf,
        "_position",
        lambda name, r: pf.schema().Position(name, "AAPL", "equity", 10, theme=r["theme"]),
    )
    (p,) = await pf.PositionsFile().fetch_aggregate(None, total)
    assert (p.theme, p.quantity) == (merged, 10 * len(themes))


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


# ---- risk limits and NAV in funds.json


def _stored_fund(role):
    from src.packs.nyu_risk import funds_file as ff

    fund = ff.StoredFund(
        "f1", "fund", "Fund", role,
        {"u1": ("me@nyu.edu", "", role), "u0": ("boss@nyu.edu", "", "admin")},
        {"eq": ("b1", None)},
        {"gross": {"block": 3.0}},
        {"eq": (1_000_000.0, {})},
    )
    return ff.Stored("u1", {"fund": fund})


def _entry(limits=None, nav=1_000_000.0, own=None, members=None):
    from src.packs.nyu_risk import funds_file as ff

    return ff.Entry(
        "fund", "Fund", members or {"u1": "risk", "u0": "admin"}, {"eq": None},
        limits={"gross": {"block": 3.0}} if limits is None else limits,
        book_risk={"eq": (nav, own or {})},
    )


async def test_funds_file_shows_limits_and_nav():
    from src.packs.nyu_risk import funds_file as ff

    content, _ = ff.FundsFile().render(_stored_fund("risk"))
    fund = json.loads(content)["funds"][0]
    assert fund["limits"] == {"gross": {"block": 3.0}}
    assert fund["books"] == [{"name": "eq", "pm": None, "nav": 1000000}]


async def test_risk_sets_limits_and_nav_but_nothing_else():
    from src.packs.nyu_risk import funds_file as ff

    file = ff.FundsFile()
    stored = _stored_fund("risk")
    assert not file.plan(None, [_entry(members={"u1": "risk", "u0": "admin"})], stored).changes
    plan = file.plan(None, [_entry(limits={"gross": {"block": 2.5}}, nav=2e6, own={"net": {"warn": 0.3}})], stored)
    (st, e), = plan.changes.update
    assert e.book_risk["eq"] == (2e6, {"net": {"warn": 0.3}})
    with pytest.raises(UserDataValidationError) as err:
        file.plan(None, [_entry(members={"u1": "admin", "u0": "admin"})], stored)
    assert "only an admin changes a fund" in err.value.hint
    for role in ("pm", "viewer"):
        with pytest.raises(UserDataValidationError) as err:
            file.plan(None, [_entry(nav=5e6, members={"u1": role, "u0": "admin"})], _stored_fund(role))
        assert "admin or risk sets limits" in err.value.hint


async def test_funds_file_checks_limit_entries(monkeypatch):
    from contextlib import asynccontextmanager

    import src.server.pack_api.db as db
    from src.packs.nyu_risk import funds
    from src.packs.nyu_risk import funds_file as ff

    @asynccontextmanager
    async def conn():
        yield None

    async def rows(_conn, _query, *params):
        return [{"user_id": "u1", "email": "me@nyu.edu"}]

    monkeypatch.setattr(db, "get_db_connection", conn)
    monkeypatch.setattr(funds, "rows", rows)
    file = ff.FundsFile()
    good = {"funds": [{"fund": "fund", "members": [{"email": "me@nyu.edu", "role": "admin"}],
                       "limits": {"sizing": {"risk_per_trade": 0.01}},
                       "books": [{"name": "eq", "pm": None, "nav": 5e6, "limits": {"gross": {"warn": 2}}}]}]}
    (entry,) = await file.parse("u1", None, json.dumps(good), None)
    assert entry.limits == {"sizing": {"risk_per_trade": 0.01}}
    assert entry.book_risk["eq"] == (5e6, {"gross": {"warn": 2.0}})
    bad = json.loads(json.dumps(good))
    bad["funds"][0]["books"][0].update(nav=-1, limits={"leverage": {"warn": 1}}, color="red")
    with pytest.raises(UserDataValidationError) as err:
        await file.parse("u1", None, json.dumps(bad), None)
    found = " ".join(w + " " + m for w, m in err.value.problems)
    assert "nav" in found and "unknown limit" in found and "color" in found
