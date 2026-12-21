"""positions.json in the profile folder: checked by the shared schema, saved as a whole."""

from __future__ import annotations

import json
from datetime import date

import pytest

from src.packs.nyu_risk import positions_file as pf
from src.server.pack_api.user_data import UserDataValidationError
from src.packs.nyu_risk.book_files import Stored
from tests.unit.nyu_portfolio_risk.conftest import EXAMPLES, SCHEMA, make_scope


def _row(order, symbol, itype="equity", quantity=10, **extra):
    row = dict(
        position_order=order, symbol=symbol, instrument_type=itype,
        quantity=quantity, strike=None, expiry=None, option_right=None, underlying=None,
        multiplier=1, strategy="", theme="", proxy=None, mark_price=None, currency="USD",
        duration=None, notes="",
    )
    row.update(extra)
    return row


async def _parse(content):
    return await pf.PositionsFile().parse("u1", None, content, None)


def test_the_server_reads_the_skill_schema():
    assert pf._SCHEMA == SCHEMA
    assert pf.schema().FIELDS[0] == "symbol"


@pytest.mark.asyncio
async def test_a_bad_save_lists_every_problem():
    content = json.dumps({"portfolios": [{"name": "b", "positions": [
        {"symbol": "X", "instrument_type": "swap", "quantity": 1},
        {"symbol": "Y", "instrument_type": "equity", "quantity": 0},
    ]}]})
    with pytest.raises(UserDataValidationError) as err:
        await _parse(content)
    assert err.value.file == "positions.json" and err.value.error_type == "schema_error"
    assert [p for p, _ in err.value.problems] == ["b.positions[0] (X)", "b.positions[1] (Y)"]
    with pytest.raises(UserDataValidationError, match="parse_error"):
        await _parse("{not json")


@pytest.mark.asyncio
async def test_render_and_save_round_trip():
    scope = make_scope({"pm": ("stern_fund", "admin", None, {"pm": "Alice Chen"}), "macro": ("", "admin", None, {})})
    items = {
        "macro": [pf._position("macro", _row(2, "USD CASH", "cash", 1000, mark_price=1))],
        "pm": [
            pf._position("pm", _row(0, "AAPL", quantity=100, strategy="core")),
            pf._position("pm", _row(1, "SPY 270319P700", "option", -5, strike=700, expiry=date(2027, 3, 19),
                                    option_right="P", underlying="SPY", multiplier=100)),
        ],
    }
    file = pf.PositionsFile()
    stored = Stored(scope, items)
    content, version = file.render(stored)
    payload = json.loads(content)
    assert [p["name"] for p in payload["portfolios"]] == ["macro", "pm"]
    assert payload["portfolios"][1]["pm"] == "Alice Chen"
    assert payload["portfolios"][1]["fund"] == "stern_fund"
    assert "fund" not in payload["portfolios"][0], "a personal book names no fund"
    assert payload["portfolios"][1]["positions"][1]["expiry"] == "2027-03-19"
    parsed = await _parse(content)
    # Writing back what was read changes nothing, in any book order.
    assert not file.plan(None, parsed, stored)
    payload["portfolios"].reverse()
    assert not file.plan(None, await _parse(json.dumps(payload)), stored)
    # A changed PM is a change, of that book only.
    payload["portfolios"][0]["pm"] = "Ben Okafor"
    plan = file.plan(None, await _parse(json.dumps(payload)), stored)
    assert list(plan.changes.books) == ["pm"]
    # Dropping a position names it, so a partial read cannot delete it unseen.
    payload["portfolios"][0]["positions"].pop(0)
    plan = file.plan(None, await _parse(json.dumps(payload)), stored)
    assert plan and plan.deletes == ["pm: AAPL"]


@pytest.mark.asyncio
async def test_the_examples_are_two_new_books():
    parsed = await _parse(EXAMPLES.read_text())
    assert {name: len(ps) for name, ps in parsed.items.items()} == {"pm_equity": 28, "pm_macro": 26}
    plan = pf.PositionsFile().plan(None, parsed, Stored(make_scope({}), {}))
    assert [b.name for b in plan.changes.new] == ["pm_equity", "pm_macro"]
    assert {b.fund for b in plan.changes.new} == {""}, "the examples go to the personal fund"
    assert plan.deletes == []
