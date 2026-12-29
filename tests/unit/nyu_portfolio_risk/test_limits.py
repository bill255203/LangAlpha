"""Risk limits: their entries, how a book measures, and a trade's verdict."""

from __future__ import annotations

import importlib.util
import sys

import pytest

from tests.unit.nyu_portfolio_risk.conftest import PLUGIN


@pytest.fixture(scope="module")
def lim():
    path = PLUGIN / "skills" / "risk-dashboard" / "scripts" / "limits.py"
    spec = importlib.util.spec_from_file_location("nyu_limits_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["nyu_limits_test"] = module
    spec.loader.exec_module(module)
    return module


def test_entries_are_checked(lim):
    got, problems = lim.parse_limits({"gross": {"block": 3}, "net": {"warn": 0.3}}, "f.limits")
    assert got == {"gross": {"block": 3.0}, "net": {"warn": 0.3}} and not problems
    for bad in ({"nope": {"warn": 1}}, {"gross": {"warn": 3, "block": 2}}, {"gross": {"warn": -1}},
                {"gross": {"warn": True}}, {"gross": {}}, {"gross": {"limit": 1}}, [1]):
        assert lim.parse_limits(bad, "x")[1], bad
    assert lim.parse_nav(5e6, "n") == (5e6, [])
    assert lim.parse_nav(0, "n")[1] and lim.parse_nav("1", "n")[1]
    eff = lim.effective({"gross": {"block": 3.0}}, {"gross": {"warn": 2.5}, "single_name": {"block": 0.05}})
    assert eff["gross"] == {"warn": 2.5, "block": 3.0}
    assert eff["single_name"] == {"warn": 0.05, "block": 0.05}, "warn never sits above block"
    assert eff["net"] == lim.DEFAULTS["net"]
    assert eff["sizing"] == {**lim.SIZING, "max_weight": 0.05}, "the cap is the single-name block"
    got, problems = lim.parse_limits({"sizing": {"risk_per_trade": 0.01, "vol_window": 30}}, "x")
    assert got == {"sizing": {"risk_per_trade": 0.01, "vol_window": 30}} and not problems
    for bad in ({"sizing": {"stop": 2}}, {"sizing": {"risk_per_trade": 0.5}}, {"sizing": {"vol_window": 2.5}}, {"sizing": 1}):
        assert lim.parse_limits(bad, "x")[1], bad
    assert lim.effective({"sizing": {"stop_vol_mult": 3.0}})["sizing"]["stop_vol_mult"] == 3.0


def _figures(aaa=800_000, bbb=-200_000, var=15_000, worst=-60_000):
    return {
        "summary": {"gross_exposure": abs(aaa) + abs(bbb), "net_exposure": aaa + bbb},
        "holdings": [
            {"key": "AAA", "symbol": "AAA", "instrument_type": "equity", "exposure": aaa},
            {"key": "AAA 2027-01-15 100C", "symbol": "AAA270115C", "underlying": "AAA",
             "instrument_type": "option", "exposure": 50_000},
            {"key": "BBB", "symbol": "BBB", "instrument_type": "equity", "exposure": bbb},
            {"key": "SPY", "symbol": "SPY", "instrument_type": "etf", "exposure": 900_000},
        ],
        "by_theme": {"tech": aaa + 50_000, "energy": bbb, "(none)": 900_000},
        "var": {"value": var},
        "stress": [{"pnl": worst}, {"pnl": 10_000}],
    }


def test_a_book_measured_against_its_limits(lim):
    m = lim.measure(_figures(), 1_000_000, [10_000, 20_000, -45_000])
    v = m["values"]
    assert v["single_name"] == pytest.approx(0.85) and m["detail"]["single_name"] == "AAA"
    assert v["sector_net"] == pytest.approx(0.85) and m["detail"]["sector_net"] == "tech"
    assert v["var_99_1d"] == pytest.approx(0.015) and v["stress_loss"] == pytest.approx(0.06)
    assert v["net"] == pytest.approx(0.6) and v["drawdown"] == pytest.approx(0.045)
    rows = {r["limit"]: r["status"] for r in lim.check(m, lim.effective())}
    assert rows == {"var_99_1d": "warn", "single_name": "block", "sector_net": "block",
                    "gross": "ok", "net": "block", "stress_loss": "ok", "drawdown": "ok"}
    # No NAV: gross stands in, and says so.
    m = lim.measure(_figures(), None)
    assert m["nav"] == 1_000_000 and "assumed" in m["nav_source"] and m["values"]["drawdown"] is None
    assert {r["status"] for r in lim.check(m, lim.effective()) if r["limit"] == "drawdown"} == {"unknown"}


def test_a_trade_that_worsens_a_breach_is_blocked(lim):
    limits = lim.effective()
    before = lim.check(lim.measure(_figures(aaa=60_000, bbb=-10_000), 1_000_000), limits)
    after = lim.check(lim.measure(_figures(aaa=120_000, bbb=-10_000), 1_000_000), limits)
    v = lim.pre_trade(before, after, adds_risk=True)
    assert v["decision"] == "block" and any("single_name" in r for r in v["reasons"])
    # Cutting a breached name goes through, even still over the limit.
    v = lim.pre_trade(after, before, adds_risk=False)
    assert v["decision"] == "ok"
    mid = lim.check(lim.measure(_figures(aaa=20_000, bbb=-10_000), 1_000_000), limits)
    warn = lim.check(lim.measure(_figures(aaa=30_000, bbb=-10_000), 1_000_000), limits)
    assert lim.pre_trade(mid, warn, adds_risk=True)["decision"] == "warn"


def test_past_the_drawdown_block_no_new_risk(lim):
    limits = lim.effective()
    small = _figures(aaa=10_000, bbb=-5_000, var=100, worst=-100)
    deep = [0, 50_000, -160_000]
    rows = lim.check(lim.measure(small, 1_000_000, deep), limits)
    assert lim.pre_trade(rows, rows, adds_risk=True)["decision"] == "block"
    assert lim.pre_trade(rows, rows, adds_risk=False)["decision"] == "ok"


def test_a_limit_that_cannot_be_measured_is_not_passed_silently(lim):
    limits = lim.effective()
    rows = lim.check(lim.measure(_figures(aaa=10_000, bbb=-5_000, var=None, worst=-100), 1_000_000), limits)
    v = lim.pre_trade(rows, rows, adds_risk=True)
    assert v["decision"] == "warn" and any("var_99_1d could not be measured" in w for w in v["warnings"])
    assert lim.pre_trade(rows, rows, adds_risk=False)["decision"] == "ok"


def test_no_recorded_pnl_means_the_drawdown_warns(lim):
    limits = lim.effective()
    small = _figures(aaa=10_000, bbb=-5_000, var=100, worst=-100)
    rows = lim.check(lim.measure(small, 1_000_000, None), limits)
    assert {r["status"] for r in rows if r["limit"] == "drawdown"} == {"unknown"}
    v = lim.pre_trade(rows, rows, adds_risk=True)
    assert v["decision"] == "warn" and any("drawdown could not be measured" in w for w in v["warnings"])
    assert lim.pre_trade(rows, rows, adds_risk=False)["decision"] == "ok", "cutting risk needs no P&L history"
    rows = lim.check(lim.measure(small, 1_000_000, [100, 200]), limits)
    assert lim.pre_trade(rows, rows, adds_risk=True)["decision"] == "ok"


def test_a_trade_is_judged_on_the_name_and_theme_it_touches(lim):
    """A book already past block in one name must still refuse a trade that
    pushes another name (or its theme) past its limit."""
    limits = lim.effective({"sector_net": {"warn": 0.2, "block": 0.25}})

    def figs(bbb):
        f = _figures(aaa=120_000, bbb=bbb)
        for h in f["holdings"]:
            h["theme"] = {"AAA": "tech", "BBB": "energy"}.get(lim._name(h), "")
        f["by_theme"] = {"tech": 170_000, "energy": bbb, "(none)": 900_000}
        return f

    before_m = lim.measure(figs(20_000), 1_000_000)
    after_m = lim.measure(figs(110_000), 1_000_000)
    before, after = lim.check(before_m, limits), lim.check(after_m, limits)
    # The book's own rows see only AAA (12%), unchanged: they let it through.
    assert lim.pre_trade(before, after, adds_risk=True)["decision"] != "block"
    traded = lim.traded_rows(before_m, after_m, limits, {"bbb"})
    assert [(r["limit"], r["on"]) for r in traded] == [("single_name", "BBB"), ("sector_net", "energy")]
    v = lim.pre_trade(before, after, adds_risk=True, traded=traded)
    assert v["decision"] == "block" and any("(BBB)" in r for r in v["reasons"]), v
    # Cutting it back is allowed, past block or not.
    back = lim.traded_rows(after_m, before_m, limits, {"BBB"})
    assert lim.pre_trade(after, before, adds_risk=False, traded=back)["decision"] == "ok"
    # Pushing the largest name further names it once, not twice.
    big = lim.measure(figs(20_000) | {"holdings": [dict(h, exposure=h["exposure"] * 2 if lim._name(h) == "AAA" else h["exposure"]) for h in figs(20_000)["holdings"]]}, 1_000_000)
    rows = lim.check(big, limits)
    v = lim.pre_trade(before, rows, adds_risk=True, traded=lim.traded_rows(before_m, big, limits, {"AAA"}))
    assert len([r for r in v["reasons"] if "single_name" in r]) == 1, v


def test_without_a_nav_the_gross_limit_is_unknown_not_passed(lim):
    limits = lim.effective()
    rows = {r["limit"]: r for r in lim.check(lim.measure(_figures(), None), limits)}
    assert rows["gross"]["status"] == "unknown", "gross over itself is always 100%"
    v = lim.pre_trade(list(rows.values()), list(rows.values()), adds_risk=True)
    assert any("nav" in w for w in v["warnings"]), v


def test_a_traded_name_without_a_price_is_refused(lim):
    limits = lim.effective()
    f = _figures()
    before = lim.measure(f, 1_000_000)
    f["holdings"].append({"key": "NEW", "symbol": "NEW", "instrument_type": "equity", "exposure": None})
    after = lim.measure(f, 1_000_000)
    traded = lim.traded_rows(before, after, limits, {"NEW"})
    assert traded[0]["status"] == "unknown"
    rows = lim.check(after, limits)
    assert lim.pre_trade(rows, rows, adds_risk=True, traded=traded)["decision"] == "block"
    assert lim.pre_trade(rows, rows, adds_risk=False, traded=traded)["decision"] != "block", "selling it is fine"


def test_a_theme_given_in_another_case_is_the_books_own(lim):
    limits = lim.effective()
    m = lim.measure(_figures(), 1_000_000)
    rows = lim.traded_rows(m, m, limits, set(), {"TECH"})
    assert [r["on"] for r in rows] == ["tech"]
