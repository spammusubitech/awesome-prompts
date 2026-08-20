#!/usr/bin/env python3
"""research_cycle - deterministic orchestration for recurring source research.

The orchestrator has two deliberately narrow responsibilities:

1. Turn an account's content-loop config into explicit Reddit and TikTok
   discovery commands.
2. In ``--live`` mode, run those read-only network collectors and retain every
   child envelope in a dated manifest, including partial results and errors.

It never generates content and never invokes a publishing tool.  Dry-run is the
default so a scheduler or human can inspect the exact commands before enabling
network collection.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import _common as c


TOOL_NAME = "research_cycle"
REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ACCOUNTS_ROOT = (REPO_ROOT / "workspace" / "accounts").resolve()
PROVIDERS = {"auto", "brave", "serpapi", "duckduckgo"}


class EnvelopeArgumentParser(argparse.ArgumentParser):
    """Make argument errors conform to the repository JSON envelope contract."""

    def error(self, message: str) -> None:
        c.fail(message, code="bad_input", exit_code=2)


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def resolve_repo_path(value: str) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else REPO_ROOT / path).resolve()


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _string_list(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a JSON array of strings")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{field} must contain only strings")
        normalized = " ".join(item.split())
        if normalized and normalized not in cleaned:
            cleaned.append(normalized)
    return cleaned


def _positive_int(value: Any, field: str, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive integer")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{field} must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a positive integer") from exc
    if parsed < 1:
        raise ValueError(f"{field} must be a positive integer")
    return parsed


def _nonnegative_float(value: Any, field: str, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a non-negative number")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a non-negative number") from exc
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{field} must be a non-negative number")
    return parsed


def load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Config not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Config is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("Config must be a JSON object")
    return payload


def validate_config(config: Mapping[str, Any]) -> dict[str, Any]:
    """Return normalized values needed by this tool; ignore publishing config."""
    account = config.get("account")
    if not isinstance(account, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", account):
        raise ValueError("config.account must be a non-empty account slug")

    research = config.get("research")
    if not isinstance(research, Mapping):
        raise ValueError("config.research must be a JSON object")
    reddit_queries = _string_list(research.get("reddit_queries"), "research.reddit_queries")
    subreddits = _string_list(research.get("subreddits"), "research.subreddits")
    tiktok_queries = _string_list(research.get("tiktok_queries"), "research.tiktok_queries")
    if not reddit_queries and not tiktok_queries:
        raise ValueError("Configure at least one research.reddit_queries or research.tiktok_queries entry")

    paths = config.get("paths")
    if not isinstance(paths, Mapping):
        raise ValueError("config.paths must be a JSON object")
    output_value = paths.get("research_output")
    if not isinstance(output_value, str) or not output_value.strip():
        raise ValueError("config.paths.research_output must be a non-empty path")
    research_output = resolve_repo_path(output_value)
    account_root = (WORKSPACE_ACCOUNTS_ROOT / account).resolve()
    if not _is_within(research_output, account_root):
        raise ValueError(
            "config.paths.research_output must be under "
            f"workspace/accounts/{account}/ (legacy workspace paths are not supported)"
        )

    reddit_provider = str(research.get("reddit_provider") or "auto")
    tiktok_provider = str(research.get("tiktok_provider") or "auto")
    if reddit_provider not in PROVIDERS:
        raise ValueError("research.reddit_provider must be auto, brave, serpapi, or duckduckgo")
    if tiktok_provider not in PROVIDERS:
        raise ValueError("research.tiktok_provider must be auto, brave, serpapi, or duckduckgo")

    reddit_recency = str(research.get("reddit_recency") or "any")
    if reddit_recency not in {"any", "day", "week", "month", "year", "24h", "7d", "30d", "365d"}:
        raise ValueError("research.reddit_recency must be any/day/week/month/year or a supported day alias")

    return {
        "account": account,
        "reddit_queries": reddit_queries,
        "subreddits": subreddits,
        "tiktok_queries": tiktok_queries,
        "research_output": research_output,
        "reddit_provider": reddit_provider,
        "reddit_recency": reddit_recency,
        "reddit_max_results_per_query": _positive_int(
            research.get("reddit_max_results_per_query"),
            "research.reddit_max_results_per_query",
            10,
        ),
        "reddit_max_total_results": _positive_int(
            research.get("reddit_max_total_results"),
            "research.reddit_max_total_results",
            50,
        ),
        "reddit_sleep": _nonnegative_float(
            research.get("reddit_sleep"),
            "research.reddit_sleep",
            0.5,
        ),
        "tiktok_provider": tiktok_provider,
        "tiktok_max_results_per_query": _positive_int(
            research.get("tiktok_max_results_per_query"),
            "research.tiktok_max_results_per_query",
            30,
        ),
        "tiktok_max_total_urls": _positive_int(
            research.get("tiktok_max_total_urls"),
            "research.tiktok_max_total_urls",
            80,
        ),
        "tiktok_sleep": _nonnegative_float(
            research.get("tiktok_sleep"),
            "research.tiktok_sleep",
            0.7,
        ),
    }


def normalize_date(value: str | None) -> str:
    if value is None:
        return date.today().isoformat()
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("--date must use YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError("--date must use YYYY-MM-DD")
    return value


def resolve_manifest_path(normalized: Mapping[str, Any], run_date: str, override: str | None) -> Path:
    research_output = normalized["research_output"]
    path = resolve_repo_path(override) if override else research_output / f"{run_date}-research-cycle.json"
    account_root = (WORKSPACE_ACCOUNTS_ROOT / normalized["account"]).resolve()
    if not _is_within(path, account_root):
        raise ValueError(f"--out must be under workspace/accounts/{normalized['account']}/")
    if path.suffix.lower() != ".json":
        raise ValueError("--out must be a .json file")
    return path


def build_collector_specs(
    normalized: Mapping[str, Any],
    run_date: str,
    python_executable: str = sys.executable,
) -> list[dict[str, Any]]:
    """Build stable command arrays; they are also the dry-run inspection API."""
    run_dir: Path = normalized["research_output"] / run_date
    specs: list[dict[str, Any]] = []

    reddit_queries: Sequence[str] = normalized["reddit_queries"]
    if reddit_queries:
        reddit_out = run_dir / "reddit.json"
        command = [
            python_executable,
            "tools/reddit_research.py",
            "--provider", str(normalized["reddit_provider"]),
            "--recency", str(normalized["reddit_recency"]),
            "--max-results-per-query", str(normalized["reddit_max_results_per_query"]),
            "--max-total-results", str(normalized["reddit_max_total_results"]),
            "--sleep", str(normalized["reddit_sleep"]),
            "--out", rel(reddit_out),
        ]
        for query in reddit_queries:
            command.extend(["--query", query])
        for subreddit in normalized["subreddits"]:
            command.extend(["--subreddit", subreddit])
        specs.append({
            "name": "reddit",
            "tool": "reddit_research",
            "command": command,
            "output": rel(reddit_out),
            "network_access": "read_only_search",
        })

    tiktok_queries: Sequence[str] = normalized["tiktok_queries"]
    if tiktok_queries:
        tiktok_out = run_dir / "tiktok"
        command = [
            python_executable,
            "tools/tiktok_category_discovery.py",
            "--provider", str(normalized["tiktok_provider"]),
            "--date", run_date,
            "--out-dir", rel(tiktok_out),
            "--max-results-per-query", str(normalized["tiktok_max_results_per_query"]),
            "--max-total-urls", str(normalized["tiktok_max_total_urls"]),
            "--sleep", str(normalized["tiktok_sleep"]),
        ]
        for query in tiktok_queries:
            command.extend(["--query", query])
        specs.append({
            "name": "tiktok",
            "tool": "tiktok_category_discovery",
            "command": command,
            "output": rel(tiktok_out),
            "network_access": "read_only_search",
        })
    return specs


def _reported_errors(envelope: Mapping[str, Any]) -> list[Any]:
    if envelope.get("ok") is False:
        error = envelope.get("error")
        return [error] if error is not None else [{"code": "child_failed", "message": "Child returned ok=false."}]
    data = envelope.get("data")
    if not isinstance(data, Mapping):
        return []
    errors = data.get("errors")
    if isinstance(errors, list) and errors:
        return list(errors)
    error_count = data.get("error_count")
    if isinstance(error_count, int) and error_count > 0:
        return [{
            "code": "collector_reported_errors",
            "message": f"Collector reported {error_count} provider error(s).",
            "count": error_count,
            "report": data.get("report"),
        }]
    return []


def run_collector(
    spec: Mapping[str, Any],
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Run one command and retain valid, invalid, and partial child output."""
    run = runner or subprocess.run
    command = list(spec["command"])
    base = {
        "name": spec["name"],
        "tool": spec["tool"],
        "command": command,
        "output": spec.get("output"),
    }
    try:
        process = run(
            command,
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            **base,
            "status": "failed",
            "exit_code": None,
            "errors": [{
                "code": "child_execution_failed",
                "message": str(exc),
                "type": type(exc).__name__,
            }],
            "envelope": None,
            "stdout": "",
            "stderr": "",
        }

    stdout = process.stdout or ""
    stderr = process.stderr or ""
    try:
        parsed = json.loads(stdout)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("ok"), bool):
            raise ValueError("Child output was not a tool envelope.")
        envelope: dict[str, Any] | None = parsed
    except (json.JSONDecodeError, ValueError) as exc:
        return {
            **base,
            "status": "failed",
            "exit_code": process.returncode,
            "errors": [{
                "code": "bad_tool_output",
                "message": str(exc),
            }],
            "envelope": None,
            "stdout": stdout,
            "stderr": stderr,
        }

    errors = _reported_errors(envelope)
    if process.returncode != 0:
        errors.append({
            "code": "nonzero_exit",
            "message": f"Child exited with status {process.returncode}.",
        })
    if envelope.get("ok") is False or process.returncode != 0:
        status = "failed"
    elif errors:
        status = "partial"
    else:
        status = "ok"
    return {
        **base,
        "status": status,
        "exit_code": process.returncode,
        "errors": errors,
        "envelope": envelope,
        "stdout": None,
        "stderr": stderr or None,
    }


def execute_collectors(
    specs: Sequence[Mapping[str, Any]],
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> list[dict[str, Any]]:
    """Run every collector even if an earlier collector fails."""
    return [run_collector(spec, runner=runner) for spec in specs]


def summarize(results: Sequence[Mapping[str, Any]]) -> dict[str, int | str]:
    counts = {
        "ok": sum(1 for result in results if result.get("status") == "ok"),
        "partial": sum(1 for result in results if result.get("status") == "partial"),
        "failed": sum(1 for result in results if result.get("status") == "failed"),
    }
    if counts["failed"] == len(results):
        status = "failed"
    elif counts["failed"] or counts["partial"]:
        status = "partial"
    else:
        status = "ok"
    return {"status": status, **counts, "total": len(results)}


def write_manifest(path: Path, manifest: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _build_parser() -> argparse.ArgumentParser:
    parser = EnvelopeArgumentParser(description="Plan or run the recurring Reddit/TikTok research cycle.")
    parser.add_argument("--config", required=True, help="Content-loop account config JSON.")
    parser.add_argument("--date", help="Run date in YYYY-MM-DD form (default: today).")
    parser.add_argument("--out", help="Optional run-manifest JSON path override.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="live", action="store_false", help="Print the plan without running collectors (default).")
    mode.add_argument("--live", dest="live", action="store_true", help="Run read-only network collectors and write the manifest.")
    parser.set_defaults(live=False)
    return parser


def main() -> None:
    c.set_tool(TOOL_NAME)
    args = _build_parser().parse_args()
    config_path = resolve_repo_path(args.config)
    try:
        config = load_config(config_path)
        normalized = validate_config(config)
        run_date = normalize_date(args.date)
        manifest_path = resolve_manifest_path(normalized, run_date, args.out)
    except FileNotFoundError as exc:
        c.fail(str(exc), code="not_found")
    except (OSError, ValueError) as exc:
        c.fail(str(exc), code="bad_config", exit_code=2)

    specs = build_collector_specs(normalized, run_date)
    plan = {
        "dry_run": not args.live,
        "mode": "live" if args.live else "dry_run",
        "run_date": run_date,
        "account": normalized["account"],
        "config": rel(config_path),
        "research_output": rel(normalized["research_output"]),
        "manifest": rel(manifest_path),
        "guardrails": {
            "network": "read-only collection; enabled only by --live",
            "content_generation": False,
            "publishing": False,
        },
        "collectors": specs,
    }
    if not args.live:
        c.emit(plan)

    started_at = datetime.now(timezone.utc).isoformat()
    results = execute_collectors(specs)
    completed_at = datetime.now(timezone.utc).isoformat()
    manifest = {
        "schema_version": "1.0",
        **plan,
        "dry_run": False,
        "started_at": started_at,
        "completed_at": completed_at,
        "collectors": results,
        "summary": summarize(results),
    }
    try:
        write_manifest(manifest_path, manifest)
    except OSError as exc:
        c.fail(
            f"Could not write research run manifest: {exc}",
            code="write_failed",
            path=str(manifest_path),
            partial_results=results,
        )
    c.emit(manifest)


if __name__ == "__main__":
    main()
