#!/usr/bin/env python3
"""Fetch Postiz post analytics, append a ledger snapshot, and decide next action.

Dry-run is the default and performs no network access, secret lookup, or database
mutation.  Pass ``--live`` for the read-only Postiz GET plus local ledger writes.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import _common as c
import content_ledger
from postiz_client import DEFAULT_BASE_URL, PostizAPIError, PostizClient, pretty_api_body


TOOL = "postiz_metrics"
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$")
CANONICAL_FIELDS = ("views", "likes", "comments", "shares", "saves", "follows", "impressions")
LABEL_ALIASES = {
    "views": ("view", "views", "video view", "video views", "post view", "post views", "play", "plays", "play count"),
    "likes": ("like", "likes", "reaction", "reactions"),
    "comments": ("comment", "comments", "reply", "replies"),
    "shares": ("share", "shares", "repost", "reposts"),
    "saves": ("save", "saves", "bookmark", "bookmarks", "favorite", "favorites"),
    "follows": ("follow", "follows", "followers", "followers gained", "new followers"),
    "impressions": ("impression", "impressions", "reach"),
}
ALIAS_LOOKUP = {
    re.sub(r"[^a-z0-9]+", " ", alias.lower()).strip(): field
    for field, aliases in LABEL_ALIASES.items()
    for alias in aliases
}


class MetricsError(ValueError):
    def __init__(self, message: str, code: str = "bad_input") -> None:
        super().__init__(message)
        self.code = code


def validate_id(value: str, field: str) -> str:
    value = str(value or "").strip()
    if not SAFE_ID_RE.fullmatch(value):
        raise MetricsError(f"{field} must be a non-empty ID containing only letters, numbers, . _ : or -")
    return value


def validate_days(value: int) -> int:
    if not 1 <= value <= 365:
        raise MetricsError("days must be between 1 and 365")
    return value


def _metric_items(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if "label" in payload:
            return [payload]
        for key in ("analytics", "metrics", "data"):
            if isinstance(payload.get(key), list):
                return payload[key]
    raise MetricsError("Postiz analytics response must be a label/data array", "bad_response")


def parse_postiz_analytics(payload: Any) -> list[dict[str, Any]]:
    """Return structurally valid metric series while retaining unusual entries."""
    parsed: list[dict[str, Any]] = []
    for item in _metric_items(payload):
        if not isinstance(item, dict):
            parsed.append({"label": None, "data": [], "raw": item, "parse_error": "metric is not an object"})
            continue
        label = item.get("label")
        data = item.get("data")
        if isinstance(data, dict):
            data = [data]
        parsed.append({
            "label": str(label).strip() if label not in (None, "") else None,
            "data": data if isinstance(data, list) else [],
            "raw": item,
            "parse_error": None if label not in (None, "") and isinstance(data, list) else "missing label or data array",
        })
    return parsed


def _number(value: Any) -> int | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    if number < 0:
        return None
    return int(number)


def _point_date(point: dict[str, Any], index: int) -> tuple[int, str, int]:
    value = point.get("date") or point.get("timestamp") or point.get("observedAt")
    if value not in (None, ""):
        text = str(value)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return (1, parsed.astimezone(timezone.utc).isoformat(), index)
        except ValueError:
            return (1, text, index)
    return (0, "", index)


def _latest_total(points: list[Any]) -> tuple[int | None, dict[str, Any] | None]:
    candidates: list[tuple[tuple[int, str, int], int, dict[str, Any]]] = []
    for index, point in enumerate(points):
        if not isinstance(point, dict):
            continue
        value = None
        for key in ("total", "value", "count", "y"):
            if key in point:
                value = _number(point[key])
                break
        if value is not None:
            candidates.append((_point_date(point, index), value, point))
    if not candidates:
        return None, None
    _, value, point = max(candidates, key=lambda candidate: candidate[0])
    return value, point


def normalize_postiz_analytics(payload: Any) -> dict[str, Any]:
    """Map the latest cumulative point in each Postiz series to ledger fields."""
    parsed = parse_postiz_analytics(payload)
    metrics: dict[str, int] = {}
    mapped_sources: dict[str, list[dict[str, Any]]] = {}
    unmapped: list[Any] = []
    for series in parsed:
        normalized_label = re.sub(r"[^a-z0-9]+", " ", (series["label"] or "").lower()).strip()
        canonical = ALIAS_LOOKUP.get(normalized_label)
        value, point = _latest_total(series["data"])
        if canonical is None or value is None:
            unmapped.append(series["raw"])
            continue
        # Multiple provider labels can describe the same cumulative counter.
        # Keep the maximum and retain every source so the mapping is auditable.
        metrics[canonical] = max(value, metrics.get(canonical, 0))
        mapped_sources.setdefault(canonical, []).append({
            "label": series["label"], "latest_point": point,
        })

    coverage = len(metrics) / len(CANONICAL_FIELDS)
    if coverage >= 0.70:
        confidence = "high"
    elif coverage >= 0.40:
        confidence = "medium"
    elif coverage > 0:
        confidence = "low"
    else:
        confidence = "unknown"
    return {
        "metrics": metrics,
        "data_confidence": confidence,
        "coverage": round(coverage, 4),
        "mapped_sources": mapped_sources,
        "unmapped": unmapped,
        "raw": payload,
    }


def endpoint_for(post_id: str, days: int) -> dict[str, Any]:
    post_id = validate_id(post_id, "post-id")
    days = validate_days(days)
    path = f"/public/v1/analytics/post/{post_id}"
    return {"method": "GET", "path": path, "params": {"date": days}, "endpoint": f"{path}?date={days}"}


def fetch_post_analytics(client: PostizClient, post_id: str, days: int) -> Any:
    request = endpoint_for(post_id, days)
    return client.request(
        "GET", request["path"], retry_safe=True, params=request["params"]
    )


def collect_and_record(
    conn,
    client: PostizClient,
    *,
    content_id: str,
    publication_id: str | None = None,
    platform: str,
    post_id: str,
    days: int = 7,
    observed_at: str | None = None,
    age_hours: float | None = None,
    checkpoint_hours: float | None = None,
    fetch: Callable[[PostizClient, str, int], Any] = fetch_post_analytics,
    min_age_hours: float = 72,
    min_views: int = 500,
    save_rate_target: float = 0.02,
    high_reach_ratio: float = 1.5,
    low_reach_ratio: float = 0.75,
    age_window_hours: float = 24,
    min_baseline: int = 1,
) -> dict[str, Any]:
    content_id = validate_id(content_id, "content-id")
    if publication_id is not None:
        publication_id = validate_id(publication_id, "publication-id")
    platform = validate_id(platform, "platform").lower()
    post_id = validate_id(post_id, "post-id")
    validate_days(days)
    raw = fetch(client, post_id, days)
    normalized = normalize_postiz_analytics(raw)
    snapshot_payload: dict[str, Any] = {
        "content_id": content_id,
        "publication_id": publication_id,
        "platform": platform,
        "observed_at": observed_at or datetime.now(timezone.utc).isoformat(),
        "data_confidence": normalized["data_confidence"],
        **normalized["metrics"],
    }
    if age_hours is not None:
        snapshot_payload["age_hours"] = age_hours
    if checkpoint_hours is not None:
        snapshot_payload["checkpoint_hours"] = checkpoint_hours
    recorded = content_ledger.record_metrics(conn, snapshot_payload)
    decision = content_ledger.decide(
        conn, content_id, platform,
        min_age_hours=min_age_hours,
        min_views=min_views,
        save_rate_target=save_rate_target,
        high_reach_ratio=high_reach_ratio,
        low_reach_ratio=low_reach_ratio,
        age_window_hours=age_window_hours,
        min_baseline=min_baseline,
        snapshot_id=recorded["snapshot"]["snapshot_id"],
    )
    return {
        "request": endpoint_for(post_id, days),
        "normalization": normalized,
        "recorded": recorded,
        "decision": decision,
    }


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Gitignored content-ledger SQLite path.")
    parser.add_argument("--content-id", required=True)
    parser.add_argument("--publication-id")
    parser.add_argument("--platform", required=True)
    parser.add_argument("--post-id", required=True, help="Postiz post ID.")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--observed-at", help="ISO timestamp for this snapshot; defaults to now.")
    parser.add_argument("--age-hours", type=float, help="Otherwise derived from ledger published_at.")
    parser.add_argument("--checkpoint-hours", type=float, help="Intended recurring checkpoint for this snapshot.")
    parser.add_argument("--min-age-hours", type=float, default=72)
    parser.add_argument("--min-views", type=int, default=500)
    parser.add_argument("--save-rate-target", type=float, default=0.02)
    parser.add_argument("--high-reach-ratio", type=float, default=1.5)
    parser.add_argument("--low-reach-ratio", type=float, default=0.75)
    parser.add_argument("--age-window-hours", type=float, default=24)
    parser.add_argument("--min-baseline", type=int, default=1)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True)
    mode.add_argument("--live", dest="dry_run", action="store_false", help="Perform read-only GET and append local results.")
    return parser


def validate_args(args: argparse.Namespace) -> None:
    if not str(args.db).strip():
        raise MetricsError("db must not be empty")
    validate_id(args.content_id, "content-id")
    if args.publication_id:
        validate_id(args.publication_id, "publication-id")
    validate_id(args.platform, "platform")
    validate_id(args.post_id, "post-id")
    validate_days(args.days)
    if args.age_hours is not None and (not math.isfinite(args.age_hours) or args.age_hours < 0):
        raise MetricsError("age-hours must be non-negative")
    if args.checkpoint_hours is not None and (
        not math.isfinite(args.checkpoint_hours) or args.checkpoint_hours <= 0
    ):
        raise MetricsError("checkpoint-hours must be positive")
    if args.min_age_hours < 0 or args.min_views < 0 or args.age_window_hours < 0 or args.min_baseline < 1:
        raise MetricsError("decision age/view/window thresholds must be non-negative and min-baseline at least 1")
    if not 0 <= args.save_rate_target <= 1:
        raise MetricsError("save-rate-target must be between 0 and 1")
    if args.low_reach_ratio < 0 or args.high_reach_ratio <= args.low_reach_ratio:
        raise MetricsError("reach ratios require 0 <= low-reach-ratio < high-reach-ratio")
    if args.observed_at:
        content_ledger.canonical_time(args.observed_at, "observed_at")


def dry_run_result(args: argparse.Namespace) -> dict[str, Any]:
    thresholds = {
        "min_age_hours": args.min_age_hours,
        "min_views": args.min_views,
        "save_rate_target": args.save_rate_target,
        "high_reach_ratio": args.high_reach_ratio,
        "low_reach_ratio": args.low_reach_ratio,
        "age_window_hours": args.age_window_hours,
        "min_baseline": args.min_baseline,
    }
    return {
        "dry_run": True,
        "request": endpoint_for(args.post_id, args.days),
        "would_record": {
            "db": str(Path(args.db).expanduser()),
            "content_id": args.content_id,
            "publication_id": args.publication_id,
            "platform": args.platform.lower(),
            "observed_at": args.observed_at or "<current UTC time>",
            "age_hours": args.age_hours if args.age_hours is not None else "<derive from publication>",
            "checkpoint_hours": args.checkpoint_hours,
        },
        "proposed_mapping": {field: list(LABEL_ALIASES[field]) for field in CANONICAL_FIELDS},
        "decision_thresholds": thresholds,
        "note": "No key read, request sent, database opened, or snapshot written. Re-run with --live.",
    }


def main() -> None:
    c.set_tool(TOOL)
    args = build_parser().parse_args()
    try:
        validate_args(args)
        if args.dry_run:
            c.emit(dry_run_result(args))

        requests = c.require("requests")
        key = c.env("POSTIZ_API_KEY")
        base = os.environ.get("POSTIZ_BASE_URL", DEFAULT_BASE_URL)
        client = PostizClient(requests, key, base)
        conn = content_ledger.connect_db(args.db)
        content_ledger.initialize_schema(conn)
        result = collect_and_record(
            conn, client, content_id=args.content_id, publication_id=args.publication_id,
            platform=args.platform,
            post_id=args.post_id, days=args.days, observed_at=args.observed_at,
            age_hours=args.age_hours, checkpoint_hours=args.checkpoint_hours,
            min_age_hours=args.min_age_hours,
            min_views=args.min_views, save_rate_target=args.save_rate_target,
            high_reach_ratio=args.high_reach_ratio, low_reach_ratio=args.low_reach_ratio,
            age_window_hours=args.age_window_hours, min_baseline=args.min_baseline,
        )
        result["dry_run"] = False
        c.emit(result)
    except MetricsError as exc:
        c.fail(str(exc), code=exc.code)
    except content_ledger.LedgerError as exc:
        c.fail(str(exc), code=exc.code)
    except PostizAPIError as exc:
        c.fail(
            str(exc), code="api_error", method=exc.method, url=exc.url,
            status=exc.status, response=pretty_api_body(exc.body),
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        c.fail(str(exc), code="bad_input")


if __name__ == "__main__":
    main()
