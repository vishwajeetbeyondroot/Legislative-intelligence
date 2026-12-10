import hashlib
import json
import sqlite3
from pathlib import Path

from src.models import Document, Section
from src.parse import parse_bill

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    bill_id TEXT NOT NULL,
    title TEXT NOT NULL,
    version TEXT NOT NULL,
    version_label TEXT NOT NULL,
    jurisdiction TEXT NOT NULL,
    published TEXT NOT NULL,
    source_url TEXT NOT NULL,
    status TEXT NOT NULL,
    sample INTEGER NOT NULL,
    notice TEXT NOT NULL,
    content_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sections (
    doc_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    section_id TEXT NOT NULL,
    heading TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (doc_id, section_id)
);
CREATE TABLE IF NOT EXISTS cache (
    cache_key TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=15, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 15000")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def init(connection: sqlite3.Connection) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version != 1:
        connection.executescript(
            "DROP TABLE IF EXISTS sections; DROP TABLE IF EXISTS documents; DROP TABLE IF EXISTS cache;"
        )
        connection.executescript(SCHEMA)
        connection.execute("PRAGMA user_version = 1")
        connection.commit()


def sync(connection: sqlite3.Connection, folder: Path) -> list[str]:
    errors: list[str] = []
    found: set[str] = set()
    for path in sorted(folder.glob("*.txt")):
        raw = path.read_text(encoding="utf-8")
        try:
            document = parse_bill(raw, path.name)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        found.add(document.doc_id)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        row = connection.execute(
            "SELECT content_hash FROM documents WHERE doc_id = ?", (document.doc_id,)
        ).fetchone()
        if row and row["content_hash"] == digest:
            continue
        _delete_related(connection, document.doc_id)
        connection.execute("DELETE FROM sections WHERE doc_id = ?", (document.doc_id,))
        connection.execute(
            """
            INSERT INTO documents (
                doc_id, bill_id, title, version, version_label, jurisdiction, published,
                source_url, status, sample, notice, content_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                bill_id = excluded.bill_id,
                title = excluded.title,
                version = excluded.version,
                version_label = excluded.version_label,
                jurisdiction = excluded.jurisdiction,
                published = excluded.published,
                source_url = excluded.source_url,
                status = excluded.status,
                sample = excluded.sample,
                notice = excluded.notice,
                content_hash = excluded.content_hash
            """,
            (
                document.doc_id,
                document.bill_id,
                document.title,
                document.version,
                document.version_label,
                document.jurisdiction,
                document.published,
                document.source_url,
                document.status,
                1 if document.sample else 0,
                document.notice,
                digest,
            ),
        )
        connection.executemany(
            "INSERT INTO sections (doc_id, position, section_id, heading, text) VALUES (?, ?, ?, ?, ?)",
            [
                (document.doc_id, section.position, section.section_id, section.heading, section.text)
                for section in document.sections
            ],
        )
    stale = [
        row["doc_id"]
        for row in connection.execute("SELECT doc_id FROM documents")
        if row["doc_id"] not in found
    ]
    for doc_id in stale:
        _delete_related(connection, doc_id)
        connection.execute("DELETE FROM sections WHERE doc_id = ?", (doc_id,))
        connection.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
    connection.commit()
    return errors


def list_bills(connection: sqlite3.Connection) -> list[dict]:
    rows = connection.execute(
        """
        SELECT bill_id, MIN(title) AS title, MIN(jurisdiction) AS jurisdiction,
               COUNT(*) AS version_count, MIN(published) AS first_published
        FROM documents
        GROUP BY bill_id
        ORDER BY first_published, bill_id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def list_versions(connection: sqlite3.Connection, bill_id: str) -> list[dict]:
    rows = connection.execute(
        """
        SELECT doc_id, version, version_label, published, status, source_url, notice
        FROM documents WHERE bill_id = ?
        ORDER BY published, version
        """,
        (bill_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_document(connection: sqlite3.Connection, bill_id: str, version: str) -> Document | None:
    row = connection.execute(
        "SELECT * FROM documents WHERE bill_id = ? AND version = ?",
        (bill_id, version),
    ).fetchone()
    if row is None:
        return None
    sections = [
        Section(
            section_id=item["section_id"],
            heading=item["heading"],
            text=item["text"],
            position=item["position"],
        )
        for item in connection.execute(
            "SELECT * FROM sections WHERE doc_id = ? ORDER BY position", (row["doc_id"],)
        )
    ]
    return Document(
        doc_id=row["doc_id"],
        bill_id=row["bill_id"],
        title=row["title"],
        version=row["version"],
        version_label=row["version_label"],
        jurisdiction=row["jurisdiction"],
        published=row["published"],
        source_url=row["source_url"],
        status=row["status"],
        sample=bool(row["sample"]),
        notice=row["notice"],
        sections=sections,
    )


def all_documents(connection: sqlite3.Connection) -> list[Document]:
    rows = connection.execute("SELECT bill_id, version FROM documents ORDER BY published").fetchall()
    return [get_document(connection, row["bill_id"], row["version"]) for row in rows]


def get_cache(connection: sqlite3.Connection, key: str):
    row = connection.execute("SELECT payload FROM cache WHERE cache_key = ?", (key,)).fetchone()
    if row is None:
        return None
    return json.loads(row["payload"])


def set_cache(connection: sqlite3.Connection, key: str, payload) -> None:
    connection.execute(
        "INSERT INTO cache (cache_key, payload) VALUES (?, ?) ON CONFLICT(cache_key) DO UPDATE SET payload = excluded.payload",
        (key, json.dumps(payload)),
    )
    connection.commit()


def delete_cache(connection: sqlite3.Connection, key: str) -> None:
    connection.execute("DELETE FROM cache WHERE cache_key = ?", (key,))
    connection.commit()


def analyzed_count(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT COUNT(*) AS n FROM cache WHERE cache_key LIKE 'summary:%:deterministic'"
    ).fetchone()
    return int(row["n"])


def _delete_related(connection: sqlite3.Connection, doc_id: str) -> None:
    keys = [row["cache_key"] for row in connection.execute("SELECT cache_key FROM cache")]
    for key in keys:
        if doc_id in key:
            connection.execute("DELETE FROM cache WHERE cache_key = ?", (key,))
