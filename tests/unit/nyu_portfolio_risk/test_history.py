"""trades.json and pnl.json: one schema for the server's checks and the skills' reads."""

from __future__ import annotations

import json
from datetime import date

import pytest

from src.packs.nyu_risk import history_files as hf
from src.packs.nyu_risk.book_files import Stored
from src.server.pack_api.user_data import UserDataValidationError
from tests.unit.nyu_portfolio_risk.conftest import make_scope

TODAY = date(2026, 12, 21)


@pytest.fixture(scope="module")
def history():
    return hf.schema()


def _trade(**kw):
    row = {"portfolio": "pm", "date": "2026-03-02", "symbol": "NVDA", "instrument_type": "equity", "quantity": 100, "price": 118.4}
    row.update(kw)
    return row


def test_trades_parse_sorted_and_round_trip(history):
    payload = {"trades": [
        _trade(date="2026-04-01", quantity=-50, price=130, fees=1.2, strategy="core"),
        _trade(symbol="SPY 270319P700", instrument_type="option", quantity=5, price=12.5,
               strike=700, expiry="2027-03-19", right="put", underlying="spy"),
    ]}
    trades = history.parse_trades(payload, today=TODAY)
    assert [t.date for t in trades] == [date(2026, 3, 2), date(2026, 4, 1)]
    opt = trades[0]
    assert (opt.right, opt.underlying, opt.multiplier, opt.key) == ("P", "SPY", 100.0, "SPY 2027-03-19 700P")
    text = history.trades_text(trades)
    assert text.count("\n") == 4, "one trade a line"
    assert history.parse_trades(json.loads(text), today=TODAY) == trades


def test_bad_trades_list_every_problem(history):
    payload = {"trades": [
        _trade(quantity=0),
        _trade(date="2027-01-01", price=-1),
        _trade(instrument_type="option"),
        _trade(portfolio="Bad Name", side="buy"),
    ]}
    with pytest.raises(history.PortfolioValidationError) as err:
        history.parse_trades(payload, today=TODAY)
    text = " | ".join(f"{w}: {m}" for w, m in err.value.problems)
    for needed in ("non-zero", "in the future", "price must", "positive strike", "C or P", "unknown field(s) side", "portfolio 'bad name'"):
        assert needed in text, needed


def _pnl(rows, columns=("date", "gross_exposure", "core", "hedge"), name="pm"):
    return {"portfolios": [{"name": name, "columns": list(columns), "rows": rows}]}


def test_pnl_parse_and_round_trip(history):
    payload = _pnl([["2026-03-03", 1_000_000, 500.5, None], ["2026-03-02", None, -20, 10]])
    books = history.parse_pnl(payload, today=TODAY)
    book = books[0]
    assert book.strategies == ("core", "hedge")
    assert [r[0] for r in book.rows] == [date(2026, 3, 2), date(2026, 3, 3)], "rows in date order"
    assert book.rows[1] == (date(2026, 3, 3), 1_000_000.0, (500.5, None))
    text = history.pnl_text(books)
    assert history.parse_pnl(json.loads(text), today=TODAY) == books


def test_bad_pnl(history):
    with pytest.raises(history.PortfolioValidationError) as err:
        history.parse_pnl(_pnl([["2026-03-02", 1, 2], ["2026-03-02", 1, 2, 3], ["2026-03-02", 1, 2, 3], ["x", 1, 2, 3], ["2026-03-04", -1, None, None]]), today=TODAY)
    text = " | ".join(m for _, m in err.value.problems)
    for needed in ("4 values", "a second row", "not YYYY-MM-DD", "must not be negative", "at least one P&L"):
        assert needed in text, needed
    with pytest.raises(history.PortfolioValidationError, match="start with"):
        history.parse_pnl(_pnl([["2026-03-02", 1, 2]], columns=("date", "pnl")), today=TODAY)


def test_size_cap_is_under_the_mount(history):
    rows = [[f"{2000 + i // 365:04d}-{1 + i // 31 % 12:02d}-{1 + i % 28:02d}", 1e7, 12345.67, -2345.67] for i in range(9000)]
    seen, unique = set(), []
    for r in rows:
        if r[0] not in seen:
            seen.add(r[0])
            unique.append(r)
    with pytest.raises(history.PortfolioValidationError, match="KB as saved"):
        history.parse_pnl(_pnl(unique), today=TODAY)
    assert history.MAX_BYTES < 256 * 1024


@pytest.mark.asyncio
async def test_trades_file_plan():
    file = hf.TradesFile()
    row = dict(trade_date=date(2026, 3, 2), symbol="NVDA", instrument_type="equity",
               quantity=100, price=118.4, strike=None, expiry=None, option_right=None, underlying=None,
               multiplier=1, fees=0, strategy="core", notes="", fill_id="")
    stored = Stored(make_scope({"pm": ("", "admin", None, {})}), {"pm": [hf._trade("pm", row)]})
    content, version = file.render(stored)
    assert version == file.render(stored)[1]
    parsed = await file.parse("u1", None, content, None)
    assert not file.plan(None, parsed, stored)
    plan = file.plan(None, await file.parse("u1", None, '{"trades": []}', None), stored)
    assert plan.deletes == ["pm: 2026-03-02 NVDA 100"] and plan.changes.books == {"pm": []}
    # A trade of a portfolio the user has no book of makes one, in their personal fund.
    plan = file.plan(None, await file.parse("u1", None, json.dumps({"trades": [_trade(portfolio="alt")]}), None), stored)
    assert [(b.name, b.fund) for b in plan.changes.new] == [("alt", "")]
    with pytest.raises(UserDataValidationError) as err:
        await file.parse("u1", None, json.dumps({"trades": [_trade(quantity=0)]}), None)
    assert err.value.file == "trades.json"


@pytest.mark.asyncio
async def test_pnl_file_render_and_plan():
    file = hf.PnlFile()
    pm = hf._pnl_book("pm", [
        dict(pnl_date=date(2026, 3, 2), strategy="core", column_order=0, pnl=10, gross_exposure=1000),
        dict(pnl_date=date(2026, 3, 2), strategy="hedge", column_order=1, pnl=-4, gross_exposure=1000),
    ])
    alt = hf._pnl_book("alt", [dict(pnl_date=date(2026, 3, 2), strategy="pnl", column_order=0, pnl=7, gross_exposure=None)])
    scope = make_scope({"pm": ("f", "pm", "u1", {}), "alt": ("f", "viewer", None, {})})
    stored = Stored(scope, {"alt": [alt], "pm": [pm]})
    content, _ = file.render(stored)
    payload = json.loads(content)
    assert payload["portfolios"][1]["columns"] == ["date", "gross_exposure", "core", "hedge"]
    # The same books in another order change nothing.
    payload["portfolios"].reverse()
    parsed = await file.parse("u1", None, json.dumps(payload), None)
    assert not file.plan(None, parsed, stored)
    # Leaving out a read-only book is refused; leaving out one's own clears it.
    with pytest.raises(UserDataValidationError) as err:
        file.plan(None, await file.parse("u1", None, '{"portfolios": []}', None), stored)
    assert err.value.error_type == "forbidden" and err.value.field_path == "alt"
    only_alt = {"portfolios": [p for p in payload["portfolios"] if p["name"] == "alt"]}
    plan = file.plan(None, await file.parse("u1", None, json.dumps(only_alt), None), stored)
    assert plan.changes.books == {"pm": []} and len(plan.deletes) == 1
