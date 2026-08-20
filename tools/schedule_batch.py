#!/usr/bin/env python3
"""Plan or execute a collision-safe batch of Postiz deliveries.

The account config selects one explicit policy: Postiz drafts, TikTok upload
drafts, approved scheduling, or approved immediate publishing. Dry-run is the
default and performs no network calls or database writes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import _common as c
import content_ledger
import schedule_post


TOOL = "schedule_batch"
REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEDULE_POST = REPO_ROOT / "tools" / "schedule_post.py"
POLICY_MODES = {
    "draft_only": "draft",
    "draft": "draft",
    "platform_draft": "platform-draft",
    "platform-draft": "platform-draft",
    "approved_schedule": "schedule",
    "schedule": "schedule",
    "approved_now": "now",
    "now": "now",
}
WEEKDAYS = {
    "mon": 0, "monday": 0, "tue": 1, "tuesday": 1,
    "wed": 2, "wednesday": 2, "thu": 3, "thursday": 3,
    "fri": 4, "friday": 4, "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
CONFIDENCE_LEVELS = {"low": 0, "medium": 1, "high": 2}


class BatchError(ValueError):
    def __init__(self, message: str, code: str = "bad_config") -> None:
        super().__init__(message)
        self.code = code


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def resolve_repo_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (REPO_ROOT / path).resolve()


def repo_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path.resolve())


def is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def load_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise BatchError(f"{label} not found: {path}", "not_found")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BatchError(f"{label} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise BatchError(f"{label} must contain a JSON object")
    return payload


def _integration_id(value: Any) -> str:
    result = str(value or "").strip()
    if not result or result == "POSTIZ_INTEGRATION_ID":
        raise BatchError("Every enabled channel needs a real Postiz integration_id")
    return result


def content_format_kind(value: Any) -> str:
    """Map descriptive manifest formats to a stable delivery category."""
    text = " ".join(str(value or "").strip().lower().replace("-", " ").split())
    if "carousel" in text or "photo post" in text:
        return "carousel"
    if "video" in text or "reel" in text:
        return "video"
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def normalize_config(payload: Mapping[str, Any], account_override: str | None = None) -> dict[str, Any]:
    account = str(payload.get("account") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", account):
        raise BatchError("config.account must be an account slug")
    if account_override and account_override != account:
        raise BatchError(f"--account {account_override} does not match config.account {account}")
    try:
        zone = ZoneInfo(str(payload.get("timezone") or "UTC"))
    except ZoneInfoNotFoundError as exc:
        raise BatchError("config.timezone is not a known IANA timezone") from exc
    policy = str(payload.get("publishing_policy") or "draft_only").strip().lower().replace("-", "_")
    mode = POLICY_MODES.get(policy)
    if not mode:
        raise BatchError("publishing_policy must be draft_only, platform_draft, approved_schedule, or approved_now")

    raw_formats = payload.get("allowed_formats")
    allowed_formats: tuple[str, ...] | None = None
    if raw_formats is not None:
        if not isinstance(raw_formats, list) or not raw_formats:
            raise BatchError("config.allowed_formats must be a non-empty array")
        normalized_formats: set[str] = set()
        for raw_format in raw_formats:
            content_format = content_format_kind(raw_format)
            if not re.fullmatch(r"[a-z0-9][a-z0-9_]*", content_format):
                raise BatchError("config.allowed_formats must contain safe format names")
            normalized_formats.add(content_format)
        allowed_formats = tuple(sorted(normalized_formats))

    raw_channels = payload.get("channels")
    if not isinstance(raw_channels, Mapping):
        raise BatchError("config.channels must be an object")
    channels: list[dict[str, Any]] = []
    for platform, raw in raw_channels.items():
        if not isinstance(raw, Mapping) or raw.get("enabled") is False:
            continue
        channel = {
            "platform": str(raw.get("platform") or platform).lower().replace("_", "-"),
            "id": _integration_id(raw.get("integration_id")),
            "settings": dict(raw),
        }
        channels.append(channel)
    channels.sort(key=lambda item: (item["platform"], item["id"]))
    if mode == "platform-draft":
        incompatible = [channel["platform"] for channel in channels if channel["platform"] != "tiktok"]
        if incompatible:
            raise BatchError(
                "platform_draft is TikTok-only; disable incompatible channels: "
                + ", ".join(sorted(set(incompatible)))
            )
    if not channels:
        raise BatchError("No enabled channel is compatible with the publishing policy")

    account_root = (REPO_ROOT / "workspace" / "accounts" / account).resolve()
    paths = payload.get("paths") if isinstance(payload.get("paths"), Mapping) else {}
    db = resolve_repo_path(str(paths.get("database") or account_root / "ops" / "content-loop.sqlite3"))
    postiz_ledger = resolve_repo_path(str(paths.get("postiz_ledger") or account_root / "ops" / "postiz-ledger.jsonl"))
    manifests_root = resolve_repo_path(str(paths.get("ready_root") or account_root / "production" / "ready"))
    for field, path in (("database", db), ("postiz_ledger", postiz_ledger), ("ready_root", manifests_root)):
        if not is_within(path, account_root):
            raise BatchError(f"config.paths.{field} must be under workspace/accounts/{account}/")

    timing = normalize_timing_optimization(
        payload.get("timing_optimization"),
        account_root,
        paths.get("posting_time_analysis"),
    )

    return {
        "account": account,
        "account_root": account_root,
        "zone": zone,
        "timezone": str(zone),
        "policy": policy,
        "mode": mode,
        "allowed_formats": allowed_formats,
        "channels": channels,
        "posting_slots": normalize_slots(payload.get("posting_slots") or []),
        "db": db,
        "postiz_ledger": postiz_ledger,
        "manifests_root": manifests_root,
        "timing_optimization": timing,
    }


def parse_clock(value: Any) -> time:
    text = str(value or "").strip()
    try:
        parsed = time.fromisoformat(text)
    except ValueError as exc:
        raise BatchError(f"Invalid posting slot time: {text!r}; use HH:MM") from exc
    if parsed.tzinfo is not None:
        raise BatchError("Posting slot times must be local wall-clock times without an offset")
    return parsed.replace(second=0, microsecond=0)


def normalize_weekdays(value: Any) -> tuple[int, ...]:
    if value in (None, "", []):
        return tuple(range(7))
    values = value if isinstance(value, list) else [value]
    result: set[int] = set()
    for item in values:
        if isinstance(item, int) and not isinstance(item, bool) and 0 <= item <= 6:
            result.add(item)
        else:
            day = WEEKDAYS.get(str(item).strip().lower())
            if day is None:
                raise BatchError(f"Invalid posting-slot weekday: {item!r}")
            result.add(day)
    return tuple(sorted(result))


def normalize_slots(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise BatchError("config.posting_slots must be a list")
    slots: list[dict[str, Any]] = []
    seen: set[tuple[tuple[int, ...], time]] = set()
    for item in value:
        if isinstance(item, str):
            clock, weekdays = parse_clock(item), tuple(range(7))
        elif isinstance(item, Mapping):
            clock = parse_clock(item.get("time"))
            weekdays = normalize_weekdays(item.get("weekdays", item.get("weekday")))
        else:
            raise BatchError("Each posting slot must be HH:MM or an object with time/weekdays")
        key = (weekdays, clock)
        if key not in seen:
            seen.add(key)
            slots.append({"time": clock, "weekdays": weekdays})
    slots.sort(key=lambda item: (item["time"], item["weekdays"]))
    return slots


def normalize_timing_optimization(
    value: Any,
    account_root: Path,
    default_analysis_path: Any = None,
) -> dict[str, Any]:
    """Validate scheduler policy without requiring analysis data to exist yet."""
    if value in (None, False):
        raw: Mapping[str, Any] = {}
    elif isinstance(value, Mapping):
        raw = value
    else:
        raise BatchError("config.timing_optimization must be an object")

    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise BatchError("timing_optimization.enabled must be true or false")
    confidence = str(raw.get("minimum_confidence") or "high").strip().lower()
    if confidence not in CONFIDENCE_LEVELS:
        raise BatchError("timing_optimization.minimum_confidence must be low, medium, or high")
    minimum_samples = raw.get("minimum_samples", 8)
    minimum_independent_groups = raw.get("minimum_independent_groups", 4)
    top_windows = raw.get("top_windows", 6)
    max_age_days = raw.get("max_age_days", 30)
    exploration_ratio = raw.get("exploration_ratio", 0.2)
    if not isinstance(minimum_samples, int) or isinstance(minimum_samples, bool) or minimum_samples < 1:
        raise BatchError("timing_optimization.minimum_samples must be a positive integer")
    if not isinstance(top_windows, int) or isinstance(top_windows, bool) or top_windows < 1:
        raise BatchError("timing_optimization.top_windows must be a positive integer")
    if (
        not isinstance(minimum_independent_groups, int)
        or isinstance(minimum_independent_groups, bool)
        or minimum_independent_groups < 1
    ):
        raise BatchError("timing_optimization.minimum_independent_groups must be a positive integer")
    if (
        not isinstance(max_age_days, (int, float))
        or isinstance(max_age_days, bool)
        or max_age_days <= 0
    ):
        raise BatchError("timing_optimization.max_age_days must be a positive number")
    if (
        not isinstance(exploration_ratio, (int, float))
        or isinstance(exploration_ratio, bool)
        or not 0 <= exploration_ratio <= 1
    ):
        raise BatchError("timing_optimization.exploration_ratio must be between 0 and 1")
    platform = str(raw.get("platform") or "").strip().lower().replace("_", "-") or None
    analysis_path = resolve_repo_path(
        str(
            raw.get("analysis_path")
            or default_analysis_path
            or account_root / "ops" / "posting-time-analysis.json"
        )
    )
    if not is_within(analysis_path, account_root):
        raise BatchError(
            "timing_optimization.analysis_path must be under the configured account workspace"
        )
    return {
        "enabled": enabled,
        "analysis_path": analysis_path,
        "minimum_confidence": confidence,
        "minimum_samples": minimum_samples,
        "minimum_independent_groups": minimum_independent_groups,
        "top_windows": top_windows,
        "max_age_days": float(max_age_days),
        "exploration_ratio": float(exploration_ratio),
        "platform": platform,
    }


def _timing_result(
    policy: Mapping[str, Any],
    *,
    status: str,
    source: str,
    reason: str | None = None,
    message: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "enabled": bool(policy.get("enabled")),
        "status": status,
        "source": source,
        "analysis": repo_path(Path(policy["analysis_path"])),
        "minimum_confidence": policy["minimum_confidence"],
        "minimum_samples": policy["minimum_samples"],
        "minimum_independent_groups": policy["minimum_independent_groups"],
        "top_windows": policy["top_windows"],
        "max_age_days": policy["max_age_days"],
        "exploration": {
            "ratio": policy["exploration_ratio"],
            "strategy": "stable_content_id_hash",
        },
    }
    if reason:
        result["fallback"] = {"code": reason, "message": message or reason.replace("_", " ")}
    result.update(extra)
    return result


def _analysis_data(payload: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Unwrap a standard tool envelope, rejecting failed or malformed output."""
    if "ok" in payload:
        if payload.get("ok") is not True or not isinstance(payload.get("data"), Mapping):
            return None
        return payload["data"]
    return payload


def parse_analysis_timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _recommendation_platform(
    normalized: Mapping[str, Any], policy: Mapping[str, Any]
) -> tuple[str | None, str | None]:
    if policy.get("platform"):
        return str(policy["platform"]), None
    platforms = sorted({str(item["platform"]) for item in normalized["channels"]})
    if len(platforms) == 1:
        return platforms[0], None
    return None, "platform_required_for_multiple_channels"


def apply_timing_optimization(
    normalized: Mapping[str, Any],
    analysis: Mapping[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Choose learned windows or explicitly fall back to configured slots.

    Analysis is deliberately advisory. Missing or weak evidence cannot stop a
    batch and never changes approval, collision, or execution behavior.
    """
    configured = list(normalized["posting_slots"])
    policy = normalized.get("timing_optimization")
    if not isinstance(policy, Mapping):
        # Keeps programmatic callers compatible with configs normalized before
        # timing optimization existed.
        account_root = Path(normalized.get("account_root") or REPO_ROOT)
        policy = normalize_timing_optimization(None, account_root)
    if normalized.get("mode") != "schedule":
        return configured, _timing_result(policy, status="not_applicable", source="configured")
    if not policy["enabled"]:
        return configured, _timing_result(policy, status="disabled", source="configured")

    if analysis is None:
        try:
            analysis = load_json(Path(policy["analysis_path"]), "Posting-time analysis")
        except BatchError as exc:
            return configured, _timing_result(
                policy,
                status="fallback",
                source="configured",
                reason="analysis_unavailable",
                message=str(exc),
            )
    data = _analysis_data(analysis)
    if not isinstance(data, Mapping):
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="invalid_analysis",
            message="The analysis is not a successful JSON tool envelope.",
        )
    if str(data.get("status") or "").lower() != "ready":
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="analysis_not_ready",
            message="Posting-time analysis has not reached ready status.",
        )
    if str(data.get("account") or "") != str(normalized.get("account") or ""):
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="account_mismatch",
            message="Posting-time analysis belongs to a different account.",
        )
    if str(data.get("timezone") or "") != str(normalized.get("timezone") or ""):
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="timezone_mismatch",
            message="Posting-time analysis uses a different timezone.",
        )
    generated_at = parse_analysis_timestamp(data.get("generated_at"))
    if generated_at is None:
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="analysis_timestamp_invalid",
            message="Posting-time analysis needs an offset-aware generated_at timestamp.",
        )
    reference = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    generated_utc = generated_at.astimezone(timezone.utc)
    age_seconds = (reference - generated_utc).total_seconds()
    age_days = max(0.0, age_seconds / 86_400)
    freshness = {
        "generated_at": generated_utc.isoformat().replace("+00:00", "Z"),
        "age_days": round(age_days, 3),
    }
    if age_seconds < -3_600:
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="analysis_from_future",
            message="Posting-time analysis timestamp is more than one hour in the future.",
            **freshness,
        )
    if age_days > policy["max_age_days"]:
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="analysis_stale",
            message=(
                f"Posting-time analysis is {age_days:.1f} days old; "
                f"the limit is {policy['max_age_days']:g} days."
            ),
            **freshness,
        )
    platform, platform_error = _recommendation_platform(normalized, policy)
    if platform_error:
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason=platform_error,
            message="Set timing_optimization.platform when a batch spans multiple platforms.",
            **freshness,
        )
    recommendations = data.get("recommendations")
    section = recommendations.get(platform) if isinstance(recommendations, Mapping) else None
    if not isinstance(section, Mapping) or str(section.get("status") or "").lower() != "ready":
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="platform_analysis_not_ready",
            message=f"No ready posting-window analysis exists for {platform}.",
            platform=platform,
            **freshness,
        )
    windows = section.get("windows")
    if not isinstance(windows, list):
        windows = []

    qualified: list[dict[str, Any]] = []
    rejected = {
        "bad_window": 0,
        "low_confidence": 0,
        "insufficient_samples": 0,
        "insufficient_independent_groups": 0,
        "non_positive_effect": 0,
        "not_ready": 0,
    }
    minimum_level = CONFIDENCE_LEVELS[policy["minimum_confidence"]]
    for raw in windows:
        if not isinstance(raw, Mapping):
            rejected["bad_window"] += 1
            continue
        window_status = str(raw.get("status") or "ready").strip().lower()
        if window_status not in {"ready", "recommended"}:
            rejected["not_ready"] += 1
            continue
        confidence = str(raw.get("confidence") or "").strip().lower()
        if confidence not in CONFIDENCE_LEVELS or CONFIDENCE_LEVELS[confidence] < minimum_level:
            rejected["low_confidence"] += 1
            continue
        sample_size = raw.get("sample_size", raw.get("n"))
        if not isinstance(sample_size, int) or isinstance(sample_size, bool) or sample_size < policy["minimum_samples"]:
            rejected["insufficient_samples"] += 1
            continue
        independent_groups = raw.get("independent_groups")
        if (
            not isinstance(independent_groups, int)
            or isinstance(independent_groups, bool)
            or independent_groups < policy["minimum_independent_groups"]
        ):
            rejected["insufficient_independent_groups"] += 1
            continue
        score_value = raw.get("score")
        lower_bound = raw.get("score_lower_bound", raw.get("lower_bound"))
        try:
            if score_value is None or float(score_value) <= 1.0:
                rejected["non_positive_effect"] += 1
                continue
            if lower_bound is not None and float(lower_bound) <= 1.0:
                rejected["non_positive_effect"] += 1
                continue
        except (TypeError, ValueError):
            rejected["bad_window"] += 1
            continue
        try:
            weekdays = normalize_weekdays(raw.get("weekday", raw.get("weekdays")))
            clock = parse_clock(raw.get("time"))
            score = float(raw.get("score", 0.0))
        except (BatchError, TypeError, ValueError):
            rejected["bad_window"] += 1
            continue
        if len(weekdays) != 1:
            rejected["bad_window"] += 1
            continue
        qualified.append({
            "weekday": weekdays[0],
            "time": clock.strftime("%H:%M"),
            "sample_size": sample_size,
            "independent_groups": independent_groups,
            "confidence": confidence,
            "score": score,
        })
    qualified.sort(key=lambda item: (-item["score"], -item["sample_size"], item["weekday"], item["time"]))
    selected: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for window in qualified:
        key = (window["weekday"], window["time"])
        if key in seen:
            continue
        seen.add(key)
        selected.append(window)
        if len(selected) >= policy["top_windows"]:
            break
    if not selected:
        return configured, _timing_result(
            policy,
            status="fallback",
            source="configured",
            reason="no_windows_meet_thresholds",
            message="No posting window met the configured status, sample, and confidence thresholds.",
            platform=platform,
            rejected=rejected,
            **freshness,
        )
    learned = normalize_slots([
        {"weekday": item["weekday"], "time": item["time"]} for item in selected
    ])
    return learned, _timing_result(
        policy,
        status="applied",
        source="learned",
        platform=platform,
        selected_windows=selected,
        rejected=rejected,
        **freshness,
    )


def parse_now(value: str | None, zone: ZoneInfo, from_date: str | None = None) -> datetime:
    if from_date:
        try:
            day = date.fromisoformat(from_date)
        except ValueError as exc:
            raise BatchError("--from-date must use YYYY-MM-DD", "bad_input") from exc
        return datetime.combine(day, time.min, tzinfo=zone)
    if not value:
        return datetime.now(zone)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BatchError("--now must be an ISO-8601 datetime", "bad_input") from exc
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def generate_slots(slot_rules: list[dict[str, Any]], start: datetime, count: int, horizon_days: int = 370) -> list[datetime]:
    if count <= 0:
        return []
    result: list[datetime] = []
    for offset in range(horizon_days + 1):
        day = (start + timedelta(days=offset)).date()
        for rule in slot_rules:
            if day.weekday() not in rule["weekdays"]:
                continue
            candidate = datetime.combine(day, rule["time"], tzinfo=start.tzinfo)
            if candidate > start:
                result.append(candidate)
    result.sort()
    if len(result) < count:
        raise BatchError("Not enough future posting slots in the planning horizon")
    return result[:count]


def resolve_material_path(value: Any, manifest_path: Path) -> Path:
    raw = Path(str(value or "")).expanduser()
    candidates = [raw if raw.is_absolute() else REPO_ROOT / raw, manifest_path.parent / raw.name]
    return next((path.resolve() for path in candidates if path.is_file()), candidates[0].resolve())


def load_candidate(manifest_path: Path, mode: str) -> dict[str, Any]:
    manifest = load_json(manifest_path, "Content manifest")
    content_id = str(manifest.get("content_id") or "").strip()
    if not content_id:
        raise BatchError(f"Manifest has no content_id: {manifest_path}")
    status = str(manifest.get("status") or "").lower()
    allowed = {"rendered", "approved"} if mode == "draft" else {"approved"}
    if status not in allowed:
        raise BatchError(f"{content_id} is {status or 'unapproved'}; {mode} requires {', '.join(sorted(allowed))}", "not_ready")
    assets = manifest.get("assets")
    if not isinstance(assets, list) or not assets:
        raise BatchError(f"{content_id} has no media assets")
    media = [resolve_material_path(item.get("path"), manifest_path) for item in assets if isinstance(item, Mapping)]
    if len(media) != len(assets):
        raise BatchError(f"{content_id} has malformed asset records")
    try:
        records = schedule_post.media_records([str(path) for path in media])
    except schedule_post.InputError as exc:
        raise BatchError(str(exc), exc.code) from exc
    expected = [{key: item.get(key) for key in ("path", "sha256", "bytes")} for item in assets]
    actual = [{key: item[key] for key in ("path", "sha256", "bytes")} for item in records]
    if expected != actual:
        raise BatchError(f"{content_id} media changed after its manifest was written", "asset_mismatch")
    basis = "\n".join(f"{item['path']}\0{item['sha256']}" for item in expected)
    if hashlib.sha256(basis.encode()).hexdigest() != manifest.get("asset_bundle_sha256"):
        raise BatchError(f"{content_id} has an invalid asset bundle hash", "asset_mismatch")
    caption_path = resolve_material_path(manifest.get("caption"), manifest_path) if manifest.get("caption") else None
    caption = caption_path.read_text(encoding="utf-8") if caption_path and caption_path.is_file() else ""
    if manifest.get("caption_sha256"):
        digest = hashlib.sha256(caption.strip().encode()).hexdigest()
        if digest != manifest["caption_sha256"]:
            raise BatchError(f"{content_id} caption changed after its manifest was written", "caption_mismatch")
    if mode != "draft":
        try:
            schedule_post.validate_approval_manifest(str(manifest_path), records, content_id, caption)
        except schedule_post.InputError as exc:
            raise BatchError(str(exc), exc.code) from exc
    return {
        "content_id": content_id,
        "manifest": manifest,
        "manifest_path": manifest_path.resolve(),
        "media": media,
        "caption_path": caption_path,
        "caption": caption,
        "cover_sha256": records[0]["sha256"],
    }


def discover_candidates(
    root: Path,
    mode: str,
    allowed_formats: tuple[str, ...] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if not root.exists():
        return [], []
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    seen: set[str] = set()
    for path in sorted(root.rglob("content-manifest.json")):
        try:
            candidate = load_candidate(path, mode)
            raw_format = candidate["manifest"].get("format")
            content_format = content_format_kind(raw_format)
            if allowed_formats is not None and content_format not in allowed_formats:
                skipped.append({
                    "manifest": repo_path(path),
                    "content_id": candidate["content_id"],
                    "reason": "format_not_allowed",
                    "message": (
                        f"{str(raw_format or 'unknown')} is not in config.allowed_formats"
                    ),
                })
                continue
            if candidate["content_id"] in seen:
                skipped.append({"manifest": repo_path(path), "reason": "duplicate_content_id"})
                continue
            seen.add(candidate["content_id"])
            candidates.append(candidate)
        except BatchError as exc:
            skipped.append({"manifest": repo_path(path), "reason": exc.code, "message": str(exc)})
    candidates.sort(key=lambda item: (
        str(item["manifest"].get("generated_at") or ""), item["content_id"], repo_path(item["manifest_path"])
    ))
    return candidates, skipped


def local_delivery_state(db_path: Path) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """Return delivered (content, channel) and occupied (channel, UTC minute)."""
    if not db_path.is_file():
        return set(), set()
    uri = f"file:{quote(db_path.resolve().as_posix(), safe='/:')}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "publications" not in tables:
            return set(), set()
        rows = conn.execute(
            "SELECT content_id,channel,status,scheduled_at FROM publications WHERE provider='postiz'"
        ).fetchall()
    finally:
        conn.close()
    delivered = {(row[0], row[1]) for row in rows if row[2] not in ("failed", "cancelled")}
    occupied = {
        (row[1], canonical_minute(row[3]))
        for row in rows if row[2] in ("scheduled", "publishing") and row[3]
    }
    return delivered, occupied


def canonical_minute(value: str) -> str:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(second=0, microsecond=0).isoformat()


def remote_occupied(posts: Any) -> set[tuple[str, str]]:
    rows = posts.get("posts", []) if isinstance(posts, Mapping) else posts
    result: set[tuple[str, str]] = set()
    for post in rows if isinstance(rows, list) else []:
        if not isinstance(post, Mapping) or not post.get("publishDate"):
            continue
        integration = post.get("integration")
        channel = integration.get("id") if isinstance(integration, Mapping) else None
        if channel:
            try:
                result.add((str(channel), canonical_minute(str(post["publishDate"]))))
            except ValueError:
                continue
    return result


def channel_flags(channels: list[dict[str, Any]]) -> list[str]:
    flags: list[str] = []
    for channel in channels:
        flags.extend(["--channel-id", channel["id"], "--platform", f"{channel['id']}={channel['platform']}"])
    tiktok = next((item["settings"] for item in channels if item["platform"] == "tiktok"), None)
    if tiktok:
        if tiktok.get("privacy_level"):
            flags.extend(["--privacy-level", str(tiktok["privacy_level"])])
        if tiktok.get("auto_add_music"):
            flags.extend(["--auto-add-music", str(tiktok["auto_add_music"])])
        if tiktok.get("duet"):
            flags.append("--duet")
        if tiktok.get("stitch"):
            flags.append("--stitch")
        if tiktok.get("comments") is False:
            flags.append("--no-comments")
        if tiktok.get("brand_content"):
            flags.append("--brand-content")
        if tiktok.get("brand_organic"):
            flags.append("--brand-organic")
    instagram = next((item["settings"] for item in channels if item["platform"].startswith("instagram")), None)
    if instagram and instagram.get("post_type"):
        flags.extend(["--instagram-post-type", str(instagram["post_type"])])
    return flags


def build_command(candidate: Mapping[str, Any], normalized: Mapping[str, Any], when: datetime | None, live: bool) -> list[str]:
    channels = list(candidate.get("_channels") or normalized["channels"])
    command = [sys.executable, str(SCHEDULE_POST), *channel_flags(channels)]
    command.extend(["--mode", normalized["mode"], "--content-id", candidate["content_id"]])
    if when is not None:
        command.extend(["--when", when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")])
    if candidate.get("caption_path"):
        command.extend(["--caption-file", str(candidate["caption_path"])])
    else:
        command.extend(["--caption", candidate.get("caption", "")])
    for media in candidate["media"]:
        command.extend(["--media", str(media)])
    command.extend(["--content-manifest", str(candidate["manifest_path"])])
    command.extend(["--ledger", str(normalized["postiz_ledger"])])
    if candidate.get("_allow_content_id_reuse"):
        command.append("--allow-content-id-reuse")
    command.append("--live" if live else "--dry-run")
    return command


def deterministic_exploration(content_id: str, ratio: float) -> bool:
    """Stable sampling that keeps the same content in the same timing lane."""
    if ratio <= 0:
        return False
    if ratio >= 1:
        return True
    value = int.from_bytes(hashlib.sha256(content_id.encode("utf-8")).digest()[:8], "big")
    return value / (1 << 64) < ratio


def timing_lane(
    normalized: Mapping[str, Any], content_id: str
) -> tuple[str, str, list[dict[str, Any]]]:
    effective = list(normalized["posting_slots"])
    configured = list(normalized.get("configured_posting_slots", effective))
    result = normalized.get("timing_optimization_result")
    if not isinstance(result, Mapping):
        return "configured", "timing_optimization_not_evaluated", effective
    if result.get("status") != "applied":
        fallback = result.get("fallback")
        if isinstance(fallback, Mapping) and fallback.get("code"):
            reason = str(fallback["code"])
        elif result.get("status") == "disabled":
            reason = "timing_optimization_disabled"
        else:
            reason = f"timing_optimization_{result.get('status') or 'not_applied'}"
        return "configured", reason, effective
    exploration = result.get("exploration")
    ratio = float(exploration.get("ratio", 0.0)) if isinstance(exploration, Mapping) else 0.0
    if deterministic_exploration(content_id, ratio):
        if configured:
            return "configured_exploration", "deterministic_exploration_sample", configured
        return "learned", "exploration_unavailable_no_configured_slots", effective
    return "learned", "qualified_learned_window", effective


def plan_batch(
    normalized: Mapping[str, Any],
    candidates: list[dict[str, Any]],
    now: datetime,
    limit: int,
    delivered: set[tuple[str, str]] | None = None,
    occupied: set[tuple[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    delivered = set(delivered or set())
    occupied = set(occupied or set())
    eligible: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for candidate in candidates:
        has_prior_delivery = any(
            content_id == candidate["content_id"] for content_id, _ in delivered
        )
        missing_channels = [
            channel for channel in normalized["channels"]
            if (candidate["content_id"], channel["id"]) not in delivered
        ]
        if not missing_channels:
            skipped.append({"content_id": candidate["content_id"], "reason": "already_delivered"})
        else:
            eligible.append({
                **candidate,
                "_channels": missing_channels,
                "_allow_content_id_reuse": has_prior_delivery,
            })
    eligible = eligible[:limit]

    slot_pools: dict[tuple[tuple[tuple[int, ...], str], ...], list[datetime | None]] = {}
    if normalized["mode"] == "schedule":
        if not normalized["posting_slots"]:
            raise BatchError("approved_schedule requires at least one posting_slots entry")

        def pool_for(rules: list[dict[str, Any]]) -> list[datetime | None]:
            key = tuple((tuple(rule["weekdays"]), rule["time"].strftime("%H:%M")) for rule in rules)
            if key not in slot_pools:
                slot_count = limit * max(2, len(rules))
                slot_pools[key] = list(generate_slots(rules, now, slot_count))
            return slot_pools[key]

    plan: list[dict[str, Any]] = []
    used_covers: set[tuple[str, str]] = set()
    last_chosen: datetime | None = None
    for candidate in eligible:
        channel_ids = [item["id"] for item in candidate["_channels"]]
        chosen: datetime | None = None
        timing_source = "not_applicable"
        timing_reason = "delivery_is_not_scheduled"
        if normalized["mode"] == "schedule":
            timing_source, timing_reason, rules = timing_lane(normalized, candidate["content_id"])
            for slot in pool_for(rules):
                assert slot is not None
                if last_chosen is not None and slot <= last_chosen:
                    continue
                minute = canonical_minute(slot.isoformat())
                local_day = slot.astimezone(normalized["zone"]).date().isoformat()
                if any((channel, minute) in occupied for channel in channel_ids):
                    continue
                if (local_day, candidate["cover_sha256"]) in used_covers:
                    continue
                chosen = slot
                for channel in channel_ids:
                    occupied.add((channel, minute))
                used_covers.add((local_day, candidate["cover_sha256"]))
                last_chosen = chosen
                break
            if chosen is None:
                raise BatchError("No collision-free posting slot remained in the planning horizon")
        plan.append({
            "content_id": candidate["content_id"],
            "manifest": repo_path(candidate["manifest_path"]),
            "mode": normalized["mode"],
            "channels": candidate["_channels"],
            "when": chosen.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if chosen else None,
            "local_when": chosen.isoformat() if chosen else None,
            "timing_source": timing_source,
            "timing_reason": timing_reason,
            "command": build_command(candidate, normalized, chosen, live=False),
            "_candidate": candidate,
            "_when": chosen,
        })
    return plan, skipped


def fetch_remote_posts(normalized: Mapping[str, Any], start: datetime, end: datetime, runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> Any:
    command = [
        sys.executable, str(SCHEDULE_POST), "--list-posts",
        "--start", start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "--end", end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    ]
    process = runner(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    try:
        envelope = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise BatchError("Postiz list-posts returned invalid JSON", "postiz_error") from exc
    if process.returncode or not envelope.get("ok"):
        message = (envelope.get("error") or {}).get("message") if isinstance(envelope, dict) else None
        raise BatchError(message or "Could not reconcile occupied Postiz slots", "postiz_error")
    return envelope.get("data", {}).get("posts", [])


def extract_post_ids(response: Any) -> dict[str, str | None]:
    rows = response if isinstance(response, list) else response.get("posts", []) if isinstance(response, Mapping) else []
    result: dict[str, str | None] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        channel = row.get("integration")
        if isinstance(channel, Mapping):
            channel = channel.get("id")
        if channel:
            result[str(channel)] = str(row.get("postId") or row.get("id") or "") or None
    return result


def publication_status(mode: str) -> str:
    return {"draft": "draft", "platform-draft": "queued", "schedule": "scheduled", "now": "published"}[mode]


def execute_plan(
    normalized: Mapping[str, Any],
    plan: list[dict[str, Any]],
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[dict[str, Any]]:
    conn = content_ledger.connect_db(normalized["db"])
    content_ledger.initialize_schema(conn)
    results: list[dict[str, Any]] = []
    try:
        for item in plan:
            candidate = item["_candidate"]
            registration = dict(candidate["manifest"])
            existing = conn.execute(
                "SELECT status,asset_bundle_sha256 FROM contents WHERE content_id=?",
                (item["content_id"],),
            ).fetchone()
            if existing:
                if (
                    existing["asset_bundle_sha256"]
                    and registration.get("asset_bundle_sha256")
                    and existing["asset_bundle_sha256"] != registration["asset_bundle_sha256"]
                ):
                    results.append({
                        "content_id": item["content_id"],
                        "status": "failed",
                        "error": {"code": "content_conflict", "message": "Delivered content ID now points to different asset bytes."},
                        "publications": [],
                    })
                    continue
                # An approved file remains approved on disk after the ledger
                # advances to scheduled/published/measured. Re-registration for
                # another channel must not roll lifecycle state backward.
                registration["status"] = existing["status"]
            try:
                content_ledger.register_content(conn, registration)
            except content_ledger.LedgerError as exc:
                results.append({
                    "content_id": item["content_id"],
                    "status": "failed",
                    "error": {"code": exc.code, "message": str(exc)},
                    "publications": [],
                })
                continue
            command = build_command(candidate, normalized, item["_when"], live=True)
            try:
                process = runner(command, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
            except Exception as exc:
                process = subprocess.CompletedProcess(command, 1, "", str(exc))
            try:
                envelope = json.loads(process.stdout)
            except json.JSONDecodeError:
                envelope = {"ok": False, "error": {"code": "bad_tool_output", "message": process.stdout.strip() or "No JSON output"}}
            ok = process.returncode == 0 and envelope.get("ok") is True
            data = envelope.get("data") if ok else None
            post_ids = extract_post_ids((data or {}).get("response")) if isinstance(data, Mapping) else {}
            missing_ids = [
                channel["id"] for channel in item["channels"]
                if not post_ids.get(channel["id"])
            ] if ok else []
            response_error = None
            if missing_ids:
                ok = False
                response_error = {
                    "code": "bad_postiz_response",
                    "message": "Postiz accepted the request but returned no post ID for: " + ", ".join(missing_ids),
                }
            records = []
            for channel in item["channels"]:
                payload = {
                    "content_id": item["content_id"],
                    "provider": "postiz",
                    "channel": channel["id"],
                    "platform": channel["platform"],
                    "postiz_post_id": post_ids.get(channel["id"]),
                    "mode": normalized["mode"],
                    "status": publication_status(normalized["mode"]) if ok else "failed",
                    "scheduled_at": item["when"] if normalized["mode"] == "schedule" else None,
                    "published_at": datetime.now(timezone.utc).isoformat() if ok and normalized["mode"] == "now" else None,
                }
                try:
                    records.append(content_ledger.record_publication(conn, payload)["publication"])
                except content_ledger.LedgerError as exc:
                    records.append({"channel": channel["id"], "ledger_error": {"code": exc.code, "message": str(exc)}})
                    ok = False
            results.append({
                "content_id": item["content_id"],
                "status": "created" if ok else "failed",
                "command": command,
                "envelope": envelope,
                "error": response_error,
                "stderr": process.stderr.strip(),
                "publications": records,
            })
    finally:
        conn.close()
    return results


def public_plan(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in item.items() if not key.startswith("_")} for item in items]


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--account")
    parser.add_argument("--db", help="Override config.paths.database (must stay inside the account workspace).")
    parser.add_argument("--manifests-root", help="Override the ready-root discovery directory.")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--now", help="Deterministic ISO planning time.")
    parser.add_argument("--from-date", help="Plan from local midnight on YYYY-MM-DD.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="live", action="store_false", help="Plan only (default).")
    mode.add_argument("--live", dest="live", action="store_true", help="Create Postiz deliveries and update ledgers.")
    parser.set_defaults(live=False)
    return parser


def main() -> None:
    c.set_tool(TOOL)
    args = build_parser().parse_args()
    try:
        if args.limit < 1:
            raise BatchError("--limit must be positive", "bad_input")
        config_path = resolve_repo_path(args.config)
        normalized = normalize_config(load_json(config_path, "Config"), args.account)
        if args.db:
            db = resolve_repo_path(args.db)
            if not is_within(db, normalized["account_root"]):
                raise BatchError("--db must stay inside the configured account workspace", "bad_input")
            normalized["db"] = db
        if args.manifests_root:
            root = resolve_repo_path(args.manifests_root)
            if not is_within(root, normalized["account_root"]):
                raise BatchError("--manifests-root must stay inside the configured account workspace", "bad_input")
            normalized["manifests_root"] = root
        now = parse_now(args.now, normalized["zone"], args.from_date)
        normalized["configured_posting_slots"] = list(normalized["posting_slots"])
        effective_slots, timing_result = apply_timing_optimization(normalized, now=now)
        normalized["posting_slots"] = effective_slots
        timing_result["exploration"]["configured_slots_available"] = bool(
            normalized["configured_posting_slots"]
        )
        normalized["timing_optimization_result"] = timing_result
        candidates, discovery_skips = discover_candidates(
            normalized["manifests_root"],
            normalized["mode"],
            normalized["allowed_formats"],
        )
        delivered, occupied = local_delivery_state(normalized["db"])
        if args.live and normalized["mode"] == "schedule":
            possible_rules = [normalized["posting_slots"]]
            if (
                timing_result["status"] == "applied"
                and timing_result["exploration"]["ratio"] > 0
                and normalized["configured_posting_slots"]
            ):
                possible_rules.append(normalized["configured_posting_slots"])
            future_ends = []
            for rules in possible_rules:
                slot_count = args.limit * max(2, len(rules))
                future_ends.append(generate_slots(rules, now, slot_count)[-1])
            posts = fetch_remote_posts(
                normalized,
                now - timedelta(days=1),
                max(future_ends) + timedelta(days=1),
            )
            occupied |= remote_occupied(posts)
        plan, delivery_skips = plan_batch(normalized, candidates, now, args.limit, delivered, occupied)
        base = {
            "dry_run": not args.live,
            "account": normalized["account"],
            "timezone": normalized["timezone"],
            "publishing_policy": normalized["policy"],
            "mode": normalized["mode"],
            "allowed_formats": list(normalized["allowed_formats"]) if normalized["allowed_formats"] else None,
            "timing_optimization": normalized["timing_optimization_result"],
            "database": repo_path(normalized["db"]),
            "postiz_ledger": repo_path(normalized["postiz_ledger"]),
            "discovered": len(candidates),
            "planned": len(plan),
            "skipped": [*discovery_skips, *delivery_skips],
            "plan": public_plan(plan),
            "guardrails": {
                "network": "none" if not args.live else "Postiz only",
                "approval_required": normalized["mode"] != "draft",
                "ai_disclosure": True,
            },
        }
        if not args.live:
            c.emit(base)
        results = execute_plan(normalized, plan)
        created = sum(item["status"] == "created" for item in results)
        c.emit({
            **base,
            "dry_run": False,
            "results": results,
            "summary": {"created": created, "failed": len(results) - created, "total": len(results)},
        })
    except BatchError as exc:
        c.fail(str(exc), code=exc.code, exit_code=2 if exc.code in {"bad_input", "bad_config"} else 1)
    except (OSError, sqlite3.Error, content_ledger.LedgerError, schedule_post.InputError) as exc:
        code = getattr(exc, "code", "error")
        c.fail(str(exc), code=code)


if __name__ == "__main__":
    main()
