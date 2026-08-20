#!/usr/bin/env python3
"""Find evidence-backed weekday/time windows from owned-post performance.

The analysis is deliberately offline and observational.  It compares posts at
one like-aged checkpoint, normalizes reach within each platform + format
cohort, and shrinks sparse bucket medians toward the neutral reach index of
1.0.  Joint weekday/time recommendations require both a minimum number of
posts and repeated evidence across distinct calendar weeks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any, Iterable, Mapping
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import _common as c


TOOL = "posting_time_analysis"
REPO_ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS_ROOT = (REPO_ROOT / "workspace" / "accounts").resolve()
ACCOUNT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
WEEKDAY_NAMES = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)
DEFAULTS = {
    "checkpoint_hours": 72.0,
    "checkpoint_tolerance_hours": 24.0,
    "time_bucket_minutes": 120,
    "minimum_samples_per_window": 3,
    "minimum_distinct_weeks": 2,
    "minimum_independent_groups": 2,
    "automatic_minimum_samples_per_window": 8,
    "automatic_minimum_independent_groups": 4,
    "prior_strength": 4.0,
    "cohort_prior_strength": 3.0,
    "top_windows": 5,
    "lookback_days": 90.0,
}


class AnalysisError(ValueError):
    def __init__(self, message: str, code: str = "bad_input") -> None:
        super().__init__(message)
        self.code = code


class EnvelopeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def resolve_repo_path(value: str) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = REPO_ROOT / candidate
    return candidate.resolve(strict=False)


def display_path(path: Path) -> str:
    try:
        return str(path.resolve(strict=False).relative_to(REPO_ROOT))
    except ValueError:
        return str(path.resolve(strict=False))


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def load_config(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser()
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AnalysisError(f"Config not found: {source}", "not_found") from exc
    except OSError as exc:
        raise AnalysisError(f"Could not read config: {exc}", "read_failed") from exc
    except json.JSONDecodeError as exc:
        raise AnalysisError(f"Config is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise AnalysisError("Config must be a JSON object")
    return payload


def _finite_number(value: Any, field: str, *, minimum: float, allow_equal: bool = True) -> float:
    if isinstance(value, bool):
        raise AnalysisError(f"{field} must be a number")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise AnalysisError(f"{field} must be a number") from exc
    valid = result >= minimum if allow_equal else result > minimum
    if not math.isfinite(result) or not valid:
        comparison = "at least" if allow_equal else "greater than"
        raise AnalysisError(f"{field} must be {comparison} {minimum:g}")
    return result


def _positive_int(value: Any, field: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool):
        raise AnalysisError(f"{field} must be an integer of at least {minimum}")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise AnalysisError(f"{field} must be an integer of at least {minimum}") from exc
    if isinstance(value, float) and not value.is_integer():
        raise AnalysisError(f"{field} must be an integer of at least {minimum}")
    if result < minimum:
        raise AnalysisError(f"{field} must be an integer of at least {minimum}")
    return result


def normalize_config(
    config: Mapping[str, Any],
    *,
    db_override: str | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    account = config.get("account")
    if not isinstance(account, str) or not ACCOUNT_RE.fullmatch(account):
        raise AnalysisError("config.account must be a safe non-empty account slug")
    timezone_name = config.get("timezone")
    if not isinstance(timezone_name, str) or not timezone_name.strip():
        raise AnalysisError("config.timezone must be an IANA timezone name")
    timezone_name = timezone_name.strip()
    try:
        timezone_info = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise AnalysisError(f"Unknown IANA timezone: {timezone_name}") from exc

    paths = config.get("paths")
    if not isinstance(paths, Mapping):
        raise AnalysisError("config.paths must be a JSON object")
    db_value = db_override or paths.get("database")
    if not isinstance(db_value, str) or not db_value.strip():
        raise AnalysisError("Pass --db or set config.paths.database")
    account_root = (ACCOUNTS_ROOT / account).resolve(strict=False)
    database = resolve_repo_path(db_value)
    if not is_within(database, account_root) or database == account_root:
        raise AnalysisError(
            f"Database must name a file under workspace/accounts/{account}/",
            "unsafe_path",
        )

    section = config.get("posting_time_analysis")
    if section is None:
        # Accept the shorter name so downstream scheduling config can use one
        # consistent term without breaking early adopters of the explicit name.
        section = config.get("timing_analysis") or {}
    if not isinstance(section, Mapping):
        raise AnalysisError("config.posting_time_analysis must be a JSON object")
    supplied = dict(overrides or {})

    def setting(name: str) -> Any:
        value = supplied.get(name)
        return value if value is not None else section.get(name, DEFAULTS[name])

    checkpoint = _finite_number(
        setting("checkpoint_hours"), "checkpoint_hours", minimum=0, allow_equal=False,
    )
    tolerance = _finite_number(
        setting("checkpoint_tolerance_hours"),
        "checkpoint_tolerance_hours",
        minimum=0,
    )
    bucket_minutes = _positive_int(
        setting("time_bucket_minutes"), "time_bucket_minutes", minimum=15,
    )
    if 1440 % bucket_minutes != 0:
        raise AnalysisError("time_bucket_minutes must divide evenly into 1440")
    minimum_samples = _positive_int(
        setting("minimum_samples_per_window"),
        "minimum_samples_per_window",
        minimum=2,
    )
    minimum_weeks = _positive_int(
        setting("minimum_distinct_weeks"), "minimum_distinct_weeks",
    )
    minimum_groups = _positive_int(
        setting("minimum_independent_groups"), "minimum_independent_groups",
    )
    automatic_minimum_samples = _positive_int(
        setting("automatic_minimum_samples_per_window"),
        "automatic_minimum_samples_per_window",
        minimum=2,
    )
    automatic_minimum_groups = _positive_int(
        setting("automatic_minimum_independent_groups"),
        "automatic_minimum_independent_groups",
    )
    if automatic_minimum_samples < minimum_samples:
        raise AnalysisError(
            "automatic_minimum_samples_per_window cannot be below minimum_samples_per_window"
        )
    if automatic_minimum_groups < minimum_groups:
        raise AnalysisError(
            "automatic_minimum_independent_groups cannot be below minimum_independent_groups"
        )
    prior_strength = _finite_number(
        setting("prior_strength"), "prior_strength", minimum=0, allow_equal=False,
    )
    cohort_prior_strength = _finite_number(
        setting("cohort_prior_strength"),
        "cohort_prior_strength",
        minimum=0,
        allow_equal=False,
    )
    lookback_days = _finite_number(
        setting("lookback_days"), "lookback_days", minimum=0,
    )
    top_windows = _positive_int(setting("top_windows"), "top_windows")

    configured_platforms: list[str] = []
    channels = config.get("channels")
    if isinstance(channels, Mapping):
        configured_platforms = sorted(
            str(name).strip().lower() for name in channels if str(name).strip()
        )

    return {
        "account": account,
        "account_root": account_root,
        "timezone": timezone_name,
        "timezone_info": timezone_info,
        "database": database,
        "configured_platforms": configured_platforms,
        "checkpoint_hours": checkpoint,
        "checkpoint_tolerance_hours": tolerance,
        "time_bucket_minutes": bucket_minutes,
        "minimum_samples_per_window": minimum_samples,
        "minimum_distinct_weeks": minimum_weeks,
        "minimum_independent_groups": minimum_groups,
        "automatic_minimum_samples_per_window": automatic_minimum_samples,
        "automatic_minimum_independent_groups": automatic_minimum_groups,
        "prior_strength": prior_strength,
        "cohort_prior_strength": cohort_prior_strength,
        "top_windows": top_windows,
        "lookback_days": lookback_days,
    }


def resolve_output_path(
    value: str,
    normalized: Mapping[str, Any],
    protected_paths: Iterable[Path] = (),
) -> Path:
    output = resolve_repo_path(value)
    account_root = normalized["account_root"]
    if not is_within(output, account_root) or output == account_root:
        raise AnalysisError(
            f"--out must name a file under workspace/accounts/{normalized['account']}/",
            "unsafe_path",
        )
    protected = {Path(normalized["database"]).resolve(strict=False)}
    protected.update(path.resolve(strict=False) for path in protected_paths)
    if output in protected:
        raise AnalysisError("--out cannot overwrite the config or content ledger", "unsafe_path")
    return output


def open_readonly_database(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise AnalysisError(f"Content ledger not found: {path}", "not_found")
    uri = f"file:{quote(str(path.resolve()), safe='/')}?mode=ro&immutable=1"
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
    except sqlite3.Error as exc:
        raise AnalysisError(f"Could not open content ledger read-only: {exc}", "read_failed") from exc
    required = {"contents", "publications", "metric_snapshots"}
    present = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('contents','publications','metric_snapshots')"
        )
    }
    if present != required:
        connection.close()
        missing = ", ".join(sorted(required - present))
        raise AnalysisError(f"Content ledger is missing required table(s): {missing}", "bad_database")
    return connection


def parse_timestamp(value: str, field: str) -> datetime:
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise AnalysisError(f"{field} is not a valid ISO-8601 datetime") from exc
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _bucket_time(local_time: datetime, bucket_minutes: int) -> tuple[int, str]:
    minute_of_day = local_time.hour * 60 + local_time.minute
    bucket = (minute_of_day // bucket_minutes) * bucket_minutes
    return bucket, f"{bucket // 60:02d}:{bucket % 60:02d}"


def _intent_rate(row: sqlite3.Row, reach: int) -> float | None:
    if reach <= 0:
        return None
    if row["saves"] is not None:
        return float(row["saves"]) / reach
    parts = [row[name] for name in ("shares", "follows", "installs") if row[name] is not None]
    return sum(float(value) for value in parts) / reach if parts else None


def _table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error as exc:
        raise AnalysisError(f"Could not inspect {table}: {exc}", "bad_database") from exc


def _independent_groups(
    connection: sqlite3.Connection, account: str,
) -> dict[str, str]:
    """Map each content item to a conservative experiment/lineage group."""
    try:
        rows = connection.execute(
            "SELECT content_id, experiment_id, parent_content_id FROM contents WHERE account = ?",
            (account,),
        ).fetchall()
    except sqlite3.Error as exc:
        raise AnalysisError(f"Could not read content lineage: {exc}", "bad_database") from exc
    by_id = {str(row["content_id"]): row for row in rows}
    result: dict[str, str] = {}
    for content_id in by_id:
        current = content_id
        seen: set[str] = set()
        while current in by_id and current not in seen:
            seen.add(current)
            parent = by_id[current]["parent_content_id"]
            if not parent or str(parent) not in by_id:
                break
            current = str(parent)
        root = by_id.get(current) or by_id[content_id]
        experiment_id = str(root["experiment_id"] or "").strip()
        result[content_id] = (
            f"experiment:{experiment_id}" if experiment_id else f"lineage:{current}"
        )
    return result


def _select_snapshot(
    connection: sqlite3.Connection,
    *,
    publication_id: str,
    content_id: str,
    platform: str,
    publication_group_size: int,
    target: float,
    tolerance: float,
    has_publication_id: bool,
    has_checkpoint_hours: bool,
) -> tuple[sqlite3.Row | None, str | None]:
    """Return first on/after-checkpoint snapshot, with safe attribution."""
    checkpoint_filter = ""
    checkpoint_order = ""
    checkpoint_params: list[Any] = []
    if has_checkpoint_hours:
        checkpoint_filter = " AND (checkpoint_hours IS NULL OR ABS(checkpoint_hours - ?) < 0.000001)"
        checkpoint_order = "CASE WHEN checkpoint_hours IS NULL THEN 1 ELSE 0 END,"
        checkpoint_params.append(target)
    base_sql = f"""
        SELECT * FROM metric_snapshots
        WHERE content_id = ? AND platform = ?
          AND age_hours >= ? AND age_hours <= ?
          {{attribution_filter}}
          {checkpoint_filter}
        ORDER BY {checkpoint_order} age_hours ASC, observed_at ASC, snapshot_id ASC
        LIMIT 1
    """
    base_params: list[Any] = [content_id, platform, target, target + tolerance]
    try:
        if has_publication_id:
            attributed = connection.execute(
                base_sql.format(attribution_filter="AND publication_id = ?"),
                [*base_params, publication_id, *checkpoint_params],
            ).fetchone()
            if attributed is not None:
                return attributed, "publication_id"
            if publication_group_size != 1:
                return None, "ambiguous_unattributed_snapshot"
            legacy = connection.execute(
                base_sql.format(attribution_filter="AND publication_id IS NULL"),
                [*base_params, *checkpoint_params],
            ).fetchone()
            return (legacy, "legacy_unique_content_platform") if legacy is not None else (None, None)
        if publication_group_size != 1:
            return None, "ambiguous_unattributed_snapshot"
        legacy = connection.execute(
            base_sql.format(attribution_filter=""),
            [*base_params, *checkpoint_params],
        ).fetchone()
        return (legacy, "legacy_unique_content_platform") if legacy is not None else (None, None)
    except sqlite3.Error as exc:
        raise AnalysisError(f"Could not read metric snapshots: {exc}", "bad_database") from exc


def select_observations(
    connection: sqlite3.Connection,
    normalized: Mapping[str, Any],
    generated_at: datetime,
) -> tuple[list[dict[str, Any]], dict[str, Any], set[str]]:
    """Select one safely attributed comparable-age snapshot per publication."""
    publication_columns = _table_columns(connection, "publications")
    source_column = (
        "p.published_at_source"
        if "published_at_source" in publication_columns
        else "NULL AS published_at_source"
    )
    confidence_column = (
        "p.published_at_confidence"
        if "published_at_confidence" in publication_columns
        else "NULL AS published_at_confidence"
    )
    try:
        publications = connection.execute(
            f"""
            SELECT p.publication_id, p.content_id, p.platform, p.channel,
                   p.published_at, {source_column}, {confidence_column},
                   c.format, c.experiment_id, c.parent_content_id
            FROM publications AS p
            JOIN contents AS c ON c.content_id = p.content_id
            WHERE c.account = ? AND p.status = 'published'
            ORDER BY p.content_id, p.platform, p.published_at, p.publication_id
            """,
            (normalized["account"],),
        ).fetchall()
    except sqlite3.Error as exc:
        raise AnalysisError(f"Could not read ledger publications: {exc}", "bad_database") from exc

    groups: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
    platforms: set[str] = set(normalized["configured_platforms"])
    for publication in publications:
        platform = str(publication["platform"] or "").strip().lower()
        if platform:
            platforms.add(platform)
        groups[(publication["content_id"], platform)].append(publication)

    excluded: Counter[str] = Counter()
    observations: list[dict[str, Any]] = []
    target = normalized["checkpoint_hours"]
    tolerance = normalized["checkpoint_tolerance_hours"]
    local_zone = normalized["timezone_info"]
    metric_columns = _table_columns(connection, "metric_snapshots")
    has_publication_id = "publication_id" in metric_columns
    has_checkpoint_hours = "checkpoint_hours" in metric_columns
    independent_groups = _independent_groups(connection, normalized["account"])
    lookback_days = normalized["lookback_days"]
    cutoff = generated_at.timestamp() - lookback_days * 86400 if lookback_days > 0 else None

    for (content_id, platform), group in groups.items():
        if not platform:
            excluded["missing_platform"] += 1
            continue
        for publication in group:
            if not publication["published_at"]:
                excluded["missing_published_at"] += 1
                continue
            try:
                published = parse_timestamp(publication["published_at"], "published_at")
            except AnalysisError:
                excluded["invalid_published_at"] += 1
                continue
            if published > generated_at:
                excluded["future_published_at"] += 1
                continue
            if cutoff is not None and published.timestamp() < cutoff:
                excluded["outside_lookback"] += 1
                continue
            snapshot, attribution = _select_snapshot(
                connection,
                publication_id=str(publication["publication_id"]),
                content_id=str(content_id),
                platform=platform,
                publication_group_size=len(group),
                target=target,
                tolerance=tolerance,
                has_publication_id=has_publication_id,
                has_checkpoint_hours=has_checkpoint_hours,
            )
            if snapshot is None:
                excluded[attribution or "no_snapshot_at_or_after_checkpoint"] += 1
                continue
            try:
                observed = parse_timestamp(snapshot["observed_at"], "observed_at")
            except AnalysisError:
                excluded["invalid_observed_at"] += 1
                continue
            if observed < published:
                excluded["observed_before_publication"] += 1
                continue
            if observed > generated_at:
                excluded["future_observed_at"] += 1
                continue
            timestamp_age = (observed - published).total_seconds() / 3600
            if abs(timestamp_age - float(snapshot["age_hours"])) > 2:
                excluded["snapshot_age_timestamp_mismatch"] += 1
                continue
            raw_reach = snapshot["views"] if snapshot["views"] is not None else snapshot["impressions"]
            if raw_reach is None:
                excluded["missing_reach"] += 1
                continue
            reach = int(raw_reach)
            if reach < 0:
                excluded["invalid_reach"] += 1
                continue
            local = published.astimezone(local_zone)
            bucket_index, bucket_label = _bucket_time(local, normalized["time_bucket_minutes"])
            iso_year, iso_week, _ = local.isocalendar()
            observation = {
                "publication_id": publication["publication_id"],
                "content_id": content_id,
                "independent_group": independent_groups.get(str(content_id), f"content:{content_id}"),
                "platform": platform,
                "format": str(publication["format"] or "unknown").strip().lower() or "unknown",
                "published_at": published.isoformat(),
                "published_at_source": publication["published_at_source"],
                "published_at_confidence": publication["published_at_confidence"] or "unknown",
                "local_date": local.date().isoformat(),
                "local_time_minutes": local.hour * 60 + local.minute,
                "weekday": local.weekday(),
                "weekday_name": WEEKDAY_NAMES[local.weekday()],
                "time_bucket_index": bucket_index,
                "time": bucket_label,
                "week": f"{iso_year:04d}-W{iso_week:02d}",
                "reach": reach,
                "intent_rate": _intent_rate(snapshot, reach),
                "snapshot_id": snapshot["snapshot_id"],
                "snapshot_attribution": attribution,
                "snapshot_age_hours": float(snapshot["age_hours"]),
                "checkpoint_lateness_hours": float(snapshot["age_hours"]) - target,
            }
            if has_checkpoint_hours:
                observation["snapshot_checkpoint_hours"] = snapshot["checkpoint_hours"]
            observations.append(observation)

    coverage = {
        "published_publications": len(publications),
        "content_platform_groups": len(groups),
        "usable_observations": len(observations),
        "excluded_publications_or_groups": sum(excluded.values()),
        "excluded_by_reason": dict(sorted(excluded.items())),
        "snapshot_schema": {
            "publication_attribution": has_publication_id,
            "checkpoint_intent": has_checkpoint_hours,
        },
        "published_at_sources": dict(sorted(Counter(
            str(row["published_at_source"] or "unknown") for row in observations
        ).items())),
        "published_at_confidence": dict(sorted(Counter(
            str(row["published_at_confidence"] or "unknown") for row in observations
        ).items())),
    }
    return observations, coverage, platforms


def _round(value: float | None, places: int = 4) -> float | None:
    return round(value, places) if value is not None and math.isfinite(value) else None


def _clock_label(minutes: float | int) -> str:
    value = int(round(float(minutes))) % 1440
    return f"{value // 60:02d}:{value % 60:02d}"


def _bootstrap_lower_median(rows: list[dict[str, Any]], repetitions: int = 1000) -> float:
    """Deterministic 90% lower bound, resampling independent creative groups."""
    grouped: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        grouped[row["independent_group"]].append(float(row["normalized_reach"]))
    group_values = [grouped[key] for key in sorted(grouped)]
    seed_material = "|".join(
        f"{row['publication_id']}:{row['normalized_reach']:.12g}" for row in sorted(
            rows, key=lambda item: str(item["publication_id"]),
        )
    )
    seed = int.from_bytes(hashlib.sha256(seed_material.encode("utf-8")).digest()[:8], "big")
    generator = random.Random(seed)
    bootstrapped: list[float] = []
    for _ in range(repetitions):
        sample: list[float] = []
        for _group in group_values:
            sample.extend(group_values[generator.randrange(len(group_values))])
        bootstrapped.append(float(median(sample)))
    bootstrapped.sort()
    index = max(0, math.ceil(0.10 * len(bootstrapped)) - 1)
    return bootstrapped[index]


def normalize_reach(
    observations: list[dict[str, Any]], cohort_prior_strength: float,
) -> list[dict[str, Any]]:
    cohorts: dict[tuple[str, str], list[int]] = defaultdict(list)
    platforms: dict[str, list[int]] = defaultdict(list)
    for observation in observations:
        cohorts[(observation["platform"], observation["format"])].append(observation["reach"])
        platforms[observation["platform"]].append(observation["reach"])
    platform_medians = {key: float(median(values)) for key, values in platforms.items()}
    normalized: list[dict[str, Any]] = []
    for observation in observations:
        key = (observation["platform"], observation["format"])
        format_values = cohorts[key]
        format_median = float(median(format_values))
        platform_median = platform_medians[observation["platform"]]
        format_weight = len(format_values) / (len(format_values) + cohort_prior_strength)
        baseline = format_weight * format_median + (1.0 - format_weight) * platform_median
        if baseline <= 0:
            # There is no meaningful relative index when every cohort post has
            # zero reach.  Keep it out of timing inference rather than inventing
            # a denominator.
            continue
        normalized.append({
            **observation,
            "cohort_sample_size": len(format_values),
            "format_median_reach": format_median,
            "platform_median_reach": platform_median,
            "cohort_baseline_reach": baseline,
            "cohort_format_weight": format_weight,
            "normalized_reach": observation["reach"] / baseline,
        })
    return normalized


def summarize_bucket(
    rows: Iterable[dict[str, Any]],
    *,
    prior_strength: float,
    minimum_samples: int,
    minimum_weeks: int,
    minimum_groups: int,
    automatic_minimum_samples: int,
    automatic_minimum_groups: int,
) -> dict[str, Any]:
    values = list(rows)
    reach_indices = [float(row["normalized_reach"]) for row in values]
    weeks = {row["week"] for row in values}
    independent_groups = {row["independent_group"] for row in values}
    observed_median = float(median(reach_indices))
    weight = len(values) / (len(values) + prior_strength)
    score = 1.0 + weight * (observed_median - 1.0)
    bootstrap_lower_median = _bootstrap_lower_median(values)
    score_lower_bound = 1.0 + weight * (bootstrap_lower_median - 1.0)
    intent_values = [float(row["intent_rate"]) for row in values if row["intent_rate"] is not None]
    directional_ready = (
        len(values) >= minimum_samples
        and len(weeks) >= minimum_weeks
        and len(independent_groups) >= minimum_groups
    )
    automatic_ready = (
        directional_ready
        and len(values) >= automatic_minimum_samples
        and len(independent_groups) >= automatic_minimum_groups
        and score_lower_bound > 1.0
    )
    confidence = (
        "high" if automatic_ready else "medium" if directional_ready else "low"
    )
    return {
        "sample_size": len(values),
        "distinct_weeks": len(weeks),
        "independent_groups": len(independent_groups),
        "confidence": confidence,
        "directional_ready": directional_ready,
        "automatic_ready": automatic_ready,
        "median_normalized_reach": _round(observed_median),
        "score": _round(score),
        "score_lower_bound": _round(score_lower_bound),
        "expected_lift": _round(score - 1.0),
        "win_rate": _round(sum(index > 1.0 for index in reach_indices) / len(reach_indices)),
        "median_reach": _round(float(median(row["reach"] for row in values)), 2),
        "median_intent_rate": _round(float(median(intent_values))) if intent_values else None,
        "shrinkage_weight": _round(weight),
        "median_observed_time": _clock_label(
            median(row["local_time_minutes"] for row in values)
        ),
    }


def _cohort_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["format"]].append(row)
    return [
        {
            "format": format_name,
            "sample_size": len(values),
            "median_reach": _round(float(median(row["reach"] for row in values)), 2),
            "platform_median_reach": _round(values[0]["platform_median_reach"], 2),
            "shrunk_baseline_reach": _round(values[0]["cohort_baseline_reach"], 2),
            "format_weight": _round(values[0]["cohort_format_weight"]),
        }
        for format_name, values in sorted(grouped.items())
    ]


def analyze_platform(rows: list[dict[str, Any]], normalized: Mapping[str, Any]) -> dict[str, Any]:
    minimum_samples = normalized["minimum_samples_per_window"]
    minimum_weeks = normalized["minimum_distinct_weeks"]
    minimum_groups = normalized["minimum_independent_groups"]
    automatic_minimum_samples = normalized["automatic_minimum_samples_per_window"]
    automatic_minimum_groups = normalized["automatic_minimum_independent_groups"]
    prior_strength = normalized["prior_strength"]
    bucket_minutes = normalized["time_bucket_minutes"]

    def summarize(groups: Mapping[Any, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for key, values in groups.items():
            summary = summarize_bucket(
                values,
                prior_strength=prior_strength,
                minimum_samples=minimum_samples,
                minimum_weeks=minimum_weeks,
                minimum_groups=minimum_groups,
                automatic_minimum_samples=automatic_minimum_samples,
                automatic_minimum_groups=automatic_minimum_groups,
            )
            if isinstance(key, tuple):
                weekday, time_index, time_label = key
                summary.update({
                    "weekday": weekday,
                    "weekday_name": WEEKDAY_NAMES[weekday],
                    "time_bucket_index": time_index,
                    "time": summary["median_observed_time"],
                    "bucket_start": time_label,
                    "bucket_end": _clock_label(time_index + bucket_minutes),
                })
            elif isinstance(key, int):
                summary.update({"weekday": key, "weekday_name": WEEKDAY_NAMES[key]})
            else:
                time_index, time_label = key.split("|", 1)
                summary.update({
                    "time_bucket_index": int(time_index),
                    "time": summary["median_observed_time"],
                    "bucket_start": time_label,
                    "bucket_end": _clock_label(int(time_index) + bucket_minutes),
                })
            result.append(summary)
        return result

    weekday_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    time_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    window_groups: dict[tuple[int, int, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        weekday_groups[row["weekday"]].append(row)
        time_groups[f"{row['time_bucket_index']}|{row['time']}"].append(row)
        window_groups[(row["weekday"], row["time_bucket_index"], row["time"])].append(row)

    weekday = sorted(summarize(weekday_groups), key=lambda item: item["weekday"])
    time_of_day = sorted(summarize(time_groups), key=lambda item: item["time_bucket_index"])
    windows = sorted(
        summarize(window_groups),
        key=lambda item: (item["weekday"], item["time_bucket_index"]),
    )
    def public_window(item: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "weekday": item["weekday"],
            "weekday_name": item["weekday_name"],
            "time": item["time"],
            "bucket_start": item["bucket_start"],
            "bucket_end": item["bucket_end"],
            "sample_size": item["sample_size"],
            "distinct_weeks": item["distinct_weeks"],
            "independent_groups": item["independent_groups"],
            "confidence": item["confidence"],
            "score": item["score"],
            "score_lower_bound": item["score_lower_bound"],
            "expected_lift": item["expected_lift"],
            "median_normalized_reach": item["median_normalized_reach"],
            "win_rate": item["win_rate"],
        }

    directional = [
        public_window(item)
        for item in windows
        if item["directional_ready"] and item["score"] is not None and item["score"] > 1.0
    ]
    directional.sort(
        key=lambda item: (-item["score"], -item["sample_size"], item["weekday"], item["time"]),
    )
    directional = directional[: normalized["top_windows"]]
    recommendations = [
        public_window(item)
        for item in windows
        if item["automatic_ready"]
    ]
    recommendations.sort(
        key=lambda item: (-item["score"], -item["sample_size"], item["weekday"], item["time"]),
    )
    recommendations = recommendations[: normalized["top_windows"]]
    status = "ready" if recommendations else "insufficient_data"
    if recommendations:
        reason = None
    elif not rows:
        reason = "no usable comparable-age observations"
    elif not any(item["directional_ready"] for item in windows):
        reason = (
            f"no joint window has at least {minimum_samples} posts across "
            f"{minimum_weeks} distinct weeks and {minimum_groups} independent groups"
        )
    elif directional:
        reason = (
            "directional windows exist, but none meets automatic scheduling thresholds "
            f"({automatic_minimum_samples} posts, {automatic_minimum_groups} independent groups, "
            "and a score lower bound above 1.0)"
        )
    else:
        reason = "no evidence-backed joint window outperformed the neutral reach index"
    return {
        "status": status,
        "reason": reason,
        "observations": len(rows),
        "format_cohorts": _cohort_summary(rows),
        "weekday_breakdown": weekday,
        "time_of_day_breakdown": time_of_day,
        "joint_window_breakdown": windows,
        "directional_windows": directional,
        "windows": recommendations,
    }


def build_analysis(
    connection: sqlite3.Connection,
    normalized: Mapping[str, Any],
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    generated_at = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    selected, coverage, platforms = select_observations(connection, normalized, generated_at)
    observations = normalize_reach(selected, normalized["cohort_prior_strength"])
    unusable_baselines = len(selected) - len(observations)
    if unusable_baselines:
        reasons = dict(coverage["excluded_by_reason"])
        reasons["unusable_zero_cohort_baseline"] = unusable_baselines
        coverage["excluded_publications_or_groups"] += unusable_baselines
        coverage["excluded_by_reason"] = dict(sorted(reasons.items()))
    coverage["normalized_observations"] = len(observations)
    coverage["lookback_days"] = normalized["lookback_days"]

    if observations:
        published_times = sorted(row["published_at"] for row in observations)
        local_dates = sorted(row["local_date"] for row in observations)
        date_range: dict[str, Any] | None = {
            "published_at_start": published_times[0],
            "published_at_end": published_times[-1],
            "local_date_start": local_dates[0],
            "local_date_end": local_dates[-1],
        }
    else:
        date_range = None

    by_platform: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for observation in observations:
        by_platform[observation["platform"]].append(observation)
    platforms.update(by_platform)
    analyses = {
        platform: analyze_platform(by_platform.get(platform, []), normalized)
        for platform in sorted(platforms)
    }
    recommendations = {
        platform: {
            "status": analysis["status"],
            "reason": analysis["reason"],
            "windows": analysis["windows"],
            "directional_windows": analysis["directional_windows"],
        }
        for platform, analysis in analyses.items()
    }
    ready_platforms = [
        platform for platform, value in recommendations.items() if value["status"] == "ready"
    ]
    return {
        "status": "ready" if ready_platforms else "insufficient_data",
        "account": normalized["account"],
        "timezone": normalized["timezone"],
        "generated_at": generated_at.isoformat(),
        "date_range": date_range,
        "method": {
            "checkpoint_hours": normalized["checkpoint_hours"],
            "checkpoint_tolerance_hours": normalized["checkpoint_tolerance_hours"],
            "time_bucket_minutes": normalized["time_bucket_minutes"],
            "minimum_samples_per_window": normalized["minimum_samples_per_window"],
            "minimum_distinct_weeks": normalized["minimum_distinct_weeks"],
            "minimum_independent_groups": normalized["minimum_independent_groups"],
            "automatic_minimum_samples_per_window": normalized[
                "automatic_minimum_samples_per_window"
            ],
            "automatic_minimum_independent_groups": normalized[
                "automatic_minimum_independent_groups"
            ],
            "prior_strength": normalized["prior_strength"],
            "cohort_prior_strength": normalized["cohort_prior_strength"],
            "lookback_days": normalized["lookback_days"],
            "snapshot_selection": (
                "first attributed snapshot at or after the checkpoint within the lateness tolerance"
            ),
            "timestamp_validation": (
                "publication and observation timestamps must be ordered and agree with recorded age within 2 hours"
            ),
            "normalization": (
                "platform+format median reach shrunk toward its platform median before indexing"
            ),
            "score": "window median normalized reach, shrunk toward 1.0 by n/(n+prior_strength)",
            "score_lower_bound": (
                "deterministic one-sided 90% bootstrap lower bound, resampling independent groups"
            ),
            "causality_note": (
                "Observational association, not a causal estimate; creative and audience mix can still confound timing."
            ),
        },
        "coverage": coverage,
        "ready_platforms": ready_platforms,
        "recommendations": recommendations,
        "platform_breakdowns": analyses,
    }


def write_analysis(path: Path, analysis: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = None
    temporary_name = None
    try:
        handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        )
        temporary_name = handle.name
        json.dump(analysis, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        handle = None
        os.replace(temporary_name, path)
    except OSError as exc:
        raise AnalysisError(f"Could not write analysis: {exc}", "write_failed") from exc
    finally:
        if handle is not None:
            handle.close()
        if temporary_name and os.path.exists(temporary_name):
            try:
                os.unlink(temporary_name)
            except OSError:
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = EnvelopeArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="Account content-loop JSON config")
    parser.add_argument("--db", help="Override config.paths.database")
    parser.add_argument("--out", help="Write the raw analysis JSON under the account workspace")
    parser.add_argument("--checkpoint-hours", type=float)
    parser.add_argument("--checkpoint-tolerance-hours", type=float)
    parser.add_argument("--time-bucket-minutes", type=int)
    parser.add_argument("--minimum-samples-per-window", type=int)
    parser.add_argument("--minimum-distinct-weeks", type=int)
    parser.add_argument("--minimum-independent-groups", type=int)
    parser.add_argument("--automatic-minimum-samples-per-window", type=int)
    parser.add_argument("--automatic-minimum-independent-groups", type=int)
    parser.add_argument("--prior-strength", type=float)
    parser.add_argument("--cohort-prior-strength", type=float)
    parser.add_argument("--lookback-days", type=float)
    parser.add_argument("--top-windows", type=int)
    parser.add_argument("--now", help="ISO-8601 analysis time for reproducible runs")
    return parser


def main() -> None:
    c.set_tool(TOOL)
    args = build_parser().parse_args()
    connection: sqlite3.Connection | None = None
    try:
        config = load_config(args.config)
        normalized = normalize_config(
            config,
            db_override=args.db,
            overrides={
                "checkpoint_hours": args.checkpoint_hours,
                "checkpoint_tolerance_hours": args.checkpoint_tolerance_hours,
                "time_bucket_minutes": args.time_bucket_minutes,
                "minimum_samples_per_window": args.minimum_samples_per_window,
                "minimum_distinct_weeks": args.minimum_distinct_weeks,
                "minimum_independent_groups": args.minimum_independent_groups,
                "automatic_minimum_samples_per_window": args.automatic_minimum_samples_per_window,
                "automatic_minimum_independent_groups": args.automatic_minimum_independent_groups,
                "prior_strength": args.prior_strength,
                "cohort_prior_strength": args.cohort_prior_strength,
                "lookback_days": args.lookback_days,
                "top_windows": args.top_windows,
            },
        )
        connection = open_readonly_database(normalized["database"])
        generated_at = parse_timestamp(args.now, "now") if args.now else datetime.now(timezone.utc)
        result = build_analysis(connection, normalized, generated_at)
        if args.out:
            output = resolve_output_path(
                args.out,
                normalized,
                protected_paths=[resolve_repo_path(args.config)],
            )
            write_analysis(output, result)
            result = {**result, "output_path": display_path(output)}
        c.emit(result)
    except AnalysisError as exc:
        c.fail(str(exc), code=exc.code)
    except sqlite3.Error as exc:
        c.fail(str(exc), code="bad_database")
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    main()
