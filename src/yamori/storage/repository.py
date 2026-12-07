# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Rylaix
"""SQLite index of links and archived posts.

The database only contains text. It runs with `secure_delete` so deleted posts are
overwritten on disk, and with `trusted_schema=OFF` as defense in depth against a tampered file.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from pydantic import ValidationError

from yamori.domain.links import PostLink
from yamori.domain.models import ArchivedPost

if TYPE_CHECKING:
    from yamori.storage.library_format import LibraryManifest

log = logging.getLogger(__name__)


class LinkState(StrEnum):
    PENDING = "pending"
    ARCHIVED = "archived"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    DISMISSED = "dismissed"
    """Deleted by the user; kept so that re-importing the same export won't resurrect it."""


@dataclass(frozen=True, slots=True)
class LinkRecord:
    post_id: str
    handle: str | None
    source: str
    state: LinkState
    error: str | None
    attempts: int
    discovered_at: datetime
    updated_at: datetime

    @property
    def link(self) -> PostLink:
        return PostLink(self.post_id, self.handle)


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    """An archived post plus the user's organisation of it."""

    archived: ArchivedPost
    favorite: bool = False
    folders: frozenset[int] = frozenset()

    @property
    def id(self) -> str:
        return self.archived.id


@dataclass(frozen=True, slots=True)
class Folder:
    id: int
    name: str


@dataclass(frozen=True, slots=True)
class BoardRecord:
    """A followed Pinterest board."""

    id: int
    url: str
    name: str
    folder_id: int | None
    checked_at: datetime | None
    error: str | None
    pins: int
    removed: int


class FolderNameError(ValueError):
    """Empty, too long, or already used folder name."""


MAX_FOLDER_NAME: Final = 60

# Each entry upgrades the schema by one version; applied in order, each in a transaction.
_MIGRATIONS: Final = (
    """
CREATE TABLE IF NOT EXISTS links (
    post_id       TEXT PRIMARY KEY,
    handle        TEXT,
    source        TEXT NOT NULL,
    state         TEXT NOT NULL,
    error         TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    discovered_at TEXT NOT NULL,
    updated_at    TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS links_state ON links(state);

CREATE TABLE IF NOT EXISTS posts (
    post_id     TEXT PRIMARY KEY,
    archived_at TEXT NOT NULL,
    document    TEXT NOT NULL
) STRICT;
""",
    """
ALTER TABLE posts ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0;

CREATE TABLE folders (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE folder_posts (
    folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    post_id   TEXT NOT NULL REFERENCES posts(post_id) ON DELETE CASCADE,
    added_at  TEXT NOT NULL,
    PRIMARY KEY (folder_id, post_id)
) STRICT;
CREATE INDEX folder_posts_post ON folder_posts(post_id);
""",
    """
CREATE TABLE boards (
    id          INTEGER PRIMARY KEY,
    url         TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    folder_id   INTEGER REFERENCES folders(id) ON DELETE SET NULL,
    followed_at TEXT NOT NULL,
    checked_at  TEXT,
    error       TEXT
) STRICT;

-- Every pin seen on a followed board. removed_at is set once a full check no longer finds
-- the pin there; the archived copy is kept.
CREATE TABLE board_pins (
    board_id   INTEGER NOT NULL REFERENCES boards(id) ON DELETE CASCADE,
    post_id    TEXT NOT NULL,
    seen_at    TEXT NOT NULL,
    removed_at TEXT,
    PRIMARY KEY (board_id, post_id)
) STRICT;
CREATE INDEX board_pins_post ON board_pins(post_id);
""",
)


SCHEMA_VERSION: Final = len(_MIGRATIONS)


@dataclass(frozen=True, slots=True)
class MergeCounts:
    posts: int = 0
    favorites: int = 0
    links: int = 0
    folders: int = 0
    boards: int = 0


def _now() -> str:
    return datetime.now(UTC).isoformat()


class Repository:
    def __init__(self, path: Path) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        for pragma in (
            "journal_mode = WAL",
            "synchronous = NORMAL",
            "foreign_keys = ON",
            "secure_delete = ON",
            "trusted_schema = OFF",
        ):
            self._db.execute(f"PRAGMA {pragma}")
        self._migrate()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _migrate(self) -> None:
        with self._lock:
            (version,) = self._db.execute("PRAGMA user_version").fetchone()
            if version > len(_MIGRATIONS):
                raise RuntimeError("Library was created by a newer version of yamori")
            for target, script in enumerate(_MIGRATIONS[version:], start=version + 1):
                self._db.executescript(
                    f"BEGIN IMMEDIATE;\n{script}\nPRAGMA user_version = {target};\nCOMMIT;"
                )

    # -- links -----------------------------------------------------------------------------

    def enqueue(self, links: Iterable[PostLink], source: str) -> list[PostLink]:
        """Record new links as pending; return the ones that were not known before."""
        added: list[PostLink] = []
        now = _now()
        with self._transaction() as db:
            for link in links:
                cursor = db.execute(
                    "INSERT OR IGNORE INTO links"
                    " (post_id, handle, source, state, discovered_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (link.post_id, link.handle, source, LinkState.PENDING, now, now),
                )
                if cursor.rowcount:
                    added.append(link)
        return added

    def states(self, post_ids: Iterable[str]) -> dict[str, LinkState]:
        """The state of each of `post_ids` that is known; unknown ones are left out."""
        ids = list(dict.fromkeys(post_ids))
        states: dict[str, LinkState] = {}
        with self._lock:
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                rows = self._db.execute(
                    "SELECT post_id, state FROM links"  # noqa: S608
                    f" WHERE post_id IN ({', '.join('?' for _ in chunk)})",
                    chunk,
                ).fetchall()
                states.update({row["post_id"]: LinkState(row["state"]) for row in rows})
        return states

    def links(self) -> list[LinkRecord]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM links ORDER BY discovered_at DESC").fetchall()
        return [_to_record(row) for row in rows]

    def links_in(self, *states: LinkState) -> list[PostLink]:
        placeholders = ", ".join("?" for _ in states)
        with self._lock:
            rows = self._db.execute(
                f"SELECT post_id, handle FROM links WHERE state IN ({placeholders})"  # noqa: S608
                " ORDER BY discovered_at",
                tuple(states),
            ).fetchall()
        return [PostLink(row["post_id"], row["handle"]) for row in rows]

    def mark(self, post_id: str, state: LinkState, error: str | None = None) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE links SET state = ?, error = ?, updated_at = ?,"
                " attempts = attempts + (? IN ('archived', 'failed', 'unavailable'))"
                " WHERE post_id = ?",
                (state, error, _now(), state, post_id),
            )

    def adopt_alias(self, alias: str, key: str) -> bool:
        """Record that the link `alias` (a pin.it short link) leads to the post `key`.

        Returns False if the user deleted that post earlier, so it must not come back.
        """
        now = _now()
        with self._transaction() as db:
            row = db.execute("SELECT state FROM links WHERE post_id = ?", (key,)).fetchone()
            if row is not None and row["state"] == LinkState.DISMISSED:
                return False
            source = db.execute("SELECT source FROM links WHERE post_id = ?", (alias,)).fetchone()
            db.execute(
                "INSERT OR IGNORE INTO links"
                " (post_id, handle, source, state, discovered_at, updated_at)"
                " VALUES (?, NULL, ?, ?, ?, ?)",
                (key, source["source"] if source else "link", LinkState.PENDING, now, now),
            )
        return True

    def revive(self, post_ids: Iterable[str], *, deleted: bool = False) -> list[str]:
        """Set failed (and, with `deleted`, deleted) links back to pending; return those."""
        states = [LinkState.FAILED, LinkState.UNAVAILABLE] + [LinkState.DISMISSED] * deleted
        marks = ", ".join("?" for _ in states)
        revived: list[str] = []
        now = _now()
        with self._transaction() as db:
            for pid in post_ids:
                cursor = db.execute(
                    "UPDATE links SET state = 'pending', error = NULL, updated_at = ?"  # noqa: S608
                    f" WHERE post_id = ? AND state IN ({marks})",
                    (now, pid, *states),
                )
                if cursor.rowcount:
                    revived.append(pid)
        return revived

    def requeue(self, post_ids: Iterable[str]) -> None:
        with self._transaction() as db:
            db.executemany(
                "UPDATE links SET state = 'pending', error = NULL, updated_at = ?"
                " WHERE post_id = ?",
                [(_now(), pid) for pid in post_ids],
            )

    def forget_links(self, post_ids: Iterable[str]) -> None:
        with self._transaction() as db:
            db.executemany(
                "DELETE FROM links"
                " WHERE post_id = ? AND post_id NOT IN (SELECT post_id FROM posts)",
                [(pid,) for pid in post_ids],
            )

    def counts(self) -> dict[LinkState, int]:
        with self._lock:
            rows = self._db.execute("SELECT state, COUNT(*) FROM links GROUP BY state").fetchall()
        counts = dict.fromkeys(LinkState, 0)
        counts.update({LinkState(state): n for state, n in rows})
        return counts

    # -- posts -----------------------------------------------------------------------------

    def save_post(self, archived: ArchivedPost) -> None:
        with self._transaction() as db:
            db.execute(
                "INSERT INTO posts (post_id, archived_at, document) VALUES (?, ?, ?)"
                " ON CONFLICT(post_id) DO UPDATE SET"
                " archived_at = excluded.archived_at, document = excluded.document",
                (archived.id, archived.archived_at.isoformat(), archived.model_dump_json()),
            )

    def post(self, post_id: str) -> ArchivedPost | None:
        with self._lock:
            row = self._db.execute(
                "SELECT post_id, document FROM posts WHERE post_id = ?", (post_id,)
            ).fetchone()
        return _to_post(row) if row else None

    def entries(self, post_ids: Iterable[str] | None = None) -> list[LibraryEntry]:
        """Library entries (newest archived first), optionally limited to `post_ids`."""
        query = (
            "SELECT p.post_id, p.document, p.favorite, group_concat(fp.folder_id) AS folders"
            " FROM posts p LEFT JOIN folder_posts fp ON fp.post_id = p.post_id"
        )
        params: tuple[str, ...] = ()
        if post_ids is not None:
            params = tuple(post_ids)
            query += f" WHERE p.post_id IN ({', '.join('?' for _ in params)})"
        query += " GROUP BY p.post_id ORDER BY p.archived_at DESC"
        with self._lock:
            rows = self._db.execute(query, params).fetchall()
        return [entry for row in rows if (entry := _to_entry(row)) is not None]

    def delete_posts(self, post_ids: Iterable[str]) -> None:
        """Remove posts (and their folder memberships); keep their links as dismissed."""
        now = _now()
        ids = [(pid,) for pid in post_ids]
        with self._transaction() as db:
            db.executemany("DELETE FROM posts WHERE post_id = ?", ids)
            db.executemany(
                "UPDATE links SET state = 'dismissed', error = NULL, updated_at = ?"
                " WHERE post_id = ?",
                [(now, pid) for (pid,) in ids],
            )

    def delete_post(self, post_id: str) -> None:
        self.delete_posts([post_id])

    # -- organisation ----------------------------------------------------------------------

    def set_favorite(self, post_ids: Iterable[str], favorite: bool) -> None:
        with self._transaction() as db:
            db.executemany(
                "UPDATE posts SET favorite = ? WHERE post_id = ?",
                [(int(favorite), pid) for pid in post_ids],
            )

    # -- followed Pinterest boards ---------------------------------------------------------

    def follow_board(self, url: str, name: str) -> BoardRecord:
        """Follow a board, with a folder of the same name (an existing one is reused)."""
        clean = _folder_name(name)
        with self._transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO folders (name, created_at) VALUES (?, ?)", (clean, _now())
            )
            (folder_id,) = db.execute(
                "SELECT id FROM folders WHERE name = ? COLLATE NOCASE", (clean,)
            ).fetchone()
            db.execute(
                "INSERT INTO boards (url, name, folder_id, followed_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (url) DO UPDATE SET"
                " folder_id = coalesce(boards.folder_id, excluded.folder_id)",
                (url, clean, folder_id, _now()),
            )
        return next(b for b in self.boards() if b.url == url)

    def boards(self) -> list[BoardRecord]:
        with self._lock:
            rows = self._db.execute(
                "SELECT b.*,"
                " (SELECT count(*) FROM board_pins p WHERE p.board_id = b.id) AS pins,"
                " (SELECT count(*) FROM board_pins p WHERE p.board_id = b.id"
                "  AND p.removed_at IS NOT NULL) AS removed"
                " FROM boards b ORDER BY b.name COLLATE NOCASE"
            ).fetchall()
        return [
            BoardRecord(
                id=row["id"],
                url=row["url"],
                name=row["name"],
                folder_id=row["folder_id"],
                checked_at=datetime.fromisoformat(row["checked_at"]) if row["checked_at"] else None,
                error=row["error"],
                pins=row["pins"],
                removed=row["removed"],
            )
            for row in rows
        ]

    def unfollow_board(self, board_id: int) -> None:
        """Stop following; the folder and the archived pins stay."""
        with self._transaction() as db:
            db.execute("DELETE FROM boards WHERE id = ?", (board_id,))

    def record_board_check(
        self, board_id: int, keys: Sequence[str], *, complete: bool, name: str = ""
    ) -> list[str]:
        """Store what a check found on a board; return the pins it had not shown before.

        Pins that come back after being removed count as present again. Only a complete
        check, one that reached the end of the board, can tell that a pin was removed.
        """
        now = _now()
        with self._transaction() as db:
            known = {
                row["post_id"]: row["removed_at"]
                for row in db.execute(
                    "SELECT post_id, removed_at FROM board_pins WHERE board_id = ?", (board_id,)
                )
            }
            new = [key for key in dict.fromkeys(keys) if key not in known]
            db.executemany(
                "INSERT INTO board_pins (board_id, post_id, seen_at) VALUES (?, ?, ?)",
                [(board_id, key, now) for key in new],
            )
            db.executemany(
                "UPDATE board_pins SET removed_at = NULL WHERE board_id = ? AND post_id = ?",
                [(board_id, key) for key in keys if known.get(key)],
            )
            if complete:
                present = set(keys)
                db.executemany(
                    "UPDATE board_pins SET removed_at = ? WHERE board_id = ? AND post_id = ?",
                    [
                        (now, board_id, key)
                        for key, removed in known.items()
                        if removed is None and key not in present
                    ],
                )
            db.execute(
                "UPDATE boards SET checked_at = ?, error = NULL,"
                " name = CASE WHEN ? = '' THEN name ELSE ? END WHERE id = ?",
                (now, name, name, board_id),
            )
        return new

    def record_board_error(self, board_id: int, error: str) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE boards SET checked_at = ?, error = ? WHERE id = ?",
                (_now(), error, board_id),
            )

    def board_folders(self, post_id: str) -> list[int]:
        """Folders of the followed boards this pin was seen on."""
        with self._lock:
            rows = self._db.execute(
                "SELECT DISTINCT b.folder_id FROM board_pins p JOIN boards b ON b.id = p.board_id"
                " WHERE p.post_id = ? AND b.folder_id IS NOT NULL",
                (post_id,),
            ).fetchall()
        return [row["folder_id"] for row in rows]

    def removed_from_boards(self, post_id: str) -> list[str]:
        """Names of the followed boards this pin was removed from on Pinterest."""
        with self._lock:
            rows = self._db.execute(
                "SELECT b.name FROM board_pins p JOIN boards b ON b.id = p.board_id"
                " WHERE p.post_id = ? AND p.removed_at IS NOT NULL ORDER BY b.name",
                (post_id,),
            ).fetchall()
        return [row["name"] for row in rows]

    def folders(self) -> list[Folder]:
        with self._lock:
            rows = self._db.execute("SELECT id, name FROM folders ORDER BY name").fetchall()
        return [Folder(row["id"], row["name"]) for row in rows]

    def create_folder(self, name: str) -> Folder:
        clean = _folder_name(name)
        try:
            with self._transaction() as db:
                cursor = db.execute(
                    "INSERT INTO folders (name, created_at) VALUES (?, ?)", (clean, _now())
                )
        except sqlite3.IntegrityError as exc:
            raise FolderNameError(f"A folder named '{clean}' already exists.") from exc
        assert cursor.lastrowid is not None
        return Folder(cursor.lastrowid, clean)

    def rename_folder(self, folder_id: int, name: str) -> None:
        clean = _folder_name(name)
        try:
            with self._transaction() as db:
                db.execute("UPDATE folders SET name = ? WHERE id = ?", (clean, folder_id))
        except sqlite3.IntegrityError as exc:
            raise FolderNameError(f"A folder named '{clean}' already exists.") from exc

    def delete_folder(self, folder_id: int) -> None:
        """Delete the folder only; its posts stay in the library."""
        with self._transaction() as db:
            db.execute("DELETE FROM folders WHERE id = ?", (folder_id,))

    def add_to_folder(self, folder_id: int, post_ids: Iterable[str]) -> None:
        now = _now()
        with self._transaction() as db:
            db.executemany(
                "INSERT OR IGNORE INTO folder_posts (folder_id, post_id, added_at)"
                " SELECT ?, post_id, ? FROM posts WHERE post_id = ?",
                [(folder_id, now, pid) for pid in post_ids],
            )

    def remove_from_folder(self, folder_id: int, post_ids: Iterable[str]) -> None:
        with self._transaction() as db:
            db.executemany(
                "DELETE FROM folder_posts WHERE folder_id = ? AND post_id = ?",
                [(folder_id, pid) for pid in post_ids],
            )

    # -- moving libraries ------------------------------------------------------------------

    def snapshot(self) -> LibraryManifest:
        """Everything in the library, in its portable form."""
        from yamori.storage.library_format import manifest_from_connection

        with self._lock:
            return manifest_from_connection(self._db, datetime.now(UTC))

    def post_keys(self) -> set[str]:
        with self._lock:
            return {row["post_id"] for row in self._db.execute("SELECT post_id FROM posts")}

    def backup_to(self, path: Path) -> None:
        """A consistent copy of the database file, taken while the library stays open."""
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = sqlite3.connect(path)
        try:
            with self._lock:
                self._db.backup(target)
        finally:
            target.close()
        path.chmod(0o600)

    def clear(self) -> None:
        """Forget every post, link, folder and board. Media files are not touched."""
        with self._transaction() as db:
            for table in ("board_pins", "boards", "folder_posts", "folders", "posts", "links"):
                db.execute(f"DELETE FROM {table}")  # noqa: S608

    def merge(self, manifest: LibraryManifest, added: set[str]) -> MergeCounts:
        """Bring another library's records in; what this library already has wins.

        `added` are the posts whose files were just copied in. Favorites, folder memberships
        and board pins of posts both libraries have are combined.
        """
        posts = links = folders = boards = favorites = 0
        with self._transaction() as db:
            for item in manifest.posts:
                key = item.archived.id
                if key in added:
                    cursor = db.execute(
                        "INSERT OR IGNORE INTO posts (post_id, archived_at, document, favorite)"
                        " VALUES (?, ?, ?, ?)",
                        (
                            key,
                            item.archived.archived_at.isoformat(),
                            item.archived.model_dump_json(),
                            int(item.favorite),
                        ),
                    )
                    posts += cursor.rowcount
                elif item.favorite:
                    favorites += db.execute(
                        "UPDATE posts SET favorite = 1 WHERE post_id = ? AND favorite = 0", (key,)
                    ).rowcount
            for link in manifest.links:
                links += db.execute(
                    "INSERT OR IGNORE INTO links (post_id, handle, source, state, error,"
                    " attempts, discovered_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        link.post_id,
                        link.handle,
                        link.source,
                        link.state,
                        link.error,
                        link.attempts,
                        link.discovered_at.isoformat(),
                        link.updated_at.isoformat(),
                    ),
                ).rowcount
            now = _now()
            for key in added:  # every post brought in has a link, marked archived
                db.execute(
                    "INSERT OR IGNORE INTO links"
                    " (post_id, handle, source, state, discovered_at, updated_at)"
                    " VALUES (?, NULL, 'library', 'archived', ?, ?)",
                    (key, now, now),
                )
                db.execute(
                    "UPDATE links SET state = 'archived', error = NULL WHERE post_id = ?", (key,)
                )
            # An imported link said "archived" but its post didn't come along: fetch it again.
            db.executemany(
                "UPDATE links SET state = 'pending', error = NULL WHERE post_id = ?"
                " AND state = 'archived' AND post_id NOT IN (SELECT post_id FROM posts)",
                [(link.post_id,) for link in manifest.links if link.post_id[:1] != "s"],
            )
            folder_ids: dict[str, int] = {}

            def folder(name: str) -> int:
                nonlocal folders
                clean = _folder_name(name)
                if clean.casefold() not in folder_ids:
                    folders += db.execute(
                        "INSERT OR IGNORE INTO folders (name, created_at) VALUES (?, ?)",
                        (clean, now),
                    ).rowcount
                    (folder_ids[clean.casefold()],) = db.execute(
                        "SELECT id FROM folders WHERE name = ? COLLATE NOCASE", (clean,)
                    ).fetchone()
                return folder_ids[clean.casefold()]

            for entry in manifest.folders:
                folder_id = folder(entry.name)
                db.executemany(
                    "INSERT OR IGNORE INTO folder_posts (folder_id, post_id, added_at)"
                    " SELECT ?, post_id, ? FROM posts WHERE post_id = ?",
                    [(folder_id, now, key) for key in entry.posts],
                )
            for board in manifest.boards:
                boards += db.execute(
                    "INSERT OR IGNORE INTO boards"
                    " (url, name, folder_id, followed_at, checked_at, error)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        board.url,
                        _folder_name(board.name),
                        folder(board.folder) if board.folder else None,
                        board.followed_at.isoformat(),
                        board.checked_at.isoformat() if board.checked_at else None,
                        board.error,
                    ),
                ).rowcount
                (board_id,) = db.execute(
                    "SELECT id FROM boards WHERE url = ?", (board.url,)
                ).fetchone()
                db.executemany(
                    "INSERT OR IGNORE INTO board_pins (board_id, post_id, seen_at, removed_at)"
                    " VALUES (?, ?, ?, ?)",
                    [
                        (
                            board_id,
                            pin.post_id,
                            pin.seen_at.isoformat(),
                            pin.removed_at.isoformat() if pin.removed_at else None,
                        )
                        for pin in board.pins
                    ],
                )
        return MergeCounts(posts, favorites, links, folders, boards)


def _folder_name(name: str) -> str:
    clean = " ".join(name.split())
    if not clean:
        raise FolderNameError("Folder name cannot be empty.")
    if len(clean) > MAX_FOLDER_NAME:
        raise FolderNameError(f"Folder names are limited to {MAX_FOLDER_NAME} characters.")
    return clean


def _to_entry(row: sqlite3.Row) -> LibraryEntry | None:
    archived = _to_post(row)
    if archived is None:
        return None
    folders = frozenset(int(f) for f in (row["folders"] or "").split(",") if f)
    return LibraryEntry(archived, bool(row["favorite"]), folders)


def _to_record(row: sqlite3.Row) -> LinkRecord:
    return LinkRecord(
        post_id=row["post_id"],
        handle=row["handle"],
        source=row["source"],
        state=LinkState(row["state"]),
        error=row["error"],
        attempts=row["attempts"],
        discovered_at=datetime.fromisoformat(row["discovered_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _to_post(row: sqlite3.Row) -> ArchivedPost | None:
    try:
        return ArchivedPost.model_validate_json(row["document"])
    except ValidationError:
        log.exception("Skipping corrupt library entry %s", row["post_id"])
        return None
