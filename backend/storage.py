"""Persist complete scoped snapshots and the reports calculated from them."""

import json
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Snapshot:
    id: str
    source: str
    scope: str
    refreshed_at: str
    records: int
    roles: list[str]
    reconciliation: str

    def metadata(self) -> dict[str, str | int]:
        return {
            "id": self.id,
            "source": self.source,
            "scope": self.scope,
            "refreshedAt": self.refreshed_at,
            "records": self.records,
            "reconciliation": self.reconciliation,
        }


def _encode(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


class ReportStore:
    def __init__(self, path: Path, scope_keys: tuple[str, str]):
        self.path = path
        self.scope_keys = scope_keys

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        with (
            closing(sqlite3.connect(self.path, timeout=10)) as connection,
            connection,
        ):
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    id TEXT PRIMARY KEY,
                    scope_key TEXT NOT NULL,
                    source TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    refreshed_at TEXT NOT NULL,
                    record_count INTEGER NOT NULL,
                    roles TEXT NOT NULL,
                    reconciliation TEXT NOT NULL,
                    settings TEXT NOT NULL,
                    records TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS latest_scoped_snapshot
                    ON snapshots(scope_key, refreshed_at DESC);
                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    snapshot_id TEXT NOT NULL REFERENCES snapshots(id),
                    created_at TEXT NOT NULL,
                    role TEXT,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS reports_by_snapshot
                    ON reports(snapshot_id);
                """)

    def publish(
        self,
        snapshot: Snapshot,
        scope_key: str,
        settings: dict[str, Any],
        records: list[dict[str, Any]],
    ) -> None:
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO snapshots (
                    id, scope_key, source, scope, refreshed_at, record_count, roles,
                    reconciliation, settings, records
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.id,
                    scope_key,
                    snapshot.source,
                    snapshot.scope,
                    snapshot.refreshed_at,
                    snapshot.records,
                    _encode(snapshot.roles),
                    snapshot.reconciliation,
                    _encode(settings),
                    _encode(records),
                ),
            )

    def active_snapshot(self) -> Snapshot | None:
        with self._connect() as db:
            row = db.execute(
                """
                SELECT id, source, scope, refreshed_at, record_count, roles, reconciliation
                FROM snapshots
                WHERE scope_key IN (?, ?)
                ORDER BY refreshed_at DESC, id DESC
                LIMIT 1
                """,
                self.scope_keys,
            ).fetchone()
        if row is None:
            return None
        return Snapshot(
            id=row["id"],
            source=row["source"],
            scope=row["scope"],
            refreshed_at=row["refreshed_at"],
            records=row["record_count"],
            roles=json.loads(row["roles"]),
            reconciliation=row["reconciliation"],
        )

    def report_inputs(
        self, snapshot_id: str
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        with self._connect() as db:
            row = db.execute(
                "SELECT records, settings FROM snapshots WHERE id = ? AND scope_key IN (?, ?)",
                (snapshot_id, *self.scope_keys),
            ).fetchone()
        if row is None:
            raise LookupError(snapshot_id)
        return json.loads(row["records"]), json.loads(row["settings"])

    def save_report(self, report: dict[str, Any]) -> None:
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO reports (id, snapshot_id, created_at, role, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    report["id"],
                    report["snapshot"]["id"],
                    report["createdAt"],
                    report["filters"].get("role"),
                    _encode(report),
                ),
            )

    def report_index(self) -> list[dict[str, str | None]]:
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT r.id, r.created_at, r.role, s.source
                FROM reports r
                JOIN snapshots s ON r.snapshot_id = s.id
                WHERE s.scope_key IN (?, ?)
                ORDER BY r.created_at DESC, r.id DESC
                """,
                self.scope_keys,
            ).fetchall()
        return [
            {
                "id": row["id"],
                "createdAt": row["created_at"],
                "source": row["source"],
                "role": row["role"],
            }
            for row in rows
        ]

    def report(self, report_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                """
                SELECT r.payload
                FROM reports r
                JOIN snapshots s ON r.snapshot_id = s.id
                WHERE r.id = ? AND s.scope_key IN (?, ?)
                """,
                (report_id, *self.scope_keys),
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def update_summary(
        self, report_id: str, summary: str
    ) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                """
                UPDATE reports
                SET payload = json_set(payload, '$.summary', ?)
                WHERE id = ? AND snapshot_id IN (
                    SELECT id FROM snapshots WHERE scope_key IN (?, ?)
                )
                RETURNING payload
                """,
                (summary, report_id, *self.scope_keys),
            ).fetchone()
        return json.loads(row["payload"]) if row else None
