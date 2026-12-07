"""SQLite persistence for Dual-SIM SMS history, forwarding rules, and delivery logs."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator


def to_local_iso(ts: str) -> str:
    """Convert any ISO-8601 timestamp string into the phone's local system timezone."""
    raw = (ts or "").strip()
    if not raw:
        return datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is not None:
            return dt.astimezone().isoformat(timespec="seconds")
        return dt.replace(tzinfo=datetime.now().astimezone().tzinfo).isoformat(timespec="seconds")
    except ValueError:
        return raw


class DashboardDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._tx() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sms_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT UNIQUE,
                    source TEXT DEFAULT 'qmi',
                    mm_path TEXT DEFAULT '',
                    storage_type INTEGER DEFAULT -1,
                    storage_index INTEGER DEFAULT -1,
                    storage_indices TEXT DEFAULT '',
                    segment_digests TEXT DEFAULT '',
                    direction TEXT NOT NULL,
                    slot INTEGER DEFAULT 1,
                    number TEXT NOT NULL,
                    text TEXT NOT NULL,
                    sms_timestamp TEXT DEFAULT '',
                    state TEXT DEFAULT '',
                    forwarded INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS forward_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    channel TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    filter_slot INTEGER DEFAULT 0,
                    filter_sender TEXT DEFAULT '',
                    filter_keyword TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS forward_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sms_id INTEGER,
                    rule_id INTEGER,
                    rule_name TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS deleted_sms_keys (
                    dedup_key TEXT PRIMARY KEY,
                    deleted_at INTEGER NOT NULL
                );
                """
            )
            cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(sms_messages)").fetchall()
            }
            if "storage_indices" not in cols:
                conn.execute("ALTER TABLE sms_messages ADD COLUMN storage_indices TEXT DEFAULT ''")
            if "segment_digests" not in cols:
                conn.execute("ALTER TABLE sms_messages ADD COLUMN segment_digests TEXT DEFAULT ''")

    def is_deleted_key(self, key: str) -> bool:
        if not key:
            return False
        with self._lock, self._tx() as conn:
            row = conn.execute(
                "SELECT 1 FROM deleted_sms_keys WHERE dedup_key = ?", (key,)
            ).fetchone()
            return row is not None

    def upsert_incoming_sms(
        self,
        dedup_key: str,
        number: str,
        text: str,
        sms_timestamp: str,
        slot: int = 1,
        state: str = "received",
        source: str = "qmi",
        mm_path: str = "",
        storage_type: int = -1,
        storage_index: int = -1,
        storage_indices: list[int] | None = None,
        segment_digests: list[str] | None = None,
    ) -> tuple[int, bool]:
        """Insert an incoming SMS if dedup_key is unseen and not previously deleted. Returns (id, is_new)."""
        clean_indices = sorted({int(i) for i in (storage_indices or []) if int(i) >= 0})
        if not clean_indices and storage_index >= 0:
            clean_indices = [int(storage_index)]
        primary_index = clean_indices[0] if clean_indices else storage_index
        indices_csv = ",".join(str(i) for i in clean_indices)
        clean_digests = sorted({str(d).strip() for d in (segment_digests or []) if str(d).strip()})
        digests_csv = ",".join(clean_digests)

        with self._lock, self._tx() as conn:
            deleted = conn.execute(
                "SELECT 1 FROM deleted_sms_keys WHERE dedup_key = ?", (dedup_key,)
            ).fetchone()
            if deleted:
                return 0, False
            for d in clean_digests:
                if conn.execute(
                    "SELECT 1 FROM deleted_sms_keys WHERE dedup_key = ?", (f"seg:{d}",)
                ).fetchone():
                    return 0, False
            existing = conn.execute(
                "SELECT id FROM sms_messages WHERE dedup_key = ?", (dedup_key,)
            ).fetchone()
            if existing:
                return int(existing["id"]), False
            cur = conn.execute(
                """
                INSERT INTO sms_messages
                    (dedup_key, source, mm_path, storage_type, storage_index, storage_indices,
                     segment_digests, direction, slot, number, text, sms_timestamp, state, forwarded, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'in', ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    dedup_key,
                    source,
                    mm_path,
                    storage_type,
                    primary_index,
                    indices_csv,
                    digests_csv,
                    slot,
                    number,
                    text,
                    to_local_iso(sms_timestamp),
                    state,
                    int(time.time()),
                ),
            )
            return int(cur.lastrowid), True

    def record_outgoing_sms(
        self,
        number: str,
        text: str,
        slot: int = 1,
        state: str = "sent",
        source: str = "qmi",
        mm_path: str = "",
    ) -> int:
        now = int(time.time())
        dedup_key = f"out:{slot}:{number}:{now}:{secrets.token_hex(8)}"
        with self._lock, self._tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO sms_messages
                    (dedup_key, source, mm_path, direction, slot, number, text,
                     sms_timestamp, state, forwarded, created_at)
                VALUES (?, ?, ?, 'out', ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    dedup_key,
                    source,
                    mm_path,
                    slot,
                    number,
                    text,
                    datetime.now().astimezone().isoformat(timespec="seconds"),
                    state,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def mark_sms_forwarded(self, sms_id: int) -> None:
        with self._lock, self._tx() as conn:
            conn.execute("UPDATE sms_messages SET forwarded = 1 WHERE id = ?", (sms_id,))

    def list_sms(
        self,
        direction: str | None = None,
        slot: int | None = None,
        search: str = "",
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        clauses = []
        params: list[Any] = []
        if direction in ("in", "out"):
            clauses.append("direction = ?")
            params.append(direction)
        if slot in (1, 2):
            clauses.append("slot = ?")
            params.append(slot)
        if search.strip():
            escaped = (
                search.strip()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            clauses.append("(number LIKE ? ESCAPE '\\' OR text LIKE ? ESCAPE '\\')")
            like = f"%{escaped}%"
            params.extend([like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(safe_limit)
        with self._lock, self._tx() as conn:
            rows = conn.execute(
                f"SELECT * FROM sms_messages {where} ORDER BY id DESC LIMIT ?", params
            ).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["sms_timestamp"] = to_local_iso(item.get("sms_timestamp", ""))
                out.append(item)
            return out

    def get_sms(self, sms_id: int) -> dict[str, Any] | None:
        with self._lock, self._tx() as conn:
            row = conn.execute("SELECT * FROM sms_messages WHERE id = ?", (sms_id,)).fetchone()
            if not row:
                return None
            item = dict(row)
            item["sms_timestamp"] = to_local_iso(item.get("sms_timestamp", ""))
            return item

    def delete_sms_record(self, sms_id: int) -> dict[str, Any] | None:
        with self._lock, self._tx() as conn:
            row = conn.execute("SELECT * FROM sms_messages WHERE id = ?", (sms_id,)).fetchone()
            if not row:
                return None
            record = dict(row)
            if record.get("direction") == "in":
                now_ts = int(time.time())
                if record.get("dedup_key"):
                    conn.execute(
                        "INSERT OR REPLACE INTO deleted_sms_keys (dedup_key, deleted_at) VALUES (?, ?)",
                        (record["dedup_key"], now_ts),
                    )
                for seg_d in str(record.get("segment_digests") or "").split(","):
                    seg_d = seg_d.strip()
                    if seg_d:
                        conn.execute(
                            "INSERT OR REPLACE INTO deleted_sms_keys (dedup_key, deleted_at) VALUES (?, ?)",
                            (f"seg:{seg_d}", now_ts),
                        )
                conn.execute(
                    """
                    DELETE FROM deleted_sms_keys
                    WHERE dedup_key NOT IN (
                        SELECT dedup_key FROM deleted_sms_keys ORDER BY deleted_at DESC LIMIT 4000
                    )
                    """
                )
            conn.execute("DELETE FROM sms_messages WHERE id = ?", (sms_id,))
            return record

    def get_unforwarded_incoming(self) -> list[dict[str, Any]]:
        with self._lock, self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM sms_messages WHERE direction = 'in' AND forwarded = 0 ORDER BY id ASC"
            ).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["sms_timestamp"] = to_local_iso(item.get("sms_timestamp", ""))
                out.append(item)
            return out

    # --- Forwarding Rules ---

    def list_rules(self) -> list[dict[str, Any]]:
        with self._lock, self._tx() as conn:
            rows = conn.execute("SELECT * FROM forward_rules ORDER BY id DESC").fetchall()
            result = []
            for r in rows:
                item = dict(r)
                item["enabled"] = bool(item["enabled"])
                item["config"] = json.loads(item.pop("config_json") or "{}")
                result.append(item)
            return result

    def create_rule(
        self,
        name: str,
        channel: str,
        config: dict[str, Any],
        enabled: bool = True,
        filter_slot: int = 0,
        filter_sender: str = "",
        filter_keyword: str = "",
    ) -> dict[str, Any]:
        with self._lock, self._tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO forward_rules
                    (name, enabled, channel, config_json, filter_slot, filter_sender, filter_keyword, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name.strip(),
                    1 if enabled else 0,
                    channel.strip(),
                    json.dumps(config, ensure_ascii=False),
                    int(filter_slot or 0),
                    filter_sender.strip(),
                    filter_keyword.strip(),
                    int(time.time()),
                ),
            )
            rule_id = int(cur.lastrowid)
        return self.get_rule(rule_id)  # type: ignore[return-value]

    def get_rule(self, rule_id: int) -> dict[str, Any] | None:
        with self._lock, self._tx() as conn:
            row = conn.execute("SELECT * FROM forward_rules WHERE id = ?", (rule_id,)).fetchone()
            if not row:
                return None
            item = dict(row)
            item["enabled"] = bool(item["enabled"])
            item["config"] = json.loads(item.pop("config_json") or "{}")
            return item

    def update_rule(self, rule_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_rule(rule_id)
        if not existing:
            return None
        name = str(fields.get("name", existing["name"])).strip()
        enabled = bool(fields.get("enabled", existing["enabled"]))
        channel = str(fields.get("channel", existing["channel"])).strip()
        config = fields.get("config", existing["config"])
        filter_slot = int(fields.get("filter_slot", existing.get("filter_slot", 0)) or 0)
        filter_sender = str(fields.get("filter_sender", existing["filter_sender"])).strip()
        filter_keyword = str(fields.get("filter_keyword", existing["filter_keyword"])).strip()
        with self._lock, self._tx() as conn:
            conn.execute(
                """
                UPDATE forward_rules
                SET name = ?, enabled = ?, channel = ?, config_json = ?,
                    filter_slot = ?, filter_sender = ?, filter_keyword = ?
                WHERE id = ?
                """,
                (
                    name,
                    1 if enabled else 0,
                    channel,
                    json.dumps(config, ensure_ascii=False),
                    filter_slot,
                    filter_sender,
                    filter_keyword,
                    rule_id,
                ),
            )
        return self.get_rule(rule_id)

    def delete_rule(self, rule_id: int) -> bool:
        with self._lock, self._tx() as conn:
            cur = conn.execute("DELETE FROM forward_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

    def add_forward_log(
        self,
        sms_id: int | None,
        rule_id: int | None,
        rule_name: str,
        channel: str,
        status: str,
        detail: str,
    ) -> None:
        with self._lock, self._tx() as conn:
            conn.execute(
                """
                INSERT INTO forward_logs
                    (sms_id, rule_id, rule_name, channel, status, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sms_id, rule_id, rule_name, channel, status, detail[:500], int(time.time())),
            )
            conn.execute(
                """
                DELETE FROM forward_logs
                WHERE id NOT IN (SELECT id FROM forward_logs ORDER BY id DESC LIMIT 500)
                """
            )

    def list_forward_logs(self, limit: int = 80) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self._lock, self._tx() as conn:
            rows = conn.execute(
                "SELECT * FROM forward_logs ORDER BY id DESC LIMIT ?", (safe_limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def has_successful_forward_log(self, sms_id: int, rule_id: int) -> bool:
        with self._lock, self._tx() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM forward_logs
                WHERE sms_id = ? AND rule_id = ? AND status = 'ok'
                LIMIT 1
                """,
                (sms_id, rule_id),
            ).fetchone()
            return row is not None
