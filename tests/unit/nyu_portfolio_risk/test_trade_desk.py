"""Checkpoint 6, the trade desk: the workflow that chains the trader and the
risk manager (run with scripted subagent answers, no model), the person's
approval of a simulated fill, and the trades.json gate that refuses a
simulated fill nobody approved. No live model or chat UI is exercised here."""

from __future__ import annotations

import contextlib
import json
from typing import Any

import pytest

from harness.agent.middleware.background_subagent.workflow.engine import (
    WorkflowLimits,
    compile_check,
    run_workflow_script,
)
from src.packs.nyu_risk import approvals
from src.packs.nyu_risk import history_files as hf
from src.packs.nyu_risk.book_files import Stored
from src.server.pack_api.user_data import UserDataValidationError
from tests.unit.nyu_portfolio_risk.conftest import PLUGIN, make_scope

SCRIPT = (PLUGIN / "skills" / "trade-desk" / "workflow.js").read_text()


class ScriptedHost:
    """The workflow's host with each subagent's answer scripted by type."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def agent(self, prompt: str, opts: dict[str, Any]) -> Any:
        self.calls.append((prompt, opts))
        return self.answers.get(opts["agentType"])

    def phase(self, title: str) -> None:
        pass

    def log(self, message: str) -> None:
        pass


PROPOSAL = {
    "decision": "buy", "symbol": "NVDA", "instrument_type": "equity", "quantity": 632,
    "entry": 124.1, "stop": 116.2, "theme": "semis", "thesis": "t", "limits_decision": "ok",
}


async def _desk(proposal, review, **params):
    host = ScriptedHost({"trader": proposal, "risk-manager": review})
    out = await run_workflow_script(
        SCRIPT, {"portfolio": "PM_Equity", "symbol": "nvda", **params}, host, WorkflowLimits()
    )
    assert out.status == "completed", out
    return out.result, host


def test_the_workflow_compiles_under_its_name():
    assert compile_check(SCRIPT).name == "trade-desk"


@pytest.mark.asyncio
async def test_approved_proposal_comes_back_for_the_person():
    review = {"decision": "approve", "quantity": 632, "limits_decision": "warn", "reasons": ["single name at warn"]}
    result, host = await _desk(PROPOSAL, review, idea="AI capex")
    assert [o["agentType"] for _, o in host.calls] == ["trader", "risk-manager"]
    assert "AI capex" in host.calls[0][0] and "pm_equity" in host.calls[0][0]
    assert "quantity=632" in host.calls[1][0] and "never place" in host.calls[1][0].lower()
    assert result["status"] == "awaiting_approval"
    assert result["fill"] == {"portfolio": "pm_equity", "symbol": "NVDA", "instrument_type": "equity", "quantity": 632, "price": 124.1}
    assert result["risk_decision"] == "warn" and result["resized"] is False
    assert "approve_simulated_fill" in result["next"]


@pytest.mark.asyncio
async def test_a_sell_is_signed_and_a_resize_is_kept():
    sell = {**PROPOSAL, "decision": "sell"}
    review = {"decision": "resize", "quantity": 300, "limits_decision": "ok", "reasons": ["block at 632"]}
    result, host = await _desk(sell, review)
    assert "quantity=-632" in host.calls[1][0]
    assert result["status"] == "awaiting_approval" and result["fill"]["quantity"] == -300
    assert result["resized"] is True


@pytest.mark.parametrize(
    "review, problem",
    [
        ({"decision": "resize", "quantity": 900, "limits_decision": "ok", "reasons": []}, "never raise"),
        ({"decision": "approve", "quantity": 500, "limits_decision": "ok", "reasons": []}, "keep the proposed"),
        ({"decision": "approve", "quantity": 632, "limits_decision": "block", "reasons": []}, "says block"),
        ({"decision": "resize", "quantity": 0, "limits_decision": "ok", "reasons": []}, "no quantity"),
    ],
)
@pytest.mark.asyncio
async def test_fixed_checks_stop_a_bad_review(review, problem):
    result, _ = await _desk(PROPOSAL, review)
    assert result["status"] == "failed_checks"
    assert any(problem in p for p in result["problems"]), result["problems"]


@pytest.mark.asyncio
async def test_no_trade_reject_and_silence_put_nothing_to_the_person():
    no_trade, host = await _desk({**PROPOSAL, "decision": "no_trade", "quantity": 0}, None)
    assert no_trade["status"] == "no_trade" and len(host.calls) == 1, "no review of no trade"
    reject, _ = await _desk(PROPOSAL, {"decision": "reject", "quantity": 0, "limits_decision": "block", "reasons": ["drawdown"]})
    assert reject["status"] == "rejected"
    silent, _ = await _desk(PROPOSAL, None)
    assert silent["status"] == "failed" and silent["stage"] == "review"
    nothing, _ = await _desk(None, None)
    assert nothing["status"] == "failed" and nothing["stage"] == "propose"
    other, _ = await _desk({**PROPOSAL, "symbol": "AMD"}, None)
    assert other["status"] == "failed" and "AMD" in other["note"]
    for r in (no_trade, reject, silent, nothing, other):
        assert "fill" not in r


# ---- the person's answer


def test_only_the_approve_option_approves():
    assert approvals.answer_of({"decisions": [{"type": "approve", "message": approvals.APPROVE}]})[0]
    assert not approvals.answer_of({"decisions": [{"type": "approve", "message": "yes sure"}]})[0]
    assert not approvals.answer_of({"decisions": [{"type": "approve", "message": approvals.REJECT}]})[0]
    assert not approvals.answer_of({"decisions": [{"type": "reject", "message": approvals.APPROVE}]})[0]
    assert not approvals.answer_of({"decisions": []})[0]
    assert not approvals.answer_of(None)[0]


def test_what_is_refused_before_asking():
    scope = make_scope({"eq": ("f", "pm", "u1", {}), "other": ("f", "pm", "u2", {})})
    assert approvals.problems_of(scope, "eq", "NVDA", 10, 100.0, "ok") == []
    assert approvals.problems_of(scope, "eq", "NVDA", -10, 100.0, "warn") == []
    assert "read-only" in approvals.problems_of(scope, "other", "NVDA", 10, 100.0, "ok")[0]
    assert "no book" in approvals.problems_of(scope, "nope", "NVDA", 10, 100.0, "ok")[0]
    assert approvals.problems_of(scope, "eq", "NVDA", 0, 100.0, "ok")
    assert approvals.problems_of(scope, "eq", "NVDA", 10, 0.0, "ok")
    assert "block" in approvals.problems_of(scope, "eq", "NVDA", 10, 100.0, "block")[0]


class FakeConn:
    """A connection that answers the approval queries from ``table``."""

    def __init__(self, table: dict[str, dict[str, Any]] | None = None) -> None:
        self.table = table or {}
        self.executed: list[tuple[str, Any]] = []

    @contextlib.asynccontextmanager
    async def cursor(self, row_factory=None):
        conn = self

        class Cur:
            async def execute(self, sql, params=None):
                conn.executed.append((" ".join(sql.split()), params))
                if sql.lstrip().startswith("INSERT INTO nyu_fill_approvals"):
                    aid, book, by, sym, typ, qty, px, summary = params
                    conn.table[aid] = {"approval_id": aid, "book_id": book, "symbol": sym,
                                       "instrument_type": typ, "quantity": qty, "price": px, "used": False}
                elif sql.lstrip().startswith("UPDATE nyu_fill_approvals"):
                    for aid in params[0]:
                        conn.table[aid]["used"] = True

            async def fetchall(self):
                sql, params = conn.executed[-1]
                if "FROM nyu_fill_approvals" in sql:
                    return [r for k, r in conn.table.items() if k in params[0] and not r["used"]]
                return []

        yield Cur()


@pytest.fixture
def tool_env(monkeypatch):
    """The approval tool over a fake database and a scripted answer."""
    scope = make_scope({"eq": ("f", "pm", "u1", {})})
    conn = FakeConn()
    asked: list[Any] = []
    answer: dict[str, Any] = {}

    @contextlib.asynccontextmanager
    async def db():
        yield conn

    async def fetch_scope(_conn, user_id):
        assert user_id == "u1"
        return scope

    def interrupt(payload):
        asked.append(payload)
        return answer["value"]

    import langgraph.types

    import src.server.pack_api.db as db_mod

    monkeypatch.setattr(db_mod, "get_db_connection", db)
    monkeypatch.setattr(approvals.funds, "fetch_scope", fetch_scope)
    monkeypatch.setattr(langgraph.types, "interrupt", interrupt)
    answer["verdict"] = {"decision": "ok", "reasons": [], "warnings": [], "after": [],
                         "nav": 1e6, "nav_source": "funds.json"}
    answer["checked"] = []

    async def server_check(user_id, portfolio, row, theme):
        answer["checked"].append((user_id, portfolio, row, theme))
        return answer["verdict"]

    monkeypatch.setattr(approvals, "server_check", server_check)
    return approvals.make_tool("u1"), conn, asked, answer


ARGS = {"portfolio": "eq", "symbol": "nvda", "quantity": 632, "price": 124.1, "risk_decision": "warn",
        "summary": "AI capex; stop 116.2; single name at warn"}


@pytest.mark.asyncio
async def test_the_tool_asks_the_person_and_writes_an_approval(tool_env):
    tool, conn, asked, answer = tool_env
    assert tool.name == "approve_simulated_fill"
    answer["value"] = {"decisions": [{"type": "approve", "message": approvals.APPROVE}]}
    reply = json.loads(await tool.ainvoke(ARGS))
    request = asked[0]["action_requests"][0]
    assert request["type"] == "ask_user_question" and request["options"] == [approvals.APPROVE, approvals.REJECT]
    assert "SIMULATED" in request["question"] and "BUY 632 NVDA" in request["question"] and "broker" in request["question"]
    assert reply["approved"] and reply["fill_id"].startswith("sim-")
    assert "check=None" in reply["next"], "the limits were checked before asking, not again"
    assert reply["fill"] == {"portfolio": "eq", "symbol": "NVDA", "instrument_type": "equity",
                             "quantity": 632, "price": 124.1, "fill_id": reply["fill_id"]}
    row = conn.table[reply["fill_id"]]
    assert row["book_id"] == "b0" and row["quantity"] == 632 and not row["used"]


@pytest.mark.asyncio
async def test_a_no_or_a_typed_answer_writes_nothing(tool_env):
    tool, conn, asked, answer = tool_env
    for value in ({"decisions": [{"type": "approve", "message": approvals.REJECT}]},
                  {"decisions": [{"type": "approve", "message": "ok go"}]},
                  {"decisions": [{"type": "reject", "message": ""}]}):
        answer["value"] = value
        reply = json.loads(await tool.ainvoke(ARGS))
        assert reply["approved"] is False and "Record nothing" in reply["next"]
    assert conn.table == {}


@pytest.mark.asyncio
async def test_a_blocked_fill_is_never_put_to_the_person(tool_env):
    tool, conn, asked, _ = tool_env
    reply = json.loads(await tool.ainvoke({**ARGS, "risk_decision": "block"}))
    assert reply["approved"] is False and reply["refused"] and asked == [] and conn.table == {}


# ---- the trades.json gate


def _trade(fill_id="", qty=632.0, price=124.1, symbol="NVDA", day="2026-12-28"):
    return hf.schema().Trade(portfolio="eq", date=__import__("datetime").date.fromisoformat(day), symbol=symbol,
                             instrument_type="equity", quantity=qty, price=price, fill_id=fill_id)


def _approved(conn, aid="sim-aaaabbbbccccdddd", qty=632.0, price=124.1):
    conn.table[aid] = {"approval_id": aid, "book_id": "b0", "symbol": "NVDA", "instrument_type": "equity",
                       "quantity": qty, "price": price, "used": False}
    return aid


@pytest.mark.asyncio
async def test_an_approved_fill_passes_once():
    conn = FakeConn()
    aid = _approved(conn)
    await approvals.check_sim_fills(conn, "trades.json", [("eq", "b0", _trade(aid))])
    assert conn.table[aid]["used"]
    with pytest.raises(UserDataValidationError) as e:
        await approvals.check_sim_fills(conn, "trades.json", [("eq", "b0", _trade(aid))])
    assert e.value.error_type == "forbidden" and "no unused approval" in e.value.hint


@pytest.mark.parametrize(
    "trade, hint",
    [
        (_trade("sim-0000000000000000"), "no unused approval"),
        (_trade("sim-aaaabbbbccccdddd", qty=1000), "differs"),
        (_trade("sim-aaaabbbbccccdddd", price=120.0), "differs"),
        (_trade("sim-aaaabbbbccccdddd", symbol="AMD"), "differs"),
    ],
)
@pytest.mark.asyncio
async def test_an_unapproved_or_changed_fill_is_refused(trade, hint):
    conn = FakeConn()
    _approved(conn)
    with pytest.raises(UserDataValidationError) as e:
        await approvals.check_sim_fills(conn, "trades.json", [("eq", "b0", trade)])
    assert hint in e.value.hint
    assert not conn.table["sim-aaaabbbbccccdddd"]["used"], "a refused save uses nothing"


@pytest.mark.asyncio
async def test_the_trades_file_gates_only_new_simulated_fills():
    scope = make_scope({"eq": ("f", "pm", "u1", {})})
    file = hf.TradesFile()
    old = [_trade("sim-1111111111111111", day="2026-12-01"), _trade("import-7", day="2026-12-02")]
    stored = Stored(scope, {"eq": old})

    def plan_of(trades):
        content = hf.schema().trades_text(trades)
        parsed = hf.Parsed({"eq": hf.schema().parse_trades(json.loads(content))})
        return file.plan(None, parsed, stored).changes

    # An import without a sim- id and the old approved fill pass ungated.
    changes = plan_of([*old, _trade("broker-9")])
    assert changes.sim_fills == []
    # A new simulated fill must be approved.
    new = _trade("sim-2222222222222222")
    changes = plan_of([*old, new])
    assert [(n, b, t.fill_id) for n, b, t in changes.sim_fills] == [("eq", "b0", new.fill_id)]
    with pytest.raises(UserDataValidationError):
        await file.commit("u1", changes, FakeConn())


def test_the_approval_tool_is_main_agent_only_and_needs_the_skill():
    from types import SimpleNamespace

    from src.packs.nyu_risk.agent import AGENT

    sets = AGENT.tool_sets(SimpleNamespace(user_id="u1", own_data=True))
    assert [s.name for s in sets] == ["nyu_fill_approval"]
    assert sets[0].main_only and sets[0].skill == "trade-desk"
    assert [t.name for t in sets[0].tools] == ["approve_simulated_fill"]
    assert AGENT.tool_sets(SimpleNamespace(user_id=None, own_data=True)) == ()
    assert AGENT.tool_sets(SimpleNamespace(user_id="u1", own_data=False)) == ()


@pytest.mark.asyncio
async def test_the_server_checks_the_limits_itself_before_asking(tool_env):
    """Whatever the agent says, a fill the server's own check blocks, or
    can't price, is never put to the person; a warning it finds is shown."""
    tool, conn, asked, answer = tool_env
    for decision in ("block", "unverified"):
        answer["verdict"] = {**answer["verdict"], "decision": decision, "reasons": ["single_name 12% (NVDA)"]}
        reply = json.loads(await tool.ainvoke({**ARGS, "risk_decision": "ok"}))
        assert reply["approved"] is False and "single_name 12% (NVDA)" in reply["refused"][0], reply
    assert asked == [] and conn.table == {}
    assert answer["checked"][0] == ("u1", "eq", {"symbol": "NVDA", "instrument_type": "equity",
                                                 "quantity": 632, "price": 124.1}, "")
    answer["verdict"] = {**answer["verdict"], "decision": "warn", "reasons": [],
                         "warnings": ["single_name 8.0% of NAV (NVDA) past warn 7.0%"]}
    answer["value"] = {"decisions": [{"type": "approve", "message": approvals.APPROVE}]}
    reply = json.loads(await tool.ainvoke({**ARGS, "risk_decision": "ok"}))
    question = asked[0]["action_requests"][0]["question"]
    assert "server warn" in question and "past warn 7.0%" in question, question
    assert reply["approved"]


def test_an_options_terms_reach_the_check():
    row = approvals.trade_row("AAA270115C00100000", 2, 3.5, "option", strike=100.0,
                              expiry="2027-01-15", right="C", underlying="aaa", multiplier=100)
    assert row["underlying"] == "AAA" and row["strike"] == 100.0 and row["right"] == "C"
    assert "strike" not in approvals.trade_row("AAA", 1, 1.0, "equity")
