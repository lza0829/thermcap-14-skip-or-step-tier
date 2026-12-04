from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(r["name"] == column for r in conn.execute(f"PRAGMA table_info({table})").fetchall())


def ensure_columns(conn: sqlite3.Connection) -> None:
    """对早期快照库做幂等加列；新库的建表语句已含这些列。"""
    additions = [
        ("rules", "read_only_celsius", "REAL"),
        ("rules", "stop_write_celsius", "REAL"),
        ("inflight", "round_id", "INTEGER"),
        ("inflight", "bag", "TEXT NOT NULL DEFAULT ''"),
    ]
    for table, column, decl in additions:
        if not _has_column(conn, table, column):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    # 显式只读阈/停写阈缺省时，沿用快照代码里的 up+5 / up+15 派生口径
    if _has_column(conn, "rules", "read_only_celsius"):
        conn.execute(
            "UPDATE rules SET read_only_celsius = up_celsius + 5 "
            "WHERE read_only_celsius IS NULL"
        )
    if _has_column(conn, "rules", "stop_write_celsius"):
        conn.execute(
            "UPDATE rules SET stop_write_celsius = up_celsius + 15 "
            "WHERE stop_write_celsius IS NULL"
        )


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        '''
        CREATE TABLE IF NOT EXISTS boards (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          active TEXT NOT NULL DEFAULT '否'
        );
        CREATE TABLE IF NOT EXISTS probes (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          name TEXT NOT NULL,
          celsius REAL NOT NULL,
          alive TEXT NOT NULL DEFAULT '是',
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tier_state (
          board_id INTEGER PRIMARY KEY,
          tier TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tier_history (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          tier TEXT NOT NULL,
          from_tier TEXT NOT NULL,
          change_type TEXT NOT NULL,
          reason TEXT NOT NULL DEFAULT '',
          round_id INTEGER,
          bag TEXT NOT NULL DEFAULT '',
          doctrine TEXT NOT NULL DEFAULT '',
          dwell_sec REAL NOT NULL DEFAULT 0,
          celsius REAL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS budget (
          board_id INTEGER PRIMARY KEY,
          points_left INTEGER NOT NULL,
          points_cap INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cool_state (
          board_id INTEGER PRIMARY KEY,
          remain_sec INTEGER NOT NULL,
          forced TEXT NOT NULL DEFAULT '否',
          fan TEXT NOT NULL DEFAULT '怠速'
        );
        CREATE TABLE IF NOT EXISTS rules (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          up_celsius REAL NOT NULL,
          down_celsius REAL NOT NULL,
          cool_seconds INTEGER NOT NULL,
          write_cost INTEGER NOT NULL,
          frozen TEXT NOT NULL DEFAULT '否',
          read_only_celsius REAL,
          stop_write_celsius REAL
        );
        CREATE TABLE IF NOT EXISTS write_log (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          payload TEXT NOT NULL,
          result TEXT NOT NULL,
          tier_seen TEXT NOT NULL,
          budget_after INTEGER,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS load_log (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          action TEXT NOT NULL,
          delta_c REAL NOT NULL,
          result TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inflight (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          payload TEXT NOT NULL,
          state TEXT NOT NULL,
          tier_at_start TEXT NOT NULL,
          at TEXT NOT NULL,
          round_id INTEGER,
          bag TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          kind TEXT NOT NULL,
          detail TEXT NOT NULL DEFAULT '',
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS verify_proj (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          kind TEXT NOT NULL,
          projection TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS store_kv (
          board_id INTEGER NOT NULL,
          key TEXT NOT NULL,
          value TEXT NOT NULL,
          PRIMARY KEY(board_id, key)
        );
        CREATE TABLE IF NOT EXISTS cross_rounds (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          bag TEXT NOT NULL DEFAULT '主袋',
          fixture TEXT NOT NULL DEFAULT '',
          账类 TEXT NOT NULL DEFAULT '升温跳档',
          doctrine TEXT NOT NULL DEFAULT 'skip',
          轮次序号 INTEGER NOT NULL DEFAULT 1,
          升前档名 TEXT NOT NULL,
          最终档名 TEXT NOT NULL DEFAULT '',
          序列 TEXT NOT NULL DEFAULT '[]',
          中间降频有无 TEXT NOT NULL DEFAULT '无',
          改档行数 INTEGER NOT NULL DEFAULT 0,
          温前 REAL NOT NULL DEFAULT 0,
          温后 REAL NOT NULL DEFAULT 0,
          温差 REAL NOT NULL DEFAULT 0,
          阈拓印 TEXT NOT NULL DEFAULT '{}',
          副芯壳温差 REAL NOT NULL DEFAULT 0,
          卯载荷 TEXT NOT NULL DEFAULT '',
          卯结果 TEXT NOT NULL DEFAULT '',
          卯成败 TEXT NOT NULL DEFAULT '',
          状态 TEXT NOT NULL DEFAULT '进行中',
          备注 TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stair_state (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          round_id INTEGER NOT NULL,
          bag TEXT NOT NULL DEFAULT '',
          from_tier TEXT NOT NULL,
          target_tier TEXT NOT NULL,
          step_tier TEXT NOT NULL,
          dwell_required REAL NOT NULL DEFAULT 8,
          dwell_done REAL NOT NULL DEFAULT 0,
          status TEXT NOT NULL DEFAULT '停留中',
          steps TEXT NOT NULL DEFAULT '[]',
          updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tier_history_round ON tier_history(round_id);
        CREATE INDEX IF NOT EXISTS idx_cross_rounds_board_bag ON cross_rounds(board_id, bag);
        CREATE INDEX IF NOT EXISTS idx_events_board ON events(board_id, id);
        '''
        )
    conn.commit()
    ensure_columns(conn)
