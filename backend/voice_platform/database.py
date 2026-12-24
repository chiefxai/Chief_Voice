"""Small SQLite-compatible database boundary for SQLite and PostgreSQL.

The stores use a deliberately narrow subset of sqlite3's API. Keeping that
subset in one adapter lets local development keep SQLite while production uses
the PostgreSQL service configured through ``VOICE_DATABASE_URL``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
import re
import sqlite3
from typing import Any


def is_postgres(path: object) -> bool:
    return isinstance(path, str) and path.startswith(("postgres://", "postgresql://"))


def database_location(path: str | object):
    """Keep DSNs intact; normalize local paths for existing SQLite stores."""
    if is_postgres(path):
        return path
    from pathlib import Path

    return Path(path)


def ensure_database_parent(path: str | object) -> None:
    if is_postgres(path):
        return
    from pathlib import Path

    Path(path).parent.mkdir(parents=True, exist_ok=True)


class _Row(Mapping[str, Any]):
    """Row supporting both sqlite3's numeric indexing and mapping access."""

    def __init__(self, names: Sequence[str], values: Sequence[Any]) -> None:
        self._names = tuple(names)
        self._values = tuple(values)
        self._index = {name: index for index, name in enumerate(self._names)}

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return self._values[self._index[key]]

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    def __len__(self) -> int:
        return len(self._names)

    def keys(self):
        return self._names


class _CompatCursor:
    def __init__(self, cursor: Any, names: Sequence[str] | None = None, rows: Sequence[Sequence[Any]] | None = None):
        self._cursor = cursor
        self._names = tuple(names or ())
        self._rows = list(rows or ())
        self._position = 0
        if cursor is not None and not self._names and cursor.description:
            self._names = tuple(column.name for column in cursor.description)

    @property
    def rowcount(self) -> int:
        return len(self._rows) if self._cursor is None else self._cursor.rowcount

    @property
    def description(self):
        if self._cursor is not None:
            return self._cursor.description
        return tuple((name, None, None, None, None, None, None) for name in self._names)

    def _wrap(self, row):
        return None if row is None else _Row(self._names, row)

    def fetchone(self):
        if self._cursor is None:
            if self._position >= len(self._rows):
                return None
            row = self._rows[self._position]
            self._position += 1
            return self._wrap(row)
        return self._wrap(self._cursor.fetchone())

    def fetchall(self):
        if self._cursor is None:
            rows = self._rows[self._position:]
            self._position = len(self._rows)
        else:
            rows = self._cursor.fetchall()
        return [self._wrap(row) for row in rows]

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row


def _translate(sql: str) -> str:
    sql = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "BIGSERIAL PRIMARY KEY", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bBLOB\b", "BYTEA", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\s+COLLATE\s+NOCASE\b", "", sql, flags=re.IGNORECASE)
    # All production statements use positional sqlite-style parameters. These
    # stores do not place question marks inside SQL string literals.
    return sql.replace("?", "%s")


class _PostgresConnection:
    def __init__(self, connection: Any) -> None:
        self._connection = connection
        self.row_factory = None

    def execute(self, sql: str, parameters=()):
        pragma = re.fullmatch(r"\s*PRAGMA\s+(?:journal_mode\s*=\s*WAL|foreign_keys\s*=\s*ON)\s*", sql, re.IGNORECASE)
        if pragma:
            names = ("journal_mode",) if "journal_mode" in sql.lower() else ()
            rows = (("wal",),) if names else ()
            return _CompatCursor(None, names, rows)
        table_info = re.fullmatch(r"\s*PRAGMA\s+table_info\(([A-Za-z_][A-Za-z0-9_]*)\)\s*", sql, re.IGNORECASE)
        if table_info:
            table = table_info.group(1).lower()
            cursor = self._connection.cursor()
            cursor.execute(
                """SELECT ordinal_position - 1 AS cid, column_name AS name, data_type AS type,
                          CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull,
                          column_default AS dflt_value,
                          CASE WHEN EXISTS (
                              SELECT 1 FROM information_schema.table_constraints tc
                              JOIN information_schema.key_column_usage kcu
                                ON tc.constraint_name = kcu.constraint_name
                               AND tc.table_schema = kcu.table_schema
                              WHERE tc.constraint_type = 'PRIMARY KEY'
                                AND tc.table_schema = current_schema()
                                AND tc.table_name = c.table_name
                                AND kcu.column_name = c.column_name
                          ) THEN 1 ELSE 0 END AS pk
                   FROM information_schema.columns c
                   WHERE table_schema = current_schema() AND table_name = %s
                   ORDER BY ordinal_position""",
                (table,),
            )
            names = tuple(column.name for column in cursor.description)
            return _CompatCursor(cursor, names)

        translated = _translate(sql)
        try:
            cursor = self._connection.cursor()
            if re.fullmatch(r"\s*BEGIN\s+IMMEDIATE\s*", translated, re.IGNORECASE):
                # SQLite used BEGIN IMMEDIATE to serialize claim-and-update
                # transactions. Keep those job claims safe across Cloud Run
                # instances with a transaction-scoped PostgreSQL advisory lock.
                # psycopg starts a transaction before this first statement.
                cursor.execute("SELECT pg_advisory_xact_lock(725641882301)")
            elif re.fullmatch(r"\s*BEGIN\s*", translated, re.IGNORECASE):
                # psycopg's default transaction mode already starts one before
                # the next SQL statement, so a second BEGIN is unnecessary.
                cursor.execute("SELECT 1")
            elif parameters:
                cursor.execute(translated, parameters)
            else:
                cursor.execute(translated)
            return _CompatCursor(cursor)
        except Exception as exc:
            self._raise_compat_error(exc)

    def executemany(self, sql: str, parameters):
        try:
            cursor = self._connection.cursor()
            cursor.executemany(_translate(sql), parameters)
            return _CompatCursor(cursor)
        except Exception as exc:
            self._raise_compat_error(exc)

    def executescript(self, script: str):
        cursor = None
        for statement in script.split(";"):
            if statement.strip():
                cursor = self.execute(statement)
        return cursor

    @staticmethod
    def _raise_compat_error(exc: Exception):
        try:
            import psycopg
        except ImportError:
            raise exc
        if isinstance(exc, psycopg.IntegrityError):
            raise sqlite3.IntegrityError(str(exc)) from exc
        raise exc

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def close(self):
        self._connection.close()

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc, traceback):
        return self._connection.__exit__(exc_type, exc, traceback)


def table_exists(connection: sqlite3.Connection | _PostgresConnection, name: str) -> bool:
    """Check for a table using the active database's catalog."""
    if isinstance(connection, _PostgresConnection):
        query = "SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?"
    else:
        query = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
    return connection.execute(query, (name,)).fetchone() is not None


def connect(path: str | object, timeout: float = 5, isolation_level: str | None = "DEFERRED"):
    if not is_postgres(path):
        return sqlite3.connect(path, timeout=timeout, isolation_level=isolation_level)
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("Install the psycopg dependency to use VOICE_DATABASE_URL") from exc
    return _PostgresConnection(psycopg.connect(str(path), connect_timeout=max(1, int(timeout))))


class DatabaseSchemaLock:
    """Serialize startup schema migrations across the API and media services."""

    def __init__(self, path: str | object) -> None:
        self.connection = None
        if is_postgres(path):
            self.connection = connect(path, timeout=10, isolation_level=None)
            self.connection.execute("SELECT pg_advisory_lock(?)", (725641882302,))
            self.connection.commit()

    def close(self) -> None:
        if self.connection is None:
            return
        connection, self.connection = self.connection, None
        try:
            connection.execute("SELECT pg_advisory_unlock(?)", (725641882302,))
            connection.commit()
        finally:
            connection.close()

    def __del__(self):
        self.close()
