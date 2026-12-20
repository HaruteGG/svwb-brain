"""SQLite + FTS5 persistence layer for svwb-brain."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .config import DB_PATH


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS card_sets (
    set_id INTEGER PRIMARY KEY,
    name_ja TEXT NOT NULL DEFAULT '',
    name_cht TEXT NOT NULL DEFAULT '',
    name_en TEXT NOT NULL DEFAULT '',
    is_rotation INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    card_id INTEGER PRIMARY KEY,
    base_card_id INTEGER NOT NULL,
    card_set_id INTEGER NOT NULL,
    class_id INTEGER NOT NULL,
    class_ja TEXT NOT NULL DEFAULT '',
    class_cht TEXT NOT NULL DEFAULT '',
    class_en TEXT NOT NULL DEFAULT '',
    card_type INTEGER NOT NULL,
    rarity INTEGER NOT NULL,
    cost INTEGER NOT NULL,
    atk INTEGER NOT NULL DEFAULT 0,
    life INTEGER NOT NULL DEFAULT 0,
    tribes_json TEXT NOT NULL DEFAULT '[]',
    name_ja TEXT NOT NULL DEFAULT '',
    name_cht TEXT NOT NULL DEFAULT '',
    name_en TEXT NOT NULL DEFAULT '',
    skill_ja TEXT NOT NULL DEFAULT '',
    skill_cht TEXT NOT NULL DEFAULT '',
    skill_en TEXT NOT NULL DEFAULT '',
    evo_skill_ja TEXT NOT NULL DEFAULT '',
    evo_skill_cht TEXT NOT NULL DEFAULT '',
    evo_skill_en TEXT NOT NULL DEFAULT '',
    is_token INTEGER NOT NULL DEFAULT 0,
    is_rotation INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts USING fts5(
    card_id UNINDEXED,
    name_cht,
    name_ja,
    name_en,
    skill_cht,
    skill_ja,
    skill_en,
    class_cht,
    class_ja,
    tribes_text
);

CREATE TABLE IF NOT EXISTS card_diffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER NOT NULL,
    card_set_id INTEGER NOT NULL,
    change_type TEXT NOT NULL, -- 'NEW', 'MODIFIED'
    name_cht TEXT NOT NULL DEFAULT '',
    name_ja TEXT NOT NULL DEFAULT '',
    diff_json TEXT NOT NULL,
    detected_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,          -- 'gamewith_tier', 'gamewith_usage', 'gamewith_wgp_day1', 'gamewith_wgp_gf', 'game8_tier', 'sv_wins_agg'
    format TEXT NOT NULL DEFAULT 'rotation',
    archetype_ja TEXT NOT NULL,
    archetype_cht TEXT NOT NULL,
    class_id INTEGER NOT NULL DEFAULT 0,
    tier TEXT NOT NULL DEFAULT '',
    tier_score REAL NOT NULL DEFAULT 0.0,
    usage_pct REAL,
    rating REAL,
    sample_count INTEGER,
    summary TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS win_streaks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL DEFAULT 'shadowverse_wins',
    streak_count INTEGER NOT NULL,
    player_name TEXT NOT NULL DEFAULT '',
    archetype_ja TEXT NOT NULL DEFAULT '',
    archetype_cht TEXT NOT NULL DEFAULT '',
    class_id INTEGER NOT NULL DEFAULT 0,
    rank_info TEXT NOT NULL DEFAULT '',
    posted_at TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,          -- 'svlabo', 'note'
    title TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    published_at TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS matchup_matrix (
    archetype_a TEXT NOT NULL,
    archetype_b TEXT NOT NULL,
    win_rate REAL NOT NULL,        -- Probability A beats B (0.0 to 1.0)
    sample_size INTEGER NOT NULL DEFAULT 30,
    source TEXT NOT NULL DEFAULT 'meta_prior',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (archetype_a, archetype_b)
);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    items_count INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    ran_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_conn(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path = DB_PATH) -> Path:
    conn = get_conn(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def rebuild_cards_fts(conn: sqlite3.Connection) -> int:
    conn.execute("DELETE FROM cards_fts;")
    rows = conn.execute(
        """
        SELECT card_id, name_cht, name_ja, name_en,
               skill_cht, skill_ja, skill_en,
               class_cht, class_ja, tribes_json
        FROM cards
        """
    ).fetchall()
    batch = []
    for r in rows:
        tribes = " ".join(json.loads(r["tribes_json"] or "[]"))
        batch.append(
            (
                r["card_id"],
                r["name_cht"],
                r["name_ja"],
                r["name_en"],
                r["skill_cht"],
                r["skill_ja"],
                r["skill_en"],
                r["class_cht"],
                r["class_ja"],
                tribes,
            )
        )
    conn.executemany(
        """
        INSERT INTO cards_fts (
            card_id, name_cht, name_ja, name_en,
            skill_cht, skill_ja, skill_en,
            class_cht, class_ja, tribes_text
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        batch,
    )
    return len(batch)


def search_cards(
    query: str = "",
    *,
    class_id: Optional[int] = None,
    cost: Optional[int] = None,
    rarity: Optional[int] = None,
    set_id: Optional[int] = None,
    rotation_only: bool = False,
    exclude_tokens: bool = True,
    limit: int = 25,
    db_path: Path = DB_PATH,
) -> List[Dict[str, Any]]:
    conn = get_conn(db_path)
    try:
        clauses: List[str] = []
        params: List[Any] = []

        if class_id is not None:
            clauses.append("c.class_id = ?")
            params.append(class_id)
        if cost is not None:
            clauses.append("c.cost = ?")
            params.append(cost)
        if rarity is not None:
            clauses.append("c.rarity = ?")
            params.append(rarity)
        if set_id is not None:
            clauses.append("c.card_set_id = ?")
            params.append(set_id)
        if rotation_only:
            clauses.append("c.is_rotation = 1")
        if exclude_tokens:
            clauses.append("c.is_token = 0")

        where_sql = (" AND ".join(clauses)) if clauses else "1=1"
        q = query.strip()
        if q:
            like_pat = f"%{q}%"
            sql = f"""
                SELECT c.*, s.name_cht AS set_name_cht, s.name_ja AS set_name_ja
                FROM cards c
                LEFT JOIN card_sets s ON c.card_set_id = s.set_id
                WHERE ({where_sql})
                  AND (
                      c.name_cht LIKE ? OR c.name_ja LIKE ? OR c.name_en LIKE ?
                      OR c.skill_cht LIKE ? OR c.skill_ja LIKE ? OR c.skill_en LIKE ?
                      OR c.tribes_json LIKE ?
                      OR CAST(c.card_id AS TEXT) = ?
                  )
                ORDER BY c.card_set_id DESC, c.cost ASC, c.rarity DESC, c.card_id ASC
                LIMIT ?
            """
            params.extend([like_pat] * 7 + [q, limit])
        else:
            sql = f"""
                SELECT c.*, s.name_cht AS set_name_cht, s.name_ja AS set_name_ja
                FROM cards c
                LEFT JOIN card_sets s ON c.card_set_id = s.set_id
                WHERE {where_sql}
                ORDER BY c.card_set_id DESC, c.cost ASC, c.rarity DESC, c.card_id ASC
                LIMIT ?
            """
            params.append(limit)

        rows = conn.execute(sql, params).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["tribes"] = json.loads(item.pop("tribes_json", "[]"))
            result.append(item)
        return result
    finally:
        conn.close()


def log_sync(
    conn: sqlite3.Connection,
    source: str,
    status: str,
    items_count: int,
    message: str = "",
) -> None:
    conn.execute(
        "INSERT INTO sync_log (source, status, items_count, message, ran_at) VALUES (?, ?, ?, ?, ?)",
        (source, status, items_count, message, now_iso()),
    )


def get_db_stats(db_path: Path = DB_PATH) -> Dict[str, Any]:
    conn = get_conn(db_path)
    try:
        stats: Dict[str, Any] = {}
        for tbl in ["card_sets", "cards", "card_diffs", "meta_entries", "win_streaks", "articles", "matchup_matrix"]:
            stats[tbl] = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        stats["rotation_cards"] = conn.execute(
            "SELECT COUNT(*) FROM cards WHERE is_rotation = 1 AND is_token = 0"
        ).fetchone()[0]
        stats["latest_set"] = dict(
            conn.execute("SELECT * FROM card_sets ORDER BY set_id DESC LIMIT 1").fetchone() or {}
        )
        stats["recent_syncs"] = [
            dict(r)
            for r in conn.execute(
                "SELECT source, status, items_count, message, ran_at FROM sync_log ORDER BY id DESC LIMIT 10"
            ).fetchall()
        ]
        return stats
    finally:
        conn.close()
