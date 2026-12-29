"""The funds a person belongs to as ``.agents/user/profile/funds.json``: who
is in each and with what role, and who manages each book.

Every member reads it; only a fund's admins change it. A fund named here for
the first time is made, with the writer as its admin. Books are added and
removed through ``positions.json`` (or trades and P&L), not here; a fund is
not deleted through the file. A person is named by the email of their
account, so they must have signed in once before they can be added.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import ModuleType
from typing import Any

from harness.agent.parts import CallContext
from src.packs.nyu_risk import funds
from src.server.pack_api.user_data import (
    Plan,
    ProfileFile,
    UserDataValidationError,
    parse_json,
    render_payload,
    stamp_version,
)

FUNDS_FILE = "funds.json"
#: Who may set a fund's risk limits and its books' NAV.
LIMIT_ROLES = ("admin", "risk")
_LIMITS = (
    Path(__file__).resolve().parent
    / "plugins/nyu_portfolio_risk/skills/risk-dashboard/scripts/limits.py"
)


@lru_cache(maxsize=1)
def limits_schema() -> ModuleType:
    """The risk limits module the engine reads, loaded once."""
    name = "nyu_risk_limits_schema"
    spec = importlib.util.spec_from_file_location(name, _LIMITS)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

_NAME_MAX = 200
_ROLE_ORDER = {r: i for i, r in enumerate(funds.ROLES)}

_README = """\
## funds.json

The shared funds the user belongs to, their members and roles, and who
manages each book. Roles: `admin` (reads and writes every book, manages
members), `risk` (reads and writes every book), `pm` (reads and writes the
books whose `pm` is them), `viewer` (reads every book), `management` (reads only the fund's total: every book's
positions netted into one read-only book, and the daily P&L by book). Only an admin may
change a fund: add or remove members by their account email, change roles,
set a book's `pm`, rename it. A fund keeps at least one admin. A new entry
makes a fund with the user as admin. Books come from positions.json; a book
not in any shared fund is in the user's personal fund, theirs alone.

Risk limits: `limits` on a fund, and on a book on top of it, as shares of the
book's NAV, `{"<limit>": {"warn": x, "block": y}}`, either level optional;
limits are var_99_1d, single_name, sector_net, gross, net, stress_loss,
drawdown. A book's `nav` is its net asset value in USD. Left out, the
provisional defaults stand (and gross exposure stands in for NAV). Admins and
the risk role set limits and NAV; risk changes nothing else.

```json
{"funds": [{"fund": "stern_fund", "name": "Stern Student Fund", "your_role": "admin",
  "members": [{"email": "alice@nyu.edu", "role": "admin"}, {"email": "ben@nyu.edu", "role": "pm"}],
  "limits": {"single_name": {"warn": 0.07, "block": 0.10}},
  "books": [{"name": "pm_macro", "pm": "ben@nyu.edu", "nav": 5000000,
             "limits": {"gross": {"warn": 2.5, "block": 3.0}}}]}]}
```

"""


@dataclass
class StoredFund:
    fund_id: str
    slug: str
    name: str
    role: str
    #: user id -> (email or user id, display name, role)
    members: dict[str, tuple[str, str, str]]
    #: book name -> (book id, pm user id)
    books: dict[str, tuple[str, str | None]]
    limits: dict[str, Any] = field(default_factory=dict)
    #: book name -> (nav or None, its own limits)
    book_risk: dict[str, tuple[float | None, dict[str, Any]]] = field(
        default_factory=dict
    )


@dataclass
class Stored:
    user_id: str
    funds: dict[str, StoredFund]


@dataclass
class Entry:
    slug: str
    name: str
    members: dict[str, str]  # user id -> role
    books: dict[str, str | None]  # book name -> pm user id
    labels: dict[str, str] = field(default_factory=dict)  # user id -> email
    limits: dict[str, Any] = field(default_factory=dict)
    book_risk: dict[str, tuple[float | None, dict[str, Any]]] = field(
        default_factory=dict
    )


@dataclass
class Changes:
    user_id: str
    create: list[Entry]
    update: list[tuple[StoredFund, Entry]]

    def __bool__(self) -> bool:
        return bool(self.create or self.update)


async def _fetch(conn: Any, user_id: str) -> Stored:
    mine = await funds.rows(
        conn,
        """
        SELECT f.fund_id::text, f.slug, f.name, m.role, f.limits
        FROM nyu_fund_members m JOIN nyu_funds f ON f.fund_id = m.fund_id
        WHERE m.user_id = %s AND f.personal_of IS NULL
        ORDER BY f.slug
        """,
        user_id,
    )
    out: dict[str, StoredFund] = {}
    ids = [r["fund_id"] for r in mine]
    if not ids:
        return Stored(user_id, out)
    for r in mine:
        out[r["fund_id"]] = StoredFund(
            r["fund_id"], r["slug"], r["name"], r["role"], {}, {}, _jsonb(r["limits"])
        )
    for r in await funds.rows(
        conn,
        """
        SELECT m.fund_id::text, m.user_id, COALESCE(u.email, m.user_id) AS email,
               COALESCE(u.name, '') AS name, m.role
        FROM nyu_fund_members m JOIN users u ON u.user_id = m.user_id
        WHERE m.fund_id = ANY(%s::uuid[])
        """,
        ids,
    ):
        out[r["fund_id"]].members[r["user_id"]] = (r["email"], r["name"], r["role"])
    for r in await funds.rows(
        conn,
        """
        SELECT fund_id::text, book_id::text, portfolio, pm_user_id, nav, limits
        FROM nyu_books WHERE fund_id = ANY(%s::uuid[]) ORDER BY portfolio
        """,
        ids,
    ):
        fund = out[r["fund_id"]]
        if fund.role == "pm" and r["pm_user_id"] != user_id:
            continue
        fund.books[r["portfolio"]] = (r["book_id"], r["pm_user_id"])
        fund.book_risk[r["portfolio"]] = (
            None if r["nav"] is None else float(r["nav"]),
            _jsonb(r["limits"]),
        )
    return Stored(user_id, {f.slug: f for f in out.values()})


def _jsonb(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value or {})


def _plain(x: float) -> float | int:
    return int(x) if float(x).is_integer() else x


def _book_row(name: str, pm: str | None, risk: tuple[float | None, dict]) -> dict:
    row: dict[str, Any] = {"name": name, "pm": pm}
    nav, limits = risk
    if nav is not None:
        row["nav"] = _plain(nav)
    if limits:
        row["limits"] = limits
    return row


def _render(stored: Stored) -> dict[str, Any]:
    out = []
    for f in stored.funds.values():
        email = {uid: m[0] for uid, m in f.members.items()}
        members = sorted(f.members.values(), key=lambda m: (_ROLE_ORDER[m[2]], m[0]))
        out.append(
            {
                "fund": f.slug,
                "name": f.name,
                "your_role": f.role,
                "members": [
                    {"email": e, **({"name": n} if n else {}), "role": r}
                    for e, n, r in members
                ],
                **({"limits": f.limits} if f.limits else {}),
                "books": [
                    _book_row(
                        name,
                        email.get(pm) if pm else None,
                        f.book_risk.get(name, (None, {})),
                    )
                    for name, (_, pm) in f.books.items()
                ],
            }
        )
    return {"funds": out}


def _problem(problems: list[tuple[str, str]]) -> UserDataValidationError:
    where, what = problems[0]
    return UserDataValidationError(
        error_type="schema_error",
        file=FUNDS_FILE,
        field_path=where,
        hint=what,
        problems=problems,
    )


class FundsFile(ProfileFile[Stored, list[Entry], Changes | None]):
    readme = _README

    async def fetch(self, user_id: str, conn: Any = None) -> Stored:
        if conn is None:
            from src.server.pack_api.db import get_db_connection

            async with get_db_connection() as own:
                return await _fetch(own, user_id)
        return await _fetch(conn, user_id)

    def render(self, stored: Stored) -> tuple[str, str]:
        return render_payload(stamp_version(_render(stored)))

    async def parse(
        self, user_id: str, call: CallContext, content: str, served: str | None
    ) -> list[Entry]:
        payload = parse_json(content, FUNDS_FILE)
        problems: list[tuple[str, str]] = []
        if not isinstance(payload, dict) or not isinstance(payload.get("funds"), list):
            raise _problem(
                [
                    (
                        "",
                        'the file is {"funds": [{"fund": ..., "members": [...], "books": [...]}]}',
                    )
                ]
            )
        wanted: set[str] = set()
        for f in payload["funds"]:
            for m in (f.get("members") or []) if isinstance(f, dict) else []:
                if isinstance(m, dict) and isinstance(m.get("email"), str):
                    wanted.add(m["email"].strip().lower())
            for b in (f.get("books") or []) if isinstance(f, dict) else []:
                if isinstance(b, dict) and isinstance(b.get("pm"), str):
                    wanted.add(b["pm"].strip().lower())
        from src.server.pack_api.db import get_db_connection

        async with get_db_connection() as conn:
            found = await funds.rows(
                conn,
                "SELECT user_id, lower(COALESCE(email, '')) AS email FROM users"
                " WHERE lower(email) = ANY(%s) OR lower(user_id) = ANY(%s)",
                sorted(wanted),
                sorted(wanted),
            )
        who: dict[str, str] = {}
        for r in found:
            who.setdefault(r["user_id"].lower(), r["user_id"])
            if r["email"]:
                who.setdefault(r["email"], r["user_id"])
        entries: list[Entry] = []
        seen: set[str] = set()
        name_re = funds_name_re()
        rules = limits_schema()
        for i, f in enumerate(payload["funds"]):
            at = f"funds[{i}]"
            if not isinstance(f, dict):
                problems.append(
                    (at, 'each fund is {"fund": ..., "members": [...], "books": [...]}')
                )
                continue
            unknown = sorted(
                set(f) - {"fund", "name", "your_role", "members", "books", "limits"}
            )
            if unknown:
                problems.append((at, f"unknown key(s) {', '.join(unknown)}"))
            slug = str(f.get("fund") or "").strip().lower()
            if not name_re.match(slug) or slug.startswith("personal-"):
                problems.append(
                    (
                        f"{at}.fund",
                        f"{slug!r}: lower-case letters, digits, '-' or '_', up to 64",
                    )
                )
                continue
            if slug in seen:
                problems.append((f"{at}.fund", f"{slug} twice"))
                continue
            seen.add(slug)
            name = str(f.get("name") or slug).strip()
            if len(name) > _NAME_MAX:
                problems.append((f"{at}.name", f"longer than {_NAME_MAX} characters"))
            entry = Entry(slug, name, {}, {})
            entry.limits, found = rules.parse_limits(f.get("limits"), f"{slug}.limits")
            problems += found
            for j, m in enumerate(f.get("members") or []):
                where = f"{slug}.members[{j}]"
                email = (
                    str((m or {}).get("email") or "").strip().lower()
                    if isinstance(m, dict)
                    else ""
                )
                role = str(m.get("role") or "") if isinstance(m, dict) else ""
                uid = who.get(email)
                if uid is None:
                    problems.append(
                        (
                            where,
                            f"no account with email {email!r}: they sign in once, then can be added",
                        )
                    )
                    continue
                if role not in funds.ROLES:
                    problems.append(
                        (where, f"role {role!r}: one of {', '.join(funds.ROLES)}")
                    )
                    continue
                if uid in entry.members:
                    problems.append((where, f"{email} twice"))
                    continue
                entry.members[uid] = role
                entry.labels[uid] = email
            for j, b in enumerate(f.get("books") or []):
                where = f"{slug}.books[{j}]"
                if not isinstance(b, dict) or not isinstance(b.get("name"), str):
                    problems.append(
                        (where, 'each book is {"name": ..., "pm": <email> or null}')
                    )
                    continue
                extra = sorted(set(b) - {"name", "pm", "nav", "limits"})
                if extra:
                    problems.append((where, f"unknown key(s) {', '.join(extra)}"))
                nav, found = rules.parse_nav(b.get("nav"), f"{where}.nav")
                problems += found
                own, found = rules.parse_limits(b.get("limits"), f"{where}.limits")
                problems += found
                entry.book_risk[b["name"].strip().lower()] = (nav, own)
                pm = b.get("pm")
                uid = None
                if pm:
                    uid = who.get(str(pm).strip().lower())
                    if uid is None:
                        problems.append(
                            (f"{where}.pm", f"no account with email {pm!r}")
                        )
                        continue
                entry.books[b["name"].strip().lower()] = uid
            entries.append(entry)
        if problems:
            raise _problem(problems)
        return entries

    def plan(
        self, call: CallContext, parsed: list[Entry], stored: Stored
    ) -> Plan[Changes | None]:
        problems: list[tuple[str, str]] = []
        create: list[Entry] = []
        update: list[tuple[StoredFund, Entry]] = []
        deletes: list[str] = []
        given = {e.slug for e in parsed}
        for slug in stored.funds:
            if slug not in given:
                problems.append(
                    (
                        slug,
                        "a fund can't be left out: funds are not deleted or left through this file",
                    )
                )
        me = stored.user_id
        for e in parsed:
            st = stored.funds.get(e.slug)
            if st is None:
                if e.members.get(me, "admin") != "admin":
                    problems.append((e.slug, "a new fund's creator is its admin"))
                e.members[me] = "admin"
                if e.books:
                    problems.append(
                        (
                            f"{e.slug}.books",
                            "a new fund has no books yet: add them in positions.json",
                        )
                    )
                create.append(e)
                continue
            members = {uid: m[2] for uid, m in st.members.items()}
            pms = {name: pm for name, (_, pm) in st.books.items()}
            same_risk = e.limits == st.limits and all(
                e.book_risk.get(n, (None, {})) == st.book_risk.get(n, (None, {}))
                for n in set(e.book_risk) | set(st.book_risk)
            )
            same_rest = e.name == st.name and e.members == members and e.books == pms
            if same_rest and same_risk:
                continue
            if not same_risk and st.role not in LIMIT_ROLES:
                problems.append(
                    (
                        e.slug,
                        f"only an admin or risk sets limits and NAV; you are {st.role}",
                    )
                )
                continue
            if not same_rest and st.role != "admin":
                problems.append(
                    (e.slug, f"only an admin changes a fund; you are {st.role}")
                )
                continue
            if set(e.books) != set(st.books):
                problems.append(
                    (
                        f"{e.slug}.books",
                        "books are added and removed in positions.json; list the fund's books as they are",
                    )
                )
            if "admin" not in e.members.values():
                problems.append(
                    (f"{e.slug}.members", "a fund keeps at least one admin")
                )
            for name, pm in e.books.items():
                if pm and pm not in e.members:
                    problems.append(
                        (
                            f"{e.slug}.books",
                            f"{name}: its pm must be a member of the fund",
                        )
                    )
            deletes += [
                f"{e.slug}: member {st.members[uid][0]}"
                for uid in members
                if uid not in e.members
            ]
            update.append((st, e))
        if problems:
            raise funds.forbidden(FUNDS_FILE, problems)
        changes = Changes(me, create, update)
        return Plan(changes if changes else None, deletes)

    async def hold(
        self, user_id: str, changes: Changes | None, stored: Stored, conn: Any
    ) -> str | None:
        if not changes:
            return None
        await funds.lock_funds(
            conn,
            [st.fund_id for st, _ in changes.update]
            + [f"slug:{e.slug}" for e in changes.create],
        )
        problems: list[tuple[str, str]] = []
        for e in changes.create:
            if await funds.fund_by_slug(conn, e.slug) is not None:
                problems.append(
                    (e.slug, "a fund of this name exists; ask its admin to add you")
                )
        for st, e in changes.update:
            added = [uid for uid in e.members if uid not in st.members]
            all_books = [
                r["portfolio"]
                for r in await funds.rows(
                    conn,
                    "SELECT portfolio FROM nyu_books WHERE fund_id = %s",
                    st.fund_id,
                )
            ]
            for who, name in await funds.names_clash(
                conn, all_books, added, st.fund_id
            ):
                problems.append(
                    (
                        f"{e.slug}.members",
                        f"{who} already has a book named {name} in another fund",
                    )
                )
        if problems:
            raise funds.forbidden(FUNDS_FILE, problems)
        return self.render(await _fetch(conn, user_id))[1]

    async def commit(
        self, user_id: str, changes: Changes | None, conn: Any
    ) -> str | None:
        if not changes:
            return None
        report = []
        async with conn.cursor() as cur:
            for e in changes.create:
                fund_id = await funds.create_fund(conn, user_id, e.slug, e.name)
                if e.limits:
                    await cur.execute(
                        "UPDATE nyu_funds SET limits = %s::jsonb WHERE fund_id = %s",
                        (json.dumps(e.limits), fund_id),
                    )
                others = [
                    (fund_id, uid, r) for uid, r in e.members.items() if uid != user_id
                ]
                if others:
                    await cur.executemany(
                        "INSERT INTO nyu_fund_members (fund_id, user_id, role) VALUES (%s, %s, %s)",
                        others,
                    )
                report.append(f"made fund {e.slug} ({len(e.members)} member(s))")
            for st, e in changes.update:
                await cur.execute(
                    "UPDATE nyu_funds SET name = %s WHERE fund_id = %s",
                    (e.name, st.fund_id),
                )
                await cur.execute(
                    "DELETE FROM nyu_fund_members WHERE fund_id = %s AND NOT (user_id = ANY(%s))",
                    (st.fund_id, list(e.members)),
                )
                await cur.executemany(
                    """
                    INSERT INTO nyu_fund_members (fund_id, user_id, role) VALUES (%s, %s, %s)
                    ON CONFLICT (fund_id, user_id) DO UPDATE SET role = EXCLUDED.role
                    """,
                    [(st.fund_id, uid, r) for uid, r in e.members.items()],
                )
                await cur.execute(
                    "UPDATE nyu_funds SET limits = %s::jsonb WHERE fund_id = %s",
                    (json.dumps(e.limits), st.fund_id),
                )
                for name, (nav, own) in e.book_risk.items():
                    if name in st.books and (nav, own) != st.book_risk.get(
                        name, (None, {})
                    ):
                        await cur.execute(
                            "UPDATE nyu_books SET nav = %s, limits = %s::jsonb,"
                            " updated_by = %s, updated_at = now() WHERE book_id = %s",
                            (nav, json.dumps(own), user_id, st.books[name][0]),
                        )
                for name, pm in e.books.items():
                    if st.books[name][1] != pm:
                        await cur.execute(
                            "UPDATE nyu_books SET pm_user_id = %s, updated_by = %s, updated_at = now()"
                            " WHERE book_id = %s",
                            (pm, user_id, st.books[name][0]),
                        )
                before = {uid: m[2] for uid, m in st.members.items()}
                moved = [
                    f"{e.labels.get(uid, uid)} {before.get(uid, 'new')}→{r}"
                    for uid, r in e.members.items()
                    if before.get(uid) != r
                ]
                gone = [st.members[uid][0] for uid in before if uid not in e.members]
                bits = moved + [f"removed {g}" for g in gone]
                report.append(f"{e.slug}: " + (", ".join(bits) if bits else "updated"))
        return "saved funds: " + "; ".join(report)


def funds_name_re():
    from src.packs.nyu_risk.positions_file import schema

    return schema().NAME_RE
