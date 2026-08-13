"""
Long-term memory of the system, shared by all four phases.

AletheIA's constitutional rule:
    **No item may exist without an `evidence_id` that exists in this database.**

This is what turns "cite your sources" from a promise the model makes into a
constraint code can verify. An LLM can write `onetonline.org` at the end of a
paragraph without having read anything; it cannot fabricate a row in here.
"""
from __future__ import annotations

import json
import sqlite3
import unicodedata
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

from .schemas import Evidence, Item, Tier

DDL = """
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id   TEXT PRIMARY KEY,
    url           TEXT NOT NULL,
    source_id     TEXT NOT NULL,
    tier          TEXT NOT NULL,
    title         TEXT,
    text          TEXT NOT NULL,
    text_norm     TEXT NOT NULL,
    published_on  TEXT,
    captured_at   TEXT NOT NULL,
    language      TEXT,
    sha256        TEXT NOT NULL,
    chunk_index   INTEGER NOT NULL,
    role_id       TEXT,
    dimension_id  TEXT,
    origin        TEXT NOT NULL DEFAULT 'external'
);
CREATE INDEX IF NOT EXISTS ix_ev_role_dim ON evidence(role_id, dimension_id, origin);
CREATE INDEX IF NOT EXISTS ix_ev_url      ON evidence(url);

CREATE TABLE IF NOT EXISTS pages (
    url          TEXT PRIMARY KEY,
    source_id    TEXT,
    tier         TEXT,
    title        TEXT,
    body         TEXT,
    status       INTEGER,
    captured_at  TEXT
);

CREATE TABLE IF NOT EXISTS items (
    item_id         TEXT PRIMARY KEY,
    role_id         TEXT NOT NULL,
    dimension_id    TEXT NOT NULL,
    origin          TEXT NOT NULL,
    subtype         TEXT,
    person_id       TEXT,
    canonical_text  TEXT NOT NULL,
    definition      TEXT,
    level           TEXT,
    numeric_value   REAL,
    unit            TEXT,
    criticality     REAL,
    citations_json  TEXT NOT NULL,
    source_count    INTEGER,
    top_tier        TEXT,
    confidence      REAL,
    state           TEXT,
    reasons         TEXT,
    extracted_at    TEXT
);
CREATE INDEX IF NOT EXISTS ix_it_role_dim ON items(role_id, dimension_id, origin);
CREATE INDEX IF NOT EXISTS ix_it_person   ON items(person_id);

CREATE TABLE IF NOT EXISTS reports (
    role_id     TEXT PRIMARY KEY,
    markdown    TEXT,
    iterations  INTEGER,
    created_at  TEXT
);

CREATE TABLE IF NOT EXISTS audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT,
    role_id     TEXT,
    stage       TEXT,
    detail      TEXT
);
"""


def normalize(text: str) -> str:
    """Lowercase, strip accents, collapse whitespace. Used by gate G3."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.split())


class EvidenceStore:
    def __init__(self, path: str | Path = "out/aletheia.db"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(DDL)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """Add columns missing from databases created by an earlier version."""
        columns = {r["name"] for r in
                   self.conn.execute("PRAGMA table_info(evidence)").fetchall()}
        if "origin" not in columns:
            self.conn.execute(
                "ALTER TABLE evidence ADD COLUMN origin TEXT NOT NULL "
                "DEFAULT 'external'")

    # ------------------------------------------------------------- writes
    def save_evidence(self, ev: Evidence, role_id: str, dimension_id: str,
                      origin: str = "external") -> str:
        """
        `origin` keeps the two research paths apart in one database.

        Without it, phase 2 writing form answers under the same (role_id,
        dimension_id) meant phase 1's writer later read those answers as if they
        were occupational-dictionary evidence — and the Externo column ended up
        quoting the internal form. The two columns exist precisely to be
        independent; sharing a store must not merge them.
        """
        self.conn.execute(
            "INSERT OR IGNORE INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ev.evidence_id, ev.url, ev.source_id, ev.tier.value, ev.title,
             ev.text, normalize(ev.text),
             ev.published_on.isoformat() if ev.published_on else None,
             ev.captured_at.isoformat(), ev.language, ev.sha256, ev.chunk_index,
             role_id, dimension_id, origin),
        )
        self.conn.commit()
        return ev.evidence_id

    def save_evidence_batch(self, items: Iterable[Evidence], role_id: str,
                            dimension_id: str,
                            origin: str = "external") -> list[str]:
        return [self.save_evidence(e, role_id, dimension_id, origin) for e in items]

    def cache_page(self, url: str, source_id: str, tier: str,
                   title: str, body: str, status: int) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO pages VALUES (?,?,?,?,?,?,?)",
            (url, source_id, tier, title, body, status, datetime.utcnow().isoformat()))
        self.conn.commit()

    def cached_page(self, url: str) -> Optional[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM pages WHERE url = ?", (url,)).fetchone()

    def save_items(self, items: Iterable[Item]) -> int:
        count = 0
        for it in items:
            self.conn.execute(
                "INSERT OR REPLACE INTO items VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (it.item_id, it.role_id, it.dimension_id, it.origin.value, it.subtype,
                 it.person_id,
                 it.canonical_text, it.definition, it.level, it.numeric_value, it.unit,
                 it.criticality,
                 json.dumps([c.model_dump(mode="json") for c in it.citations],
                            ensure_ascii=False),
                 it.independent_sources,
                 it.top_tier.value if it.top_tier else None,
                 it.confidence, it.state.value,
                 "; ".join(it.rejection_reasons), it.extracted_at.isoformat()),
            )
            count += 1
        self.conn.commit()
        return count

    def save_report(self, role_id: str, markdown: str, iterations: int) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO reports VALUES (?,?,?,?)",
            (role_id, markdown, iterations, datetime.utcnow().isoformat()))
        self.conn.commit()

    def log(self, role_id: str, stage: str, detail: str) -> None:
        self.conn.execute(
            "INSERT INTO audit (ts, role_id, stage, detail) VALUES (?,?,?,?)",
            (datetime.utcnow().isoformat(), role_id, stage, detail[:4000]))
        self.conn.commit()

    # -------------------------------------------------------------- reads
    def get_evidence(self, evidence_id: str) -> Optional[Evidence]:
        row = self.conn.execute(
            "SELECT * FROM evidence WHERE evidence_id = ?", (evidence_id,)).fetchone()
        return _row_to_evidence(row) if row else None

    def has_evidence(self, evidence_id: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM evidence WHERE evidence_id = ?", (evidence_id,)
        ).fetchone() is not None

    def evidence_for(self, role_id: str, dimension_id: str | None = None,
                     origin: str | None = "external") -> list[Evidence]:
        """
        Defaults to external, so phase 1 cannot accidentally read phase 2's form
        answers. Pass origin=None only when you deliberately want both.
        """
        sql = "SELECT * FROM evidence WHERE role_id=?"
        params: list = [role_id]
        if dimension_id:
            sql += " AND dimension_id=?"
            params.append(dimension_id)
        if origin:
            sql += " AND origin=?"
            params.append(origin)
        sql += " ORDER BY tier, url"
        return [_row_to_evidence(r)
                for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def items_for(self, role_id: str, origin: str | None = None,
                  person_id: str | None = None) -> list[sqlite3.Row]:
        """Used by phases 3 and 4 to read back what earlier phases produced."""
        sql = "SELECT * FROM items WHERE role_id=?"
        params: list = [role_id]
        if origin:
            sql += " AND origin=?"
            params.append(origin)
        if person_id:
            sql += " AND person_id=?"
            params.append(person_id)
        return self.conn.execute(sql, tuple(params)).fetchall()

    def people_in_role(self, role_id: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT person_id FROM items "
            "WHERE role_id=? AND person_id IS NOT NULL", (role_id,)).fetchall()
        return [r["person_id"] for r in rows]

    def load_items(self, role_id: str, origin: str | None = None) -> list[Item]:
        """
        Rebuild Items from storage. Phases 3 and 4 read here rather than
        re-deriving anything, and the exporter uses it to fill the workbook from
        whatever has been produced so far — phase 1 only, phase 2 only, or both.
        """
        return [_row_to_item(r) for r in self.items_for(role_id, origin)]

    def roles_with_items(self, origin: str | None = None) -> list[str]:
        sql = "SELECT DISTINCT role_id FROM items"
        params: tuple = ()
        if origin:
            sql += " WHERE origin=?"
            params = (origin,)
        return [r["role_id"] for r in self.conn.execute(sql, params).fetchall()]

    def coverage(self, role_id: str) -> dict[str, dict[str, int]]:
        """Evidence count and tier mix per dimension. Feeds the supervisor."""
        rows = self.conn.execute(
            "SELECT dimension_id, tier, COUNT(*) n, COUNT(DISTINCT url) urls "
            "FROM evidence WHERE role_id=? AND origin='external' "
            "GROUP BY dimension_id, tier", (role_id,)).fetchall()
        out: dict[str, dict[str, int]] = {}
        for r in rows:
            entry = out.setdefault(r["dimension_id"], {"A": 0, "B": 0, "C": 0, "urls": 0})
            entry[r["tier"]] = entry.get(r["tier"], 0) + r["n"]
            entry["urls"] += r["urls"]
        return out

    def seen_urls(self, role_id: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT url FROM evidence WHERE role_id=? AND origin='external'",
            (role_id,)).fetchall()
        return {r["url"] for r in rows}

    def close(self) -> None:
        self.conn.close()


def _row_to_item(r: sqlite3.Row) -> Item:
    from .schemas import Citation, Origin, VerificationState
    citations = [Citation(**c) for c in json.loads(r["citations_json"] or "[]")]
    return Item(
        item_id=r["item_id"], role_id=r["role_id"], dimension_id=r["dimension_id"],
        origin=Origin(r["origin"]), subtype=r["subtype"], person_id=r["person_id"],
        canonical_text=r["canonical_text"], definition=r["definition"],
        level=r["level"], numeric_value=r["numeric_value"], unit=r["unit"],
        criticality=r["criticality"], citations=citations,
        independent_sources=r["source_count"] or 0,
        top_tier=Tier(r["top_tier"]) if r["top_tier"] else None,
        confidence=r["confidence"] or 0.0,
        state=VerificationState(r["state"]) if r["state"] else VerificationState.SUSPECT,
        extracted_at=datetime.fromisoformat(r["extracted_at"]),
    )


def _row_to_evidence(r: sqlite3.Row) -> Evidence:
    return Evidence(
        evidence_id=r["evidence_id"], url=r["url"], source_id=r["source_id"],
        tier=Tier(r["tier"]), title=r["title"] or "", text=r["text"],
        published_on=date.fromisoformat(r["published_on"]) if r["published_on"] else None,
        captured_at=datetime.fromisoformat(r["captured_at"]),
        language=r["language"] or "es", sha256=r["sha256"], chunk_index=r["chunk_index"],
    )
