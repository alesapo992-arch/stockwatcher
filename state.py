"""state.py — memoria fra un run e l'altro (SQLite, stdlib).

`report.json` viene sovrascritto a ogni run: non c'e' memoria di ieri, quindi non
si puo' dire "e' cambiato qualcosa". Qui restano gli snapshot, gli eventi emessi
e le proposte dello screener.

Tre tabelle, con lo schema minimo concordato piu' i campi che servono davvero
agli alert (`buy_below` per l'attraversamento, `status` per distinguere una
valutazione da un rifiuto).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parent
DEFAULT_DB = BASE / "state.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker        TEXT    NOT NULL,
    ts            TEXT    NOT NULL,
    price         REAL,
    fair_value    REAL,
    fair_low      REAL,
    fair_high     REAL,
    verdict       TEXT,
    status        TEXT,
    confidence    REAL,
    implied_growth REAL,
    hist_years    INTEGER,
    eps_used      REAL,
    basis         TEXT,
    buy_below     REAL,
    payload_json  TEXT
);
CREATE INDEX IF NOT EXISTS idx_snap_ticker_ts ON snapshots(ticker, ts DESC);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker   TEXT NOT NULL,
    ts       TEXT NOT NULL,
    kind     TEXT NOT NULL,
    detail   TEXT,
    notified INTEGER NOT NULL DEFAULT 0,
    shadow   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);

CREATE TABLE IF NOT EXISTS proposals (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT NOT NULL,
    ticker   TEXT NOT NULL,
    score    REAL,
    lane     TEXT,
    reason   TEXT,
    question TEXT,
    acted    INTEGER NOT NULL DEFAULT 0,   -- l'utente ci ha agito sopra
    shadow   INTEGER NOT NULL DEFAULT 1    -- proposta non operativa (track record)
);
CREATE INDEX IF NOT EXISTS idx_prop_ts ON proposals(ts DESC);
"""


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Apre (o crea) il database e applica lo schema. Idempotente."""
    p = Path(path) if path else DEFAULT_DB
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


# --------------------------------------------------------------------------- #
# snapshot
# --------------------------------------------------------------------------- #
def last_snapshot(conn: sqlite3.Connection, ticker: str) -> dict | None:
    """L'ultimo snapshot del ticker, o None al primo run."""
    row = conn.execute(
        "SELECT * FROM snapshots WHERE ticker = ? ORDER BY ts DESC, id DESC LIMIT 1",
        (ticker.upper(),)).fetchone()
    return dict(row) if row else None


def save_snapshot(conn: sqlite3.Connection, r: dict, ts: str | None = None) -> None:
    """Salva il report come snapshot. Accetta anche i record non valutabili."""
    rng = r.get("fair_range") or [None, None]
    ts = ts or r.get("ts") or ""
    conn.execute(
        """INSERT INTO snapshots
           (ticker, ts, price, fair_value, fair_low, fair_high, verdict, status,
            confidence, implied_growth, hist_years, eps_used, basis, buy_below,
            payload_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (r.get("ticker", "").upper(), ts, r.get("price"), r.get("fair_value"),
         rng[0] if len(rng) > 0 else None, rng[1] if len(rng) > 1 else None,
         r.get("verdict"), r.get("status"), r.get("confidence"),
         r.get("implied_growth_pct"), r.get("hist_years"), r.get("eps_used"),
         r.get("eps_basis"), r.get("buy_below"),
         json.dumps(r, ensure_ascii=False, default=str)))
    conn.commit()


def history(conn: sqlite3.Connection, ticker: str, limit: int = 30) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM snapshots WHERE ticker = ? ORDER BY ts DESC, id DESC LIMIT ?",
        (ticker.upper(), limit)).fetchall()
    return [dict(x) for x in rows]


# --------------------------------------------------------------------------- #
# eventi
# --------------------------------------------------------------------------- #
def add_event(conn: sqlite3.Connection, ticker: str, ts: str, kind: str,
              detail: str, shadow: bool = False) -> int:
    cur = conn.execute(
        "INSERT INTO events (ticker, ts, kind, detail, notified, shadow) "
        "VALUES (?,?,?,?,0,?)",
        (ticker.upper(), ts, kind, detail, 1 if shadow else 0))
    conn.commit()
    return int(cur.lastrowid)


def pending_events(conn: sqlite3.Connection, since_ts: str | None = None) -> list[dict]:
    """Eventi non ancora notificati (o tutti da un certo istante)."""
    if since_ts:
        rows = conn.execute(
            "SELECT * FROM events WHERE ts >= ? ORDER BY id", (since_ts,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM events WHERE notified = 0 ORDER BY id").fetchall()
    return [dict(x) for x in rows]


def mark_notified(conn: sqlite3.Connection, ids: list[int]) -> None:
    if not ids:
        return
    conn.executemany("UPDATE events SET notified = 1 WHERE id = ?",
                     [(i,) for i in ids])
    conn.commit()


def recent_events(conn: sqlite3.Connection, limit: int = 40) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(x) for x in rows]


# --------------------------------------------------------------------------- #
# proposte (screener)
# --------------------------------------------------------------------------- #
def add_proposal(conn: sqlite3.Connection, ts: str, ticker: str, score: float,
                 lane: str, reason: str, question: str, acted: bool = False,
                 shadow: bool = True) -> None:
    conn.execute(
        "INSERT INTO proposals (ts, ticker, score, lane, reason, question, acted, "
        "shadow) VALUES (?,?,?,?,?,?,?,?)",
        (ts, ticker.upper(), score, lane, reason, question,
         1 if acted else 0, 1 if shadow else 0))
    conn.commit()


def proposals(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM proposals ORDER BY ts DESC, id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(x) for x in rows]