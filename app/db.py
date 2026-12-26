import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional
from app.config import DB_PATH

_lock = threading.Lock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    awb TEXT NOT NULL,
                    ndr_id TEXT,
                    brand TEXT,
                    reason_code TEXT,
                    courier_remark TEXT,
                    language TEXT DEFAULT 'en',
                    status TEXT DEFAULT 'open',
                    outcome TEXT,
                    state_json TEXT DEFAULT '{}',
                    human_takeover INTEGER DEFAULT 0,
                    opted_out INTEGER DEFAULT 0,
                    reminder_sent INTEGER DEFAULT 0,
                    tms_api_key TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    text TEXT NOT NULL,
                    masked_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(id)
                );

                CREATE TABLE IF NOT EXISTS timeline_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    awb TEXT NOT NULL,
                    conversation_id TEXT,
                    event_type TEXT NOT NULL,
                    payload_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS idempotency_log (
                    idem_key TEXT PRIMARY KEY,
                    awb TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    status_code INTEGER,
                    response_json TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )
            conn.commit()
        finally:
            conn.close()


def log_timeline(awb: str, event_type: str, payload: dict[str, Any], conversation_id: Optional[str] = None) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO timeline_events (awb, conversation_id, event_type, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (awb, conversation_id, event_type, json.dumps(payload, ensure_ascii=False), utc_now()),
            )
            conn.commit()
        finally:
            conn.close()


def create_conversation(conv: dict[str, Any]) -> None:
    now = utc_now()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO conversations (
                    id, awb, ndr_id, brand, reason_code, courier_remark, language,
                    status, outcome, state_json, human_takeover, opted_out,
                    reminder_sent, tms_api_key, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conv["id"], conv["awb"], conv.get("ndr_id"), conv.get("brand"),
                    conv.get("reason_code"), conv.get("courier_remark"), conv.get("language", "en"),
                    conv.get("status", "open"), conv.get("outcome"),
                    json.dumps(conv.get("state", {}), ensure_ascii=False),
                    int(conv.get("human_takeover", 0)), int(conv.get("opted_out", 0)),
                    int(conv.get("reminder_sent", 0)), conv.get("tms_api_key", ""),
                    now, now,
                ),
            )
            conn.commit()
        finally:
            conn.close()


def get_conversation(conv_id: str) -> Optional[dict[str, Any]]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["state"] = json.loads(d.pop("state_json") or "{}")
        d["human_takeover"] = bool(d["human_takeover"])
        d["opted_out"] = bool(d["opted_out"])
        d["reminder_sent"] = bool(d["reminder_sent"])
        return d
    finally:
        conn.close()


def update_conversation(conv_id: str, **fields: Any) -> None:
    if not fields:
        return
    if "state" in fields:
        fields["state_json"] = json.dumps(fields.pop("state"), ensure_ascii=False)
    for k in ("human_takeover", "opted_out", "reminder_sent"):
        if k in fields:
            fields[k] = int(bool(fields[k]))
    fields["updated_at"] = utc_now()
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [conv_id]
    with _lock:
        conn = get_conn()
        try:
            conn.execute(f"UPDATE conversations SET {cols} WHERE id = ?", vals)
            conn.commit()
        finally:
            conn.close()


def add_message(conv_id: str, sender: str, text: str, masked_text: str) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO messages (conversation_id, sender, text, masked_text, created_at) VALUES (?, ?, ?, ?, ?)",
                (conv_id, sender, text, masked_text, utc_now()),
            )
            conn.commit()
        finally:
            conn.close()


def get_messages(conv_id: str) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT sender, text, masked_text, created_at FROM messages WHERE conversation_id = ? ORDER BY id ASC",
            (conv_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_timeline(awb: str) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT event_type, payload_json, created_at, conversation_id FROM timeline_events WHERE awb = ? ORDER BY id ASC",
            (awb,),
        ).fetchall()
        return [
            {
                "event_type": r["event_type"],
                "payload": json.loads(r["payload_json"] or "{}"),
                "created_at": r["created_at"],
                "conversation_id": r["conversation_id"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def list_conversations(status: Optional[str] = None, brand: Optional[str] = None, reason_code: Optional[str] = None) -> list[dict[str, Any]]:
    query = "SELECT * FROM conversations WHERE 1=1"
    params: list[Any] = []
    if status:
        query += " AND status = ?"
        params.append(status)
    if brand:
        query += " AND brand = ?"
        params.append(brand)
    if reason_code:
        query += " AND reason_code = ?"
        params.append(reason_code)
    query += " ORDER BY updated_at DESC"
    conn = get_conn()
    try:
        rows = conn.execute(query, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["state"] = json.loads(d.pop("state_json") or "{}")
            d["human_takeover"] = bool(d["human_takeover"])
            d["opted_out"] = bool(d["opted_out"])
            d["reminder_sent"] = bool(d["reminder_sent"])
            out.append(d)
        return out
    finally:
        conn.close()