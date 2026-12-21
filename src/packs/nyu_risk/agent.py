"""What NYU portfolio risk adds to an agent: its plugin bundle and skills."""

from __future__ import annotations

from harness.agent.parts import AgentPart, PlacedSkill


def _skills() -> tuple[PlacedSkill, ...]:
    from src.packs.nyu_risk.skills import SKILLS

    return SKILLS


def _bundles() -> tuple[str, ...]:
    """The portfolio-risk skills, shipped whole."""
    return ("nyu-portfolio-risk",)


AGENT = AgentPart(name="nyu_risk", skills=_skills, bundles=_bundles)
