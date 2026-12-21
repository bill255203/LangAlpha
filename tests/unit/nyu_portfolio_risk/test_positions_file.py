"""positions.json in the profile folder: checked by the shared schema, saved as a whole."""

from __future__ import annotations

import json
from datetime import date

import pytest

from src.packs.nyu_risk import positions_file as pf
from src.server.pack_api.user_data import UserDataValidationError
from tests.unit.nyu_portfolio_risk.conftest import EXAMPLES, SCHEMA


def _row(portfolio, order, symbol, itype="equity", quantity=10, **extra):
    row = dict(
        portfolio=portfolio, position_order=order, symbol=symbol, instrument_type=itype,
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
    rows = [
        _row("pm", 0, "AAPL", quantity=100, strategy="core"),
        _row("pm", 1, "SPY 270319P700", "option", -5, strike=700, expiry=date(2027, 3, 19),
             option_right="P", underlying="SPY", multiplier=100),
        _row("macro", 2, "USD CASH", "cash", 1000, mark_price=1),
    ]
    file = pf.PositionsFile()
    stored = pf.Stored(rows, {"pm": {"fund": "stern_fund", "pm": "Alice Chen"}})
    content, version = file.render(stored)
    payload = json.loads(content)
    assert [p["name"] for p in payload["portfolios"]] == ["pm", "macro"]
    assert payload["portfolios"][0]["pm"] == "Alice Chen"
    assert "fund" not in payload["portfolios"][1]
    assert payload["portfolios"][0]["positions"][1]["expiry"] == "2027-03-19"
    parsed = await _parse(content)
    # Writing back what was read changes nothing.
    assert not file.plan(None, parsed, stored)
    # A changed PM is a change.
    payload["portfolios"][0]["pm"] = "Ben Okafor"
    assert file.plan(None, await _parse(json.dumps(payload)), stored)
    # Dropping a position names it, so a partial read cannot delete it unseen.
    payload["portfolios"][0]["positions"].pop(0)
    plan = file.plan(None, await _parse(json.dumps(payload)), stored)
    assert plan and plan.deletes == ["pm: AAPL"]


@pytest.mark.asyncio
async def test_the_examples_save_as_written():
    parsed = await _parse(EXAMPLES.read_text())
    assert {name: len(ps) for name, ps in parsed.books.items()} == {"pm_equity": 28, "pm_macro": 26}

    class Cursor:
        def __init__(self):
            self.calls = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def execute(self, sql, params):
            self.calls.append(("execute", sql, params))

        async def executemany(self, sql, values):
            self.calls.append(("executemany", sql, values))

    cur = Cursor()

    class Conn:
        def cursor(self):
            return cur

    report = await pf.PositionsFile().commit("u1", parsed, Conn())
    assert report.startswith("saved 54 positions (pm_equity 28, pm_macro 26)")
    assert cur.calls[0][0] == "execute" and "DELETE FROM nyu_positions" in cur.calls[0][1]
    assert "DELETE FROM nyu_books" in cur.calls[1][1]
    values = next(c[2] for c in cur.calls if c[0] == "executemany" and "nyu_positions" in c[1])
    assert [v[2] for v in values] == list(range(54)), "position_order keeps the file's order"
    assert all(v[0] == "u1" for v in values)
