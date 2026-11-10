from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .config import MAX_STORED_MATCHES, cutoff_ts, now_ts


class Store:
    """Only whitelisted match facts persist. No PUUIDs, player names, keys, or raw responses."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "matches.sqlite3"
        with self.connect() as db:
            db.executescript(f"""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS matches (
                    match_id TEXT PRIMARY KEY, started_at INTEGER NOT NULL,
                    patch TEXT NOT NULL, region TEXT NOT NULL, queue INTEGER NOT NULL,
                    blue_win INTEGER NOT NULL, payload TEXT NOT NULL, inserted_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS matches_window ON matches(region, queue, started_at);
                CREATE TABLE IF NOT EXISTS downloads (
                    match_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'pending', reason TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS matches_retention_order ON matches(started_at, match_id);
                CREATE TABLE IF NOT EXISTS match_count (id INTEGER PRIMARY KEY CHECK(id=1), total INTEGER NOT NULL);
                INSERT INTO match_count SELECT 1, (SELECT COUNT(*) FROM matches)
                WHERE NOT EXISTS (SELECT 1 FROM match_count);
                CREATE TRIGGER IF NOT EXISTS matches_after_delete AFTER DELETE ON matches BEGIN
                    UPDATE match_count SET total=total-1 WHERE id=1;
                END;
                CREATE TRIGGER IF NOT EXISTS matches_after_insert AFTER INSERT ON matches BEGIN
                    UPDATE match_count SET total=total+1 WHERE id=1;
                    DELETE FROM matches WHERE match_id IN (
                        SELECT match_id FROM matches ORDER BY started_at, match_id
                        LIMIT (SELECT MAX(total-{MAX_STORED_MATCHES}, 0) FROM match_count WHERE id=1)
                    );
                END;
                DELETE FROM matches WHERE match_id IN (
                    SELECT match_id FROM matches ORDER BY started_at, match_id
                    LIMIT (SELECT MAX(total-{MAX_STORED_MATCHES}, 0) FROM match_count WHERE id=1)
                );
                COMMIT;
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                yield db
        finally:
            db.close()

    def insert(self, match: dict) -> bool:
        with self.connect() as db:
            cursor = db.execute("INSERT OR IGNORE INTO matches VALUES (?,?,?,?,?,?,?,?)", (
                match["match_id"], match["started_at"], match["patch"], match["region"], match["queue"],
                int(match["blue_win"]), json.dumps(match, separators=(",", ":")), now_ts(),
            ))
            return cursor.rowcount == 1

    def recent(self, region=None, queue=None, patches=None, limit=None):
        query = "SELECT payload FROM matches WHERE started_at>=? AND started_at<=?"
        args = [cutoff_ts(), now_ts()]
        if region:
            query += " AND region=?"
            args.append(region)
        if queue:
            query += " AND queue=?"
            args.append(queue)
        if patches:
            query += " AND patch IN (" + ",".join("?" for _ in patches) + ")"
            args.extend(patches)
        query += " ORDER BY started_at, match_id"
        if limit:
            query += " LIMIT ?"
            args.append(limit)
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute(query, args)]

    def stats(self, region=None, queue=None, patches=None):
        cutoff = cutoff_ts()
        training_cutoff = cutoff + 86400
        clause = "started_at>=? AND started_at<=?"
        args = [cutoff, now_ts()]
        if region:
            clause += " AND region=?"
            args.append(region)
        if queue:
            clause += " AND queue=?"
            args.append(queue)
        if patches:
            clause += " AND patch IN (" + ",".join("?" for _ in patches) + ")"
            args.extend(patches)
        with self.connect() as db:
            stored = db.execute("SELECT total FROM match_count WHERE id=1").fetchone()[0]
            pending = db.execute("SELECT COUNT(*) FROM downloads WHERE status='pending'").fetchone()[0]
            count, oldest, newest, trainable = db.execute(
                "SELECT COUNT(*),MIN(started_at),MAX(started_at),"
                "COALESCE(SUM(CASE WHEN started_at>=? THEN 1 ELSE 0 END),0) "
                "FROM matches WHERE " + clause, [training_cutoff] + args
            ).fetchone()
            patch_counts = dict(db.execute("SELECT patch,COUNT(*) FROM matches WHERE " + clause + " GROUP BY patch", args))
        return {
            "matches": count, "stored_total": stored,
            "outside_filter_or_expired": stored - count,
            "patches": patch_counts,
            "oldest": oldest, "newest": newest,
            "training_matches": trainable, "training_window_days": 29,
            "training_cutoff": training_cutoff, "aging_matches": count - trainable,
            "last_refresh": self.get_meta("last_refresh"), "pending_downloads": pending,
            "window_days": 30, "cutoff": cutoff,
        }

    def set_meta(self, key, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json.dumps(value)))

    def get_meta(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def enqueue(self, ids):
        with self.connect() as db:
            db.executemany("INSERT OR IGNORE INTO downloads(match_id) VALUES (?)", ((i,) for i in ids))

    def pending(self, region, limit=100):
        with self.connect() as db:
            return [r[0] for r in db.execute(
                "SELECT match_id FROM downloads WHERE status='pending' AND match_id LIKE ? LIMIT ?",
                (region + "_%", limit),
            )]

    def downloaded(self, match_id, status="done", reason=""):
        with self.connect() as db:
            db.execute("UPDATE downloads SET status=?,reason=? WHERE match_id=?", (status, reason, match_id))
