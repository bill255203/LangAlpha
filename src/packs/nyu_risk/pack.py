"""What NYU portfolio risk adds: the skills of its own plugins/nyu_portfolio_risk
bundle, and each user's portfolios, trades and daily P&L, kept in its own
tables and shown to the agent as ``positions.json``, ``trades.json`` and
``pnl.json`` in ``.agents/user/profile/``.

Its numbers come from a script the skills copy into the workspace, and the
sandbox packages it imports are in the base image
(``harness/core/sandbox/_defaults.py``)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.packs import Pack, ServerPart
from src.packs.nyu_risk.agent import AGENT

if TYPE_CHECKING:
    from src.server.pack_api.user_data import UserData


def _user_data() -> UserData:
    from src.packs.nyu_risk.positions_file import NyuRiskUserData

    return NyuRiskUserData()


PACK = Pack(
    name="nyu_risk",
    agent=AGENT,
    server=ServerPart(
        user_data=_user_data,
        # ``positions_file.FILES``, spelled out so the pack loads without it.
        profile_files=("positions.json", "trades.json", "pnl.json"),
        # Created by its own chain, ``migrations/versions``.
        tables=("nyu_positions", "nyu_books", "nyu_trades", "nyu_pnl_daily"),
    ),
)
