"""Local persistence for the five most recent attendance comparisons."""

from __future__ import annotations

from datetime import datetime, timezone
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading


DATA_DIR = Path(__file__).parent / "data"
DATABASE = DATA_DIR / "history.sqlite3"
KEEP_RUNS = 5
_write_lock = threading.Lock()


def _connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE, timeout=15)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def _connection():
    connection = _connect()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_history():
    with _connection() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS comparison_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                saved_at TEXT NOT NULL,
                division TEXT NOT NULL,
                ek_name TEXT NOT NULL,
                saviour_name TEXT NOT NULL,
                ek_report BLOB NOT NULL,
                saviour_report BLOB NOT NULL,
                comparison_json TEXT NOT NULL,
                created_by TEXT NOT NULL DEFAULT 'legacy'
            )
        """)
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(comparison_runs)")}
        if "created_by" not in columns:
            connection.execute("ALTER TABLE comparison_runs ADD COLUMN created_by TEXT NOT NULL DEFAULT 'legacy'")


def save_comparison(division, ek_name, ek_report, saviour_name, saviour_report, comparison, created_by):
    saved_at = datetime.now(timezone.utc).isoformat()
    with _write_lock, _connection() as connection:
        cursor = connection.execute(
            """INSERT INTO comparison_runs
               (saved_at, division, ek_name, saviour_name, ek_report, saviour_report, comparison_json, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (saved_at, division, ek_name, saviour_name, ek_report, saviour_report, json.dumps(comparison, ensure_ascii=False), created_by),
        )
        run_id = cursor.lastrowid
        connection.execute(
            "DELETE FROM comparison_runs WHERE id NOT IN (SELECT id FROM comparison_runs ORDER BY id DESC LIMIT ?)",
            (KEEP_RUNS,),
        )
    return run_id, saved_at


def list_comparisons():
    with _connection() as connection:
        rows = connection.execute(
            """SELECT id, saved_at, division, ek_name, saviour_name, comparison_json, created_by
               FROM comparison_runs ORDER BY id DESC LIMIT ?""",
            (KEEP_RUNS,),
        ).fetchall()
    result = []
    for row in rows:
        comparison = json.loads(row["comparison_json"])
        result.append({
            "id": row["id"],
            "savedAt": row["saved_at"],
            "division": row["division"],
            "ekName": row["ek_name"],
            "saviourName": row["saviour_name"],
            "createdBy": row["created_by"],
            "summary": comparison.get("summary", {}),
        })
    return result


def get_comparison(run_id):
    with _connection() as connection:
        row = connection.execute(
            """SELECT id, saved_at, division, ek_name, saviour_name, comparison_json, created_by
               FROM comparison_runs WHERE id = ?""",
            (run_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "savedAt": row["saved_at"],
        "division": row["division"],
        "ekName": row["ek_name"],
        "saviourName": row["saviour_name"],
        "createdBy": row["created_by"],
        "comparison": json.loads(row["comparison_json"]),
    }


def get_report(run_id, report_key):
    column = "ek_report" if report_key == "ek_hr" else "saviour_report" if report_key == "saviour" else None
    filename_column = "ek_name" if report_key == "ek_hr" else "saviour_name" if report_key == "saviour" else None
    if column is None:
        return None
    with _connection() as connection:
        row = connection.execute(
            f"SELECT {column}, {filename_column} FROM comparison_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
    if row is None:
        return None
    return row[filename_column], bytes(row[column])
