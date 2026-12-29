"""The nyu-portfolio-risk bundle: its manifest, its skills, and the pack that ships them."""

from __future__ import annotations

import json
import re

import pytest
import yaml

from harness.agent.middleware.skills.content import load_skill_content, resolve_skill_dir
from harness.agent.middleware.skills.registry import builtin_skills, list_skills
from tests.unit.nyu_portfolio_risk.conftest import PLUGIN, SCRIPT

SKILLS = ["risk-dashboard", "import-portfolio", "sod-eod-review", "scenario-regime", "portfolio-construction", "performance-attribution", "fund-oversight", "risk-manager", "trade-proposal", "trade-desk"]
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _frontmatter(name: str) -> dict:
    match = _FRONTMATTER_RE.match((PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8"))
    assert match, name
    return yaml.safe_load(match.group(1))


def test_manifest():
    manifest = json.loads((PLUGIN / "plugin.json").read_text())
    assert manifest["$schema"].endswith("/1.0.0/plugin.schema.json")
    assert manifest["name"] == "nyu-portfolio-risk"
    assert manifest["version"] == "0.1.0"
    servers = json.loads((PLUGIN / "mcp.json").read_text())["mcpServers"]
    assert list(servers) == ["nyu_risk_engine"], "one server, the risk engine"
    declared = manifest["extensions"]["ai.langalpha"]["skills"]
    assert sorted(declared) == sorted(SKILLS)
    assert sorted(p.name for p in (PLUGIN / "skills").iterdir() if p.is_dir()) == sorted(SKILLS)


@pytest.mark.parametrize("name", SKILLS)
def test_skill_frontmatter(name):
    fm = _frontmatter(name)
    assert fm["name"] == name
    assert "Triggers on" in fm["description"]
    body = (PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
    assert 30 <= body.count("\n") <= 150
    if name != "risk-dashboard":
        assert ".agents/skills/risk-dashboard/references/conventions.md" in body


def test_shared_files_ship_inside_the_skill_they_belong_to():
    """Only a skill's folder reaches the computer, so the scripts and page the
    other skills point to live in risk-dashboard's, and the examples in
    import-portfolio's."""
    base = PLUGIN / "skills" / "risk-dashboard"
    for rel in ("scripts/refresh.py", "scripts/positions.py", "assets/index.html", "references/conventions.md"):
        assert (base / rel).is_file(), rel
    assert SCRIPT == base / "scripts" / "refresh.py"
    assert (PLUGIN / "skills" / "import-portfolio" / "examples" / "positions.json").is_file()
    assert not (base / "examples").exists(), "positions come from the profile file, not CSVs"


@pytest.mark.pack("nyu_risk")
@pytest.mark.parametrize("name", SKILLS)
def test_registered_with_the_frontmatter_description(name):
    skill = builtin_skills()[name]
    assert skill.description == _frontmatter(name)["description"]
    assert skill.skill_md_path == f"skills/{name}/SKILL.md"
    assert skill.command == name
    assert name in {s["name"] for s in list_skills()}
    assert resolve_skill_dir(name) == PLUGIN / "skills" / name
    if name != "risk-dashboard":
        assert "risk-dashboard" in skill.requires


def test_page_reads_only_the_written_out_data_file():
    page = (PLUGIN / "skills" / "risk-dashboard" / "assets" / "index.html").read_text()
    assert "fetch('data/risk.json')" in page
    assert "<la-updated src=\"data/risk.json\"" in page
    assert "la-portfolio" not in page and "portfolio.holdings" not in page


def test_trade_proposal_never_orders():
    body = (PLUGIN / "skills" / "trade-proposal" / "SKILL.md").read_text(encoding="utf-8")
    assert "PROPOSAL ONLY" in body
    assert "never places" in _frontmatter("trade-proposal")["description"]
    assert "qk.trade_plan" in body


@pytest.mark.pack("nyu_risk")
def test_subagents_preload_their_skill_and_reach_no_brokerage():
    from src.packs.nyu_risk.subagents import SUBAGENTS

    by_name = {s.name: s for s in SUBAGENTS}
    assert sorted(by_name) == ["risk-manager", "trader"]
    assert by_name["risk-manager"].preload_skills == ["risk-manager"]
    assert by_name["trader"].preload_skills == ["trade-proposal"]
    for defn in SUBAGENTS:
        assert defn.brokerages == "off"
        assert "execute_code" in defn.tools
        for skill in defn.preload_skills:
            body = load_skill_content(skill, registry=dict(builtin_skills()))
            assert body and "never" in body
    from harness.agent.subagents.builtins import builtin_subagents

    assert {"risk-manager", "trader"} <= set(builtin_subagents())
