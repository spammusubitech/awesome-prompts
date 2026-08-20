#!/usr/bin/env python3
"""Run recurring, checkpointed Postiz analytics for published owned content.

Dry-run is the default.  It opens an existing ledger read-only and plans work;
``--live`` performs only analytics GETs and local append-only ledger writes.
Reconciliation recognizes both scheduled releases and Postiz drafts that a
human later publishes from the Postiz UI.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import _common as c
import content_ledger
import postiz_metrics
from postiz_client import DEFAULT_BASE_URL, PostizAPIError, PostizClient, pretty_api_body


TOOL = "metrics_cycle"
REPO_ROOT = Path(__file__).resolve().parents[1]
ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
DEFAULT_CHECKPOINTS = [24.0, 72.0, 168.0]
DEFAULT_THRESHOLDS = {
    "min_age_hours": 72.0,
    "min_views": 500,
    "save_rate_target": 0.02,
    "high_reach_ratio": 1.5,
    "low_reach_ratio": 0.75,
    "age_window_hours": 24.0,
    "min_baseline": 1,
}
THRESHOLD_ALIASES = {
    "minimum_age_hours": "min_age_hours",
    "minimum_views": "min_views",
    "scale_reach_ratio": "high_reach_ratio",
    "kill_reach_ratio": "low_reach_ratio",
    "intent_rate": "save_rate_target",
    **{key: key for key in DEFAULT_THRESHOLDS},
}


class CycleError(ValueError):
    def __init__(self, message: str, code: str = "bad_input") -> None:
        super().__init__(message)
        self.code = code


def parse_time(value: str | None, field: str = "now") -> datetime:
    if value in (None, ""):
        return datetime.now(timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise CycleError(f"{field} must be an ISO-8601 datetime") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def load_config(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CycleError(f"Config not found: {source}", "not_found") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise CycleError(f"Cannot read config {source}: {exc}") from exc
    if not isinstance(payload, dict):
        raise CycleError("Config must contain a JSON object")
    return payload


def normalize_checkpoints(value: Any) -> list[float]:
    if value is None:
        value = DEFAULT_CHECKPOINTS
    if not isinstance(value, list) or not value:
        raise CycleError("metric_checkpoints_hours must be a non-empty array")
    checkpoints: set[float] = set()
    for raw in value:
        try:
            checkpoint = float(raw)
        except (TypeError, ValueError) as exc:
            raise CycleError("metric_checkpoints_hours must contain positive numbers") from exc
        if not math.isfinite(checkpoint) or checkpoint <= 0:
            raise CycleError("metric_checkpoints_hours must contain positive numbers")
        checkpoints.add(checkpoint)
    return sorted(checkpoints)


def normalize_thresholds(value: Any) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise CycleError("decision_thresholds must be an object")
    result = dict(DEFAULT_THRESHOLDS)
    for supplied, raw in value.items():
        canonical = THRESHOLD_ALIASES.get(supplied)
        if canonical is None:
            continue
        try:
            result[canonical] = int(raw) if canonical in ("min_views", "min_baseline") else float(raw)
        except (TypeError, ValueError) as exc:
            raise CycleError(f"decision_thresholds.{supplied} must be numeric") from exc
    if result["min_age_hours"] < 0 or result["min_views"] < 0 or result["age_window_hours"] < 0:
        raise CycleError("decision age/view/window thresholds must be non-negative")
    if result["min_baseline"] < 1:
        raise CycleError("decision min_baseline must be at least 1")
    if not 0 <= result["save_rate_target"] <= 1:
        raise CycleError("decision save_rate_target must be between 0 and 1")
    if result["low_reach_ratio"] < 0 or result["high_reach_ratio"] <= result["low_reach_ratio"]:
        raise CycleError("decision reach ratios require 0 <= low < high")
    return result


def normalize_config(config: dict[str, Any]) -> dict[str, Any]:
    account = str(config.get("account") or "").strip()
    if not ACCOUNT_RE.fullmatch(account):
        raise CycleError("config.account must be a safe non-empty account slug")
    return {
        "account": account,
        "metric_checkpoints_hours": normalize_checkpoints(config.get("metric_checkpoints_hours")),
        "decision_thresholds": normalize_thresholds(config.get("decision_thresholds")),
        "paths": config.get("paths") if isinstance(config.get("paths"), dict) else {},
    }


def resolve_db_path(config: dict[str, Any], override: str | None = None) -> Path:
    account = config["account"]
    raw = override or config.get("paths", {}).get("database")
    if not isinstance(raw, str) or not raw.strip():
        raise CycleError("Pass --db or set config.paths.database")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = REPO_ROOT / candidate
    candidate = candidate.resolve(strict=False)
    allowed = (REPO_ROOT / "workspace" / "accounts" / account).resolve(strict=False)
    try:
        candidate.relative_to(allowed)
    except ValueError as exc:
        raise CycleError(f"Database must be under workspace/accounts/{account}/") from exc
    if candidate == allowed:
        raise CycleError("Database path must name a file below the account directory")
    return candidate


def open_readonly_db(path: str | Path) -> sqlite3.Connection:
    db_path = Path(path)
    if not db_path.is_file():
        raise CycleError(f"Ledger database not found: {db_path}", "not_found")
    # immutable=1 prevents SQLite from creating journal/shared-memory sidecars.
    uri = f"file:{quote(str(db_path.resolve()), safe='/')}?mode=ro&immutable=1"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise CycleError(f"Cannot open ledger read-only: {exc}", "storage_error") from exc
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _published_age_hours(published_at: str, now: datetime) -> float:
    published = parse_time(published_at, "published_at")
    return max(0.0, (now - published).total_seconds() / 3600)


def plan_cycle(
    conn: sqlite3.Connection,
    account: str,
    checkpoints_hours: list[float],
    now: datetime,
) -> dict[str, Any]:
    due: list[dict[str, Any]] = []
    not_due: list[dict[str, Any]] = []
    reconciliation: list[dict[str, Any]] = []
    metric_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(metric_snapshots)")
    }
    has_publication_metrics = "publication_id" in metric_columns
    has_checkpoint_metrics = "checkpoint_hours" in metric_columns
    published_rows = conn.execute(
        """SELECT p.*, c.account, c.format FROM publications p
           JOIN contents c ON c.content_id=p.content_id
           WHERE c.account=? AND p.status='published'
           ORDER BY p.published_at,p.publication_id""",
        (account,),
    ).fetchall()
    publication_counts = {
        (row["content_id"], row["platform"]): row["publication_count"]
        for row in conn.execute(
            """SELECT p.content_id,p.platform,COUNT(*) AS publication_count
               FROM publications p JOIN contents c ON c.content_id=p.content_id
               WHERE c.account=? AND p.status='published'
               GROUP BY p.content_id,p.platform""",
            (account,),
        )
    }
    for row in published_rows:
        item = {
            "publication_id": row["publication_id"],
            "content_id": row["content_id"],
            "platform": row["platform"],
            "channel": row["channel"],
            "postiz_post_id": row["postiz_post_id"],
            "published_at": row["published_at"],
        }
        if not row["published_at"]:
            reconciliation.append({**item, "reason": "published status has no published_at timestamp"})
            continue
        if not row["postiz_post_id"]:
            reconciliation.append({**item, "reason": "published post has no postiz_post_id"})
            continue
        age_hours = _published_age_hours(row["published_at"], now)
        if has_publication_metrics:
            checkpoint_expression = (
                "COALESCE(checkpoint_hours,age_hours)" if has_checkpoint_metrics else "age_hours"
            )
            latest_row = conn.execute(
                f"""SELECT MAX(age_hours) AS max_age,
                           MAX({checkpoint_expression}) AS max_checkpoint
                    FROM metric_snapshots WHERE publication_id=?""",
                (row["publication_id"],),
            ).fetchone()
        else:
            latest_row = {"max_age": None, "max_checkpoint": None}
        legacy_snapshot_used = False
        if (
            latest_row["max_checkpoint"] is None
            and publication_counts[(row["content_id"], row["platform"])] == 1
        ):
            # A v1 snapshot can safely suppress a checkpoint only when there is
            # exactly one possible published destination. Never guess when the
            # same creative has multiple channels on one platform.
            legacy_publication_clause = "publication_id IS NULL AND " if has_publication_metrics else ""
            checkpoint_expression = (
                "COALESCE(checkpoint_hours,age_hours)" if has_checkpoint_metrics else "age_hours"
            )
            latest_row = conn.execute(
                f"""SELECT MAX(age_hours) AS max_age,
                           MAX({checkpoint_expression}) AS max_checkpoint
                    FROM metric_snapshots WHERE {legacy_publication_clause}
                      content_id=? AND platform=?""",
                (row["content_id"], row["platform"]),
            ).fetchone()
            legacy_snapshot_used = latest_row["max_checkpoint"] is not None
        latest_age = latest_row["max_age"]
        latest_checkpoint = latest_row["max_checkpoint"]
        elapsed = [checkpoint for checkpoint in checkpoints_hours if checkpoint <= age_hours]
        newer = [
            checkpoint for checkpoint in elapsed
            if latest_checkpoint is None or checkpoint > float(latest_checkpoint)
        ]
        planned = {
            **item,
            "current_age_hours": round(age_hours, 3),
            "latest_snapshot_age_hours": float(latest_age) if latest_age is not None else None,
            "latest_checkpoint_hours": (
                float(latest_checkpoint) if latest_checkpoint is not None else None
            ),
            "legacy_snapshot_used": legacy_snapshot_used,
        }
        if newer:
            checkpoint = max(newer)
            analytics_days = min(365, max(1, math.ceil(age_hours / 24)))
            due.append({
                **planned,
                "checkpoint_hours": checkpoint,
                "analytics_days": analytics_days,
                "request": postiz_metrics.endpoint_for(row["postiz_post_id"], analytics_days),
            })
        else:
            reason = "no checkpoint elapsed" if not elapsed else "newest elapsed checkpoint already recorded"
            not_due.append({**planned, "reason": reason})

    overdue = conn.execute(
        """SELECT p.*, c.account FROM publications p
           JOIN contents c ON c.content_id=p.content_id
           WHERE c.account=? AND p.status<>'published' AND p.status<>'cancelled'
             AND p.scheduled_at IS NOT NULL ORDER BY p.scheduled_at,p.publication_id""",
        (account,),
    ).fetchall()
    for row in overdue:
        scheduled = parse_time(row["scheduled_at"], "scheduled_at")
        if scheduled < now:
            reconciliation.append({
                "publication_id": row["publication_id"],
                "content_id": row["content_id"],
                "platform": row["platform"],
                "channel": row["channel"],
                "postiz_post_id": row["postiz_post_id"],
                "scheduled_at": row["scheduled_at"],
                "status": row["status"],
                "reason": "scheduled time passed but publication is not marked published",
            })

    drafts = conn.execute(
        """SELECT p.* FROM publications p
           JOIN contents c ON c.content_id=p.content_id
           WHERE c.account=? AND p.provider='postiz'
             AND p.status='draft' AND p.mode='draft'
             AND p.postiz_post_id IS NOT NULL
           ORDER BY p.created_at,p.publication_id""",
        (account,),
    ).fetchall()
    for row in drafts:
        reconciliation.append({
            "publication_id": row["publication_id"],
            "content_id": row["content_id"],
            "platform": row["platform"],
            "channel": row["channel"],
            "postiz_post_id": row["postiz_post_id"],
            "created_at": row["created_at"],
            "status": row["status"],
            "reason": "Postiz draft may have been published manually",
        })
    return {
        "due": due,
        "not_due": not_due,
        "needs_reconciliation": reconciliation,
        "published_candidates": len(published_rows),
    }


def make_client() -> PostizClient:
    requests = c.require("requests")
    key = c.env("POSTIZ_API_KEY")
    return PostizClient(requests, key, os.environ.get("POSTIZ_BASE_URL", DEFAULT_BASE_URL))


def reconcile_publications(
    conn: sqlite3.Connection,
    account: str,
    now: datetime,
    client: PostizClient,
) -> dict[str, Any]:
    """Confirm scheduled or manually published drafts from Postiz evidence."""
    rows = conn.execute(
        """SELECT p.* FROM publications p
           JOIN contents c ON c.content_id=p.content_id
           WHERE c.account=? AND p.provider='postiz'
             AND p.postiz_post_id IS NOT NULL AND (
             (p.status='draft' AND p.mode='draft') OR (
               p.status IN ('scheduled','publishing')
               AND p.scheduled_at IS NOT NULL AND p.scheduled_at<=?
             )
           )
           ORDER BY COALESCE(p.scheduled_at,p.created_at),p.publication_id""",
        (account, now.isoformat()),
    ).fetchall()
    if not rows:
        return {"checked": 0, "reconciled": [], "unresolved": []}
    start = min(
        parse_time(
            row["scheduled_at"] or row["created_at"],
            "scheduled_at" if row["scheduled_at"] else "created_at",
        )
        for row in rows
    ) - timedelta(days=1)
    response = client.list_posts(
        start_date=start.isoformat(),
        end_date=(now + timedelta(days=1)).isoformat(),
    )
    posts = response.get("posts", []) if isinstance(response, dict) else response
    lookup: dict[str, dict[str, Any]] = {}
    for post in posts if isinstance(posts, list) else []:
        if not isinstance(post, dict):
            continue
        post_id = post.get("id") or post.get("postId")
        if post_id:
            lookup[str(post_id)] = post
    reconciled: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for row in rows:
        post = lookup.get(str(row["postiz_post_id"]))
        release_url = (post or {}).get("releaseURL") or (post or {}).get("releaseUrl")
        if not post or not release_url:
            unresolved.append({
                "publication_id": row["publication_id"],
                "content_id": row["content_id"],
                "postiz_post_id": row["postiz_post_id"],
                "reason": "not returned with a release URL",
            })
            continue
        provider_published_at = post.get("publishDate")
        if row["status"] == "draft" and not provider_published_at:
            unresolved.append({
                "publication_id": row["publication_id"],
                "content_id": row["content_id"],
                "postiz_post_id": row["postiz_post_id"],
                "reason": "release URL is present but publishDate is missing",
            })
            continue
        if provider_published_at:
            try:
                provider_time = parse_time(str(provider_published_at), "publishDate")
            except CycleError as exc:
                unresolved.append({
                    "publication_id": row["publication_id"],
                    "content_id": row["content_id"],
                    "postiz_post_id": row["postiz_post_id"],
                    "reason": str(exc),
                })
                continue
            if provider_time > now:
                unresolved.append({
                    "publication_id": row["publication_id"],
                    "content_id": row["content_id"],
                    "postiz_post_id": row["postiz_post_id"],
                    "reason": "publishDate is in the future",
                })
                continue
            published_at = provider_time.isoformat()
        else:
            published_at = row["scheduled_at"]
        try:
            result = content_ledger.record_publication(conn, {
                "publication_id": row["publication_id"],
                "content_id": row["content_id"],
                "provider": row["provider"],
                "channel": row["channel"],
                "platform": row["platform"],
                "postiz_post_id": row["postiz_post_id"],
                "platform_post_id": row["platform_post_id"],
                "url": release_url,
                "mode": row["mode"],
                "status": "published",
                "scheduled_at": row["scheduled_at"],
                "published_at": published_at,
                "published_at_source": (
                    "postiz_publish_date" if provider_published_at else "scheduled_at_fallback"
                ),
                "published_at_confidence": "high" if provider_published_at else "low",
                # A release URL plus Postiz publishDate is observational evidence
                # that a human promoted this Postiz-only draft. This never initiates
                # a platform action and does not fabricate a manifest approval.
                "observed_external_publication": row["status"] == "draft",
            })
        except content_ledger.LedgerError as exc:
            unresolved.append({
                "publication_id": row["publication_id"],
                "content_id": row["content_id"],
                "postiz_post_id": row["postiz_post_id"],
                "reason": str(exc),
                "code": exc.code,
            })
            continue
        reconciled.append(result["publication"])
    return {"checked": len(rows), "reconciled": reconciled, "unresolved": unresolved}


def _error_dict(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, PostizAPIError):
        return {
            "code": "api_error", "message": str(exc), "method": exc.method,
            "url": exc.url, "status": exc.status, "response": pretty_api_body(exc.body),
        }
    if isinstance(exc, content_ledger.LedgerError):
        return {"code": exc.code, "message": str(exc)}
    if isinstance(exc, postiz_metrics.MetricsError):
        return {"code": exc.code, "message": str(exc)}
    return {"code": "error", "message": str(exc)}


def run_cycle(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    now: datetime,
    *,
    live: bool,
    client: PostizClient | None = None,
    client_factory: Callable[[], PostizClient] = make_client,
) -> dict[str, Any]:
    plan = plan_cycle(conn, config["account"], config["metric_checkpoints_hours"], now)
    items: list[dict[str, Any]] = []
    if not live:
        for item in plan["due"]:
            items.append({**item, "status": "planned"})
    else:
        active_client = client
        for item in plan["due"]:
            base = {
                key: item[key]
                for key in ("publication_id", "content_id", "platform", "channel", "postiz_post_id", "checkpoint_hours", "current_age_hours", "analytics_days")
            }
            try:
                if active_client is None:
                    active_client = client_factory()
                result = postiz_metrics.collect_and_record(
                    conn, active_client,
                    content_id=item["content_id"], publication_id=item["publication_id"],
                    platform=item["platform"],
                    post_id=item["postiz_post_id"], days=item["analytics_days"],
                    observed_at=now.isoformat(), age_hours=item["current_age_hours"],
                    checkpoint_hours=item["checkpoint_hours"],
                    **config["decision_thresholds"],
                )
                items.append({
                    **base,
                    "status": "recorded" if result["recorded"]["created"] else "already_recorded",
                    "snapshot": result["recorded"]["snapshot"],
                    "decision": result["decision"]["decision"],
                    "normalization": result["normalization"],
                })
            except Exception as exc:  # each post is an independent recurring job
                items.append({**base, "status": "error", "error": _error_dict(exc)})

    succeeded = sum(item["status"] in ("recorded", "already_recorded") for item in items)
    failed = sum(item["status"] == "error" for item in items)
    return {
        "dry_run": not live,
        "account": config["account"],
        "now": now.isoformat(),
        "metric_checkpoints_hours": config["metric_checkpoints_hours"],
        "decision_thresholds": config["decision_thresholds"],
        "items": items,
        "not_due": plan["not_due"],
        "needs_reconciliation": plan["needs_reconciliation"],
        "summary": {
            "published_candidates": plan["published_candidates"],
            "due": len(plan["due"]),
            "planned": len(items) if not live else 0,
            "processed": len(items) if live else 0,
            "succeeded": succeeded,
            "failed": failed,
            "not_due": len(plan["not_due"]),
            "needs_reconciliation": len(plan["needs_reconciliation"]),
        },
    }


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--db", help="Override config.paths.database.")
    parser.add_argument("--now", help="UTC ISO timestamp override for deterministic runs.")
    parser.add_argument(
        "--reconcile",
        action="store_true",
        help=(
            "With --live, confirm overdue schedules and manually published Postiz drafts "
            "from release evidence."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True)
    mode.add_argument("--live", dest="dry_run", action="store_false")
    return parser


def main() -> None:
    c.set_tool(TOOL)
    args = build_parser().parse_args()
    conn: sqlite3.Connection | None = None
    try:
        config = normalize_config(load_config(args.config))
        db_path = resolve_db_path(config, args.db)
        now = parse_time(args.now)
        if args.dry_run:
            conn = open_readonly_db(db_path)
        else:
            conn = content_ledger.connect_db(db_path)
            content_ledger.initialize_schema(conn)
        client = None
        reconciliation: dict[str, Any] | None = None
        if not args.dry_run and args.reconcile:
            client = make_client()
            try:
                reconciliation = reconcile_publications(conn, config["account"], now, client)
            except Exception as exc:
                reconciliation = {"checked": 0, "reconciled": [], "unresolved": [], "error": _error_dict(exc)}
        result = run_cycle(conn, config, now, live=not args.dry_run, client=client)
        result["reconciliation"] = reconciliation or {
            "enabled": False,
            "note": (
                "Pass --live --reconcile to confirm scheduled releases and manually "
                "published Postiz drafts before collecting metrics."
            ),
        }
        result["db"] = str(db_path)
        c.emit(result)
    except CycleError as exc:
        c.fail(str(exc), code=exc.code)
    except sqlite3.Error as exc:
        c.fail(str(exc), code="storage_error")
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    main()
