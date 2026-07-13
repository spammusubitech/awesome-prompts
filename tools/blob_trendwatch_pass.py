#!/usr/bin/env python3
"""blob_trendwatch_pass - Blob wrapper around the repo's research tools.

This script does not try to replace the Trendwatch skill's synthesis step. It
handles the practical local plumbing: collect accounts or manual URLs, run the
offline analytics tools, write competitor/status files, and record graceful
fallbacks when TikTok collection is blocked.

Usage:
  python3 tools/blob_trendwatch_pass.py --handle opal --handle onesecapp --count 30
  python3 tools/blob_trendwatch_pass.py --category-query doomscrolling --category-query "screen time"
  python3 tools/blob_trendwatch_pass.py --manual-url-file workspace/accounts/blob/production/manual-urls/urls.txt
  python3 tools/blob_trendwatch_pass.py --seed-competitors --dry-run
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
DEFAULT_WORKSPACE = REPO_ROOT / "workspace" / "accounts" / "blob" / "trendwatch"
SEED_HANDLES = [
    "opal",
    "jomoapp",
    "screenzenapp",
    "onesecapp",
    "getbrick",
    "clearspace",
    "roots",
    "freedom",
]


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def slug(value: str) -> str:
    return value.strip().lstrip("@").replace("/", "-").replace(" ", "-").lower()


def run_tool(args: list[str], input_payload=None) -> dict:
    cmd = [sys.executable, *args]
    raw_input = None
    if input_payload is not None:
        raw_input = json.dumps(input_payload)
    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        input=raw_input,
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        envelope = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {
            "ok": False,
            "tool": Path(args[0]).stem,
            "error": {
                "code": "bad_tool_output",
                "message": "Tool did not emit parseable JSON.",
                "stdout": proc.stdout[-1000:],
                "stderr": proc.stderr[-1000:],
                "exit_code": proc.returncode,
            },
        }
    if proc.stderr:
        envelope.setdefault("stderr", proc.stderr.strip())
    envelope.setdefault("exit_code", proc.returncode)
    return envelope


def markdown_table(videos: list[dict], limit: int = 10) -> str:
    lines = [
        "| Rank | Date | URL | Views | Engagement | Freshness | Attribution | Hook/caption |",
        "|---|---|---|---:|---:|---|---|---|",
    ]
    for idx, video in enumerate(videos[:limit], start=1):
        caption = (video.get("caption") or "").replace("\n", " ")
        if len(caption) > 90:
            caption = caption[:87] + "..."
        lines.append(
            "| {rank} | {date} | {url} | {views} | {eng} | {fresh} | {attr} | {caption} |".format(
                rank=idx,
                date=(video.get("created") or "")[:10],
                url=video.get("url") or "",
                views=video.get("views") or "",
                eng=video.get("engagement_score") or "",
                fresh=video.get("freshness") or "",
                attr=video.get("attribution") or "",
                caption=caption.replace("|", "/"),
            )
        )
    return "\n".join(lines)


def write_competitor_file(workspace: Path, handle: str, account: dict, stats: dict, engagement: dict) -> Path:
    path = workspace / "competitors" / f"{slug(handle)}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    videos = engagement.get("videos") or []
    summary = engagement.get("summary") or {}
    data = stats.get("data") or {}
    lines = [
        f"# @{slug(handle)}",
        "",
        f"_Last updated: {date.today().isoformat()}_",
        "",
        f"- **Source**: {account.get('source', 'unknown')}",
        f"- **Followers**: {data.get('follower_count') or account.get('follower_count') or 'unknown'}",
        f"- **Follower bucket**: {data.get('follower_bucket') or 'unknown'}",
        f"- **Median views**: {data.get('account_median_views') or 'unknown'}",
        f"- **Format-attributable videos in pull**: {summary.get('format_attributable', 0)}",
        f"- **Fresh/rising or peak videos in pull**: {summary.get('fresh_or_peak', 0)}",
        "",
        "## Top Videos By Engagement x Recency",
        "",
        markdown_table(videos),
        "",
        "## Signals",
        "",
        "```json",
        json.dumps(data.get("signals", {}), indent=2, ensure_ascii=False),
        "```",
        "",
        "## Next Synthesis Notes",
        "- Decompose only videos with format-attributable or mixed attribution.",
        "- Use this file as source material for `trends/YYYY-MM-DD.md` and `ideas/YYYY-MM-DD.md`.",
        "- If the pull produced no useful videos, add direct post URLs to the manual URL fallback file.",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def collect_handle(handle: str, args, workspace: Path) -> dict:
    raw_dir = workspace / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    clean = slug(handle)

    account_env = run_tool([
        "tools/tiktok_account.py",
        "--handle", clean,
        "--count", str(args.count),
        "--comments", str(args.comments),
        *("--force-ytdlp".split() if args.force_ytdlp else []),
    ])
    if not account_env.get("ok"):
        return {
            "handle": clean,
            "ok": False,
            "stage": "collect",
            "error": account_env.get("error", {}),
        }
    account = account_env["data"]
    raw_path = raw_dir / f"{clean}.json"
    raw_path.write_text(json.dumps(account, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    stats_env = run_tool(["tools/account_stats.py", "--in", str(raw_path)])
    if not stats_env.get("ok"):
        return {
            "handle": clean,
            "ok": False,
            "stage": "account_stats",
            "raw": rel(raw_path),
            "error": stats_env.get("error", {}),
        }

    stats_data = stats_env["data"]
    engagement_env = run_tool([
        "tools/engagement.py",
        "--in", str(raw_path),
        "--top", str(args.top),
        "--follower-count", str(stats_data.get("follower_count") or account.get("follower_count") or 0),
        "--account-median", str(int(stats_data.get("account_median_views") or 0)),
    ])
    if not engagement_env.get("ok"):
        return {
            "handle": clean,
            "ok": False,
            "stage": "engagement",
            "raw": rel(raw_path),
            "error": engagement_env.get("error", {}),
        }

    comp_path = write_competitor_file(workspace, clean, account, stats_env, engagement_env["data"])
    return {
        "handle": clean,
        "ok": True,
        "raw": rel(raw_path),
        "competitor_file": rel(comp_path),
        "n_videos": len(account.get("videos") or []),
        "source": account.get("source"),
    }


def collect_manual_urls(url_file: Path, args, workspace: Path) -> dict:
    raw_dir = workspace / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    metadata_env = run_tool(["tools/video_metadata.py", "--url-file", str(url_file)])
    if not metadata_env.get("ok"):
        return {
            "ok": False,
            "stage": "video_metadata",
            "url_file": rel(url_file),
            "error": metadata_env.get("error", {}),
        }
    raw_path = raw_dir / f"manual-urls-{args.date}.json"
    raw_path.write_text(json.dumps(metadata_env["data"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    engagement_env = run_tool(["tools/engagement.py", "--in", str(raw_path), "--top", str(args.top)])
    if not engagement_env.get("ok"):
        return {
            "ok": False,
            "stage": "engagement",
            "url_file": rel(url_file),
            "raw": rel(raw_path),
            "error": engagement_env.get("error", {}),
        }
    out_path = workspace / "competitors" / f"manual-urls-{args.date}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        "\n".join([
            f"# Manual URL Pull - {args.date}",
            "",
            f"- **Source file**: `{rel(url_file)}`",
            f"- **Raw metadata**: `{rel(raw_path)}`",
            "",
            "## Ranked Videos",
            "",
            markdown_table((engagement_env["data"].get("videos") or []), limit=args.top),
            "",
        ]),
        encoding="utf-8",
    )
    return {
        "ok": True,
        "url_file": rel(url_file),
        "raw": rel(raw_path),
        "competitor_file": rel(out_path),
    }


def collect_category_queries(args, workspace: Path) -> dict | None:
    if not args.category_query and not args.category_query_file:
        return None

    discovery_dir = workspace / "discovery"
    cmd = [
        "tools/tiktok_category_discovery.py",
        "--out-dir", str(discovery_dir),
        "--date", args.date,
        "--provider", args.category_provider,
        "--max-results-per-query", str(args.category_max_results_per_query),
        "--max-total-urls", str(args.category_max_total_urls),
        "--sleep", str(args.category_sleep),
    ]
    for query in args.category_query:
        cmd.extend(["--query", query])
    if args.category_query_file:
        cmd.extend(["--query-file", args.category_query_file])
    for seed_file in args.seed_url_file:
        cmd.extend(["--seed-url-file", seed_file])
    for account in args.exclude_account:
        cmd.extend(["--exclude-account", account])
    if args.include_seed_accounts:
        cmd.append("--include-seed-accounts")

    discovery_env = run_tool(cmd)
    if not discovery_env.get("ok"):
        return {
            "ok": False,
            "stage": "category_discovery",
            "error": discovery_env.get("error", {}),
        }

    discovery_data = discovery_env["data"]
    url_count = discovery_data.get("post_url_count", 0)
    if not url_count:
        return {
            "ok": True,
            "stage": "category_discovery",
            "status": "no_urls",
            "raw": discovery_data.get("report"),
            "competitor_file": discovery_data.get("report"),
            "category_discovery": discovery_data,
        }

    url_file = Path(discovery_data["url_file_abs"])
    result = collect_manual_urls(url_file, args, workspace)
    result["stage"] = "category_discovery_metadata"
    result["category_discovery"] = discovery_data
    result["category_discovery_report"] = discovery_data.get("report")
    result["category_url_count"] = url_count
    return result


def write_status_report(workspace: Path, run_date: str, results: list[dict], dry_run: bool) -> Path:
    path = workspace / "trends" / f"{run_date}-collection-status.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Blob Collection Status - {run_date}",
        "",
        f"- **Generated at**: {datetime.now(timezone.utc).isoformat()}",
        f"- **Dry run**: {str(dry_run).lower()}",
        "",
        "## Results",
        "",
    ]
    for result in results:
        label = result.get("handle") or result.get("url_file") or result.get("stage") or "input"
        if result.get("ok"):
            lines.extend([
                f"### {label}",
                "- **Status**: ok",
                f"- **Stage**: {result.get('stage', 'collect')}",
                f"- **Output**: `{result.get('competitor_file')}`",
                f"- **Raw**: `{result.get('raw', '')}`",
            ])
            if result.get("category_discovery_report"):
                lines.append(f"- **Category discovery**: `{result.get('category_discovery_report')}`")
            if result.get("category_url_count") is not None:
                lines.append(f"- **Category URLs ranked**: {result.get('category_url_count')}")
            if result.get("status"):
                lines.append(f"- **Note**: {result.get('status')}")
            lines.append("")
        else:
            err = result.get("error") or {}
            lines.extend([
                f"### {label}",
                "- **Status**: failed",
                f"- **Stage**: {result.get('stage')}",
                f"- **Error code**: {err.get('code')}",
                f"- **Message**: {err.get('message')}",
                "",
                "Fallback:",
                "- Verify the handle manually.",
                "- Add direct post URLs to `workspace/accounts/blob/production/manual-urls/urls.txt`.",
                "- Run `python3 tools/blob_trendwatch_pass.py --manual-url-file workspace/accounts/blob/production/manual-urls/urls.txt`.",
                "",
            ])
    lines.extend([
        "## Next Step",
        "Ask Codex to read the updated competitor files and synthesize the dated trend report plus Blob ideas.",
        "",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a Blob-local trendwatch collection pass.")
    parser.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
    parser.add_argument("--handle", action="append", default=[], help="TikTok handle without @. Repeatable.")
    parser.add_argument("--handles-file", help="One TikTok handle per line.")
    parser.add_argument("--seed-competitors", action="store_true", help="Use seeded competitor handle guesses.")
    parser.add_argument("--manual-url-file", help="One direct TikTok/Reels/Shorts URL per line.")
    parser.add_argument("--category-query", action="append", default=[], help="Category/search query to discover TikTok URLs. Repeatable.")
    parser.add_argument("--category-query-file", help="One category/search query per line.")
    parser.add_argument("--category-provider", choices=["auto", "duckduckgo", "brave", "serpapi"], default="auto")
    parser.add_argument("--category-max-results-per-query", type=int, default=30)
    parser.add_argument("--category-max-total-urls", type=int, default=80)
    parser.add_argument("--category-sleep", type=float, default=0.7)
    parser.add_argument("--seed-url-file", action="append", default=[], help="Seed URL file whose accounts should be excluded from category discovery.")
    parser.add_argument("--exclude-account", action="append", default=[], help="Additional TikTok handle to exclude from category discovery.")
    parser.add_argument("--include-seed-accounts", action="store_true", help="Keep seed accounts in category discovery results.")
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--comments", type=int, default=0)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--jobs", type=int, default=4, help="Parallel account collection jobs.")
    parser.add_argument("--force-ytdlp", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Only show what would be collected.")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args()
    c.set_tool("blob_trendwatch_pass")

    workspace = Path(args.workspace)
    if not workspace.is_absolute():
        workspace = REPO_ROOT / workspace

    handles = [slug(h) for h in args.handle]
    if args.handles_file:
        path = Path(args.handles_file)
        if not path.is_absolute():
            path = REPO_ROOT / path
        if not path.exists():
            c.fail(f"Handles file not found: {path}", code="not_found")
        handles.extend(slug(line) for line in path.read_text(encoding="utf-8").splitlines()
                       if line.strip() and not line.strip().startswith("#"))
    if args.seed_competitors:
        handles.extend(SEED_HANDLES)
    handles = list(dict.fromkeys(h for h in handles if h))

    manual_file = Path(args.manual_url_file) if args.manual_url_file else None
    if manual_file and not manual_file.is_absolute():
        manual_file = REPO_ROOT / manual_file

    if not handles and not manual_file and not args.category_query and not args.category_query_file:
        c.fail("Pass --handle, --handles-file, --seed-competitors, --manual-url-file, or --category-query.", code="bad_input", exit_code=2)

    planned = {
        "handles": handles,
        "manual_url_file": rel(manual_file) if manual_file else None,
        "category_queries": args.category_query,
        "category_query_file": args.category_query_file,
        "category_provider": args.category_provider,
        "category_max_total_urls": args.category_max_total_urls,
        "seed_url_files": args.seed_url_file,
        "workspace": rel(workspace),
        "count": args.count,
        "comments": args.comments,
        "top": args.top,
        "jobs": args.jobs,
    }
    if args.dry_run:
        report = write_status_report(workspace, args.date, [
            {"ok": True, "handle": h, "competitor_file": f"would collect @{h}", "raw": "dry-run"}
            for h in handles
        ] + ([
            {
                "ok": True,
                "stage": "category_discovery",
                "competitor_file": "would discover category URLs",
                "raw": "dry-run",
                "category_url_count": args.category_max_total_urls,
            }
        ] if args.category_query or args.category_query_file else []), dry_run=True)
        c.emit({"dry_run": True, "planned": planned, "status_report": rel(report)})

    results: list[dict] = []
    if handles:
        if args.jobs <= 1 or len(handles) == 1:
            for handle in handles:
                results.append(collect_handle(handle, args, workspace))
        else:
            ordered_results: list[dict | None] = [None] * len(handles)
            max_workers = min(args.jobs, len(handles))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(collect_handle, handle, args, workspace): idx
                    for idx, handle in enumerate(handles)
                }
                for future in as_completed(futures):
                    ordered_results[futures[future]] = future.result()
            results.extend(result for result in ordered_results if result is not None)
    if manual_file:
        if not manual_file.exists():
            results.append({
                "ok": False,
                "stage": "manual_url_file",
                "url_file": rel(manual_file),
                "error": {"code": "not_found", "message": f"Manual URL file not found: {manual_file}"},
            })
        else:
            results.append(collect_manual_urls(manual_file, args, workspace))

    category_result = collect_category_queries(args, workspace)
    if category_result:
        results.append(category_result)

    report = write_status_report(workspace, args.date, results, dry_run=False)
    c.emit({
        "dry_run": False,
        "planned": planned,
        "status_report": rel(report),
        "results": results,
        "ok_count": sum(1 for result in results if result.get("ok")),
        "failed_count": sum(1 for result in results if not result.get("ok")),
    })


if __name__ == "__main__":
    main()
