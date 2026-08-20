#!/usr/bin/env python3
"""Durable content lineage, publication, metrics, and experiment decisions.

The database is deliberately supplied with ``--db`` so product-specific state can
live in a gitignored workspace.  Every CLI response uses the shared JSON envelope.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

import _common as c


TOOL = "content_ledger"
CONTENT_STATUSES = (
    "researched", "drafted", "rendered", "approved", "staged", "scheduled",
    "published", "measured", "killed", "archived",
)
CONTENT_TRANSITIONS = {
    "researched": {"drafted", "killed", "archived"},
    "drafted": {"rendered", "killed", "archived"},
    "rendered": {"drafted", "approved", "killed", "archived"},
    "approved": {"rendered", "staged", "killed", "archived"},
    "staged": {"approved", "scheduled", "published", "killed", "archived"},
    "scheduled": {"staged", "published", "killed", "archived"},
    "published": {"measured", "archived"},
    "measured": {"killed", "archived"},
    "killed": {"archived"},
    "archived": set(),
}
CONTENT_STAGE_RANK = {
    "researched": 0, "drafted": 1, "rendered": 2, "approved": 3,
    "staged": 4, "scheduled": 5, "published": 6, "measured": 7,
}
PUBLICATION_STATUSES = ("draft", "queued", "scheduled", "publishing", "published", "failed", "cancelled")
PUBLICATION_TRANSITIONS = {
    "draft": {"queued", "scheduled", "publishing", "published", "failed", "cancelled"},
    "queued": {"scheduled", "publishing", "published", "failed", "cancelled"},
    "scheduled": {"publishing", "published", "failed", "cancelled"},
    "publishing": {"published", "failed", "cancelled"},
    "failed": {"draft", "queued", "scheduled", "publishing", "published", "cancelled"},
    "published": set(),
    "cancelled": {"draft", "queued", "scheduled"},
}
PUBLICATION_MODES = ("draft", "platform-draft", "schedule", "now")
TIMESTAMP_CONFIDENCE = ("high", "medium", "low", "unknown")
METRIC_FIELDS = (
    "views", "likes", "comments", "shares", "saves", "follows", "installs", "impressions",
)
JSON_FIELDS = ("angle_tags", "source_tags", "source_urls", "assets", "approval", "variant")


class LedgerError(Exception):
    def __init__(self, message: str, code: str = "bad_input") -> None:
        super().__init__(message)
        self.code = code


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_time(value: Any | None, field: str, *, default_now: bool = False) -> str | None:
    if value in (None, ""):
        return utc_now() if default_now else None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise LedgerError(f"{field} must be an ISO-8601 datetime") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def json_load(value: str | None, fallback: Any) -> Any:
    return json.loads(value) if value else fallback


def normalize_list(value: Any, field: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        value = [value]
    result: list[Any] = []
    seen: set[str] = set()
    for item in value:
        if item in (None, ""):
            continue
        key = json_dump(item)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def require_text(payload: dict[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise LedgerError(f"{field} is required")
    return value.strip()


def normalize_status(value: Any, allowed: tuple[str, ...], field: str) -> str:
    status = str(value).strip().lower().replace("_", "-")
    # Content statuses use underscores nowhere today; this also accepts scheduled style values.
    if status not in allowed:
        raise LedgerError(f"{field} must be one of: {', '.join(allowed)}")
    return status


def connect_db(path: str | Path) -> sqlite3.Connection:
    db_path = Path(path).expanduser()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _metric_snapshots_table_sql(table: str = "metric_snapshots") -> str:
    return f"""
        CREATE TABLE {table} (
            snapshot_id TEXT PRIMARY KEY,
            content_id TEXT NOT NULL REFERENCES contents(content_id),
            publication_id TEXT REFERENCES publications(publication_id),
            platform TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            age_hours REAL NOT NULL,
            checkpoint_hours REAL,
            views INTEGER,
            likes INTEGER,
            comments INTEGER,
            shares INTEGER,
            saves INTEGER,
            follows INTEGER,
            installs INTEGER,
            impressions INTEGER,
            completion_rate REAL,
            data_confidence TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _rebuild_metric_snapshots(conn: sqlite3.Connection) -> None:
    """Migrate v1 snapshots without changing IDs referenced by decisions."""
    old_columns = _table_columns(conn, "metric_snapshots")
    copy_columns = [
        name for name in (
            "snapshot_id", "content_id", "publication_id", "platform", "observed_at",
            "age_hours", "checkpoint_hours", *METRIC_FIELDS, "completion_rate",
            "data_confidence", "created_at",
        )
        if name in old_columns
    ]
    foreign_keys_enabled = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    conn.commit()
    if foreign_keys_enabled:
        conn.execute("PRAGMA foreign_keys = OFF")
    try:
        with conn:
            conn.execute("DROP TABLE IF EXISTS metric_snapshots_v2")
            conn.execute(_metric_snapshots_table_sql("metric_snapshots_v2"))
            names = ",".join(copy_columns)
            conn.execute(
                f"INSERT INTO metric_snapshots_v2({names}) SELECT {names} FROM metric_snapshots"
            )
            conn.execute("DROP TABLE metric_snapshots")
            conn.execute("ALTER TABLE metric_snapshots_v2 RENAME TO metric_snapshots")
    finally:
        if foreign_keys_enabled:
            conn.execute("PRAGMA foreign_keys = ON")
    violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise sqlite3.IntegrityError("Foreign-key violation while migrating metric snapshots")


def initialize_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS contents (
            content_id TEXT PRIMARY KEY,
            experiment_id TEXT NOT NULL,
            account TEXT NOT NULL,
            title TEXT NOT NULL,
            hook TEXT,
            format TEXT NOT NULL,
            angle_tags_json TEXT NOT NULL DEFAULT '[]',
            source_tags_json TEXT NOT NULL DEFAULT '[]',
            source_urls_json TEXT NOT NULL DEFAULT '[]',
            parent_content_id TEXT,
            variant_axis TEXT,
            variant_json TEXT,
            assets_json TEXT NOT NULL DEFAULT '[]',
            asset_bundle_sha256 TEXT,
            approval_json TEXT,
            status TEXT NOT NULL,
            manifest_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_contents_comparable
            ON contents(account, format, status);

        CREATE TABLE IF NOT EXISTS status_history (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_id TEXT NOT NULL REFERENCES contents(content_id),
            from_status TEXT,
            to_status TEXT NOT NULL,
            changed_at TEXT NOT NULL,
            reason TEXT,
            UNIQUE(content_id, from_status, to_status, changed_at)
        );

        CREATE TABLE IF NOT EXISTS publications (
            publication_id TEXT PRIMARY KEY,
            content_id TEXT NOT NULL REFERENCES contents(content_id),
            provider TEXT NOT NULL,
            channel TEXT NOT NULL,
            platform TEXT NOT NULL,
            postiz_post_id TEXT,
            platform_post_id TEXT,
            url TEXT,
            mode TEXT NOT NULL,
            status TEXT NOT NULL,
            scheduled_at TEXT,
            published_at TEXT,
            published_at_source TEXT,
            published_at_confidence TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(content_id, provider, channel)
        );
        CREATE INDEX IF NOT EXISTS idx_publications_platform
            ON publications(content_id, platform, status);

        CREATE TABLE IF NOT EXISTS metric_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            content_id TEXT NOT NULL REFERENCES contents(content_id),
            publication_id TEXT REFERENCES publications(publication_id),
            platform TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            age_hours REAL NOT NULL,
            checkpoint_hours REAL,
            views INTEGER,
            likes INTEGER,
            comments INTEGER,
            shares INTEGER,
            saves INTEGER,
            follows INTEGER,
            installs INTEGER,
            impressions INTEGER,
            completion_rate REAL,
            data_confidence TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS decisions (
            decision_id TEXT PRIMARY KEY,
            content_id TEXT NOT NULL REFERENCES contents(content_id),
            snapshot_id TEXT NOT NULL REFERENCES metric_snapshots(snapshot_id),
            decided_at TEXT NOT NULL,
            verdict TEXT NOT NULL,
            is_final INTEGER NOT NULL,
            baseline_n INTEGER NOT NULL,
            baseline_median_views REAL,
            reach_ratio REAL,
            reach_bucket TEXT,
            save_rate REAL,
            intent_rate REAL,
            intent_bucket TEXT,
            rationale TEXT NOT NULL,
            config_json TEXT NOT NULL,
            UNIQUE(snapshot_id, config_json)
        );
        """
    )
    publication_columns = _table_columns(conn, "publications")
    for column in ("published_at_source", "published_at_confidence"):
        if column not in publication_columns:
            conn.execute(f"ALTER TABLE publications ADD COLUMN {column} TEXT")

    metric_columns = _table_columns(conn, "metric_snapshots")
    metric_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='metric_snapshots'"
    ).fetchone()
    metric_sql = re.sub(r"\s+", "", (metric_sql_row["sql"] or "").lower())
    legacy_unique = "unique(content_id,platform,observed_at)" in metric_sql
    if not {"publication_id", "checkpoint_hours"}.issubset(metric_columns) or legacy_unique:
        _rebuild_metric_snapshots(conn)

    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_metrics_comparable
            ON metric_snapshots(platform, age_hours, content_id);
        CREATE INDEX IF NOT EXISTS idx_metrics_publication_checkpoint
            ON metric_snapshots(publication_id, checkpoint_hours, observed_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_metrics_publication_observed
            ON metric_snapshots(publication_id, observed_at)
            WHERE publication_id IS NOT NULL;
        CREATE UNIQUE INDEX IF NOT EXISTS idx_metrics_legacy_observed
            ON metric_snapshots(content_id, platform, observed_at)
            WHERE publication_id IS NULL;
        PRAGMA user_version = 2;
        """
    )
    conn.commit()


def init_db(conn: sqlite3.Connection) -> dict[str, Any]:
    initialize_schema(conn)
    return {"initialized": True, "schema_version": 2}


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    result = dict(row)
    for field in JSON_FIELDS:
        column = f"{field}_json"
        if column in result:
            result[field] = json_load(result.pop(column), [] if field not in ("approval", "variant") else None)
    if "manifest_json" in result:
        result["manifest"] = json_load(result.pop("manifest_json"), {})
    if "config_json" in result:
        result["config"] = json_load(result.pop("config_json"), {})
    if "is_final" in result:
        result["is_final"] = bool(result["is_final"])
    return result


def _get_content(conn: sqlite3.Connection, content_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM contents WHERE content_id = ?", (content_id,)).fetchone()
    if row is None:
        raise LedgerError(f"Unknown content_id: {content_id}", "not_found")
    return row


def _change_content_status(
    conn: sqlite3.Connection, content_id: str, target: str, changed_at: str, reason: str
) -> bool:
    row = _get_content(conn, content_id)
    current = row["status"]
    if current == target:
        return False
    if target not in CONTENT_TRANSITIONS[current]:
        raise LedgerError(f"Illegal content lifecycle transition: {current} -> {target}", "invalid_transition")
    conn.execute(
        "UPDATE contents SET status = ?, updated_at = ? WHERE content_id = ?",
        (target, changed_at, content_id),
    )
    conn.execute(
        "INSERT INTO status_history(content_id, from_status, to_status, changed_at, reason) VALUES(?,?,?,?,?)",
        (content_id, current, target, changed_at, reason),
    )
    return True


def register_content(conn: sqlite3.Connection, manifest: dict[str, Any], now: str | None = None) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise LedgerError("Content manifest must be a JSON object")
    if isinstance(manifest.get("content"), dict):
        manifest = manifest["content"]
    content_id = require_text(manifest, "content_id")
    existing = conn.execute("SELECT * FROM contents WHERE content_id = ?", (content_id,)).fetchone()
    timestamp = canonical_time(now, "now", default_now=True)
    assert timestamp is not None

    if existing is None:
        for field in ("experiment_id", "account", "title", "format"):
            require_text(manifest, field)
        status = normalize_status(manifest.get("status", "researched"), CONTENT_STATUSES, "status")
        merged = dict(manifest)
        created = True
    else:
        for immutable in ("experiment_id", "account"):
            if immutable in manifest and str(manifest[immutable]).strip() != existing[immutable]:
                raise LedgerError(f"{immutable} cannot change for content_id {content_id}", "conflict")
        merged = json_load(existing["manifest_json"], {})
        merged.update(manifest)
        status = normalize_status(merged.get("status", existing["status"]), CONTENT_STATUSES, "status")
        created = False

    fields: dict[str, Any] = {
        "content_id": content_id,
        "experiment_id": require_text(merged, "experiment_id"),
        "account": require_text(merged, "account"),
        "title": require_text(merged, "title"),
        "hook": str(merged.get("hook") or "").strip() or None,
        "format": require_text(merged, "format").lower(),
        "angle_tags_json": json_dump(normalize_list(merged.get("angle_tags"), "angle_tags")),
        "source_tags_json": json_dump(normalize_list(merged.get("source_tags"), "source_tags")),
        "source_urls_json": json_dump(normalize_list(merged.get("source_urls"), "source_urls")),
        "parent_content_id": str(merged.get("parent_content_id") or "").strip() or None,
        "variant_axis": str(merged.get("variant_axis") or "").strip() or None,
        "variant_json": json_dump(merged.get("variant")) if "variant" in merged else None,
        "assets_json": json_dump(normalize_list(merged.get("assets"), "assets")),
        "asset_bundle_sha256": str(merged.get("asset_bundle_sha256") or "").strip() or None,
        "approval_json": json_dump(merged.get("approval")) if "approval" in merged else None,
        "status": status,
        "manifest_json": json_dump(merged),
        "updated_at": timestamp,
    }

    with conn:
        if existing is None:
            columns = list(fields) + ["created_at"]
            values = [fields[name] for name in fields] + [timestamp]
            conn.execute(
                f"INSERT INTO contents({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                values,
            )
            conn.execute(
                "INSERT INTO status_history(content_id, from_status, to_status, changed_at, reason) VALUES(?,?,?,?,?)",
                (content_id, None, status, timestamp, "registered"),
            )
        else:
            if status != existing["status"]:
                if status not in CONTENT_TRANSITIONS[existing["status"]]:
                    raise LedgerError(
                        f"Illegal content lifecycle transition: {existing['status']} -> {status}",
                        "invalid_transition",
                    )
            assignments = ",".join(f"{name} = ?" for name in fields)
            conn.execute(
                f"UPDATE contents SET {assignments} WHERE content_id = ?",
                [fields[name] for name in fields] + [content_id],
            )
            if status != existing["status"]:
                conn.execute(
                    "INSERT INTO status_history(content_id, from_status, to_status, changed_at, reason) VALUES(?,?,?,?,?)",
                    (content_id, existing["status"], status, timestamp, "manifest update"),
                )
    return {"created": created, "content": _row_dict(_get_content(conn, content_id))}


def _stable_id(prefix: str, parts: list[Any]) -> str:
    digest = hashlib.sha256(json_dump(parts).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


def record_publication(conn: sqlite3.Connection, payload: dict[str, Any], now: str | None = None) -> dict[str, Any]:
    content_id = require_text(payload, "content_id")
    _get_content(conn, content_id)
    provider = str(payload.get("provider") or "postiz").strip().lower()
    channel = require_text(payload, "channel")
    platform = require_text(payload, "platform").lower()
    mode = normalize_status(payload.get("mode", "draft"), PUBLICATION_MODES, "mode")
    status = normalize_status(payload.get("status", "draft"), PUBLICATION_STATUSES, "status")
    timestamp = canonical_time(now, "now", default_now=True)
    assert timestamp is not None
    publication_id = str(payload.get("publication_id") or _stable_id("pub", [content_id, provider, channel]))
    existing = conn.execute(
        "SELECT * FROM publications WHERE content_id=? AND provider=? AND channel=?",
        (content_id, provider, channel),
    ).fetchone()
    scheduled_at = canonical_time(payload.get("scheduled_at"), "scheduled_at")
    published_at = canonical_time(payload.get("published_at"), "published_at")
    observed_external_publication = payload.get("observed_external_publication") is True
    if observed_external_publication:
        if (
            provider != "postiz"
            or status != "published"
            or mode != "draft"
            or existing is None
            or existing["status"] != "draft"
            or existing["mode"] != "draft"
            or not existing["postiz_post_id"]
            or not payload.get("url")
            or published_at is None
        ):
            raise LedgerError(
                "observed_external_publication requires an existing Postiz draft, "
                "release URL, and explicit published_at timestamp",
                "bad_evidence",
            )
    published_at_source = str(payload.get("published_at_source") or "").strip() or None
    raw_confidence = str(payload.get("published_at_confidence") or "").strip().lower() or None
    if raw_confidence and raw_confidence not in TIMESTAMP_CONFIDENCE:
        raise LedgerError(
            f"published_at_confidence must be one of: {', '.join(TIMESTAMP_CONFIDENCE)}"
        )
    published_at_confidence = raw_confidence
    if published_at is not None:
        published_at_source = published_at_source or "provided"
        published_at_confidence = published_at_confidence or "high"
    if status == "published" and published_at is None and (existing is None or existing["published_at"] is None):
        published_at = timestamp
        published_at_source = published_at_source or "recorded_at_fallback"
        published_at_confidence = published_at_confidence or "low"

    with conn:
        if existing is None:
            conn.execute(
                """INSERT INTO publications(
                    publication_id,content_id,provider,channel,platform,postiz_post_id,platform_post_id,
                    url,mode,status,scheduled_at,published_at,published_at_source,
                    published_at_confidence,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (publication_id, content_id, provider, channel, platform, payload.get("postiz_post_id"),
                 payload.get("platform_post_id"), payload.get("url"), mode, status, scheduled_at,
                 published_at, published_at_source, published_at_confidence, timestamp, timestamp),
            )
            created = True
        else:
            if payload.get("publication_id") and publication_id != existing["publication_id"]:
                raise LedgerError("publication_id conflicts with the existing channel publication", "conflict")
            if platform != existing["platform"]:
                raise LedgerError("platform cannot change for an existing publication", "conflict")
            if status != existing["status"] and status not in PUBLICATION_TRANSITIONS[existing["status"]]:
                raise LedgerError(
                    f"Illegal publication transition: {existing['status']} -> {status}", "invalid_transition"
                )
            rescheduling_cancelled = existing["status"] == "cancelled" and status in {
                "draft", "queued", "scheduled"
            }
            for key in ("postiz_post_id", "platform_post_id"):
                if (
                    payload.get(key)
                    and existing[key]
                    and str(payload[key]) != existing[key]
                    and not rescheduling_cancelled
                ):
                    raise LedgerError(f"{key} conflicts with the recorded value", "conflict")
            conn.execute(
                """UPDATE publications SET postiz_post_id=?,platform_post_id=?,url=?,mode=?,status=?,
                   scheduled_at=?,published_at=?,published_at_source=?,published_at_confidence=?,
                   updated_at=? WHERE publication_id=?""",
                (payload.get("postiz_post_id") if rescheduling_cancelled else payload.get("postiz_post_id") or existing["postiz_post_id"],
                 payload.get("platform_post_id") if rescheduling_cancelled else payload.get("platform_post_id") or existing["platform_post_id"],
                 payload.get("url") or existing["url"], mode, status,
                 scheduled_at if rescheduling_cancelled else scheduled_at or existing["scheduled_at"],
                 published_at or existing["published_at"],
                 published_at_source or existing["published_at_source"],
                 published_at_confidence or existing["published_at_confidence"],
                 timestamp, existing["publication_id"]),
            )
            publication_id = existing["publication_id"]
            created = False

        content_status = _get_content(conn, content_id)["status"]
        # A Postiz-only draft is allowed before human approval. Keep rendered
        # content rendered until approval; only an already-approved creative
        # advances to the staged lifecycle state.
        target = (
            "staged" if status in ("draft", "queued") and content_status == "approved"
            else "scheduled" if status in ("scheduled", "publishing")
            else "published" if status == "published"
            else None
        )
        if target and content_status in ("killed", "archived"):
            raise LedgerError(
                f"Cannot apply publication evidence to {content_status} content",
                "invalid_transition",
            )
        if (
            target == "published"
            and observed_external_publication
            and content_status == "rendered"
        ):
            # A human can review and publish a Postiz-only draft in Postiz even
            # when the local manifest was never hash-approved. Record that real
            # external state without manufacturing an approval event. This is
            # deliberately narrower than the normal automated-posting path.
            conn.execute(
                "UPDATE contents SET status=?,updated_at=? WHERE content_id=?",
                ("published", timestamp, content_id),
            )
            conn.execute(
                """INSERT INTO status_history(
                       content_id,from_status,to_status,changed_at,reason
                   ) VALUES(?,?,?,?,?)""",
                (
                    content_id,
                    content_status,
                    "published",
                    timestamp,
                    "observed external publication of Postiz draft",
                ),
            )
            content_status = "published"
            target = None
        if target and CONTENT_STAGE_RANK.get(target, -1) <= CONTENT_STAGE_RANK.get(content_status, -1):
            target = None
        # Move through required gates when the publication proves a later stage.
        paths = {
            ("approved", "scheduled"): ["staged", "scheduled"],
            ("approved", "published"): ["staged", "published"],
            ("staged", "published"): ["published"],
            ("scheduled", "published"): ["published"],
        }
        if target and content_status != target:
            steps = paths.get((content_status, target), [target])
            for step in steps:
                _change_content_status(conn, content_id, step, timestamp, f"publication {status}")

    row = conn.execute("SELECT * FROM publications WHERE publication_id=?", (publication_id,)).fetchone()
    return {"created": created, "publication": dict(row), "content_status": _get_content(conn, content_id)["status"]}


def _nonnegative_int(value: Any, field: str) -> int | None:
    if value in (None, ""):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise LedgerError(f"{field} must be a non-negative integer") from exc
    if number < 0:
        raise LedgerError(f"{field} must be a non-negative integer")
    return number


def record_metrics(conn: sqlite3.Connection, payload: dict[str, Any], now: str | None = None) -> dict[str, Any]:
    content_id = require_text(payload, "content_id")
    content = _get_content(conn, content_id)
    if content["status"] not in ("published", "measured"):
        raise LedgerError("Metrics require content status published or measured", "invalid_transition")
    platform = require_text(payload, "platform").lower()
    publication_id = str(payload.get("publication_id") or "").strip() or None
    publication = None
    if publication_id:
        publication = conn.execute(
            "SELECT * FROM publications WHERE publication_id=?", (publication_id,)
        ).fetchone()
        if publication is None:
            raise LedgerError(f"Unknown publication_id: {publication_id}", "not_found")
        if publication["content_id"] != content_id or publication["platform"] != platform:
            raise LedgerError(
                "publication_id does not belong to the supplied content_id and platform", "conflict"
            )
    observed_at = canonical_time(payload.get("observed_at") or now, "observed_at", default_now=True)
    assert observed_at is not None
    age_value = payload.get("age_hours")
    if age_value in (None, ""):
        if publication is not None:
            publications = [publication] if publication["published_at"] else []
        else:
            publications = conn.execute(
                """SELECT published_at FROM publications
                   WHERE content_id=? AND platform=? AND published_at IS NOT NULL
                   ORDER BY published_at,publication_id""",
                (content_id, platform),
            ).fetchall()
        if not publications:
            raise LedgerError("age_hours is required when no publication timestamp is recorded")
        if publication is None and len(publications) > 1:
            raise LedgerError(
                "publication_id is required to derive age_hours when multiple publications match"
            )
        age_value = (
            datetime.fromisoformat(observed_at)
            - datetime.fromisoformat(publications[0]["published_at"])
        ).total_seconds() / 3600
    try:
        age_hours = float(age_value)
    except (TypeError, ValueError) as exc:
        raise LedgerError("age_hours must be a non-negative number") from exc
    if not math.isfinite(age_hours) or age_hours < 0:
        raise LedgerError("age_hours must be a non-negative number")
    checkpoint_value = payload.get("checkpoint_hours")
    if checkpoint_value in (None, ""):
        checkpoint_hours = None
    else:
        try:
            checkpoint_hours = float(checkpoint_value)
        except (TypeError, ValueError) as exc:
            raise LedgerError("checkpoint_hours must be a positive number") from exc
        if not math.isfinite(checkpoint_hours) or checkpoint_hours <= 0:
            raise LedgerError("checkpoint_hours must be a positive number")
    metrics = {field: _nonnegative_int(payload.get(field), field) for field in METRIC_FIELDS}
    completion_rate = payload.get("completion_rate")
    if completion_rate not in (None, ""):
        try:
            completion_rate = float(completion_rate)
        except (TypeError, ValueError) as exc:
            raise LedgerError("completion_rate must be between 0 and 1") from exc
        if not 0 <= completion_rate <= 1:
            raise LedgerError("completion_rate must be between 0 and 1")
    else:
        completion_rate = None
    confidence = str(payload.get("data_confidence") or "unknown").strip().lower()
    snapshot_id = str(
        payload.get("snapshot_id")
        or _stable_id("met", [publication_id or content_id, platform, observed_at])
    )
    values = [
        snapshot_id, content_id, publication_id, platform, observed_at, age_hours,
        checkpoint_hours,
    ]
    values += [metrics[name] for name in METRIC_FIELDS]
    values += [completion_rate, confidence, canonical_time(now, "now", default_now=True)]

    if publication_id:
        existing = conn.execute(
            "SELECT * FROM metric_snapshots WHERE publication_id=? AND observed_at=?",
            (publication_id, observed_at),
        ).fetchone()
    else:
        existing = conn.execute(
            """SELECT * FROM metric_snapshots WHERE publication_id IS NULL
               AND content_id=? AND platform=? AND observed_at=?""",
            (content_id, platform, observed_at),
        ).fetchone()
    candidate_columns = [
        "snapshot_id", "content_id", "publication_id", "platform", "observed_at",
        "age_hours", "checkpoint_hours", *METRIC_FIELDS, "completion_rate", "data_confidence",
    ]
    if existing is not None:
        candidate = dict(zip(candidate_columns, values[: len(candidate_columns)]))
        if any(existing[key] != candidate[key] for key in candidate_columns):
            raise LedgerError("Metric snapshot already exists and is append-only", "conflict")
        return {"created": False, "snapshot": dict(existing), "content_status": content["status"]}

    with conn:
        columns = [*candidate_columns, "created_at"]
        conn.execute(
            f"INSERT INTO metric_snapshots({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
            values,
        )
        if content["status"] == "published":
            _change_content_status(conn, content_id, "measured", observed_at, "first metrics snapshot")
    row = conn.execute("SELECT * FROM metric_snapshots WHERE snapshot_id=?", (snapshot_id,)).fetchone()
    return {"created": True, "snapshot": dict(row), "content_status": _get_content(conn, content_id)["status"]}


def decide(
    conn: sqlite3.Connection,
    content_id: str,
    platform: str,
    *,
    min_age_hours: float = 72,
    min_views: int = 500,
    save_rate_target: float = 0.02,
    high_reach_ratio: float = 1.5,
    low_reach_ratio: float = 0.75,
    age_window_hours: float = 24,
    min_baseline: int = 1,
    snapshot_id: str | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    content = _get_content(conn, content_id)
    platform = platform.lower()
    if snapshot_id:
        target = conn.execute(
            """SELECT * FROM metric_snapshots
               WHERE snapshot_id=? AND content_id=? AND platform=?""",
            (snapshot_id, content_id, platform),
        ).fetchone()
    else:
        target = conn.execute(
            """SELECT * FROM metric_snapshots WHERE content_id=? AND platform=?
               ORDER BY age_hours DESC, observed_at DESC LIMIT 1""",
            (content_id, platform),
        ).fetchone()
    if target is None:
        raise LedgerError("No metric snapshot exists for this content/platform", "not_found")
    rows = conn.execute(
        """SELECT m.*, COALESCE(m.views,m.impressions) AS comparison_reach,
                  c.content_id AS comparison_content_id FROM metric_snapshots m
           JOIN contents c ON c.content_id=m.content_id
           WHERE c.account=? AND c.format=? AND m.platform=? AND c.content_id<>?
             AND COALESCE(m.views,m.impressions) IS NOT NULL AND ABS(m.age_hours-?)<=?""",
        (content["account"], content["format"], platform, content_id, target["age_hours"], age_window_hours),
    ).fetchall()
    closest: dict[str, sqlite3.Row] = {}
    for row in rows:
        old = closest.get(row["comparison_content_id"])
        if old is None or abs(row["age_hours"] - target["age_hours"]) < abs(old["age_hours"] - target["age_hours"]):
            closest[row["comparison_content_id"]] = row
    baseline_views = [row["comparison_reach"] for row in closest.values()]
    baseline_median = float(median(baseline_views)) if baseline_views else None
    # Some providers expose reach only as impressions. Treat it as the
    # comparable reach denominator while retaining both raw fields.
    views = target["views"] if target["views"] is not None else (target["impressions"] or 0)
    ready = target["age_hours"] >= min_age_hours or views >= min_views
    reach_ratio = views / baseline_median if baseline_median and baseline_median > 0 else None
    reach_bucket = None
    if reach_ratio is not None:
        reach_bucket = "high" if reach_ratio >= high_reach_ratio else "low" if reach_ratio <= low_reach_ratio else "typical"
    save_rate = target["saves"] / views if views and target["saves"] is not None else None
    intent_parts = [target[name] for name in ("shares", "follows", "installs") if target[name] is not None]
    intent_rate = save_rate if save_rate is not None else (sum(intent_parts) / views if views and intent_parts else None)
    intent_bucket = "high" if intent_rate is not None and intent_rate >= save_rate_target else "low" if intent_rate is not None else None

    reasons: list[str] = []
    if not ready:
        reasons.append(f"wait until {min_age_hours:g}h or {min_views} views")
    if len(baseline_views) < min_baseline:
        reasons.append(f"need {min_baseline} like-aged baseline post(s); found {len(baseline_views)}")
    if reach_bucket is None:
        reasons.append("no usable reach baseline")
    if intent_bucket is None:
        reasons.append("no save/share/follow/install intent data")
    if reasons:
        verdict, is_final = "WAIT", False
        rationale = "; ".join(reasons)
    elif reach_bucket == "high" and intent_bucket == "high":
        verdict, is_final = "SCALE", True
        rationale = "high relative reach and high intent; create controlled variants"
    elif reach_bucket == "low" and intent_bucket == "low":
        verdict, is_final = "KILL", True
        rationale = "low relative reach and low intent"
    else:
        verdict, is_final = "ITERATE", True
        rationale = "only one of reach and intent is strong; preserve the winner and change one variable"

    config = {
        "min_age_hours": min_age_hours, "min_views": min_views,
        "save_rate_target": save_rate_target, "high_reach_ratio": high_reach_ratio,
        "low_reach_ratio": low_reach_ratio, "age_window_hours": age_window_hours,
        "min_baseline": min_baseline,
    }
    config_json = json_dump(config)
    decision_id = _stable_id("dec", [target["snapshot_id"], config])
    decided_at = canonical_time(now, "now", default_now=True)
    assert decided_at is not None
    with conn:
        conn.execute(
            """INSERT OR IGNORE INTO decisions(
                decision_id,content_id,snapshot_id,decided_at,verdict,is_final,baseline_n,
                baseline_median_views,reach_ratio,reach_bucket,save_rate,intent_rate,intent_bucket,
                rationale,config_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (decision_id, content_id, target["snapshot_id"], decided_at, verdict, int(is_final),
             len(baseline_views), baseline_median, reach_ratio, reach_bucket, save_rate, intent_rate,
             intent_bucket, rationale, config_json),
        )
    decision = conn.execute("SELECT * FROM decisions WHERE decision_id=?", (decision_id,)).fetchone()
    return {
        "decision": _row_dict(decision),
        "target_snapshot": dict(target),
        "baseline": {"n": len(baseline_views), "median_views": baseline_median, "views": sorted(baseline_views)},
    }


def show(conn: sqlite3.Connection, content_id: str | None = None, experiment_id: str | None = None, account: str | None = None) -> dict[str, Any]:
    clauses, values = [], []
    for column, value in (("content_id", content_id), ("experiment_id", experiment_id), ("account", account)):
        if value:
            clauses.append(f"{column}=?")
            values.append(value)
    rows = conn.execute(
        "SELECT * FROM contents" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY created_at,content_id",
        values,
    ).fetchall()
    if content_id and not rows:
        raise LedgerError(f"Unknown content_id: {content_id}", "not_found")
    contents = [_row_dict(row) for row in rows]
    if content_id:
        return {
            "content": contents[0],
            "status_history": [dict(row) for row in conn.execute("SELECT * FROM status_history WHERE content_id=? ORDER BY event_id", (content_id,))],
            "publications": [dict(row) for row in conn.execute("SELECT * FROM publications WHERE content_id=? ORDER BY created_at", (content_id,))],
            "metrics": [dict(row) for row in conn.execute("SELECT * FROM metric_snapshots WHERE content_id=? ORDER BY observed_at", (content_id,))],
            "decisions": [_row_dict(row) for row in conn.execute("SELECT * FROM decisions WHERE content_id=? ORDER BY decided_at", (content_id,))],
        }
    return {"count": len(contents), "contents": contents}


def export_experiments(conn: sqlite3.Connection) -> str:
    experiments = conn.execute("SELECT DISTINCT experiment_id FROM contents ORDER BY experiment_id").fetchall()
    lines = ["# Content experiments", ""]
    for experiment in experiments:
        experiment_id = experiment["experiment_id"]
        lines.extend([
            f"## {experiment_id}", "",
            "| Content | Status | Lineage | Format / hook | Latest metrics | Decision |",
            "|---|---|---|---|---|---|",
        ])
        rows = conn.execute("SELECT * FROM contents WHERE experiment_id=? ORDER BY created_at,content_id", (experiment_id,)).fetchall()
        for row in rows:
            decision = conn.execute(
                """SELECT d.*,m.age_hours,m.views,m.impressions,m.saves,m.shares
                   FROM decisions d JOIN metric_snapshots m ON m.snapshot_id=d.snapshot_id
                   WHERE d.content_id=? ORDER BY d.decided_at DESC LIMIT 1""",
                (row["content_id"],),
            ).fetchone()
            lineage = "—"
            if row["parent_content_id"]:
                lineage = f"{row['parent_content_id']} → {row['variant_axis'] or 'variant'}"
            metrics = "—"
            verdict = "—"
            if decision:
                reach = decision["views"] if decision["views"] is not None else decision["impressions"]
                parts = [f"{decision['age_hours']:g}h"]
                if reach is not None:
                    parts.append(f"reach {reach}")
                if decision["saves"] is not None:
                    parts.append(f"saves {decision['saves']}")
                if decision["shares"] is not None:
                    parts.append(f"shares {decision['shares']}")
                metrics = ", ".join(parts)
                ratio = f" ({decision['reach_ratio']:.2f}× reach)" if decision["reach_ratio"] is not None else ""
                verdict = f"{decision['verdict']}{ratio}: {decision['rationale']}"
            format_hook = f"{row['format']} — {row['hook'] or ''}".rstrip(" —")
            values = [row["content_id"], row["status"], lineage, format_hook, metrics, verdict]
            escaped = [str(value).replace("|", "\\|").replace("\n", " ") for value in values]
            lines.append("| " + " | ".join(escaped) + " |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--db", help="SQLite ledger path (keep product-specific DBs gitignored).")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "register-content", "record-publication", "record-metrics", "decide", "show", "export-experiments"):
        command = sub.add_parser(name)
        command.add_argument("--db", dest="command_db", help=argparse.SUPPRESS)
        if name in ("register-content", "record-publication", "record-metrics"):
            command.add_argument("--in", dest="infile", help="JSON file, or '-' for stdin.")
        if name == "record-publication":
            for flag in (
                "content-id", "provider", "channel", "platform", "postiz-post-id",
                "platform-post-id", "url", "mode", "status", "scheduled-at", "published-at",
                "published-at-source", "published-at-confidence",
            ):
                command.add_argument(f"--{flag}")
        if name == "record-metrics":
            for flag in ("content-id", "publication-id", "platform", "observed-at", "data-confidence"):
                command.add_argument(f"--{flag}")
            command.add_argument("--age-hours", type=float)
            command.add_argument("--checkpoint-hours", type=float)
            for field in METRIC_FIELDS:
                command.add_argument(f"--{field}", type=int)
            command.add_argument("--completion-rate", type=float)
        if name == "decide":
            command.add_argument("--content-id", required=True)
            command.add_argument("--platform", required=True)
            command.add_argument("--min-age-hours", type=float, default=72)
            command.add_argument("--min-views", type=int, default=500)
            command.add_argument("--save-rate-target", type=float, default=0.02)
            command.add_argument("--high-reach-ratio", type=float, default=1.5)
            command.add_argument("--low-reach-ratio", type=float, default=0.75)
            command.add_argument("--age-window-hours", type=float, default=24)
            command.add_argument("--min-baseline", type=int, default=1)
        if name == "show":
            command.add_argument("--content-id")
            command.add_argument("--experiment-id")
            command.add_argument("--account")
        if name == "export-experiments":
            command.add_argument("--out", help="Optional Markdown output path.")
    return parser


def _payload_from_args(args: argparse.Namespace) -> dict[str, Any]:
    payload = c.load_input(getattr(args, "infile", None)) or {}
    if not isinstance(payload, dict):
        raise LedgerError("Input must be a JSON object")
    for key, value in vars(args).items():
        if key in ("db", "command_db", "command", "infile") or value is None:
            continue
        payload[key] = value
    return payload


def main() -> None:
    c.set_tool(TOOL)
    args = build_parser().parse_args()
    db_path = args.command_db or args.db
    if not db_path:
        c.fail("--db is required", code="bad_usage", exit_code=2)
    try:
        conn = connect_db(db_path)
        initialize_schema(conn)
        if args.command == "init":
            result = init_db(conn)
        elif args.command == "register-content":
            result = register_content(conn, _payload_from_args(args))
        elif args.command == "record-publication":
            result = record_publication(conn, _payload_from_args(args))
        elif args.command == "record-metrics":
            result = record_metrics(conn, _payload_from_args(args))
        elif args.command == "decide":
            result = decide(
                conn, args.content_id, args.platform, min_age_hours=args.min_age_hours,
                min_views=args.min_views, save_rate_target=args.save_rate_target,
                high_reach_ratio=args.high_reach_ratio, low_reach_ratio=args.low_reach_ratio,
                age_window_hours=args.age_window_hours, min_baseline=args.min_baseline,
            )
        elif args.command == "show":
            result = show(conn, args.content_id, args.experiment_id, args.account)
        else:
            markdown = export_experiments(conn)
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(markdown, encoding="utf-8")
                result = {"path": str(out.resolve()), "experiments": markdown.count("\n## ")}
            else:
                result = {"markdown": markdown, "experiments": markdown.count("\n## ")}
        c.emit(result)
    except LedgerError as exc:
        c.fail(str(exc), code=exc.code)
    except (OSError, sqlite3.Error) as exc:
        c.fail(str(exc), code="storage_error")


if __name__ == "__main__":
    main()
