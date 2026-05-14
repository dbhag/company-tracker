import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).parent.parent / "companies.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL,
    website             TEXT,
    description         TEXT,
    funding_amount_usd  REAL,
    round_type          TEXT,
    funding_date        TEXT,
    headcount_min       INTEGER,
    headcount_max       INTEGER,
    is_ai_native        INTEGER DEFAULT 0,
    ai_confidence       REAL DEFAULT 0.0,
    crunchbase_slug     TEXT,
    source_url          TEXT,
    investors           TEXT,
    location            TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    UNIQUE(name, funding_date)
);
CREATE INDEX IF NOT EXISTS idx_funding_date ON companies(funding_date);
CREATE INDEX IF NOT EXISTS idx_is_ai_native ON companies(is_ai_native);
"""


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def upsert_company(data: dict) -> tuple[int, bool]:
    # Strip internal pipeline fields (prefixed with _) that have no DB column.
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    """Insert or update a company. Returns (id, was_inserted)."""
    now = datetime.now(timezone.utc).isoformat()
    data = {**data, "updated_at": now}
    if "created_at" not in data:
        data["created_at"] = now

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM companies WHERE name = ? AND funding_date = ?",
            (data.get("name"), data.get("funding_date")),
        ).fetchone()

        if existing:
            fields = [k for k in data if k not in ("name", "funding_date", "created_at")]
            set_clause = ", ".join(f"{f} = ?" for f in fields)
            conn.execute(
                f"UPDATE companies SET {set_clause} WHERE id = ?",
                [data[f] for f in fields] + [existing["id"]],
            )
            return existing["id"], False
        else:
            cols = list(data.keys())
            placeholders = ", ".join("?" * len(cols))
            conn.execute(
                f"INSERT INTO companies ({', '.join(cols)}) VALUES ({placeholders})",
                [data[c] for c in cols],
            )
            row = conn.execute(
                "SELECT last_insert_rowid() as id"
            ).fetchone()
            return row["id"], True


def query_companies(
    min_amount: float = 0,
    min_headcount: int = 0,
    ai_only: bool = False,
    days_back: int = 90,
    search: str = "",
) -> list[dict[str, Any]]:
    cutoff = datetime.now(timezone.utc).date()
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).date().isoformat()

    clauses = ["funding_date >= ?", "funding_amount_usd >= ?"]
    params: list[Any] = [cutoff, min_amount]

    if min_headcount > 0:
        clauses.append("(headcount_max >= ? OR headcount_min >= ?)")
        params += [min_headcount, min_headcount]

    if ai_only:
        clauses.append("is_ai_native = 1")

    if search:
        clauses.append("(name LIKE ? OR description LIKE ?)")
        params += [f"%{search}%", f"%{search}%"]

    where = " AND ".join(clauses)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM companies WHERE {where} ORDER BY funding_date DESC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def get_stats() -> dict[str, Any]:
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) as n FROM companies").fetchone()["n"]
        ai_count = conn.execute(
            "SELECT COUNT(*) as n FROM companies WHERE is_ai_native = 1"
        ).fetchone()["n"]
        by_round = conn.execute(
            "SELECT round_type, COUNT(*) as n FROM companies GROUP BY round_type ORDER BY n DESC"
        ).fetchall()
        by_month = conn.execute(
            "SELECT substr(funding_date,1,7) as month, COUNT(*) as n "
            "FROM companies GROUP BY month ORDER BY month DESC LIMIT 6"
        ).fetchall()
    return {
        "total": total,
        "ai_native": ai_count,
        "by_round": [dict(r) for r in by_round],
        "by_month": [dict(r) for r in by_month],
    }
