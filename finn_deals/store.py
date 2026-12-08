"""SQLite-lager for annonser og prishistorikk."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .finn import Listing

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
  id TEXT PRIMARY KEY,
  search TEXT NOT NULL,
  title TEXT,
  price INTEGER,
  url TEXT,
  image TEXT,
  location TEXT,
  published INTEGER,
  first_seen INTEGER NOT NULL,
  defect INTEGER DEFAULT 0,
  analysis TEXT,
  notified INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_search_seen ON listings(search, first_seen);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.executescript(SCHEMA)

    def known(self, listing_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM listings WHERE id=?", (listing_id,)).fetchone() is not None

    def add(self, l: Listing, defect: bool) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO listings(id,search,title,price,url,image,location,published,first_seen,defect)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (l.id, l.search, l.title, l.price, l.url, l.image, l.location, l.published, int(time.time()), int(defect)),
        )

    def prices(self, search: str, days: int) -> list[int]:
        since = int(time.time()) - days * 86400
        rows = self.db.execute(
            "SELECT price FROM listings WHERE search=? AND first_seen>=? AND defect=0 AND price IS NOT NULL AND price>0",
            (search, since),
        ).fetchall()
        return [r[0] for r in rows]

    def count(self, search: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM listings WHERE search=?", (search,)).fetchone()[0]

    # notified: 0 = ikke varslet, 1 = push sendt, 2 = venter på daglig oppsummering, 3 = med i oppsummering
    def save_analysis(self, listing_id: str, analysis: dict, notified: int) -> None:
        self.db.execute("UPDATE listings SET analysis=?, notified=? WHERE id=?",
                        (json.dumps(analysis, ensure_ascii=False), int(notified), listing_id))

    def pending_digest(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT id,title,price,url,analysis FROM listings WHERE notified=2 ORDER BY first_seen").fetchall()
        items = [{"id": r[0], "title": r[1], "price": r[2], "url": r[3], "analysis": json.loads(r[4] or "{}")}
                 for r in rows]
        return sorted(items, key=lambda i: -(i["analysis"].get("deal_score") or 0))

    def mark_digested(self, ids: list[str]) -> None:
        self.db.executemany("UPDATE listings SET notified=3 WHERE id=?", [(i,) for i in ids])

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, value))

    def prune(self, days: int) -> None:
        self.db.execute("DELETE FROM listings WHERE first_seen < ?", (int(time.time()) - days * 86400,))

    def commit(self) -> None:
        self.db.commit()
