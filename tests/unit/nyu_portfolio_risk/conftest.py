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


def make_scope(books, user="u1"):
    """A reader's scope with no database: ``books`` maps a name to (fund slug,
    the reader's role there, the book's pm user id, its meta); an empty slug
    is the reader's personal fund."""
    from src.packs.nyu_risk import funds

    fund_of: dict[str, funds.Fund] = {}
    out = {}
    for i, (name, (slug, role, pm_user, meta)) in enumerate(sorted(books.items())):
        key = slug or "personal-u1"
        fund = fund_of.setdefault(key, funds.Fund(f"f-{key}", key, key, not slug, role))
        writable = role in ("admin", "risk") or (role == "pm" and pm_user == user)
        out[name] = funds.Book(
            f"b{i}", name, fund, pm_user, meta.get("pm", ""), meta.get("benchmark", ""),
            meta.get("description", ""), writable,
        )
    return funds.Scope(user, {f.slug: f for f in fund_of.values()}, out)
