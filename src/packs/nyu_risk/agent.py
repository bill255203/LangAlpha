"""What NYU portfolio risk adds to an agent: its plugin bundle, skills,
subagents, and the tool that asks a person to approve a simulated fill."""

from __future__ import annotations

from typing import TYPE_CHECKING

from harness.agent.parts import AgentPart, PlacedSkill, ToolSet

if TYPE_CHECKING:
    from harness.agent.parts import ToolBuild
    from harness.agent.subagents.definition import SubagentDefinition


def _skills() -> tuple[PlacedSkill, ...]:
    from src.packs.nyu_risk.skills import SKILLS

    return SKILLS


def _subagents() -> tuple[SubagentDefinition, ...]:
    from src.packs.nyu_risk.subagents import SUBAGENTS

    return SUBAGENTS


def _tool_sets(build: ToolBuild) -> tuple[ToolSet, ...]:
    """The approval tool, on the main agent only: its question goes to the
    person, whom no subagent or workflow child answers to. Only in a build
    with the trade-desk skill, and only for a signed-in person."""
    from src.packs.nyu_risk.approvals import make_tool

    if not build.user_id or not build.own_data:
        return ()
    tool = make_tool(build.user_id)
    return (
        ToolSet(
            name="nyu_fill_approval",
            tools=(tool,),
            free_of_computer=(tool.name,),
            main_only=True,
            skill="trade-desk",
        ),
    )


def _bundles() -> tuple[str, ...]:
    """The portfolio-risk skills, shipped whole."""
    return ("nyu-portfolio-risk",)


AGENT = AgentPart(
    name="nyu_risk",
    skills=_skills,
    subagents=_subagents,
    bundles=_bundles,
    tool_sets=_tool_sets,
)
