"""The dashboard's portfolio widget: who sees which portfolio, and that a
figure nobody can know is said to be missing, never 0 or fine."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from datetime import date

import pytest
from fastapi import HTTPException

from src.packs.nyu_risk import funds, portfolio_view, routes
from src.packs.nyu_risk.history_files import schema as history_schema
from src.packs.nyu_risk.positions_file import schema as positions_schema
from tests.unit.nyu_portfolio_risk.conftest import make_scope


def _position(symbol, quantity, **kw):
    return positions_schema().Position("eq", symbol, "equity", quantity, **kw)


def _trade(symbol, quantity, price, book="eq"):
    return history_schema().Trade(
        portfolio=book, date=date(2026, 3, 2), symbol=symbol,
        instrument_type="equity", quantity=quantity, price=price,
    )


def _data(positions, *, nets=(), **kw):
    book = make_scope({"eq": ("fund", "admin", None, {})}).books["eq"]
    values = {
        "trades": [], "pnl": [1.0, 2.0], "nav": 1_000_000.0,
        "fund_limits": {}, "book_limits": {}, **kw,
    }
    return portfolio_view.BookData(dataclasses.replace(book, nets=nets), positions, **values)


def _figures(prices, positions, **kw):
    holdings = [
        {
            "key": p.key, "symbol": p.symbol, "underlying": None,
            "instrument_type": p.instrument_type, "quantity": p.quantity,
            "currency": p.currency, "price": prices.get(p.key),
            "price_source": "yfinance" if p.key in prices else "missing",
            "market_value": p.quantity * prices[p.key] if p.key in prices else None,
            "exposure": p.quantity * prices[p.key] if p.key in prices else None,
        }
        for p in positions
    ]
    known = [h["exposure"] for h in holdings if h["exposure"] is not None]
    return {
        "summary": {
            "prices_as_of": "2026-12-28", "n_priced": len(known), "market_value": sum(known),
            "gross_exposure": sum(map(abs, known)), "net_exposure": sum(known),
        },
        "holdings": holdings, "by_theme": {"tech": sum(known)}, "var": {"value": 1000.0},
        "stress": [{"id": "gfc", "pnl": -2000.0, "excluded": []}], "gaps": [], **kw,
    }


def _view(data, figures, lots=(), expired=()):
    result = {"figures": figures, "lots": list(lots), "expired": list(expired)}
    return portfolio_view.build_view(data, {"as_of": "now", "result": result})


def _lot(key, quantity, unrealized):
    return {"key": key, "quantity": quantity, "unrealized": unrealized}


def test_a_book_with_everything_known_is_ok():
    held = [_position("AAA", 100)]
    view = _view(_data(held), _figures({"AAA": 10.0}, held), [_lot("AAA", 100, 50.0)])
    assert view["limits"]["status"] == "ok"
    assert (view["market_value"], view["unrealized"]) == (1000.0, 50.0)
    assert (view["n_unrealized"], view["n_unrealized_of"]) == (1, 1)


def test_a_breach_shows_with_the_level_the_book_set():
    held = [_position("AAA", 100)]
    data = _data(held, book_limits={"single_name": {"warn": 0.0001, "block": 0.0005}})
    view = _view(data, _figures({"AAA": 10.0}, held))
    assert view["limits"]["status"] == "block"
    row = next(r for r in view["limits"]["rows"] if r["limit"] == "single_name")
    assert (row["status"], row["on"], row["block"]) == ("block", "AAA", 0.0005)


def test_without_a_nav_nothing_is_called_fine():
    held = [_position("AAA", 100)]
    limits = _view(_data(held, nav=None), _figures({"AAA": 10.0}, held))["limits"]
    assert (limits["status"], limits["estimated"], limits["nav"]) == ("no_nav", True, None)
    gross = next(r for r in limits["rows"] if r["limit"] == "gross")
    assert (gross["value"], gross["status"]) == (None, "unknown"), "gross over itself"


def test_a_missing_price_is_missing_and_not_zero():
    held = [_position("AAA", 100), _position("BBB", 5)]
    lots = [_lot("AAA", 100, 50.0), _lot("BBB", 5, None)]
    view = _view(_data(held), _figures({"AAA": 10.0}, held), lots)
    b = next(h for h in view["holdings"] if h["key"] == "BBB")
    assert (b["price"], b["market_value"], b["unrealized"]) == (None, None, None)
    assert b["unrealized_missing"] == "no_price"
    assert (view["n_priced"], view["n_holdings"]) == (1, 2)
    assert (view["n_unrealized"], view["n_unrealized_of"]) == (1, 2)
    assert (view["limits"]["status"], view["limits"]["left_out"]) == ("incomplete", ["BBB"])


@pytest.mark.parametrize("nothing", ["failed", "no price at all"])
def test_no_prices_leaves_the_holdings_and_no_figure(nothing):
    held = [_position("AAA", 100)]
    figures = None if nothing == "failed" else _figures({}, held)
    view = _view(_data(held), figures, [_lot("AAA", 100, None)])
    assert [h["key"] for h in view["holdings"]] == ["AAA"]
    assert view["market_value"] is None and view["unrealized"] is None
    assert view["limits"]["status"] == "no_prices"
    assert {r["status"] for r in view["limits"]["rows"]} == {"unknown"}


@pytest.mark.parametrize(
    ("change", "lots", "why"),
    [
        ({}, [], "no_cost"),
        ({}, [_lot("AAA", 60, 5.0)], "trades_differ"),
        ({"currency": "EUR"}, [_lot("AAA", 100, 5.0)], "not_comparable"),
    ],
)
def test_no_unrealised_figure_without_a_cost_to_hold_it_against(change, lots, why):
    held = [_position("AAA", 100, **change)]
    view = _view(_data(held), _figures({"AAA": 10.0}, held), lots)
    assert (view["holdings"][0]["unrealized"], view["holdings"][0]["unrealized_missing"]) == (None, why)
    assert view["unrealized"] is None


@pytest.mark.parametrize("change", ["left out of VaR", "no theme", "no recorded P&L"])
def test_a_limit_measured_on_part_of_the_book_is_incomplete(change):
    held = [_position("AAA", 100)]
    figures = _figures({"AAA": 10.0}, held)
    data = _data(held, pnl=None if change == "no recorded P&L" else [1.0])
    if change == "left out of VaR":
        figures["gaps"] = [{"symbol": "AAA", "issue": "no return history; out of VaR"}]
    if change == "no theme":
        figures["by_theme"] = {"(none)": 1000.0}
    assert _view(data, figures)["limits"]["status"] == "incomplete"


def test_a_funds_total_gives_the_sum_and_no_holdings_pnl():
    held = [_position("AAA", 100)]
    # Two books' lots, and one name in which they offset and which the total
    # therefore does not list.
    lots = [_lot("AAA", 150, 70.0), _lot("AAA", -50, -20.0), _lot("ZZZ", 10, 5.0), _lot("ZZZ", -10, 1.0)]
    view = _view(_data(held, nets=(("b1", "one"), ("b2", "two"))), _figures({"AAA": 10.0}, held), lots)
    assert view["unrealized"] == 50.0 and view["holdings"][0]["unrealized"] is None
    assert (view["n_unrealized"], view["n_unrealized_of"]) == (1, 2)
    assert "one" not in json.dumps(view) and "two" not in json.dumps(view)


class _Conn:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


@pytest.fixture
def as_reader(monkeypatch):
    def use(scope):
        async def fetch_scope(conn, user_id):
            return scope

        monkeypatch.setattr(funds, "fetch_scope", fetch_scope)
        monkeypatch.setattr(routes, "get_db_connection", _Conn)

    return use


@pytest.mark.asyncio
async def test_a_reader_is_offered_and_served_only_their_scope(as_reader):
    as_reader(make_scope({"mine": ("fund", "pm", "u1", {"pm": "Ann"}), "own": ("", "admin", None, {})}))
    got = (await routes.list_portfolios("u1")).portfolios
    assert [(p.name, p.fund, p.pm, p.aggregate) for p in got] == [
        ("mine", "fund", "Ann", False), ("own", None, "", False),
    ]
    with pytest.raises(HTTPException) as err:
        await routes.get_portfolio("theirs", "u1")
    assert err.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(("navs", "total"), [((100, 200), 300.0), ((100, None), None)])
async def test_management_gets_the_fund_netted(as_reader, monkeypatch, navs, total):
    fund = funds.Fund("f", "fund", "Fund", False, "management")
    book = funds.Book("", "fund-aggregate", fund, None, "", "", "", False, (("b1", "one"), ("b2", "two")))
    as_reader(funds.Scope("u1", {"fund": fund}, {book.name: book}))
    position = {
        "symbol": "AAA", "instrument_type": "equity", "strike": None, "expiry": None,
        "option_right": None, "underlying": None, "multiplier": 1, "strategy": "", "theme": "",
        "proxy": None, "mark_price": None, "currency": "USD", "duration": None, "notes": "secret",
    }

    async def rows(conn, query, ids):
        assert ids == ["b1", "b2"]
        if "nyu_positions" in query:
            return [{**position, "book_id": "b1", "quantity": 10}, {**position, "book_id": "b2", "quantity": -4}]
        if "nyu_books" in query:
            return [{"nav": n, "limits": {"gross": {"block": 9}}, "fund_limits": {"net": {"block": 0.3}}} for n in navs]
        return []

    monkeypatch.setattr(funds, "rows", rows)
    data = await portfolio_view.fetch_book(None, "u1", "fund-aggregate")
    assert [(p.symbol, p.quantity, p.notes) for p in data.positions] == [("AAA", 6.0, "")]
    assert (data.nav, data.book_limits, data.fund_limits) == (total, {}, {"net": {"block": 0.3}})
    with pytest.raises(portfolio_view.NoSuchPortfolio):
        await portfolio_view.fetch_book(None, "u1", "one")


class _Cache:
    def __init__(self):
        self.kept, self.ttl = {}, None

    async def get(self, key):
        return self.kept.get(key)

    async def set(self, key, value, ttl):
        self.kept[key], self.ttl = value, ttl

    async def acquire_lock(self, *_):
        return True

    async def release_lock(self, *_):
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("works", "ttl"), [(True, portfolio_view.PRICED_TTL_S), (False, portfolio_view.FAILED_TTL_S)]
)
async def test_a_book_is_priced_once_and_a_failure_kept_briefly(monkeypatch, works, ttl):
    held = [_position("AAA", 100)]
    cache, runs = _Cache(), []

    async def run(request):
        runs.append(json.loads(request))
        return {"figures": _figures({"AAA": 1.0}, held), "lots": [], "expired": []} if works else None

    monkeypatch.setattr("src.server.pack_api.cache.get_cache_client", lambda: cache)
    monkeypatch.setattr(portfolio_view, "_run_valuation", run)
    data = _data(held, trades=[_trade("AAA", 100, 9.0)])
    first = await portfolio_view.value_book(data)
    assert await portfolio_view.value_book(data) == first
    assert len(runs) == 1 and cache.ttl == ttl
    # A changed book is another question.
    await portfolio_view.value_book(_data([_position("AAA", 90)]))
    assert len(runs) == 2


def test_the_program_answers_as_it_is_started():
    """Isolated, in the server's interpreter. An expired option alone needs no price."""
    old = positions_schema().Position(
        "eq", "OLD", "option", 1, strike=10, expiry=date(2020, 1, 17), right="C",
        underlying="AAA", multiplier=100,
    )
    data = _data([old], trades=[_trade("AAA", 100, 9.0, "eq")])
    done = subprocess.run(
        [sys.executable, "-I", str(portfolio_view._SCRIPT)],
        input=portfolio_view._request(data), capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        "figures": None,
        "expired": [old.key],
        "lots": [{"key": "AAA", "quantity": 100.0, "unrealized": None}],
    }


# ---- a fill checked on the server before the person is asked


def _priced(rows, by_theme=None):
    """Figures for {symbol: exposure}, each priced at 1."""
    positions = [_position(s, q) for s, q in rows.items()]
    return _figures({p.key: 1.0 for p in positions}, positions, by_theme=by_theme or {"(none)": 0.0})


@pytest.fixture
def valuation(monkeypatch):
    answer, asked = {}, []

    async def run(request):
        asked.append(json.loads(request))
        return answer.get("value")

    monkeypatch.setattr(portfolio_view, "_run_valuation", run)
    return answer, asked


@pytest.mark.asyncio
async def test_the_server_blocks_a_fill_past_a_limit_behind_a_larger_breach(valuation):
    """AAA is already past the 10% single-name block. Buying BBB to 12% is
    refused, though the book's largest name doesn't change."""
    answer, asked = valuation
    data = _data([_position("AAA", 150_000), _position("BBB", 50_000)])
    answer["value"] = {
        "figures": _priced({"AAA": 150_000, "BBB": 50_000}),
        "after": _priced({"AAA": 150_000, "BBB": 120_000}),
        "lots": [], "expired": [],
    }
    trade = {"symbol": "BBB", "instrument_type": "equity", "quantity": 70_000, "price": 1.0}
    v = await portfolio_view.check_trade(data, trade)
    assert v["decision"] == "block" and any("(BBB)" in r for r in v["reasons"]), v
    assert asked[0]["trade"]["portfolio"] == "eq" and asked[0]["trade"]["quantity"] == 70_000
    # A smaller step that stays under the warn level is fine.
    answer["value"]["after"] = _priced({"AAA": 150_000, "BBB": 60_000})
    assert (await portfolio_view.check_trade(data, {**trade, "quantity": 10_000}))["decision"] == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("value, why", [
    (None, "could not be fetched"),
    ({"figures": None, "after": None, "problems": ["trade: quantity must not be 0"]}, "does not parse"),
    ({"figures": _priced({"AAA": 50_000}),
      "after": _figures({"AAA": 1.0}, [_position("AAA", 50_000), _position("NEW", 10)])}, "no price for NEW"),
])
async def test_a_fill_the_server_cannot_check_is_unverified(valuation, value, why):
    answer, _ = valuation
    answer["value"] = value
    v = await portfolio_view.check_trade(
        _data([_position("AAA", 50_000)]),
        {"symbol": "NEW", "instrument_type": "equity", "quantity": 10, "price": 5.0},
    )
    assert v["decision"] == "unverified" and why in v["reasons"][0], v


def test_the_program_reports_a_fill_that_does_not_parse():
    old = positions_schema().Position(
        "eq", "OLD", "option", 1, strike=10, expiry=date(2020, 1, 17), right="C",
        underlying="AAA", multiplier=100,
    )
    request = json.loads(portfolio_view._request(_data([old])))
    request["trade"] = {"portfolio": "eq", "date": "2026-12-28", "symbol": "AAA",
                        "instrument_type": "equity", "quantity": 0, "price": 1.0}
    done = subprocess.run(
        [sys.executable, "-I", str(portfolio_view._SCRIPT)],
        input=json.dumps(request), capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert out["after"] is None and out["problems"], out


@pytest.mark.asyncio
async def test_the_answer_acts_on_the_verdict_the_person_was_shown(valuation, monkeypatch):
    """The tool re-runs when the person answers; the verdict they read is
    kept, not priced again, until the book or the trade changes."""
    answer, asked = valuation
    cache = _Cache()
    monkeypatch.setattr("src.server.pack_api.cache.get_cache_client", lambda: cache)
    data = _data([_position("AAA", 50_000), _position("BBB", 50_000)])
    answer["value"] = {"figures": _priced({"AAA": 50_000, "BBB": 50_000}),
                       "after": _priced({"AAA": 50_000, "BBB": 60_000})}
    trade = {"symbol": "BBB", "instrument_type": "equity", "quantity": 10_000, "price": 1.0}
    first = await portfolio_view.check_trade_once(data, trade, user_id="u1")
    # Prices move before the person answers: the kept verdict stands.
    answer["value"] = {"figures": _priced({"AAA": 50_000, "BBB": 50_000}),
                       "after": _priced({"AAA": 50_000, "BBB": 150_000})}
    again = await portfolio_view.check_trade_once(data, trade, user_id="u1")
    assert first == again and first["decision"] == "ok" and len(asked) == 1
    # Another trade, book or person is checked afresh.
    assert (await portfolio_view.check_trade_once(data, {**trade, "quantity": 9_000}, user_id="u1"))["decision"] == "block"
    assert (await portfolio_view.check_trade_once(data, trade, user_id="u2"))["decision"] == "block"
    assert len(asked) == 3
    # A check that couldn't be made is never kept.
    answer["value"] = None
    other = _data([_position("AAA", 1)])
    assert (await portfolio_view.check_trade_once(other, trade))["decision"] == "unverified"
    answer["value"] = {"figures": _priced({"AAA": 1}), "after": _priced({"AAA": 1, "BBB": 10_000})}
    assert (await portfolio_view.check_trade_once(other, trade))["decision"] != "unverified"
