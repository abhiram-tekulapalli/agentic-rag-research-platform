"""SQLite source library, full-text index and durable report snapshots."""
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from src.ingestion.documents import chunk_pages, fingerprint

STOP_WORDS = set("a an and are as at be by can do does for from how i in is it of on or that the their this to was were what when where which who why with would you about into using between".split())


def terms(text):
    return list(dict.fromkeys(
        word for word in re.findall(r"[^\W_]+", text.lower(), re.UNICODE)
        if len(word) > 1 and word not in STOP_WORDS
    ))[:32]


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, data_dir):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "research.sqlite3"
        with self.connection() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS sources (
                    id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL, kind TEXT NOT NULL, url TEXT NOT NULL,
                    created_at TEXT NOT NULL, metadata TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY, source_id TEXT REFERENCES sources(id) ON DELETE CASCADE,
                    ordinal INTEGER NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS chunks_source ON chunks(source_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunk_search USING fts5(
                    chunk_id UNINDEXED, title, text, tokenize='porter unicode61'
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, question TEXT NOT NULL, mode TEXT NOT NULL,
                    status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def add_source(self, title, pages, kind="upload", url="", metadata=None):
        digest = fingerprint(pages, kind, url)
        source_id = digest[:24]
        chunks = chunk_pages(pages)
        with self.connection() as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO sources VALUES (?,?,?,?,?,?,?)",
                (source_id, digest, title[:300], kind, url, now(), json.dumps(metadata or {})),
            ).rowcount
            if inserted:
                for chunk in chunks:
                    chunk_id = f"{source_id}-{chunk['ordinal']}"
                    db.execute("INSERT INTO chunks VALUES (?,?,?,?,?)", (
                        chunk_id, source_id, chunk["ordinal"], chunk["page"], chunk["text"],
                    ))
                    db.execute("INSERT INTO chunk_search VALUES (?,?,?)", (
                        chunk_id, title[:300], chunk["text"],
                    ))
        return {"id": source_id, "title": title[:300], "chunks": len(chunks), "duplicate": not inserted}

    def sources(self):
        with self.connection() as db:
            rows = db.execute("""
                SELECT s.id, s.title, s.kind, s.url, s.created_at, s.metadata, COUNT(c.id) AS chunks
                FROM sources s LEFT JOIN chunks c ON c.source_id=s.id
                GROUP BY s.id ORDER BY s.created_at DESC
            """).fetchall()
        return [{**dict(row), "metadata": json.loads(row["metadata"])} for row in rows]

    def delete_source(self, source_id):
        with self.connection() as db:
            db.execute("DELETE FROM chunk_search WHERE chunk_id IN (SELECT id FROM chunks WHERE source_id=?)", (source_id,))
            return bool(db.execute("DELETE FROM sources WHERE id=?", (source_id,)).rowcount)

    def search(self, query, limit=12, source_ids=None, uploads_only=False):
        words = terms(query)
        if not words or source_ids == []:
            return []
        match = " OR ".join('"' + word + '"' for word in words)
        conditions, params = ["chunk_search MATCH ?"], [match]
        if source_ids is not None:
            conditions.append("s.id IN (" + ",".join("?" for _ in source_ids) + ")")
            params.extend(source_ids)
        if uploads_only:
            conditions.append("s.kind IN ('upload', 'note')")
        params.append(limit)
        with self.connection() as db:
            rows = db.execute(f"""
                SELECT c.id AS chunk_id, c.source_id, c.text, c.page, s.title, s.url, s.kind,
                    s.metadata, bm25(chunk_search,0,2,1) AS rank
                FROM chunk_search JOIN chunks c ON c.id=chunk_search.chunk_id
                    JOIN sources s ON s.id=c.source_id
                WHERE {' AND '.join(conditions)} ORDER BY rank LIMIT ?
            """, params).fetchall()
        return [{**dict(row), "metadata": json.loads(row["metadata"])} for row in rows]

    def all_chunks(self, source_ids=None, uploads_only=False):
        conditions, params = [], []
        if source_ids == []:
            return []
        if source_ids is not None:
            conditions.append("s.id IN (" + ",".join("?" for _ in source_ids) + ")")
            params.extend(source_ids)
        if uploads_only:
            conditions.append("s.kind IN ('upload', 'note')")
        clause = " WHERE " + " AND ".join(conditions) if conditions else ""
        with self.connection() as db:
            rows = db.execute("""
                SELECT c.id AS chunk_id, c.source_id, c.text, c.page,
                    s.title, s.url, s.kind, s.metadata
                FROM chunks c JOIN sources s ON c.source_id=s.id
            """ + clause, params).fetchall()
        return [{**dict(row), "metadata": json.loads(row["metadata"])} for row in rows]

    def create_run(self, question, mode):
        run_id, stamp = uuid.uuid4().hex, now()
        with self.connection() as db:
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)", (
                run_id, question, mode, "queued", stamp, stamp,
                json.dumps({"events": [], "warnings": []}),
            ))
        return run_id

    def update_run(self, run_id, status, payload):
        with self.connection() as db:
            db.execute("UPDATE runs SET status=?, updated_at=?, payload=? WHERE id=?", (
                status, now(), json.dumps(payload), run_id,
            ))

    def get_run(self, run_id):
        with self.connection() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data.update(json.loads(data.pop("payload")))
        return data

    def runs(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id,question,mode,status,created_at,updated_at FROM runs ORDER BY created_at DESC LIMIT 100"
            ).fetchall()]

    def recover_runs(self):
        with self.connection() as db:
            db.execute("""UPDATE runs SET status='failed', updated_at=?, payload=?
                WHERE status IN ('queued','running')""", (
                now(), json.dumps({"error": "The server restarted during this run. Start a new research run.", "events": [], "warnings": []}),
            ))
