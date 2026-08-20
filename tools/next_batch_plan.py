#!/usr/bin/env python3
"""Build the next content allocation from final owned-post decisions.

The planner is intentionally read-only: it opens the content ledger with
SQLite's ``mode=ro``, performs no network calls, and writes only when ``--out``
is supplied.  SCALE posts become controlled, one-axis variants; research
allocations remain explicit queues grounded only in configured queries and an
existing research-cycle manifest.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import quote

import _common as c


TOOL = "next_batch_plan"
REPO_ROOT = Path(__file__).resolve().parents[1]
ACCOUNTS_ROOT = (REPO_ROOT / "workspace" / "accounts").resolve()
MIX_KEYS = (
    "owned_winner_variants",
    "adjacent_external_patterns",
    "new_reddit_tiktok_bets",
)
VARIANT_AXES = (
    "cover_visual",
    "thumb_stop",
    "setting",
    "creator",
    "pacing",
    "payoff",
)


class PlanError(Exception):
    def __init__(self, message: str, code: str = "bad_config") -> None:
        super().__init__(message)
        self.code = code


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        c.fail(message, code="bad_usage", exit_code=2)


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else REPO_ROOT / path).resolve()


def display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path.resolve())


def is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise PlanError(f"Config not found: {path}", "not_found")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PlanError(f"Config is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise PlanError(f"Could not read config: {exc}", "read_failed") from exc
    if not isinstance(value, dict):
        raise PlanError("Config must be a JSON object")
    return value


def string_list(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PlanError(f"{field} must be a JSON array of strings")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise PlanError(f"{field} must contain only strings")
        cleaned = " ".join(item.split())
        if cleaned and cleaned not in result:
            result.append(cleaned)
    return result


def normalized_ratios(value: Any) -> dict[str, Decimal]:
    if not isinstance(value, Mapping):
        raise PlanError("config.weekly_mix must be a JSON object")
    ratios: dict[str, Decimal] = {}
    for key in MIX_KEYS:
        raw = value.get(key)
        if raw is None or isinstance(raw, bool):
            raise PlanError(f"config.weekly_mix.{key} must be a non-negative ratio")
        try:
            ratio = Decimal(str(raw))
        except (InvalidOperation, ValueError) as exc:
            raise PlanError(f"config.weekly_mix.{key} must be a non-negative ratio") from exc
        if not ratio.is_finite() or ratio < 0:
            raise PlanError(f"config.weekly_mix.{key} must be a non-negative ratio")
        ratios[key] = ratio
    total = sum(ratios.values(), Decimal(0))
    if abs(total - Decimal(1)) > Decimal("0.000001"):
        raise PlanError("config.weekly_mix ratios must sum to 1")
    return ratios


def largest_remainder(size: int, ratios: Mapping[str, Decimal | float | int]) -> dict[str, int]:
    """Allocate an exact integer batch with stable Hamilton tie-breaking."""
    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
        raise PlanError("--size must be a positive integer", "bad_input")
    decimal_ratios: dict[str, Decimal] = {}
    for key in MIX_KEYS:
        try:
            decimal_ratios[key] = Decimal(str(ratios[key]))
        except (KeyError, InvalidOperation, ValueError) as exc:
            raise PlanError(f"Missing or invalid ratio: {key}") from exc
        if not decimal_ratios[key].is_finite() or decimal_ratios[key] < 0:
            raise PlanError(f"Missing or invalid ratio: {key}")
    total = sum(decimal_ratios.values(), Decimal(0))
    if total <= 0:
        raise PlanError("weekly_mix ratios must have a positive total")
    quotas = {key: Decimal(size) * decimal_ratios[key] / total for key in MIX_KEYS}
    allocation = {
        key: int(quotas[key].to_integral_value(rounding=ROUND_FLOOR))
        for key in MIX_KEYS
    }
    remainder = size - sum(allocation.values())
    order = sorted(
        MIX_KEYS,
        key=lambda key: (-(quotas[key] - Decimal(allocation[key])), MIX_KEYS.index(key)),
    )
    for key in order[:remainder]:
        allocation[key] += 1
    return allocation


def validate_config(config: Mapping[str, Any], db_override: str | None = None) -> dict[str, Any]:
    account = config.get("account")
    if not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", account):
        raise PlanError("config.account must be a non-empty account slug")
    ratios = normalized_ratios(config.get("weekly_mix"))
    paths = config.get("paths")
    if not isinstance(paths, Mapping):
        raise PlanError("config.paths must be a JSON object")
    db_value = db_override or paths.get("database")
    if not isinstance(db_value, str) or not db_value.strip():
        raise PlanError("Set --db or config.paths.database")
    db_path = resolve_path(db_value)
    account_root = (ACCOUNTS_ROOT / account).resolve()
    if not is_within(db_path, account_root):
        raise PlanError(
            f"Database must be under workspace/accounts/{account}/",
            "unsafe_path",
        )

    research = config.get("research") or {}
    if not isinstance(research, Mapping):
        raise PlanError("config.research must be a JSON object")
    reddit_queries = string_list(research.get("reddit_queries"), "config.research.reddit_queries")
    tiktok_queries = string_list(research.get("tiktok_queries"), "config.research.tiktok_queries")

    output_value = paths.get("research_output")
    research_output: Path | None = None
    if output_value not in (None, ""):
        if not isinstance(output_value, str):
            raise PlanError("config.paths.research_output must be a path string")
        research_output = resolve_path(output_value)
        if not is_within(research_output, account_root):
            raise PlanError(f"config.paths.research_output must be under workspace/accounts/{account}/")

    return {
        "account": account,
        "account_root": account_root,
        "ratios": ratios,
        "database": db_path,
        "research_output": research_output,
        "reddit_queries": reddit_queries,
        "tiktok_queries": tiktok_queries,
    }


def open_readonly_database(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise PlanError(f"Content ledger not found: {path}", "not_found")
    uri = f"file:{quote(str(path), safe='/:')}?mode=ro&immutable=1"
    try:
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
    except sqlite3.Error as exc:
        raise PlanError(f"Could not open content ledger read-only: {exc}", "read_failed") from exc
    required = {"contents", "decisions"}
    present = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('contents','decisions')"
        )
    }
    if present != required:
        connection.close()
        missing = ", ".join(sorted(required - present))
        raise PlanError(f"Content ledger is missing required table(s): {missing}", "bad_database")
    return connection


def json_object(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        decoded = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def finite_number(value: Any) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return float("-inf")
    return parsed if math.isfinite(parsed) else float("-inf")


def scale_winners(connection: sqlite3.Connection, account: str) -> list[dict[str, Any]]:
    """Return one latest final decision per content, then retain/rank SCALE rows."""
    try:
        rows = connection.execute(
            """
            WITH final_ranked AS (
                SELECT d.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY d.content_id
                           ORDER BY d.decided_at DESC, d.decision_id DESC
                       ) AS final_rank
                FROM decisions AS d
                WHERE d.is_final = 1
            )
            SELECT c.content_id, c.experiment_id, c.title, c.hook, c.format,
                   c.manifest_json, d.decision_id, d.decided_at, d.verdict,
                   d.reach_ratio, d.intent_rate
            FROM contents AS c
            JOIN final_ranked AS d ON d.content_id = c.content_id AND d.final_rank = 1
            WHERE c.account = ?
            """,
            (account,),
        ).fetchall()
    except sqlite3.Error as exc:
        raise PlanError(f"Could not read ledger decisions: {exc}", "bad_database") from exc

    winners: list[dict[str, Any]] = []
    for row in rows:
        if str(row["verdict"]).upper() != "SCALE":
            continue
        manifest = json_object(row["manifest_json"])
        message = None
        for field in ("message", "core_message", "creative_message"):
            value = manifest.get(field)
            if value not in (None, ""):
                message = value
                break
        winners.append({
            "content_id": row["content_id"],
            "experiment_id": row["experiment_id"],
            "title": row["title"],
            "hook": row["hook"],
            "format": row["format"],
            "message": message,
            "decision_id": row["decision_id"],
            "decided_at": row["decided_at"],
            "reach_ratio": row["reach_ratio"],
            "intent_rate": row["intent_rate"],
        })
    winners.sort(
        key=lambda item: (
            -finite_number(item["reach_ratio"]),
            -finite_number(item["intent_rate"]),
            item["content_id"],
        )
    )
    return winners


def used_variant_axes(connection: sqlite3.Connection, parent_ids: Sequence[str]) -> dict[str, set[str]]:
    result = {content_id: set() for content_id in parent_ids}
    if not parent_ids:
        return result
    placeholders = ",".join("?" for _ in parent_ids)
    try:
        rows = connection.execute(
            f"SELECT parent_content_id, variant_axis, manifest_json FROM contents "
            f"WHERE parent_content_id IN ({placeholders})",
            list(parent_ids),
        ).fetchall()
    except sqlite3.Error as exc:
        raise PlanError(f"Could not inspect owned variants: {exc}", "bad_database") from exc
    for row in rows:
        axis = row["variant_axis"]
        if not axis:
            axis = json_object(row["manifest_json"]).get("variant_axis")
        normalized = str(axis or "").strip().lower().replace("-", "_").replace(" ", "_")
        if normalized in VARIANT_AXES:
            result[row["parent_content_id"]].add(normalized)
    return result


def next_axis(used: set[str]) -> str | None:
    return next((axis for axis in VARIANT_AXES if axis not in used), None)


def latest_research_manifest(output: Path | None) -> Path | None:
    if output is None or not output.is_dir():
        return None
    candidates = [path for path in output.rglob("*-research-cycle.json") if path.is_file()]
    if not candidates:
        return None

    def manifest_key(path: Path) -> tuple[str, str, str]:
        run_date = ""
        completed_at = ""
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                run_date = str(payload.get("run_date") or "")
                completed_at = str(payload.get("completed_at") or payload.get("started_at") or "")
        except (OSError, json.JSONDecodeError):
            pass
        return (run_date, completed_at, str(path))

    return max(candidates, key=manifest_key)


def interleaved_queries(reddit: Sequence[str], tiktok: Sequence[str]) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    length = max(len(reddit), len(tiktok), 0)
    for index in range(length):
        if index < len(reddit):
            result.append(("reddit", reddit[index]))
        if index < len(tiktok):
            result.append(("tiktok", tiktok[index]))
    return result


def research_items(
    bucket: str,
    count: int,
    *,
    start_slot: int,
    reddit_queries: Sequence[str],
    tiktok_queries: Sequence[str],
    manifest: Path | None,
) -> list[dict[str, Any]]:
    if bucket == "adjacent_external_patterns":
        candidates = [("tiktok", query) for query in tiktok_queries]
        if not candidates:
            candidates = [("reddit", query) for query in reddit_queries]
    else:
        candidates = interleaved_queries(reddit_queries, tiktok_queries)
    manifest_value = display_path(manifest) if manifest else None
    configured = {"reddit": list(reddit_queries), "tiktok": list(tiktok_queries)}
    items: list[dict[str, Any]] = []
    for offset in range(count):
        focus = candidates[offset % len(candidates)] if candidates else None
        items.append({
            "slot": start_slot + offset,
            "allocation": bucket,
            "type": "research_queue",
            "status": "queued" if focus else "needs_query",
            "focus": {"platform": focus[0], "query": focus[1]} if focus else None,
            "configured_queries": configured,
            "latest_research_manifest": manifest_value,
            "source_urls": [],
        })
    return items


def build_plan(
    connection: sqlite3.Connection,
    normalized: Mapping[str, Any],
    size: int = 20,
) -> dict[str, Any]:
    allocation = largest_remainder(size, normalized["ratios"])
    winners = scale_winners(connection, str(normalized["account"]))
    axes = used_variant_axes(connection, [winner["content_id"] for winner in winners])
    eligible: list[tuple[dict[str, Any], str]] = []
    exhausted: list[str] = []
    available_by_winner: list[tuple[dict[str, Any], list[str]]] = []
    for winner in winners:
        available = [axis for axis in VARIANT_AXES if axis not in axes[winner["content_id"]]]
        if not available:
            exhausted.append(winner["content_id"])
        else:
            available_by_winner.append((winner, available))
    # Round-robin across ranked winners so one hit can yield several controlled
    # tests without letting a single parent monopolize the whole batch.
    depth = max((len(available) for _, available in available_by_winner), default=0)
    for index in range(depth):
        for winner, available in available_by_winner:
            if index < len(available):
                eligible.append((winner, available[index]))

    items: list[dict[str, Any]] = []
    owned_count = allocation["owned_winner_variants"]
    for offset in range(owned_count):
        slot = offset + 1
        if offset >= len(eligible):
            items.append({
                "slot": slot,
                "allocation": "owned_winner_variants",
                "type": "needs_winner",
                "status": "blocked",
                "reason": "no_unused_scale_winner",
            })
            continue
        winner, axis = eligible[offset]
        items.append({
            "slot": slot,
            "allocation": "owned_winner_variants",
            "type": "owned_winner_variant",
            "status": "ready",
            "parent_content_id": winner["content_id"],
            "experiment_id": winner["experiment_id"],
            "title": winner["title"],
            "locked_fields": {
                "hook": winner["hook"],
                "format": winner["format"],
                "message": winner["message"],
            },
            "variant_axis": axis,
            "previously_used_variant_axes": sorted(
                axes[winner["content_id"]], key=VARIANT_AXES.index
            ),
            "decision": {
                "decision_id": winner["decision_id"],
                "decided_at": winner["decided_at"],
                "verdict": "SCALE",
                "reach_ratio": winner["reach_ratio"],
                "intent_rate": winner["intent_rate"],
            },
        })

    research_manifest = latest_research_manifest(normalized.get("research_output"))
    next_slot = owned_count + 1
    adjacent = research_items(
        "adjacent_external_patterns",
        allocation["adjacent_external_patterns"],
        start_slot=next_slot,
        reddit_queries=normalized["reddit_queries"],
        tiktok_queries=normalized["tiktok_queries"],
        manifest=research_manifest,
    )
    items.extend(adjacent)
    next_slot += len(adjacent)
    items.extend(research_items(
        "new_reddit_tiktok_bets",
        allocation["new_reddit_tiktok_bets"],
        start_slot=next_slot,
        reddit_queries=normalized["reddit_queries"],
        tiktok_queries=normalized["tiktok_queries"],
        manifest=research_manifest,
    ))

    return {
        "schema_version": "1.0",
        "account": normalized["account"],
        "batch_size": size,
        "database": display_path(normalized["database"]),
        "allocation": allocation,
        "latest_research_manifest": display_path(research_manifest) if research_manifest else None,
        "winner_summary": {
            "scale_winners": len(winners),
            "eligible_winners": len(available_by_winner),
            "eligible_variant_slots": len(eligible),
            "exhausted_parent_content_ids": exhausted,
            "unfilled_owned_slots": max(0, owned_count - len(eligible)),
        },
        "items": items,
    }


def write_output(path: Path, payload: Mapping[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        raise PlanError(f"Could not write plan: {exc}", "write_failed") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="Account content-loop config JSON.")
    parser.add_argument("--db", help="Optional read-only ledger override.")
    parser.add_argument("--size", type=int, default=20, help="Exact batch size (default: 20).")
    parser.add_argument("--out", help="Optional JSON output path; no file is written without this flag.")
    return parser


def main() -> None:
    c.set_tool(TOOL)
    args = build_parser().parse_args()
    connection: sqlite3.Connection | None = None
    try:
        config_path = resolve_path(args.config)
        config = load_config(config_path)
        normalized = validate_config(config, args.db)
        connection = open_readonly_database(normalized["database"])
        plan = build_plan(connection, normalized, args.size)
        if args.out:
            output_path = resolve_path(args.out)
            if not is_within(output_path, normalized["account_root"]):
                raise PlanError(
                    f"--out must be under workspace/accounts/{normalized['account']}/",
                    "unsafe_path",
                )
            if output_path in (config_path, normalized["database"]):
                raise PlanError("--out cannot overwrite the config or database", "unsafe_path")
            plan["output"] = display_path(output_path)
            write_output(output_path, plan)
    except PlanError as exc:
        c.fail(str(exc), code=exc.code, exit_code=2 if exc.code in {"bad_config", "bad_input", "bad_usage", "unsafe_path"} else 1)
    except sqlite3.Error as exc:
        c.fail(f"Could not read content ledger: {exc}", code="bad_database")
    finally:
        if connection is not None:
            connection.close()
    c.emit(plan)


if __name__ == "__main__":
    main()
