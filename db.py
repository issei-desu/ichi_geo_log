import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

JST = timezone(timedelta(hours=9))
DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "geo_log.db")


def get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or os.environ.get("GEO_DB_PATH", DEFAULT_DB_PATH)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Optional[str] = None) -> None:
    with closing(get_connection(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS locations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL DEFAULT 'default',
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                accuracy REAL,
                altitude REAL,
                battery INTEGER,
                source TEXT NOT NULL DEFAULT 'api',
                recorded_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_locations_recorded_at
            ON locations (recorded_at DESC, id DESC)
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_locations_device_id
            ON locations (device_id, recorded_at DESC)
            """
        )
        conn.commit()


def save_location(
    latitude: float,
    longitude: float,
    device_id: str = "default",
    accuracy: Optional[float] = None,
    altitude: Optional[float] = None,
    battery: Optional[int] = None,
    source: str = "api",
    timestamp: Optional[int] = None,
    db_path: Optional[str] = None,
) -> int:
    now_jst = datetime.now(JST).isoformat(timespec="seconds")
    if timestamp is not None:
        recorded_dt = datetime.fromtimestamp(timestamp, tz=JST)
        recorded_at = recorded_dt.isoformat(timespec="seconds")
    else:
        recorded_at = now_jst

    with closing(get_connection(db_path)) as conn:
        cursor = conn.execute(
            """
            INSERT INTO locations (
                device_id, latitude, longitude, accuracy, altitude, battery, source, recorded_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                device_id,
                float(latitude),
                float(longitude),
                float(accuracy) if accuracy is not None else None,
                float(altitude) if altitude is not None else None,
                int(battery) if battery is not None else None,
                source,
                recorded_at,
                now_jst,
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def get_latest_location(
    device_id: Optional[str] = None, db_path: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    with closing(get_connection(db_path)) as conn:
        if device_id:
            row = conn.execute(
                """
                SELECT * FROM locations
                WHERE device_id = ?
                ORDER BY recorded_at DESC, id DESC
                LIMIT 1
                """,
                (device_id,),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT * FROM locations
                ORDER BY recorded_at DESC, id DESC
                LIMIT 1
                """
            ).fetchone()
        return dict(row) if row else None


def get_location_history(
    limit: int = 5, device_id: Optional[str] = None, db_path: Optional[str] = None
) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 20))
    with closing(get_connection(db_path)) as conn:
        if device_id:
            rows = conn.execute(
                """
                SELECT * FROM locations
                WHERE device_id = ?
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (device_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM locations
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_locations_for_export(
    days: Optional[int] = None,
    limit: int = 50000,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 200000))
    with closing(get_connection(db_path)) as conn:
        if days is not None and int(days) > 0:
            cutoff = (datetime.now(JST) - timedelta(days=int(days))).isoformat(timespec="seconds")
            rows = conn.execute(
                """
                SELECT id, device_id, latitude, longitude, accuracy, altitude, battery, source, recorded_at
                FROM locations
                WHERE recorded_at >= ?
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (cutoff, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, device_id, latitude, longitude, accuracy, altitude, battery, source, recorded_at
                FROM locations
                ORDER BY recorded_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_stats(db_path: Optional[str] = None) -> Dict[str, Any]:
    with closing(get_connection(db_path)) as conn:
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM locations").fetchone()
        total = total_row["cnt"] if total_row else 0
        latest = get_latest_location(db_path=db_path)
        devices = conn.execute(
            """
            SELECT device_id, COUNT(*) AS count, MAX(recorded_at) AS last_seen
            FROM locations
            GROUP BY device_id
            ORDER BY last_seen DESC
            """
        ).fetchall()
        return {
            "total_records": total,
            "latest": latest,
            "devices": [dict(d) for d in devices],
        }
