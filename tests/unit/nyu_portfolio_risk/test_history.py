"""trades.json and pnl.json: one schema for the server's checks and the skills' reads."""

from __future__ import annotations

import json
from datetime import date

import pytest

from src.packs.nyu_risk import history_files as hf
from src.server.pack_api.user_data import UserDataValidationError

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
async def test_trades_file_plan_and_commit():
    file = hf.TradesFile()
    rows = [dict(portfolio="pm", trade_date=date(2026, 3, 2), symbol="NVDA", instrument_type="equity",
                 quantity=100, price=118.4, strike=None, expiry=None, option_right=None, underlying=None,
                 multiplier=1, fees=0, strategy="core", notes="")]
    content, version = file.render(rows)
    assert version == file.render(rows)[1]
    parsed = await file.parse("u1", None, content, None)
    assert not file.plan(None, parsed, rows)
    plan = file.plan(None, await file.parse("u1", None, '{"trades": []}', None), rows)
    assert plan.deletes == ["pm: 2026-03-02 NVDA 100"]
    with pytest.raises(UserDataValidationError) as err:
        await file.parse("u1", None, json.dumps({"trades": [_trade(quantity=0)]}), None)
    assert err.value.file == "trades.json"


@pytest.mark.asyncio
async def test_pnl_file_render_plan_and_commit():
    file = hf.PnlFile()
    rows = [
        dict(portfolio="pm", pnl_date=date(2026, 3, 2), strategy="core", column_order=0, pnl=10, gross_exposure=1000),
        dict(portfolio="pm", pnl_date=date(2026, 3, 2), strategy="hedge", column_order=1, pnl=-4, gross_exposure=1000),
        dict(portfolio="alt", pnl_date=date(2026, 3, 2), strategy="pnl", column_order=0, pnl=7, gross_exposure=None),
    ]
    content, _ = file.render(rows)
    payload = json.loads(content)
    assert payload["portfolios"][1]["columns"] == ["date", "gross_exposure", "core", "hedge"]
    # The same books in another order change nothing.
    payload["portfolios"].reverse()
    parsed = await file.parse("u1", None, json.dumps(payload), None)
    assert not file.plan(None, parsed, rows)
    plan = file.plan(None, await file.parse("u1", None, '{"portfolios": []}', None), rows)
    assert len(plan.deletes) == 2

    class Cur:
        calls = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, sql, params):
            self.calls.append((sql, params))

        async def executemany(self, sql, values):
            self.calls.append((sql, values))

    class Conn:
        def cursor(self):
            return Cur()

    report = await file.commit("u1", parsed, Conn())
    assert report.startswith("saved daily P&L:")
    values = Cur.calls[1][1]
    assert ("u1", "pm", date(2026, 3, 2), "hedge", 1, -4.0, 1000.0) in values
