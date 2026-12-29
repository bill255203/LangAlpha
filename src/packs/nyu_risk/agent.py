"""What NYU portfolio risk adds to an agent: its plugin bundle, skills and subagents."""

from __future__ import annotations

from typing import TYPE_CHECKING

from harness.agent.parts import AgentPart, PlacedSkill

if TYPE_CHECKING:
    from harness.agent.subagents.definition import SubagentDefinition


def _skills() -> tuple[PlacedSkill, ...]:
    from src.packs.nyu_risk.skills import SKILLS

    return SKILLS


def _subagents() -> tuple[SubagentDefinition, ...]:
    from src.packs.nyu_risk.subagents import SUBAGENTS

    return SUBAGENTS


def _bundles() -> tuple[str, ...]:
    """The portfolio-risk skills, shipped whole."""
    return ("nyu-portfolio-risk",)


AGENT = AgentPart(
    name="nyu_risk", skills=_skills, subagents=_subagents, bundles=_bundles
)
