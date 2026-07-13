#!/usr/bin/env python3
"""tiktok_category_discovery - discover TikTok posts from category search terms.

This is the broad-discovery companion to the account/manual URL collectors. It
queries public web search results for TikTok post URLs, excludes seed accounts
by default, and writes URL/handle files that can feed `blob_trendwatch_pass.py`.

Usage:
  python3 tools/tiktok_category_discovery.py \
      --query "doomscrolling" --query "screen time" \
      --seed-url-file workspace/accounts/blob/production/manual-urls/urls.txt

The default `auto` provider tries Brave Search or SerpAPI when their API keys
exist, then falls back to DuckDuckGo's lightweight HTML endpoint. If a provider
blocks/changes, the output report records the errors instead of pretending
discovery worked.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlsplit, urlunsplit

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = REPO_ROOT / "workspace" / "accounts" / "blob" / "trendwatch" / "discovery"

POST_RE = re.compile(
    r"https?://(?:www\.)?tiktok\.com/@[A-Za-z0-9._-]+/(?:video|photo)/\d+",
    re.IGNORECASE,
)
PROFILE_RE = re.compile(
    r"https?://(?:www\.)?tiktok\.com/@[A-Za-z0-9._-]+",
    re.IGNORECASE,
)


class LinkCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for key, value in attrs:
            if key == "href" and value:
                self.links.append(value)


def rel(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def resolve_repo_path(value: str | None, default: Path | None = None) -> Path | None:
    if value is None:
        return default
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


def read_lines(path: Path | None) -> list[str]:
    if not path or not path.exists():
        return []
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def canonical_tiktok_url(url: str | None) -> str:
    value = (url or "").strip()
    if not value:
        return ""
    value = html.unescape(value)
    for _ in range(3):
        value = unquote(value)
    try:
        parts = urlsplit(value)
    except ValueError:
        return value.split("?", 1)[0].rstrip("/")
    if "tiktok.com" not in parts.netloc.lower():
        return ""
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) >= 3 and segments[0].startswith("@") and segments[1] in {"video", "photo"}:
        path = f"/{segments[0]}/{segments[1]}/{segments[2]}"
    elif segments and segments[0].startswith("@"):
        path = f"/{segments[0]}"
    else:
        return ""
    return urlunsplit(("https", "www.tiktok.com", path.rstrip("/"), "", ""))


def account_from_url(url: str | None) -> str:
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return ""
    segments = [segment for segment in parts.path.split("/") if segment]
    if segments and segments[0].startswith("@"):
        return segments[0][1:].lower()
    return ""


def load_seed_context(paths: list[Path]) -> tuple[set[str], set[str]]:
    urls: set[str] = set()
    accounts: set[str] = set()
    for path in paths:
        for line in read_lines(path):
            canonical = canonical_tiktok_url(line)
            if canonical:
                urls.add(canonical)
            account = account_from_url(canonical or line)
            if account:
                accounts.add(account)
    return urls, accounts


def search_query_variants(query: str) -> list[str]:
    clean = query.strip()
    if not clean:
        return []
    return [
        f'site:tiktok.com/@ "{clean}"',
        f'site:tiktok.com/@ inurl:/video/ "{clean}"',
        f'site:tiktok.com/@ inurl:/photo/ "{clean}"',
    ]


def unwrap_search_url(url: str) -> str:
    value = html.unescape(url)
    for _ in range(3):
        value = unquote(value)
    try:
        parts = urlsplit(value)
    except ValueError:
        return value
    query = parse_qs(parts.query)
    for key in ("uddg", "u", "url"):
        if query.get(key):
            return unwrap_search_url(query[key][0])
    return value


def extract_tiktok_candidates(document: str) -> tuple[set[str], set[str]]:
    collector = LinkCollector()
    collector.feed(document)
    scan_chunks = [document, unquote(document), *collector.links]
    posts: set[str] = set()
    profiles: set[str] = set()
    for chunk in scan_chunks:
        unwrapped = unwrap_search_url(chunk)
        for raw in POST_RE.findall(unwrapped):
            canonical = canonical_tiktok_url(raw)
            if canonical:
                posts.add(canonical)
        for raw in PROFILE_RE.findall(unwrapped):
            canonical = canonical_tiktok_url(raw)
            if canonical:
                profiles.add(canonical)
    return posts, profiles


def duckduckgo_search(query: str, timeout: int) -> tuple[set[str], set[str]]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        document = response.read().decode("utf-8", errors="replace")
    if "challenge-form" in document or "anomaly.js" in document:
        raise RuntimeError("DuckDuckGo returned an anti-bot challenge page.")
    return extract_tiktok_candidates(document)


def brave_search(query: str, timeout: int, count: int) -> tuple[set[str], set[str]]:
    api_key = os.environ.get("BRAVE_SEARCH_API_KEY")
    if not api_key:
        raise RuntimeError("Missing BRAVE_SEARCH_API_KEY.")
    params = (
        f"q={quote_plus(query)}"
        f"&count={max(1, min(count, 20))}"
        "&country=US&search_lang=en&safesearch=moderate"
    )
    request = urllib.request.Request(
        f"https://api.search.brave.com/res/v1/web/search?{params}",
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
            "User-Agent": "automatic-ugc-carousels-category-discovery/1.0",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    links = [
        item.get("url", "")
        for item in ((payload.get("web") or {}).get("results") or [])
        if isinstance(item, dict)
    ]
    return extract_tiktok_candidates("\n".join(links))


def serpapi_search(query: str, timeout: int, count: int) -> tuple[set[str], set[str]]:
    api_key = os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERP_API_KEY")
    if not api_key:
        raise RuntimeError("Missing SERPAPI_API_KEY.")
    params = (
        f"engine=google&q={quote_plus(query)}"
        f"&num={max(1, min(count, 100))}"
        f"&api_key={quote_plus(api_key)}"
    )
    request = urllib.request.Request(
        f"https://serpapi.com/search.json?{params}",
        headers={"User-Agent": "automatic-ugc-carousels-category-discovery/1.0"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    links = [
        item.get("link", "")
        for item in (payload.get("organic_results") or [])
        if isinstance(item, dict)
    ]
    return extract_tiktok_candidates("\n".join(links))


def providers_for(value: str) -> list[str]:
    if value != "auto":
        return [value]
    providers: list[str] = []
    if os.environ.get("BRAVE_SEARCH_API_KEY"):
        providers.append("brave")
    if os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERP_API_KEY"):
        providers.append("serpapi")
    providers.append("duckduckgo")
    return providers


def provider_search(provider: str, query: str, timeout: int, count: int) -> tuple[set[str], set[str]]:
    if provider == "brave":
        return brave_search(query, timeout, count)
    if provider == "serpapi":
        return serpapi_search(query, timeout, count)
    if provider == "duckduckgo":
        return duckduckgo_search(query, timeout)
    raise RuntimeError(f"Unknown provider: {provider}")


def write_outputs(
    out_dir: Path,
    run_date: str,
    provider: str,
    providers_attempted: list[str],
    queries: list[str],
    post_items: dict[str, dict],
    profile_items: dict[str, dict],
    excluded: list[dict],
    errors: list[dict],
    seed_accounts: set[str],
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    url_file = out_dir / f"{run_date}-category-urls.txt"
    handle_file = out_dir / f"{run_date}-category-handles.txt"
    report_file = out_dir / f"{run_date}-category-discovery.md"

    sorted_posts = sorted(post_items.values(), key=lambda item: (item["account"], item["url"]))
    sorted_profiles = sorted(profile_items.values(), key=lambda item: (item["account"], item["url"]))
    url_file.write_text(
        "\n".join(item["url"] for item in sorted_posts) + ("\n" if sorted_posts else ""),
        encoding="utf-8",
    )
    handle_file.write_text(
        "\n".join(item["account"] for item in sorted_profiles if item["account"]) + ("\n" if sorted_profiles else ""),
        encoding="utf-8",
    )

    lines = [
        f"# TikTok Category Discovery - {run_date}",
        "",
        f"- **Generated at**: {datetime.now(timezone.utc).isoformat()}",
        f"- **Provider**: {provider}",
        f"- **Providers attempted**: {', '.join(providers_attempted)}",
        f"- **Queries requested**: {len(queries)}",
        f"- **Post URLs discovered**: {len(sorted_posts)}",
        f"- **Handles discovered**: {len(sorted_profiles)}",
        f"- **Seed accounts excluded**: {len(seed_accounts)}",
        f"- **Excluded seed-account/seed-URL hits**: {len(excluded)}",
        f"- **Errors**: {len(errors)}",
        "",
        "## Queries",
        "",
    ]
    lines.extend(f"- `{query}`" for query in queries)
    lines.extend(["", "## Discovered Post URLs", ""])
    if sorted_posts:
        lines.extend([
            "| Account | URL | Source queries |",
            "|---|---|---|",
        ])
        for item in sorted_posts:
            lines.append(f"| @{item['account']} | {item['url']} | {'; '.join(sorted(item['queries']))} |")
    else:
        lines.append("No post URLs found.")
    lines.extend(["", "## Discovered Handles", ""])
    if sorted_profiles:
        lines.extend([
            "| Account | Profile | Source queries |",
            "|---|---|---|",
        ])
        for item in sorted_profiles:
            lines.append(f"| @{item['account']} | {item['url']} | {'; '.join(sorted(item['queries']))} |")
    else:
        lines.append("No handles found.")
    if excluded:
        lines.extend(["", "## Excluded Seed Hits", ""])
        for item in excluded:
            lines.append(f"- @{item.get('account') or 'unknown'} - {item.get('url')} ({item.get('reason')})")
    if errors:
        lines.extend(["", "## Provider Errors", ""])
        for item in errors:
            prefix = f"{item.get('provider')}: " if item.get("provider") else ""
            lines.append(f"- `{item.get('query')}`: {prefix}{item.get('error')}")
    report_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "url_file": rel(url_file),
        "url_file_abs": str(url_file),
        "handle_file": rel(handle_file),
        "handle_file_abs": str(handle_file),
        "report": rel(report_file),
        "report_abs": str(report_file),
        "post_url_count": len(sorted_posts),
        "handle_count": len(sorted_profiles),
        "excluded_count": len(excluded),
        "error_count": len(errors),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover TikTok posts/handles from category search terms.")
    parser.add_argument("--query", action="append", default=[], help="Category/search query. Repeatable.")
    parser.add_argument("--query-file", help="One category/search query per line.")
    parser.add_argument("--provider", choices=["auto", "duckduckgo", "brave", "serpapi"], default="auto")
    parser.add_argument("--out-dir", default=rel(DEFAULT_OUT_DIR))
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--seed-url-file", action="append", default=[], help="Seed URL file whose accounts should be excluded.")
    parser.add_argument("--exclude-account", action="append", default=[], help="Additional TikTok handle to exclude.")
    parser.add_argument("--include-seed-accounts", action="store_true", help="Keep results from accounts found in seed URL files.")
    parser.add_argument("--max-results-per-query", type=int, default=30)
    parser.add_argument("--max-total-urls", type=int, default=80)
    parser.add_argument("--sleep", type=float, default=0.7, help="Delay between provider requests.")
    parser.add_argument("--timeout", type=int, default=20)
    args = parser.parse_args()
    c.set_tool("tiktok_category_discovery")

    query_file = resolve_repo_path(args.query_file)
    queries = [query.strip() for query in args.query if query.strip()]
    queries.extend(read_lines(query_file))
    queries = list(dict.fromkeys(queries))
    if not queries:
        c.fail("Pass --query or --query-file.", code="bad_input", exit_code=2)

    seed_files = [resolve_repo_path(path) for path in args.seed_url_file]
    seed_files = [path for path in seed_files if path is not None]
    seed_urls, seed_accounts = load_seed_context(seed_files)
    excluded_accounts = set(seed_accounts if not args.include_seed_accounts else set())
    excluded_accounts.update(account.strip().lstrip("@").lower() for account in args.exclude_account if account.strip())

    post_items: dict[str, dict] = {}
    profile_items: dict[str, dict] = {}
    excluded: list[dict] = []
    errors: list[dict] = []
    provider_queries = []
    for query in queries:
        provider_queries.extend(search_query_variants(query))
    provider_queries = list(dict.fromkeys(provider_queries))
    providers = providers_for(args.provider)
    if args.provider == "brave" and "brave" not in providers_for("auto"):
        c.fail("Missing BRAVE_SEARCH_API_KEY for --provider brave.", code="missing_env", variable="BRAVE_SEARCH_API_KEY")
    if args.provider == "serpapi" and "serpapi" not in providers_for("auto"):
        c.fail("Missing SERPAPI_API_KEY for --provider serpapi.", code="missing_env", variable="SERPAPI_API_KEY")

    for provider_query in provider_queries:
        if args.max_total_urls and len(post_items) >= args.max_total_urls:
            break
        query_posts: set[str] = set()
        query_profiles: set[str] = set()
        for provider in providers:
            try:
                posts, profiles = provider_search(
                    provider,
                    provider_query,
                    args.timeout,
                    args.max_results_per_query,
                )
                query_posts.update(posts)
                query_profiles.update(profiles)
            except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, json.JSONDecodeError) as exc:
                errors.append({"provider": provider, "query": provider_query, "error": str(exc)})
                continue

        for url in sorted(query_posts)[: args.max_results_per_query]:
            canonical = canonical_tiktok_url(url)
            account = account_from_url(canonical)
            if not canonical or not account:
                continue
            if canonical in seed_urls:
                excluded.append({"url": canonical, "account": account, "query": provider_query, "reason": "seed_url"})
                continue
            if account in excluded_accounts:
                excluded.append({"url": canonical, "account": account, "query": provider_query, "reason": "seed_account"})
                continue
            post_items.setdefault(canonical, {"url": canonical, "account": account, "queries": set()})
            post_items[canonical]["queries"].add(provider_query)
            if args.max_total_urls and len(post_items) >= args.max_total_urls:
                break

        for url in sorted(query_profiles)[: args.max_results_per_query]:
            canonical = canonical_tiktok_url(url)
            account = account_from_url(canonical)
            if not canonical or not account or account in excluded_accounts:
                continue
            profile_items.setdefault(canonical, {"url": canonical, "account": account, "queries": set()})
            profile_items[canonical]["queries"].add(provider_query)

        if args.sleep:
            time.sleep(args.sleep)

    out_dir = resolve_repo_path(args.out_dir, DEFAULT_OUT_DIR)
    assert out_dir
    outputs = write_outputs(
        out_dir,
        args.date,
        args.provider,
        providers,
        provider_queries,
        post_items,
        profile_items,
        excluded,
        errors,
        seed_accounts,
    )
    c.emit({
        "provider": args.provider,
        "providers_attempted": providers,
        "queries": queries,
        "provider_queries": provider_queries,
        "seed_url_files": [rel(path) for path in seed_files],
        "seed_accounts": sorted(seed_accounts),
        "excluded_accounts": sorted(excluded_accounts),
        **outputs,
    })


if __name__ == "__main__":
    main()
