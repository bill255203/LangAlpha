"""Who reaches which book: funds, their members and roles.

A fund holds books; a book holds positions, trades and daily P&L. A person
reaches a fund's books through a membership with a role:

- ``admin`` reads and writes every book of the fund and manages its members;
- ``risk`` reads and writes every book;
- ``pm`` reads and writes only the books they manage (``pm_user_id``);
- ``viewer`` reads every book;
- ``management`` reads the fund's totals only: one read-only book per fund,
  every book's positions netted, and the daily P&L by book, never a
  book's own positions or trades.

Everyone also has a personal fund, theirs alone, made on first use. A
person's three profile files show every book they reach; a save changes only
the books it changed, and refuses one the writer may only read. Saves by two
people of one fund are serialized by a lock per fund (:func:`lock_funds`),
taken in the save's ``hold`` so the version check sees the other's write.

One rule keeps a book's name enough to find it in a person's files: no two
books a person can belong to share a name. It is checked where it could
break, when a book is added to a fund and when a person joins one.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from psycopg.rows import dict_row

from src.server.pack_api.user_data import UserDataValidationError

ROLES = ("admin", "risk", "pm", "viewer", "management")
#: Roles that may add a book to a fund.
ADDS_BOOKS = frozenset({"admin", "risk", "pm"})


@dataclass(frozen=True)
class Fund:
    fund_id: str
    slug: str
    name: str
    personal: bool
    role: str


@dataclass(frozen=True)
class Book:
    book_id: str
    name: str
    fund: Fund
    pm_user_id: str | None
    pm: str
    benchmark: str
    description: str
    writable: bool
    #: For a fund's aggregate (management): the (book id, name) of every book
    #: it nets; empty for a real book.
    nets: tuple[tuple[str, str], ...] = ()

    def meta(self) -> dict[str, str]:
        """The book's fields as ``positions.json`` shows them; the fund is
        left out for a personal book, ``access`` set on a read-only one."""
        out = {"fund": "" if self.fund.personal else self.fund.slug}
        out.update(pm=self.pm, benchmark=self.benchmark, description=self.description)
        out = {k: v for k, v in out.items() if v}
        if not self.writable:
            out["access"] = "read"
        return out

    def why_read_only(self) -> str:
        if self.nets:
            return f"it is fund {self.fund.slug}'s total, which management reads only"
        if self.fund.role == "viewer":
            return f"you are a viewer of fund {self.fund.slug}"
        return f"it is another PM's book in fund {self.fund.slug}"


@dataclass(frozen=True)
class Scope:
    """What one person reaches: every fund they belong to and every book of
    those they may read, by name."""

    user_id: str
    funds: dict[str, Fund]
    books: dict[str, Book]

    @property
    def fund_ids(self) -> set[str]:
        return {f.fund_id for f in self.funds.values()}


async def rows(conn: Any, query: str, *params: Any) -> list[dict[str, Any]]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(query, params)
        return [dict(r) for r in await cur.fetchall()]


_FUNDS = """
    SELECT f.fund_id::text, f.slug, f.name, f.personal_of IS NOT NULL AS personal, m.role
    FROM nyu_fund_members m JOIN nyu_funds f ON f.fund_id = m.fund_id
    WHERE m.user_id = %s
"""
_BOOKS = """
    SELECT b.book_id::text, b.portfolio, b.fund_id::text, b.pm_user_id, b.pm,
           b.benchmark, b.description
    FROM nyu_books b JOIN nyu_fund_members m ON m.fund_id = b.fund_id
    WHERE m.user_id = %s AND m.role <> 'management'
      AND (m.role <> 'pm' OR b.pm_user_id = %s)
    ORDER BY b.portfolio
"""
_MANAGED = """
    SELECT b.book_id::text, b.portfolio, b.fund_id::text
    FROM nyu_books b JOIN nyu_fund_members m ON m.fund_id = b.fund_id
    WHERE m.user_id = %s AND m.role = 'management'
    ORDER BY b.portfolio
"""


def aggregate_name(slug: str) -> str:
    """The book name a fund's total takes in a management reader's files."""
    return f"{slug[:52]}-aggregate"


async def fetch_scope(conn: Any, user_id: str) -> Scope:
    funds = {r["fund_id"]: Fund(**r) for r in await rows(conn, _FUNDS, user_id)}
    books: dict[str, Book] = {}
    for r in await rows(conn, _BOOKS, user_id, user_id):
        fund = funds[r["fund_id"]]
        writable = fund.role in ("admin", "risk") or (
            fund.role == "pm" and r["pm_user_id"] == user_id
        )
        books[r["portfolio"]] = Book(
            r["book_id"],
            r["portfolio"],
            fund,
            r["pm_user_id"],
            r["pm"],
            r["benchmark"],
            r["description"],
            writable,
        )
    nets: dict[str, list[tuple[str, str]]] = {}
    for r in await rows(conn, _MANAGED, user_id):
        nets.setdefault(r["fund_id"], []).append((r["book_id"], r["portfolio"]))
    for fund_id, members in nets.items():
        fund = funds[fund_id]
        name = aggregate_name(fund.slug)
        books[name] = Book(
            "",
            name,
            fund,
            None,
            "",
            "",
            f"{fund.name}: every book netted (management view)",
            False,
            tuple(members),
        )
    return Scope(
        user_id, {f.slug: f for f in funds.values()}, dict(sorted(books.items()))
    )


def personal_slug(user_id: str) -> str:
    return "personal-" + hashlib.md5(user_id.encode()).hexdigest()[:10]


async def personal_fund(conn: Any, user_id: str) -> str:
    """The person's own fund, made on first use; its id."""
    found = await rows(
        conn, "SELECT fund_id::text FROM nyu_funds WHERE personal_of = %s", user_id
    )
    if found:
        return found[0]["fund_id"]
    async with conn.cursor() as cur:
        await cur.execute(
            "INSERT INTO nyu_funds (slug, name, personal_of, created_by)"
            " VALUES (%s, 'Personal', %s, %s) RETURNING fund_id::text",
            (personal_slug(user_id), user_id, user_id),
        )
        fund_id = (await cur.fetchone())[0]
        await cur.execute(
            "INSERT INTO nyu_fund_members (fund_id, user_id, role) VALUES (%s, %s, 'admin')",
            (fund_id, user_id),
        )
    return fund_id


async def create_fund(conn: Any, user_id: str, slug: str, name: str = "") -> str:
    """A shared fund with ``user_id`` as its admin; its id."""
    async with conn.cursor() as cur:
        await cur.execute(
            "INSERT INTO nyu_funds (slug, name, created_by) VALUES (%s, %s, %s)"
            " RETURNING fund_id::text",
            (slug, name or slug, user_id),
        )
        fund_id = (await cur.fetchone())[0]
        await cur.execute(
            "INSERT INTO nyu_fund_members (fund_id, user_id, role) VALUES (%s, %s, 'admin')",
            (fund_id, user_id),
        )
    return fund_id


async def lock_funds(conn: Any, keys: Iterable[str]) -> None:
    """Hold each fund (or fund slug about to be made) for the rest of the
    transaction, in one order so two saves never wait on each other."""
    async with conn.cursor() as cur:
        for key in sorted(set(keys)):
            await cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"nyu_fund:{key}",),
            )


async def fund_by_slug(conn: Any, slug: str) -> dict[str, Any] | None:
    found = await rows(
        conn,
        "SELECT fund_id::text, personal_of FROM nyu_funds WHERE slug = %s",
        slug,
    )
    return found[0] if found else None


async def members_of(conn: Any, fund_id: str) -> list[str]:
    found = await rows(
        conn, "SELECT user_id FROM nyu_fund_members WHERE fund_id = %s", fund_id
    )
    return [r["user_id"] for r in found]


async def names_clash(
    conn: Any, names: Iterable[str], people: Iterable[str], fund_id: str | None
) -> list[tuple[str, str]]:
    """Each (person, name) where one of ``people`` already belongs to a fund
    other than ``fund_id`` that has a book named one of ``names``."""
    names, people = sorted(set(names)), sorted(set(people))
    if not names or not people:
        return []
    found = await rows(
        conn,
        """
        SELECT DISTINCT COALESCE(u.email, u.user_id) AS who, b.portfolio
        FROM nyu_fund_members m
        JOIN nyu_books b ON b.fund_id = m.fund_id
        JOIN users u ON u.user_id = m.user_id
        WHERE m.user_id = ANY(%s) AND m.fund_id IS DISTINCT FROM %s::uuid
          AND b.portfolio = ANY(%s)
        ORDER BY 1, 2
        """,
        people,
        fund_id,
        names,
    )
    return [(r["who"], r["portfolio"]) for r in found]


def forbidden(file: str, problems: list[tuple[str, str]]) -> UserDataValidationError:
    where, what = problems[0]
    return UserDataValidationError(
        error_type="forbidden",
        file=file,
        field_path=where,
        hint=what,
        problems=problems,
    )


@dataclass
class NewBook:
    """A book a save adds: to the named fund, or the writer's personal one
    when ``fund`` is empty. A fund that does not exist yet is made, with the
    writer as its admin."""

    name: str
    fund: str = ""


def plan_new_books(scope: Scope, new: list[NewBook]) -> list[tuple[str, str]]:
    """Problems with adding ``new``, from what the scope already says."""
    problems = []
    for b in new:
        fund = scope.funds.get(b.fund) if b.fund else None
        if b.fund and fund is not None and fund.role not in ADDS_BOOKS:
            problems.append(
                (
                    b.name,
                    f"you are a viewer of fund {b.fund}; ask its admin to add the book",
                )
            )
    return problems


async def hold_new_books(
    conn: Any, scope: Scope, new: list[NewBook], file: str
) -> dict[str, str]:
    """Under the fund locks: check each new book's fund and name, making a
    fund named for the first time. Returns each book's fund id, or raises."""
    problems: list[tuple[str, str]] = []
    out: dict[str, str] = {}
    by_fund: dict[str, list[str]] = {}
    for b in new:
        if not b.fund:
            fund_id = await personal_fund(conn, scope.user_id)
        elif b.fund in scope.funds:
            fund_id = scope.funds[b.fund].fund_id
        else:
            found = await fund_by_slug(conn, b.fund)
            if found is not None:
                problems.append(
                    (
                        b.name,
                        f"fund {b.fund} is someone else's: ask its admin to add you "
                        "(funds.json), then add the book",
                    )
                )
                continue
            fund_id = await create_fund(conn, scope.user_id, b.fund)
            scope.funds[b.fund] = Fund(fund_id, b.fund, b.fund, False, "admin")
        out[b.name] = fund_id
        by_fund.setdefault(fund_id, []).append(b.name)
    for fund_id, names in by_fund.items():
        taken = await rows(
            conn,
            "SELECT portfolio FROM nyu_books WHERE fund_id = %s AND portfolio = ANY(%s)",
            fund_id,
            names,
        )
        for r in taken:
            problems.append(
                (
                    r["portfolio"],
                    "the fund already has a book of this name, another PM's",
                )
            )
        people = {scope.user_id, *await members_of(conn, fund_id)}
        for who, name in await names_clash(conn, names, people, fund_id):
            problems.append(
                (
                    name,
                    f"{who} already has a book of this name in another fund; pick another name",
                )
            )
    if problems:
        raise forbidden(file, problems)
    return out


async def insert_books(
    conn: Any,
    scope: Scope,
    fund_ids: dict[str, str],
    meta: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    """Add the books ``hold_new_books`` admitted; each name's book id. A PM's
    new book is theirs to manage."""
    meta = meta or {}
    out = {}
    roles = {f.fund_id: f.role for f in scope.funds.values()}
    async with conn.cursor() as cur:
        for name, fund_id in fund_ids.items():
            m = meta.get(name, {})
            await cur.execute(
                """
                INSERT INTO nyu_books (fund_id, portfolio, pm_user_id, pm, benchmark,
                                       description, updated_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING book_id::text
                """,
                (
                    fund_id,
                    name,
                    scope.user_id if roles.get(fund_id) == "pm" else None,
                    m.get("pm", ""),
                    m.get("benchmark", ""),
                    m.get("description", ""),
                    scope.user_id,
                ),
            )
            out[name] = (await cur.fetchone())[0]
    return out


async def drop_empty_books(conn: Any, book_ids: Iterable[str]) -> None:
    """Delete each book that holds no positions, trades or P&L any more."""
    ids = list(book_ids)
    if not ids:
        return
    async with conn.cursor() as cur:
        await cur.execute(
            """
            DELETE FROM nyu_books b WHERE b.book_id = ANY(%s::uuid[])
              AND NOT EXISTS (SELECT 1 FROM nyu_positions p WHERE p.book_id = b.book_id)
              AND NOT EXISTS (SELECT 1 FROM nyu_trades t WHERE t.book_id = b.book_id)
              AND NOT EXISTS (SELECT 1 FROM nyu_pnl_daily d WHERE d.book_id = b.book_id)
            """,
            (ids,),
        )


async def touch_books(conn: Any, user_id: str, book_ids: Iterable[str]) -> None:
    ids = list(book_ids)
    if ids:
        async with conn.cursor() as cur:
            await cur.execute(
                "UPDATE nyu_books SET updated_by = %s, updated_at = now()"
                " WHERE book_id = ANY(%s::uuid[])",
                (user_id, ids),
            )
