from __future__ import annotations
import sqlite3
import datetime
from pathlib import Path
from src.models import Listing

DB_PATH = Path("listings_cache.db")


class ListingCache:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS listings (
                    id TEXT PRIMARY KEY,
                    source TEXT,
                    data TEXT,
                    scraped_at TEXT
                )
            """)
            conn.commit()

    def get(self, listing_id: str, max_age_hours: int = 24) -> Listing | None:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT data, scraped_at FROM listings WHERE id = ?",
                (listing_id,)
            ).fetchone()

        if not row:
            return None

        age = datetime.datetime.now() - datetime.datetime.fromisoformat(row[1])
        if age.total_seconds() > max_age_hours * 3600:
            return None

        return Listing.model_validate_json(row[0])

    def put(self, listing: Listing):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO listings (id, source, data, scraped_at) VALUES (?, ?, ?, ?)",
                (listing.id, listing.source, listing.model_dump_json(),
                 listing.scraped_at.isoformat())
            )
            conn.commit()

    def get_all_fresh(self, max_age_hours: int = 24) -> list[Listing]:
        cutoff = (datetime.datetime.now() - datetime.timedelta(hours=max_age_hours)).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT data FROM listings WHERE scraped_at > ? AND data LIKE '%final_score%'",
                (cutoff,)
            ).fetchall()
        return [Listing.model_validate_json(r[0]) for r in rows]

    def count(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]

    def clear(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM listings")
            conn.commit()
