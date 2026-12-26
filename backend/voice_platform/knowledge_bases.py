"""Workspace-scoped knowledge collections and their uploaded source records."""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import http.client
from html.parser import HTMLParser
import ipaddress
from pathlib import Path
import socket
import ssl
import sqlite3
from .database import connect as db_connect, database_location, ensure_database_parent
from typing import Iterator
from urllib.parse import urlsplit
from uuid import uuid4


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class KnowledgeBaseStore:
    max_source_bytes = 10 * 1024 * 1024
    max_post_call_context_chars = 48_000
    max_post_call_source_chars = 12_000
    max_url_source_bytes = 2 * 1024 * 1024

    def __init__(self, path: str | Path) -> None:
        self.path = database_location(path)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(db_connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def initialize(self) -> None:
        ensure_database_parent(self.path)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.executescript("""
                CREATE TABLE IF NOT EXISTS knowledge_bases (
                    id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS knowledge_bases_customer
                    ON knowledge_bases(customer_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS knowledge_sources (
                    id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    knowledge_base_id TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('file', 'url')),
                    label TEXT NOT NULL,
                    url TEXT,
                    content_type TEXT,
                    content BLOB,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS knowledge_sources_base
                    ON knowledge_sources(customer_id, knowledge_base_id, created_at DESC);
            """)

    @staticmethod
    def _source(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "kind": row["kind"], "label": row["label"],
                "url": row["url"], "content_type": row["content_type"],
                "size_bytes": row["size_bytes"], "created_at": row["created_at"]}

    def list(self, customer_id: str) -> list[dict]:
        with self._connection() as db:
            rows = db.execute("""
                SELECT b.*, COUNT(s.id) AS source_count
                FROM knowledge_bases b
                LEFT JOIN knowledge_sources s ON s.customer_id = b.customer_id AND s.knowledge_base_id = b.id
                WHERE b.customer_id = ? GROUP BY b.id ORDER BY b.updated_at DESC, b.name
            """, (customer_id,))
            return [{"id": row["id"], "name": row["name"], "description": row["description"],
                     "source_count": row["source_count"], "created_at": row["created_at"],
                     "updated_at": row["updated_at"]} for row in rows]

    def list_page(self, customer_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
        with self._connection() as db:
            total = int(db.execute("SELECT COUNT(*) FROM knowledge_bases WHERE customer_id = ?", (customer_id,)).fetchone()[0])
            rows = db.execute("""
                SELECT b.*, COUNT(s.id) AS source_count
                FROM knowledge_bases b
                LEFT JOIN knowledge_sources s ON s.customer_id = b.customer_id AND s.knowledge_base_id = b.id
                WHERE b.customer_id = ? GROUP BY b.id
                ORDER BY b.updated_at DESC, b.name, b.id LIMIT ? OFFSET ?
            """, (customer_id, limit, offset)).fetchall()
            items = [{"id": row["id"], "name": row["name"], "description": row["description"],
                      "source_count": row["source_count"], "created_at": row["created_at"],
                      "updated_at": row["updated_at"]} for row in rows]
            return items, total

    def get(self, customer_id: str, base_id: str, source_limit: int = 100, source_offset: int = 0) -> dict | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM knowledge_bases WHERE customer_id = ? AND id = ?",
                             (customer_id, base_id)).fetchone()
            if row is None:
                return None
            source_count = int(db.execute(
                "SELECT COUNT(*) FROM knowledge_sources WHERE customer_id = ? AND knowledge_base_id = ?",
                (customer_id, base_id),
            ).fetchone()[0])
            sources = db.execute("""
                SELECT id, kind, label, url, content_type, size_bytes, created_at
                FROM knowledge_sources WHERE customer_id = ? AND knowledge_base_id = ?
                ORDER BY created_at DESC, id LIMIT ? OFFSET ?
            """, (customer_id, base_id, source_limit, source_offset))
            source_items = [self._source(source) for source in sources]
            return {"id": row["id"], "name": row["name"], "description": row["description"],
                    "created_at": row["created_at"], "updated_at": row["updated_at"],
                    "source_count": source_count, "sources": source_items,
                    "sources_pagination": {"limit": source_limit, "offset": source_offset,
                                           "total": source_count,
                                           "has_more": source_offset + source_limit < source_count,
                                           "next_offset": source_offset + source_limit
                                           if source_offset + source_limit < source_count else None}}

    def save(self, customer_id: str, name: str, description: str, base_id: str | None = None) -> dict:
        name, description = name.strip(), description.strip()
        if not name or len(name) > 100 or len(description) > 2000:
            raise ValueError("Knowledge base name must be 1–100 characters and description at most 2000 characters")
        now = _now()
        with self._connection() as db:
            existing = db.execute("SELECT created_at FROM knowledge_bases WHERE customer_id = ? AND id = ?",
                                  (customer_id, base_id)).fetchone() if base_id else None
            if base_id and existing is None:
                raise LookupError("Knowledge base not found")
            identifier = base_id or str(uuid4())
            created_at = existing["created_at"] if existing else now
            db.execute("""
                INSERT INTO knowledge_bases (id, customer_id, name, description, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, description=excluded.description,
                    updated_at=excluded.updated_at
            """, (identifier, customer_id, name, description, created_at, now))
            source_count = db.execute("SELECT COUNT(*) FROM knowledge_sources WHERE customer_id = ? AND knowledge_base_id = ?",
                                      (customer_id, identifier)).fetchone()[0]
            return {"id": identifier, "name": name, "description": description,
                    "source_count": source_count, "created_at": created_at, "updated_at": now}

    def has_ids(self, customer_id: str, base_ids: list[str]) -> bool:
        unique_ids = list(dict.fromkeys(base_ids))
        if len(unique_ids) != len(base_ids):
            return False
        if not unique_ids:
            return True
        placeholders = ",".join("?" for _ in unique_ids)
        with self._connection() as db:
            count = db.execute(f"SELECT COUNT(*) FROM knowledge_bases WHERE customer_id = ? AND id IN ({placeholders})",
                               (customer_id, *unique_ids)).fetchone()[0]
            return count == len(unique_ids)

    def post_call_context(self, customer_id: str, base_ids: list[str]) -> str:
        """Build a bounded, content-only snapshot for a post-call evaluation.

        Text documents and previously fetched text URLs are read from the
        private source store; binary and unknown formats are omitted rather
        than sent as garbled text.
        """
        unique_ids = list(dict.fromkeys(base_ids))
        if not unique_ids:
            return ""
        placeholders = ",".join("?" for _ in unique_ids)
        with self._connection() as db:
            bases = db.execute(
                f"SELECT id, name, description FROM knowledge_bases "
                f"WHERE customer_id = ? AND id IN ({placeholders}) ORDER BY name",
                (customer_id, *unique_ids),
            ).fetchall()
            sections: list[str] = []
            used = 0
            for base in bases:
                rows = db.execute(
                    "SELECT kind, label, url, content_type, content FROM knowledge_sources "
                    "WHERE customer_id = ? AND knowledge_base_id = ? ORDER BY created_at, id",
                    (customer_id, base["id"]),
                ).fetchall()
                for source in rows:
                    if source["content"] is None:
                        continue
                    text = self._text_source(source["label"], source["content_type"], source["content"])
                    if not text:
                        continue
                    remaining = self.max_post_call_context_chars - used
                    if remaining <= 0:
                        break
                    text = text[: min(self.max_post_call_source_chars, remaining)].strip()
                    if not text:
                        continue
                    source_location = f" ({source['url']})" if source["kind"] == "url" else ""
                    section = f"Knowledge base: {base['name']}\nSource: {source['label']}{source_location}\n{text}"
                    if len(section) > remaining:
                        section = section[:remaining]
                    sections.append(section)
                    used += len(section) + 2
                if used >= self.max_post_call_context_chars:
                    break
        return "\n\n".join(sections)

    @staticmethod
    def _text_source(label: str, content_type: str | None, content: bytes) -> str:
        suffix = Path(label).suffix.lower()
        supported_suffixes = {".txt", ".md", ".markdown", ".csv", ".json", ".xml", ".html", ".htm"}
        supported_types = ("text/", "application/json", "application/xml", "application/csv")
        if suffix not in supported_suffixes and not (content_type or "").lower().startswith(supported_types):
            return ""
        if b"\x00" in content[:4096]:
            return ""
        text = content.decode("utf-8-sig", errors="replace")
        if suffix in {".html", ".htm"} or (content_type or "").lower().startswith("text/html"):
            class VisibleText(HTMLParser):
                def __init__(self) -> None:
                    super().__init__(convert_charrefs=True)
                    self.parts: list[str] = []
                    self.hidden = 0

                def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
                    del attrs
                    if tag.lower() in {"script", "style", "noscript"}:
                        self.hidden += 1

                def handle_endtag(self, tag: str) -> None:
                    if tag.lower() in {"script", "style", "noscript"} and self.hidden:
                        self.hidden -= 1

                def handle_data(self, data: str) -> None:
                    if not self.hidden and data.strip():
                        self.parts.append(data.strip())

            parser = VisibleText()
            try:
                parser.feed(text)
                text = "\n".join(parser.parts)
            except Exception:
                return ""
        return "\n".join(line.rstrip() for line in text.splitlines() if line.strip())

    def add_url(self, customer_id: str, base_id: str, label: str, url: str) -> dict:
        label, url = label.strip(), url.strip()
        if not label or len(label) > 200 or len(url) > 2048:
            raise ValueError("Enter a source name and a URL under 2048 characters")
        if self.get(customer_id, base_id) is None:
            raise LookupError("Knowledge base not found")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Knowledge source URL must use HTTPS and cannot include credentials or a fragment")
        content_type, content = self._fetch_url_text(url)
        return self._add_source(customer_id, base_id, "url", label, url, content_type, content, len(content))

    @classmethod
    def _fetch_url_text(cls, url: str) -> tuple[str, bytes]:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").encode("idna").decode("ascii")
        port = parsed.port or 443
        try:
            addresses = list(dict.fromkeys(
                item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            ))
        except (OSError, UnicodeError, ValueError) as exc:
            raise ValueError("Knowledge source host could not be resolved") from exc
        if not addresses:
            raise ValueError("Knowledge source host could not be resolved")
        try:
            parsed_addresses = [ipaddress.ip_address(address) for address in addresses]
        except ValueError as exc:
            raise ValueError("Knowledge source URL has an invalid host address") from exc
        if any(not address.is_global for address in parsed_addresses):
            raise ValueError("Knowledge source URL must resolve to a public address")

        class PinnedHTTPSConnection(http.client.HTTPSConnection):
            def connect(self) -> None:
                raw = socket.create_connection((addresses[0], self.port), self.timeout, self.source_address)
                self.sock = self._context.wrap_socket(raw, server_hostname=self.host)

        connection = PinnedHTTPSConnection(host, port=port, timeout=5, context=ssl.create_default_context())
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        try:
            connection.request("GET", target, headers={
                "Host": parsed.netloc,
                "Accept": "text/html,text/plain,application/json,application/xml;q=0.9,*/*;q=0.1",
                "Accept-Encoding": "identity",
                "User-Agent": "ChiefVoiceKnowledge/1.0",
            })
            response = connection.getresponse()
            if response.status != 200:
                raise ValueError("Knowledge source URL did not return a successful response")
            content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if not content_type.startswith(("text/", "application/json", "application/xml", "application/csv")):
                raise ValueError("Knowledge source URL must return a text, HTML, JSON, or XML document")
            content = response.read(cls.max_url_source_bytes + 1)
            if len(content) > cls.max_url_source_bytes:
                raise ValueError("Knowledge source URL response is larger than 2 MB")
            if not content:
                raise ValueError("Knowledge source URL returned an empty document")
            return content_type, content
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise ValueError("Knowledge source URL could not be fetched securely") from exc
        finally:
            connection.close()

    def add_file(self, customer_id: str, base_id: str, label: str, content_type: str,
                 content: bytes) -> dict:
        label = label.strip()
        if not label or len(label) > 255:
            raise ValueError("Enter a file name under 256 characters")
        if not content or len(content) > self.max_source_bytes:
            raise ValueError("File must be between 1 byte and 10 MB")
        return self._add_source(customer_id, base_id, "file", label, None,
                                content_type[:150] or "application/octet-stream", content, len(content))

    def _add_source(self, customer_id: str, base_id: str, kind: str, label: str, url: str | None,
                    content_type: str | None, content: bytes | None, size_bytes: int) -> dict:
        source_id, created_at = str(uuid4()), _now()
        with self._connection() as db:
            exists = db.execute("SELECT 1 FROM knowledge_bases WHERE customer_id = ? AND id = ?",
                                (customer_id, base_id)).fetchone()
            if not exists:
                raise LookupError("Knowledge base not found")
            db.execute("""
                INSERT INTO knowledge_sources (id, customer_id, knowledge_base_id, kind, label,
                    url, content_type, content, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (source_id, customer_id, base_id, kind, label, url, content_type, content, size_bytes, created_at))
            db.execute("UPDATE knowledge_bases SET updated_at = ? WHERE id = ? AND customer_id = ?",
                       (created_at, base_id, customer_id))
        return {"id": source_id, "kind": kind, "label": label, "url": url,
                "content_type": content_type, "size_bytes": size_bytes, "created_at": created_at}

    def delete_source(self, customer_id: str, base_id: str, source_id: str) -> bool:
        with self._connection() as db:
            result = db.execute("DELETE FROM knowledge_sources WHERE customer_id = ? AND knowledge_base_id = ? AND id = ?",
                                (customer_id, base_id, source_id))
            return result.rowcount == 1

    def delete(self, customer_id: str, base_id: str) -> bool:
        with self._connection() as db:
            db.execute("DELETE FROM knowledge_sources WHERE customer_id = ? AND knowledge_base_id = ?",
                       (customer_id, base_id))
            result = db.execute("DELETE FROM knowledge_bases WHERE customer_id = ? AND id = ?", (customer_id, base_id))
            return result.rowcount == 1
