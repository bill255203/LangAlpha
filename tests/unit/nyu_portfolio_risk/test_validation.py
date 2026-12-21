"""The positions schema: every problem reported, by position, before anything is saved or priced."""

from __future__ import annotations

import json
from datetime import date

import pytest

from tests.unit.nyu_portfolio_risk.conftest import EXAMPLES

TODAY = date(2026, 12, 21)


def _book(*positions, name="book"):
    return {"portfolios": [{"name": name, "positions": list(positions)}]}


def _eq(symbol, quantity=1, **fields):
    return {"symbol": symbol, "instrument_type": "equity", "quantity": quantity, **fields}


def test_examples_validate(schema):
    books, expired = schema.load_book(EXAMPLES, today=TODAY)
    assert set(books) == {"pm_equity", "pm_macro"} and expired == []
    for positions in books.values():
        assert 20 <= len(positions) <= 30
        types = {p.instrument_type for p in positions}
        assert {"option", "future", "bond", "cash"} <= types
        assert any(p.quantity < 0 for p in positions), "examples include shorts"
        assert any(p.instrument_type == "bond" and p.proxy for p in positions)
        for p in positions:
            if p.instrument_type == "option":
                assert p.expiry > TODAY and p.multiplier == 100


def test_examples_file_is_in_the_form_the_server_renders(schema):
    """The examples are what the profile file shows, so adding them is a copy."""
    payload = json.loads(EXAMPLES.read_text())
    books, _ = schema.parse_book(payload, today=TODAY)
    assert schema.book_payload(books) == payload


def test_every_problem_is_reported_with_its_place(schema):
    with pytest.raises(schema.PortfolioValidationError) as err:
        schema.parse_book(
            _book(
                _eq("AAPL", "abc"),
                {"symbol": "XYZ", "instrument_type": "swap", "quantity": 10},
                {"symbol": "SPY P", "instrument_type": "option", "quantity": 1, "expiry": "2027-03-19", "right": "X"},
                {"symbol": "ES=F", "instrument_type": "future", "quantity": 1},
                {"symbol": "CORP BOND", "instrument_type": "bond", "quantity": 100000, "multiplier": 0.01},
                _eq("MSFT", 0),
                _eq("TSLA", 5, strike=100),
                _eq("META", 1, colour="blue"),
            ),
            today=TODAY,
        )
    text = str(err.value)
    for needle in (
        "book.positions[0] (AAPL): a numeric field",
        "book.positions[1] (XYZ): instrument_type 'swap'",
        "book.positions[2] (SPY P): an option needs a positive strike",
        "book.positions[2] (SPY P): option right 'X'",
        "book.positions[2] (SPY P): an option needs an underlying",
        "book.positions[3] (ES=F): a future needs its contract multiplier",
        "book.positions[4] (CORP BOND): a bond needs a proxy",
        "book.positions[5] (MSFT): quantity must be a non-zero",
        "book.positions[6] (TSLA): strike, expiry and right are for options only",
        "book.positions[7]: unknown field(s) colour",
    ):
        assert needle in text, needle
    assert len(err.value.problems) >= 10


def test_expired_options_are_kept_or_left_out(schema):
    old = {"symbol": "NVDA 145C", "instrument_type": "option", "quantity": 1, "strike": 145,
           "expiry": "2026-01-16", "right": "C", "underlying": "NVDA"}
    books, expired = schema.parse_book(_book(_eq("AAPL"), old), today=TODAY)
    assert [p.symbol for p in books["book"]] == ["AAPL"]
    assert expired == ["book: NVDA 2026-01-16 145C expired"]
    kept, _ = schema.parse_book(_book(_eq("AAPL"), old), today=TODAY, keep_expired=True)
    assert len(kept["book"]) == 2


def test_names(schema):
    for name, needle in (("total", "reserved"), ("My Book", "lower-case")):
        with pytest.raises(schema.PortfolioValidationError, match=needle):
            schema.parse_book(_book(_eq("AAPL"), name=name), today=TODAY)
    two = {"portfolios": [{"name": "a", "positions": [_eq("AAPL")]}, {"name": "A", "positions": [_eq("MSFT")]}]}
    with pytest.raises(schema.PortfolioValidationError, match="second portfolio named 'a'"):
        schema.parse_book(two, today=TODAY)
    with pytest.raises(schema.PortfolioValidationError, match="the file is"):
        schema.parse_book({"holdings": []}, today=TODAY)
    with pytest.raises(schema.PortfolioValidationError, match="at least one position"):
        schema.parse_book(_book(), today=TODAY)


def test_duplicates_are_refused(schema):
    with pytest.raises(schema.PortfolioValidationError, match="second row for AAPL"):
        schema.parse_book(_book(_eq("AAPL"), _eq("aapl", 2)), today=TODAY)


def test_option_defaults_cash_and_round_trip(schema):
    books, _ = schema.parse_book(
        _book(
            {"symbol": "NVDA 2027-03-19 145C", "instrument_type": "option", "quantity": -2, "strike": "145",
             "expiry": "2027-03-19", "right": "call", "underlying": "nvda"},
            {"symbol": "USD CASH", "instrument_type": "cash", "quantity": "1,000"},
        ),
        today=TODAY,
    )
    opt, cash = books["book"]
    assert (opt.right, opt.underlying, opt.multiplier, opt.price_symbol) == ("C", "NVDA", 100.0, "NVDA")
    assert opt.key == "NVDA 2027-03-19 145C"
    assert cash.quantity == 1000 and cash.mark_price == 1.0 and cash.price_symbol is None
    payload = schema.book_payload(books)
    again, _ = schema.parse_book(payload, today=TODAY)
    assert schema.book_payload(again) == payload


def test_positions_file_lookup(rf, tmp_path, monkeypatch):
    monkeypatch.delenv("NYU_POSITIONS_FILE", raising=False)
    copy = tmp_path / "dashboard" / "positions.json"
    profile = tmp_path / ".agents/user/profile/positions.json"
    copy.parent.mkdir(parents=True)
    copy.write_text("{}")
    assert rf.find_positions_file(tmp_path) == copy
    profile.parent.mkdir(parents=True)
    profile.write_text("{}")
    assert rf.find_positions_file(tmp_path) == profile
    with pytest.raises(rf.PortfolioValidationError, match="import a portfolio first"):
        rf.find_positions_file(tmp_path / "empty")
