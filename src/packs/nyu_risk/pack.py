"""What NYU portfolio risk adds: the skills of its own plugins/nyu_portfolio_risk bundle.

It has no server part. Its numbers come from a script the skills copy into the
workspace, and the sandbox packages it imports are in the base image
(``harness/core/sandbox/_defaults.py``)."""

from __future__ import annotations

from src.packs import Pack
from src.packs.nyu_risk.agent import AGENT

PACK = Pack(name="nyu_risk", agent=AGENT)
