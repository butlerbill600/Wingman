from __future__ import annotations

import asyncio
import hashlib
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import sqlite_vec

from .config import Settings, settings

EmbedFn = Callable[[str], Awaitable[list[float]]]


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def chunk_markdown(text: str, max_chars: int = 900, overlap: int = 150) -> list[str]:
    cleaned = text.strip()
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""

    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            start = 0
            step = max(1, max_chars - overlap)
            while start < len(para):
                piece = para[start : start + max_chars].strip()
                if piece:
                    chunks.append(piece)
                start += step
            continue

        candidate = f"{current}\n\n{para}".strip() if current else para
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            tail = current[-overlap:].strip() if overlap > 0 and current else ""
            current = f"{tail}\n\n{para}".strip() if tail else para

    if current:
        chunks.append(current)

    return chunks


class VectorStore:
    def __init__(self, cfg: Settings = settings) -> None:
        self.cfg = cfg
        self._lock = asyncio.Lock()

    def _connect(self) -> sqlite3.Connection:
        self.cfg.data_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.cfg.vector_db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        self._ensure_base_schema(conn)
        return conn

    def _ensure_base_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT UNIQUE NOT NULL,
                content_hash TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                chunk_index INTEGER NOT NULL,
                content TEXT NOT NULL,
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            );
            """
        )
        conn.commit()

    def _ensure_vec_table(self, conn: sqlite3.Connection, dim: int) -> None:
        row = conn.execute("SELECT value FROM meta WHERE key = 'dimension'").fetchone()
        existing_dim = int(row["value"]) if row else None
        if existing_dim is not None and existing_dim != dim:
            conn.execute("DROP TABLE IF EXISTS vec_chunks")
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM documents")

        conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(chunk_id INTEGER PRIMARY KEY, embedding float[{dim}])"
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('dimension', ?)",
            (str(dim),),
        )
        conn.commit()

    def _relative_path(self, file_path: Path) -> str:
        try:
            return file_path.resolve().relative_to(self.cfg.data_dir.resolve()).as_posix()
        except ValueError:
            return file_path.name

    def _is_indexable(self, file_path: Path) -> bool:
        if file_path.suffix.lower() not in {".md", ".txt"}:
            return False
        try:
            rel = file_path.resolve().relative_to(self.cfg.data_dir.resolve())
        except ValueError:
            return False
        if rel.parts and rel.parts[0] == "backups":
            return False
        return file_path.is_file()

    def _delete_doc_vectors(self, conn: sqlite3.Connection, doc_id: int) -> None:
        has_vec = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vec_chunks'"
        ).fetchone()
        if has_vec:
            chunk_rows = conn.execute(
                "SELECT id FROM chunks WHERE document_id = ?", (doc_id,)
            ).fetchall()
            for row in chunk_rows:
                conn.execute("DELETE FROM vec_chunks WHERE chunk_id = ?", (row["id"],))
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))

    async def index_file(
        self,
        file_path: Path,
        embed_fn: EmbedFn,
    ) -> dict[str, Any]:
        if not self._is_indexable(file_path):
            return {"status": "ignored", "chunks": 0}

        text = file_path.read_text(encoding="utf-8")
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        rel_path = self._relative_path(file_path)

        async with self._lock:
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT id, content_hash FROM documents WHERE path = ?",
                    (rel_path,),
                ).fetchone()
                if existing and existing["content_hash"] == content_hash:
                    return {"status": "unchanged", "path": rel_path, "chunks": 0}

        chunks = chunk_markdown(text)
        vectors: list[list[float]] = []
        for chunk in chunks:
            vectors.append(await embed_fn(chunk))

        async with self._lock:
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT id FROM documents WHERE path = ?",
                    (rel_path,),
                ).fetchone()
                if existing:
                    self._delete_doc_vectors(conn, existing["id"])

                cursor = conn.execute(
                    "INSERT INTO documents (path, content_hash, updated_at) VALUES (?, ?, ?)",
                    (rel_path, content_hash, _utc_now_iso()),
                )
                doc_id = int(cursor.lastrowid)

                if vectors:
                    self._ensure_vec_table(conn, len(vectors[0]))
                    for idx, (chunk_text, vec) in enumerate(zip(chunks, vectors)):
                        chunk_cursor = conn.execute(
                            "INSERT INTO chunks (document_id, chunk_index, content) VALUES (?, ?, ?)",
                            (doc_id, idx, chunk_text),
                        )
                        chunk_id = int(chunk_cursor.lastrowid)
                        conn.execute(
                            "INSERT INTO vec_chunks (chunk_id, embedding) VALUES (?, ?)",
                            (chunk_id, sqlite_vec.serialize_float32(vec)),
                        )
                conn.commit()

        return {"status": "indexed", "path": rel_path, "chunks": len(chunks)}

    async def remove_file(self, file_path: Path) -> bool:
        rel_path = self._relative_path(file_path)
        async with self._lock:
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT id FROM documents WHERE path = ?",
                    (rel_path,),
                ).fetchone()
                if not existing:
                    return False
                self._delete_doc_vectors(conn, existing["id"])
                conn.commit()
                return True

    async def rebuild_index(self, embed_fn: EmbedFn) -> dict[str, Any]:
        self.cfg.ensure_data_dirs()
        disk_files = [
            p
            for p in sorted(self.cfg.data_dir.rglob("*"))
            if self._is_indexable(p)
        ]
        disk_rel_paths = {self._relative_path(p) for p in disk_files}

        removed_files = 0
        async with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT id, path FROM documents").fetchall()
                for row in rows:
                    if row["path"] not in disk_rel_paths:
                        self._delete_doc_vectors(conn, row["id"])
                        removed_files += 1
                conn.commit()

        indexed_files = 0
        skipped_files = 0
        total_chunks = 0
        for file_path in disk_files:
            result = await self.index_file(file_path, embed_fn)
            if result["status"] == "indexed":
                indexed_files += 1
                total_chunks += result["chunks"]
            elif result["status"] == "unchanged":
                skipped_files += 1

        async with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT COUNT(*) AS cnt FROM chunks").fetchone()
                db_chunks = int(row["cnt"]) if row else 0

        return {
            "indexed_files": indexed_files,
            "skipped_files": skipped_files,
            "removed_files": removed_files,
            "total_chunks": db_chunks,
        }

    async def search(
        self,
        query: str,
        embed_fn: EmbedFn,
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        if not query.strip():
            return []

        query_vec = await embed_fn(query)
        async with self._lock:
            with self._connect() as conn:
                has_vec = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='vec_chunks'"
                ).fetchone()
                if not has_vec:
                    return []

                rows = conn.execute(
                    """
                    SELECT
                        v.chunk_id,
                        v.distance,
                        c.chunk_index,
                        c.content,
                        d.path
                    FROM vec_chunks v
                    JOIN chunks c ON c.id = v.chunk_id
                    JOIN documents d ON d.id = c.document_id
                    WHERE v.embedding MATCH ? AND k = ?
                    ORDER BY v.distance ASC
                    """,
                    (sqlite_vec.serialize_float32(query_vec), top_k),
                ).fetchall()

        return [
            {
                "path": row["path"],
                "chunk_index": row["chunk_index"],
                "content": row["content"],
                "distance": float(row["distance"]),
                "score": 1.0 / (1.0 + float(row["distance"])),
            }
            for row in rows
        ]
