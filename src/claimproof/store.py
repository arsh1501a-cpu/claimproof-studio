"""SQLite WAL + FTS5 evidence and verification store."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from claimproof.models import EvidenceDocument, SearchHit

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def sanitize_fts5_query(query: str, match_mode: Literal["any", "all"] = "any") -> str:
    """Convert arbitrary user/claim strings into a safe FTS5 MATCH expression."""
    tokens = _TOKEN_RE.findall(query or "")
    if not tokens:
        return ""
    deduped: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        key = tok.lower()
        if key not in seen:
            seen.add(key)
            escaped = tok.replace('"', '""')
            deduped.append(f'"{escaped}"')
    joiner = " OR " if match_mode == "any" else " "
    return joiner.join(deduped)


def _utc_iso() -> str:
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class EvidenceStore:
    """Thread-safe SQLite WAL + FTS5 store with explicit WAL truncation on close."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("EvidenceStore is closed")

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    doc_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source_uri TEXT NOT NULL,
                    content TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
                    doc_id UNINDEXED,
                    title,
                    source_uri,
                    content,
                    tokenize = 'porter unicode61'
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS verification_runs (
                    run_id TEXT PRIMARY KEY,
                    workspace_root TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def upsert_document(
        self,
        title: str,
        content: str,
        source_uri: str = "",
        doc_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> EvidenceDocument:
        with self._lock:
            self._require_open()
            content_norm = content or ""
            sha = hashlib.sha256(content_norm.encode("utf-8")).hexdigest()
            resolved_id = doc_id or f"doc_{sha[:12]}"
            meta_dict = dict(metadata or {})
            meta_json = json.dumps(meta_dict, ensure_ascii=False)
            now = _utc_iso()

            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO documents (
                        doc_id, title, source_uri, content, sha256, metadata_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(doc_id) DO UPDATE SET
                        title = excluded.title,
                        source_uri = excluded.source_uri,
                        content = excluded.content,
                        sha256 = excluded.sha256,
                        metadata_json = excluded.metadata_json,
                        created_at = excluded.created_at
                    """,
                    (resolved_id, title, source_uri, content_norm, sha, meta_json, now),
                )
                self._conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (resolved_id,))
                self._conn.execute(
                    """
                    INSERT INTO documents_fts (doc_id, title, source_uri, content)
                    VALUES (?, ?, ?, ?)
                    """,
                    (resolved_id, title, source_uri, content_norm),
                )

            return EvidenceDocument(
                doc_id=resolved_id,
                title=title,
                source_uri=source_uri,
                content=content_norm,
                sha256=sha,
                metadata=meta_dict,
                created_at=now,
            )

    def _row_to_doc(self, row: sqlite3.Row) -> EvidenceDocument:
        try:
            meta = json.loads(str(row["metadata_json"]))
        except (ValueError, TypeError):
            meta = {}
        return EvidenceDocument(
            doc_id=str(row["doc_id"]),
            title=str(row["title"]),
            source_uri=str(row["source_uri"]),
            content=str(row["content"]),
            sha256=str(row["sha256"]),
            metadata=meta if isinstance(meta, dict) else {},
            created_at=str(row["created_at"]),
        )

    def get_document(self, doc_id: str) -> EvidenceDocument | None:
        with self._lock:
            self._require_open()
            row = self._conn.execute(
                """
                SELECT doc_id, title, source_uri, content, sha256, metadata_json, created_at
                FROM documents
                WHERE doc_id = ?
                """,
                (doc_id,),
            ).fetchone()
            return self._row_to_doc(row) if row is not None else None

    def list_documents(self, limit: int = 100) -> list[EvidenceDocument]:
        with self._lock:
            self._require_open()
            rows = self._conn.execute(
                """
                SELECT doc_id, title, source_uri, content, sha256, metadata_json, created_at
                FROM documents
                ORDER BY created_at DESC, doc_id ASC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [self._row_to_doc(r) for r in rows]

    def count_documents(self) -> int:
        with self._lock:
            self._require_open()
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM documents").fetchone()
            return int(row["cnt"]) if row is not None else 0

    def delete_document(self, doc_id: str) -> bool:
        with self._lock:
            self._require_open()
            with self._conn:
                cur = self._conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
                self._conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (doc_id,))
            return cur.rowcount > 0

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        match_mode: Literal["any", "all"] = "any",
    ) -> list[SearchHit]:
        with self._lock:
            self._require_open()
            fts_expr = sanitize_fts5_query(query, match_mode=match_mode)
            if not fts_expr:
                return []
            rows = self._conn.execute(
                """
                SELECT
                    d.doc_id,
                    d.title,
                    d.source_uri,
                    d.content,
                    d.sha256,
                    d.metadata_json,
                    d.created_at,
                    bm25(documents_fts) AS raw_bm25,
                    snippet(documents_fts, 3, '[', ']', '...', 24) AS hit_snippet
                FROM documents_fts
                JOIN documents d ON d.doc_id = documents_fts.doc_id
                WHERE documents_fts MATCH ?
                ORDER BY raw_bm25 ASC
                LIMIT ?
                """,
                (fts_expr, max(1, int(limit))),
            ).fetchall()
            hits: list[SearchHit] = []
            for row in rows:
                raw_bm25 = float(row["raw_bm25"])
                norm_bm25 = round(min(1.0, max(0.0, (-raw_bm25) / (abs(raw_bm25) + 4.0))), 4)
                hits.append(
                    SearchHit(
                        document=self._row_to_doc(row),
                        bm25_score=norm_bm25,
                        snippet=str(row["hit_snippet"] or ""),
                    )
                )
            return hits

    def save_run(self, run_id: str, workspace_root: str | None, payload: dict[str, Any]) -> None:
        with self._lock:
            self._require_open()
            now = _utc_iso()
            serialized = json.dumps(payload, ensure_ascii=False)
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO verification_runs (run_id, workspace_root, payload_json, created_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        workspace_root = excluded.workspace_root,
                        payload_json = excluded.payload_json,
                        created_at = excluded.created_at
                    """,
                    (run_id, workspace_root, serialized, now),
                )

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            with contextlib.suppress(sqlite3.Error):
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            try:
                self._conn.close()
            finally:
                self._closed = True

    def __enter__(self) -> EvidenceStore:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
