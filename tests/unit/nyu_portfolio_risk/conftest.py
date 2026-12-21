"""Load the plugin's scripts as modules, as the sandbox runs them."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PLUGIN = ROOT / "src" / "packs" / "nyu_risk" / "plugins" / "nyu_portfolio_risk"
SCRIPT = PLUGIN / "skills" / "risk-dashboard" / "scripts" / "refresh.py"
SCHEMA = PLUGIN / "skills" / "risk-dashboard" / "scripts" / "positions.py"
EXAMPLES = PLUGIN / "skills" / "import-portfolio" / "examples" / "positions.json"


@pytest.fixture(scope="session")
def rf():
    name = "nyu_risk_refresh"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve their annotations through sys.modules.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def schema(rf):
    """The positions schema, as refresh.py imported it."""
    return sys.modules["positions"]
