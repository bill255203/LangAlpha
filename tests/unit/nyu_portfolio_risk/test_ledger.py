"""Fills to positions to P&L: average cost, reconciliation, recording a fill."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date

import pytest

from tests.unit.nyu_portfolio_risk.conftest import PLUGIN

SCRIPTS = PLUGIN / "skills" / "risk-dashboard" / "scripts"


@pytest.fixture(scope="module")
def led(rf):
    # refresh.py put the scripts folder on sys.path and imported history.
    spec = importlib.util.spec_from_file_location("ledger", SCRIPTS / "ledger.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ledger"] = module
    spec.loader.exec_module(module)
    return module


def _t(h, qty, price, *, day="2026-03-02", sym="AAA", book="eq", **kw):
    return h.Trade(book, date.fromisoformat(day), sym, kw.pop("instrument_type", "equity"), qty, price, **kw)


def test_average_cost_realised_and_unrealised(led):
    h = led.history
    lots = led.build([_t(h, 100, 50), _t(h, -40, 60, day="2026-03-05")])
    lot = lots[("eq", "AAA")]
    assert (lot.quantity, lot.avg_cost, lot.realized) == (60, 50, 400)
    row = led.mark(lots, {"AAA": 62})[0]
    assert row["unrealized"] == pytest.approx(720) and row["total_pnl"] == pytest.approx(1120)
    # Buying more averages the cost; selling never moves it.
    lot = led.apply(lot, _t(h, 60, 56))
    assert lot.avg_cost == pytest.approx(53) and lot.quantity == 120


def test_shorts_through_zero_fees_and_multipliers(led):
    h = led.history
    lots = led.build([_t(h, -100, 20, fees=5), _t(h, 150, 15, fees=5, day="2026-03-03")])
    lot = lots[("eq", "AAA")]
    assert lot.realized == pytest.approx(500) and lot.realized_net == pytest.approx(490)
    assert (lot.quantity, lot.avg_cost) == (50, 15), "the rest opens at the crossing price"
    opt = dict(instrument_type="option", strike=100.0, expiry=date(2027, 1, 15), right="C",
               underlying="AAA", multiplier=100.0, sym="AAA270115C00100000")
    lots = led.build([_t(h, 2, 3.0, **opt), _t(h, -2, 4.5, day="2026-03-04", **opt)])
    (lot,) = lots.values()
    assert lot.quantity == 0 and lot.realized == pytest.approx(300)
    assert lot.key == "AAA 2027-01-15 100C"


def test_totals_reconcile_and_duplicates(led, schema):
    h = led.history
    trades = [_t(h, 100, 50), _t(h, 100, 50), _t(h, 10, 20, sym="BBB"), _t(h, -5, 30, sym="ZZZ", book="other")]
    lots = led.build(trades)
    books = {"eq": [schema.Position("eq", "AAA", "equity", 200), schema.Position("eq", "CCC", "equity", 7)]}
    diffs = {(d["portfolio"], d["key"]): d for d in led.reconcile(lots, books)}
    assert set(diffs) == {("eq", "BBB"), ("eq", "CCC"), ("other", "ZZZ")}
    assert diffs[("eq", "CCC")]["difference"] == 7
    assert led.duplicates(trades) == [[0, 1]]
    tot = led.totals(led.mark(lots, {"AAA": 55}))
    assert tot["eq"]["unrealized"] == pytest.approx(1000) and tot["eq"]["unpriced"] == 1


def test_one_fill_is_recorded_once(led):
    h = led.history
    row = {"portfolio": "eq", "date": "2026-03-02", "symbol": "AAA", "instrument_type": "equity",
           "quantity": 1, "price": 1}
    with pytest.raises(h.PortfolioValidationError) as err:
        h.parse_trades({"trades": [{**row, "fill_id": "x1"}, {**row, "fill_id": "x1"}]})
    assert "recorded once" in str(err.value)
    # The same id in two books, and fills without one, are fine.
    assert len(h.parse_trades({"trades": [{**row, "fill_id": "x1"}, {**row, "portfolio": "b", "fill_id": "x1"}, row, row]})) == 4
    with pytest.raises(h.PortfolioValidationError):
        h.parse_trades({"trades": [{**row, "fill_id": "bad id!"}]})


def test_positions_follow_the_fill(led):
    h = led.history
    payload = {"portfolios": [
        {"name": "eq", "fund": "f", "positions": [{"symbol": "AAA", "instrument_type": "equity", "quantity": 100}]},
        {"name": "ro", "access": "read", "positions": []},
    ]}
    out = led.apply_to_positions(payload, _t(h, -40, 60))
    assert out["portfolios"][0]["positions"][0]["quantity"] == 60
    assert payload["portfolios"][0]["positions"][0]["quantity"] == 100, "the input is left alone"
    out = led.apply_to_positions(out, _t(h, -60, 60))
    assert out["portfolios"][0]["positions"] == []
    out = led.apply_to_positions(out, _t(h, 5, 10, sym="NEW", strategy="core"), theme="tech")
    assert out["portfolios"][0]["positions"] == [
        {"symbol": "NEW", "instrument_type": "equity", "quantity": 5, "strategy": "core", "theme": "tech"}
    ]
    out = led.apply_to_positions(out, _t(h, 1, 1, book="fresh"))
    assert out["portfolios"][-1]["name"] == "fresh"
    with pytest.raises(PermissionError):
        led.apply_to_positions(payload, _t(h, 1, 1, book="ro"))


def test_record_fill_checks_first_and_writes_both(led, tmp_path):
    profile = tmp_path / ".agents/user/profile"
    profile.mkdir(parents=True)
    positions = {"portfolios": [{"name": "eq", "positions": [{"symbol": "AAA", "instrument_type": "equity", "quantity": 100}]}]}
    (profile / "positions.json").write_text(json.dumps(positions))
    (profile / "trades.json").write_text(json.dumps({"trades": [
        {"portfolio": "eq", "date": "2026-03-02", "symbol": "AAA", "instrument_type": "equity", "quantity": 100, "price": 50}
    ]}))
    fill = {"portfolio": "eq", "symbol": "AAA", "instrument_type": "equity", "quantity": -40, "price": 60, "date": "2026-03-05"}

    def block(trade, theme):
        return {"decision": "block", "reasons": ["single_name past block"], "warnings": []}

    out = led.record_fill(fill, check=block, workspace=tmp_path)
    assert out["recorded"] is False
    assert json.loads((profile / "positions.json").read_text()) == positions, "a blocked fill writes nothing"
    assert len(json.loads((profile / "trades.json").read_text())["trades"]) == 1

    seen = []

    def ok(trade, theme):
        seen.append(trade)
        return {"decision": "ok", "reasons": [], "warnings": []}

    out = led.record_fill(fill, check=ok, workspace=tmp_path)
    assert out["recorded"] and out["trade"]["fill_id"].startswith("sim-")
    assert out["lot"] == {"quantity": 60, "avg_cost": 50, "realized_net": 400}
    assert json.loads((profile / "positions.json").read_text())["portfolios"][0]["positions"][0]["quantity"] == 60
    trades = json.loads((profile / "trades.json").read_text())["trades"]
    assert len(trades) == 2 and trades[-1]["fill_id"] == out["trade"]["fill_id"]
    with pytest.raises(ValueError):
        led.record_fill({**fill, "fill_id": out["trade"]["fill_id"]}, check=ok, workspace=tmp_path)
    # A warning goes through unless the caller says not to.
    warn = lambda t, th: {"decision": "warn", "reasons": [], "warnings": ["gross"]}  # noqa: E731
    assert led.record_fill({**fill, "quantity": -1}, check=warn, workspace=tmp_path, override_warn=False)["recorded"] is False
