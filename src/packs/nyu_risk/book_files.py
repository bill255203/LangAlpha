"""A profile file whose rows belong to books: what ``positions.json``,
``trades.json`` and ``pnl.json`` share.

Each shows every book the reader reaches (``funds.fetch_scope``), and a save
is compared book by book: a book written back unchanged is left alone, a
changed one needs the writer's write access, a new name is a new book (in the
writer's personal fund unless the file names a fund), and a book left out of
the file loses this file's rows. Only the changed books are rewritten, so two
PMs of one fund each save their own book without touching the other's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar

from harness.agent.parts import CallContext
from src.packs.nyu_risk import funds
from src.server.pack_api.user_data import Plan, ProfileFile


@dataclass
class Stored:
    scope: funds.Scope
    #: Each reachable book's items of this file, by book name; a book with
    #: none is left out.
    items: dict[str, list[Any]]


@dataclass
class Parsed:
    items: dict[str, list[Any]]
    #: Fields a book says of itself in this file (positions only).
    meta: dict[str, dict[str, str]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


@dataclass
class Changes:
    scope: funds.Scope
    #: The items of each book the save rewrites, by name; an empty list
    #: clears the book of this file's rows.
    books: dict[str, list[Any]]
    new: list[funds.NewBook]
    meta: dict[str, dict[str, str]]
    notes: list[str]
    new_fund_ids: dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.books)


class BookFile(ProfileFile[Stored, Parsed, Changes | None]):
    file: ClassVar[str]
    #: Meta fields compared to tell a changed book (positions only).
    meta_fields: ClassVar[tuple[str, ...]] = ()

    # ---- what each file says

    async def fetch_items(
        self, conn: Any, books: dict[str, str]
    ) -> dict[str, list[Any]]:
        """Each book's items, by name; ``books`` maps book id to name."""
        raise NotImplementedError

    async def fetch_aggregate(self, conn: Any, book: funds.Book) -> list[Any]:
        """A fund's total for a management reader; none unless the file has one."""
        return []

    def render_items(
        self, scope: funds.Scope, items: dict[str, list[Any]]
    ) -> tuple[str, str]:
        raise NotImplementedError

    def key(self, item: Any) -> Any:
        """What two items compare by."""
        raise NotImplementedError

    def label(self, name: str, item: Any) -> str:
        raise NotImplementedError

    async def write_book(self, conn: Any, book_id: str, items: list[Any]) -> None:
        """Replace one book's rows of this file."""
        raise NotImplementedError

    def report(self, changes: Changes) -> str:
        raise NotImplementedError

    # ---- the save, shared

    async def fetch(self, user_id: str, conn: Any = None) -> Stored:
        if conn is None:
            from src.server.pack_api.db import get_db_connection

            async with get_db_connection() as own:
                return await self.fetch(user_id, own)
        scope = await funds.fetch_scope(conn, user_id)
        items = await self.fetch_items(
            conn, {b.book_id: b.name for b in scope.books.values() if not b.nets}
        )
        for b in scope.books.values():
            if b.nets:
                items[b.name] = await self.fetch_aggregate(conn, b)
        return Stored(scope, {k: v for k, v in sorted(items.items()) if v})

    def render(self, stored: Stored) -> tuple[str, str]:
        return self.render_items(stored.scope, stored.items)

    def _meta_changed(self, book: funds.Book, meta: dict[str, str]) -> bool:
        have = book.meta()
        return any(meta.get(f, "") != have.get(f, "") for f in self.meta_fields)

    def plan(
        self, call: CallContext, parsed: Parsed, stored: Stored
    ) -> Plan[Changes | None]:
        scope = stored.scope
        problems: list[tuple[str, str]] = []
        books: dict[str, list[Any]] = {}
        new: list[funds.NewBook] = []
        deletes: list[str] = []
        for name, items in parsed.items.items():
            meta = parsed.meta.get(name, {})
            book = scope.books.get(name)
            if book is None:
                new.append(funds.NewBook(name, meta.get("fund", "")))
                books[name] = items
                continue
            if self.meta_fields:
                given = meta.get("fund", "")
                if given != book.meta().get("fund", ""):
                    problems.append(
                        (
                            f"{name}.fund",
                            f"{name} is in {'your personal fund' if book.fund.personal else 'fund ' + book.fund.slug}; "
                            "a book can't move to another fund (save it under a new name there)",
                        )
                    )
                    continue
            old = stored.items.get(name, [])
            if [self.key(i) for i in items] == [
                self.key(i) for i in old
            ] and not self._meta_changed(book, meta):
                continue
            if not book.writable:
                problems.append((name, f"read-only for you: {book.why_read_only()}"))
                continue
            kept = {repr(self.key(i)) for i in items}
            deletes += [
                self.label(name, i) for i in old if repr(self.key(i)) not in kept
            ]
            books[name] = items
        for name, old in stored.items.items():
            if name in parsed.items:
                continue
            book = scope.books[name]
            if not book.writable:
                problems.append(
                    (name, f"left out, but read-only for you: {book.why_read_only()}")
                )
                continue
            deletes += [self.label(name, i) for i in old]
            books[name] = []
        problems += funds.plan_new_books(scope, new)
        if problems:
            raise funds.forbidden(self.file, problems)
        if not books:
            return Plan(None)
        return Plan(Changes(scope, books, new, parsed.meta, parsed.notes), deletes)

    async def hold(
        self, user_id: str, changes: Changes | None, stored: Stored, conn: Any
    ) -> str | None:
        if not changes:
            return None
        scope = changes.scope
        keys = {scope.books[n].fund.fund_id for n in changes.books if n in scope.books}
        for b in changes.new:
            known = scope.funds.get(b.fund) if b.fund else None
            keys.add(
                known.fund_id
                if known
                else (f"slug:{b.fund}" if b.fund else f"personal:{user_id}")
            )
        await funds.lock_funds(conn, keys)
        changes.new_fund_ids = await funds.hold_new_books(
            conn, scope, changes.new, self.file
        )
        return self.render(await self.fetch(user_id, conn))[1]

    async def update_meta(self, conn: Any, book_id: str, meta: dict[str, str]) -> None:
        """Write the fields a book says of itself (positions only)."""

    async def commit(
        self, user_id: str, changes: Changes | None, conn: Any
    ) -> str | None:
        if not changes:
            return None
        scope = changes.scope
        added = await funds.insert_books(
            conn, scope, changes.new_fund_ids, changes.meta
        )
        touched = []
        for name, items in changes.books.items():
            book_id = added.get(name) or scope.books[name].book_id
            await self.write_book(conn, book_id, items)
            if name not in added and self.meta_fields:
                await self.update_meta(conn, book_id, changes.meta.get(name, {}))
            touched.append(book_id)
        await funds.touch_books(conn, user_id, touched)
        await funds.drop_empty_books(
            conn,
            [
                scope.books[n].book_id
                for n, items in changes.books.items()
                if not items and n in scope.books
            ],
        )
        return self.report(changes)
