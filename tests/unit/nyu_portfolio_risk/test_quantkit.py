"""quantkit: the analysis functions the skills share, on small known inputs."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date

import numpy as np
import pandas as pd
import pytest

from tests.unit.nyu_portfolio_risk.conftest import PLUGIN

QUANTKIT = PLUGIN / "skills" / "risk-dashboard" / "scripts" / "quantkit.py"


@pytest.fixture(scope="module")
def qk():
    spec = importlib.util.spec_from_file_location("nyu_risk_quantkit", QUANTKIT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["nyu_risk_quantkit"] = module
    spec.loader.exec_module(module)
    return module


def test_pnl_frame_and_beta_split(qk):
    history = sys.modules["history"]
    idx = pd.bdate_range("2026-01-02", periods=250)
    rng = np.random.default_rng(1)
    spy = pd.Series(rng.normal(0.0004, 0.01, 250), index=idx)
    gross = 1_000_000.0
    beta_leg = 0.8 * spy * gross
    alpha_leg = pd.Series(rng.normal(200, 300, 250), index=idx)
    book = history.PnlBook(
        "pm",
        ("beta_sleeve", "alpha_sleeve"),
        tuple(
            (d.date(), gross, (float(beta_leg[d]), float(alpha_leg[d]))) for d in idx
        ),
    )
    f = qk.pnl_frame(book)
    assert list(f.columns) == ["gross", "beta_sleeve", "alpha_sleeve", "pnl", "ret"]
    assert np.isnan(f["ret"].iloc[0]) and f["ret"].iloc[1] == pytest.approx(
        f["pnl"].iloc[1] / gross
    )
    split = qk.beta_split(f[["beta_sleeve", "alpha_sleeve"]], f["gross"], spy)
    assert split.loc["beta_sleeve", "beta"] == pytest.approx(0.8, abs=0.02)
    assert (
        abs(split.loc["beta_sleeve", "residual"])
        < 0.05 * abs(split.loc["beta_sleeve", "pnl"]) + 1
    )
    assert split.loc["alpha_sleeve", "residual_t"] > 2


def test_weight_metrics_and_changes(qk):
    idx = pd.bdate_range("2025-01-02", periods=300)
    rng = np.random.default_rng(2)
    rets = pd.DataFrame(
        rng.normal(0.0003, 0.01, (300, 3)), index=idx, columns=["A", "B", "C"]
    )
    cur = pd.Series({"A": 0.5, "B": 0.5})
    new = pd.Series({"A": 0.2, "B": 0.3, "C": 0.5})
    m = qk.weight_metrics(new, rets, rets["A"], cur)
    assert m["turnover"] == pytest.approx(0.5)
    assert m["effective_n"] == pytest.approx(1 / (0.04 + 0.09 + 0.25))
    assert m["var99_1d"] > 0
    table = qk.compare({"new": new}, rets, rets["A"], cur)
    assert (
        list(table.index) == ["current", "new"]
        and table.loc["current", "turnover"] == 0
    )
    assert qk.largest_changes(new, cur, 1).index[0] == "C"


def test_vol_regime_bands(qk):
    idx = pd.bdate_range("2020-01-01", periods=400)
    calm = np.random.default_rng(4).normal(0, 0.004, 300)
    wild = np.random.default_rng(5).normal(0, 0.03, 100)
    out = qk.vol_regime(pd.Series(np.r_[calm, wild], index=idx))
    assert out["band"] == "crisis" and out["percentile"] > 0.7
    assert date.fromisoformat(out["since"]) > idx[300].date()


def test_holding_periods(qk):
    history = sys.modules["history"]

    def t(d, q, s="AAA"):
        return history.Trade("pm", date.fromisoformat(d), s, "equity", q, 10.0)

    hp = qk.holding_periods(
        [t("2026-01-02", 100), t("2026-02-02", -100), t("2026-01-05", 50, "BBB")]
    )
    assert bool(hp.loc[("pm", "AAA"), "closed"]) and hp.loc[("pm", "AAA"), "days"] == 31
    assert not bool(hp.loc[("pm", "BBB"), "closed"])


def test_risk_contribution_adds_up_and_finds_the_hedge(qk):
    rng = np.random.default_rng(3)
    mkt = rng.normal(0, 1, 500)
    pnl = pd.DataFrame(
        {
            "long": 1000 * mkt + rng.normal(0, 200, 500),
            "other": 500 * mkt + rng.normal(0, 400, 500),
            "hedge": -600 * mkt + rng.normal(0, 100, 500),
        }
    )
    out = qk.risk_contribution(pnl, 0.99)
    books = out["books"]
    assert sum(b["component_es"] for b in books.values()) == pytest.approx(
        out["fund"]["es"]
    )
    assert sum(b["share_of_es"] for b in books.values()) == pytest.approx(1.0)
    assert books["hedge"]["component_es"] < 0 < books["long"]["component_es"]
    assert out["diversification"] > 0 and out["fund"]["tail_days"] == 5


def test_allocation_weights_sum_to_one(qk):
    pytest.importorskip("riskfolio")
    rng = np.random.default_rng(4)
    rets = pd.DataFrame(
        {
            "calm": rng.normal(0, 0.005, 300),
            "wild": rng.normal(0, 0.02, 300),
            "mid": rng.normal(0, 0.01, 300),
        }
    )
    out = qk.allocation(rets, pd.Series({"calm": 1.0, "wild": 2.0, "mid": 1.0}))
    assert list(out.columns) == ["current", "inverse_vol", "equal_risk", "hrp"]
    assert np.allclose(out.sum(), 1.0, atol=1e-4)
    # Less volatile books get more capital under every risk-based rule.
    assert (
        out.loc["calm", ["inverse_vol", "equal_risk"]]
        > out.loc["wild", ["inverse_vol", "equal_risk"]]
    ).all()


def test_trade_plan_sizes_to_the_risk_budget(qk):
    idx = pd.bdate_range("2026-01-02", periods=60)
    rng = np.random.default_rng(7)
    px = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.02, 60)), index=idx)
    plan = qk.trade_plan(px, "buy", 1_000_000, max_weight=1.0)
    vol = px.pct_change().iloc[-20:].std()
    distance = 2 * vol * px.iloc[-1]
    assert plan["stop"] < plan["entry"]
    assert plan["stop"] == pytest.approx(px.iloc[-1] - distance, abs=1e-3)
    assert plan["quantity"] == int(5_000 / distance)
    assert plan["risk_at_stop"] <= plan["risk_budget"] + 1e-6
    assert not plan["capped"]
    short = qk.trade_plan(px, "SELL", 1_000_000)
    assert short["stop"] > short["entry"] and short["signed_quantity"] == -short["quantity"]


def test_trade_plan_caps_the_weight(qk):
    idx = pd.bdate_range("2026-01-02", periods=30)
    px = pd.Series(np.linspace(100, 100.5, 30), index=idx)  # almost no movement: a tight stop
    plan = qk.trade_plan(px, "buy", 100_000, lot=10)
    assert plan["capped"]
    assert plan["weight"] <= 0.10
    assert plan["quantity"] % 10 == 0
    with pytest.raises(ValueError):
        qk.trade_plan(px, "hold", 100_000)
    with pytest.raises(ValueError):
        qk.trade_plan(px.iloc[:5], "buy", 100_000)


def _daily(seed=11, n=500, mu=0.0004, sd=0.01):
    idx = pd.bdate_range("2024-01-02", periods=n)
    return pd.Series(np.random.default_rng(seed).normal(mu, sd, n), index=idx)


def test_performance_takes_an_annual_risk_free_rate(qk):
    pytest.importorskip("quantstats")
    ret = _daily()
    rf = 0.04
    daily_rf = (1 + rf) ** (1 / 252) - 1
    ex = ret - daily_rf
    out = qk.performance(ret, rf=rf)
    assert out["sharpe"] == pytest.approx(ex.mean() / ex.std(ddof=1) * np.sqrt(252), rel=1e-9)
    downside = np.sqrt((ex[ex < 0] ** 2).sum() / ex.count())
    assert out["sortino"] == pytest.approx(ex.mean() / downside * np.sqrt(252), rel=1e-9)
    # The rate counts: 4% lowers the Sharpe by about 0.04 / annual vol.
    zero = qk.performance(ret, rf=0.0)["sharpe"]
    assert zero - out["sharpe"] == pytest.approx(daily_rf / ex.std(ddof=1) * np.sqrt(252), rel=1e-9)
    assert zero - out["sharpe"] > 0.2


def test_risk_free_rate_never_falls_back_to_zero(qk, monkeypatch):
    idx = pd.bdate_range("2026-12-14", periods=5)
    monkeypatch.setattr(qk, "closes", lambda s, start, end=None: pd.DataFrame({"^IRX": [4.1, 4.0, 3.9, 3.95, 3.92]}, index=idx))
    rate, as_of = qk.risk_free_rate()
    assert rate == pytest.approx(0.0392) and as_of == idx[-1].date().isoformat()
    monkeypatch.setattr(qk, "closes", lambda s, start, end=None: pd.DataFrame({"^IRX": [np.nan]}, index=idx[:1]))
    with pytest.raises(LookupError):
        qk.risk_free_rate()

    def down(s, start, end=None):
        raise ConnectionError("no network")

    monkeypatch.setattr(qk, "closes", down)
    with pytest.raises(LookupError):
        qk.risk_free_rate()


def test_cap_weights_moves_the_excess_and_refuses_the_impossible(qk):
    w = pd.Series({"A": 0.5, "B": 0.2, "C": 0.1, "D": 0.1, "E": 0.05, "F": 0.05})
    capped = qk.cap_weights(w, 0.3)
    assert capped.sum() == pytest.approx(1.0) and capped.max() <= 0.3 + 1e-9
    assert capped["B"] / capped["C"] == pytest.approx(2.0), "the excess goes pro rata"
    themed = qk.cap_weights(w, 0.3, {"A": "t", "B": "t", "C": "t"}, 0.5)
    assert themed[["A", "B", "C"]].sum() == pytest.approx(0.5) and themed.sum() == pytest.approx(1.0)
    with pytest.raises(ValueError):
        qk.cap_weights(w.iloc[:3], 0.3)


def test_black_litterman_can_refuse_to_loosen(qk):
    pytest.importorskip("pypfopt")
    idx = pd.bdate_range(end="2026-12-24", periods=500)
    rng = np.random.default_rng(2)
    px = pd.DataFrame({s: 100 * np.cumprod(1 + rng.normal(0, 0.01, len(idx))) for s in "ABC"}, index=idx)
    caps = {s: 1e9 for s in "ABC"}
    with pytest.raises(ValueError, match="no portfolio within"):
        qk.black_litterman(px, caps, bounds=(0.0, 0.30), loosen=False)
    loose = qk.black_litterman(px, caps, bounds=(0.0, 0.30))
    assert loose["note"].startswith("retried")
