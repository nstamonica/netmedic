from datetime import datetime, timezone
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "incidents.db"


def connect():
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fingerprint TEXT NOT NULL,
                alertname TEXT NOT NULL,
                site TEXT,
                started_at TEXT NOT NULL,
                resolved_at TEXT,
                status TEXT NOT NULL,
                diagnosis TEXT,
                diagnosed_at TEXT,
                UNIQUE (fingerprint, started_at)
            )
        """)


def open_incident(alert):
    """Save a new incident. Returns its id, or None if it already exists."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO incidents (fingerprint, alertname, site, started_at, status) "
            "VALUES (?, ?, ?, ?, 'open')",
            (alert["fingerprint"], alert["labels"]["alertname"],
             alert["labels"].get("site"), alert["startsAt"]),
        )
        return cur.lastrowid if cur.rowcount else None


def resolve_incident(alert):
    with connect() as conn:
        conn.execute(
            "UPDATE incidents SET status='resolved', resolved_at=? "
            "WHERE fingerprint=? AND started_at=? AND status='open'",
            (alert["endsAt"], alert["fingerprint"], alert["startsAt"]),
        )

def set_diagnosis(incident_id, diagnosis):
    with connect() as conn:
        conn.execute(
            "UPDATE incidents SET diagnosis=?, diagnosed_at=? WHERE id=?",
            (diagnosis, datetime.now(timezone.utc).isoformat(), incident_id),
        )