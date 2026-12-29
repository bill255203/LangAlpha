"""What NYU portfolio risk adds: the skills of its own plugins/nyu_portfolio_risk
bundle, and portfolios (books) with their positions, trades and daily P&L,
held by funds that people share with a role each (``funds.py``), kept in its
own tables and shown to the agent as ``positions.json``, ``trades.json``,
``pnl.json`` and ``funds.json`` in ``.agents/user/profile/``. The dashboard's portfolio widget
reads them through ``routes.py``, which writes nothing.

Its numbers come from a script the skills copy into the workspace, and the
sandbox packages it imports are in the base image
(``harness/core/sandbox/_defaults.py``)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.packs import HttpPart, Pack, ServerPart
from src.packs.nyu_risk.agent import AGENT

if TYPE_CHECKING:
    from src.server.pack_api.user_data import UserData


def _http() -> HttpPart:
    from src.packs.nyu_risk.routes import router

    return HttpPart(routers=(router,))


def _user_data() -> UserData:
    from src.packs.nyu_risk.positions_file import NyuRiskUserData

    return NyuRiskUserData()


PACK = Pack(
    name="nyu_risk",
    agent=AGENT,
    server=ServerPart(
        http=_http,
        user_data=_user_data,
        # ``positions_file.FILES``, spelled out so the pack loads without it.
        profile_files=("positions.json", "trades.json", "pnl.json", "funds.json"),
        # Created by its own chain, ``migrations/versions``.
        tables=(
            "nyu_funds",
            "nyu_fund_members",
            "nyu_books",
            "nyu_positions",
            "nyu_trades",
            "nyu_pnl_daily",
        ),
    ),
)
