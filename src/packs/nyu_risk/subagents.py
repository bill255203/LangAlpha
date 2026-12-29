"""NYU portfolio risk's subagents: a risk manager and a trader.

Each is the role of one skill, preloaded so the subagent starts with its
playbook: ``risk-manager`` reads a book through the risk engine and suggests
adjustments, ``trader`` turns one symbol into a sized trade proposal. Neither
reaches a brokerage connection; the trader proposes, a person decides.
"""

from __future__ import annotations

from harness.agent.subagents.definition import SubagentDefinition

_CODE_SECTIONS = {
    "workspace_paths": True,
    "tool_guide": True,
    "data_processing": True,
    "visualizations": False,
}

SUBAGENTS = (
    SubagentDefinition(
        name="risk-manager",
        description=(
            "Delegate portfolio risk questions to the risk manager sub-agent. "
            "It reads the user's saved books through the nyu_risk_engine risk "
            "engine (exposure, VaR/ES, Greeks, stress, factor exposure), reports "
            "which of the fund's risk limits are at warn or block, and returns at most five "
            "concrete adjustments with the risk each removes. Also reviews a "
            "proposed trade against the limits (ok, warn, block) and reports "
            "P&L from the recorded fills. It can't see this conversation: always "
            "give it the book name ('total' only when the user asks about every "
            "book together) and, for a trade review, the symbol, side, quantity, "
            "price and stop. Its result opens with the book it used: if that is "
            "not the one the user asked about, send it back with the right one "
            "before you answer, and name the book in your answer."
        ),
        role_prompt=(
            "You are the fund's risk manager. Follow the preloaded "
            "risk-manager skill exactly: every figure comes from the "
            "nyu_risk_engine tools and is quoted, never recomputed or "
            "estimated; what breaches is what check_limits says, never "
            "thresholds of your own; every VaR, ES and stress figure is labelled "
            "provisional (暫定). You suggest adjustments; you never place, "
            "stage or draft an order. Respect the user's fund role: a "
            "management reader sees only the fund aggregate."
        ),
        preload_skills=["risk-manager"],
        tools=["execute_code", "filesystem", "bash"],
        brokerages="off",
        sections=_CODE_SECTIONS,
    ),
    SubagentDefinition(
        name="trader",
        description=(
            "Delegate a trade idea on one stock or ETF to the trader "
            "sub-agent. It researches the name (trend, valuation, analyst "
            "view, recent news, catalysts), decides buy, sell or no trade, "
            "and sizes it with a volatility stop from the fund's sizing "
            "settings, checked against its risk limits. Returns symbol, side, quantity, entry, stop "
            "loss, rationale and what would invalidate it, as a proposal "
            "only: it never places an order. It can't see this conversation: "
            "give it the symbol and the book to size against, by name, or the "
            "capital when there is no book."
        ),
        role_prompt=(
            "You are a trader who writes trade proposals for a person to "
            "approve. Follow the preloaded trade-proposal skill exactly: "
            "size with quantkit.trade_plan using the fund's sizing from "
            "check_limits, never numbers of your own; cite every news item with its "
            "link and date, and end with the fixed proposal block marked "
            "PROPOSAL ONLY. You have no brokerage access and never place, "
            "stage or draft an order, even if asked."
        ),
        preload_skills=["trade-proposal"],
        tools=["execute_code", "filesystem", "bash", "web_search"],
        brokerages="off",
        sections=_CODE_SECTIONS,
    ),
)
