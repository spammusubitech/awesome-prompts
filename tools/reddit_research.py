#!/usr/bin/env python3
"""reddit_research - low-volume, provenance-first Reddit discovery.

This tool discovers Reddit *submission permalinks* through web-search results or
an operator-supplied URL file.  It deliberately does not crawl submissions,
comments, users, or subreddit feeds.  Search snippets are leads for human
research, not a substitute for verifying the source on Reddit.

Examples:
  python3 tools/reddit_research.py \
    --query "phone addiction" --query "doomscrolling" \
    --subreddit ADHD --recency month

  python3 tools/reddit_research.py \
    --url-file workspace/research/reddit-urls.txt \
    --out workspace/research/reddit-results.json

The default ``auto`` provider tries configured Brave Search and SerpAPI keys in
that order, then falls back to DuckDuckGo's lightweight HTML search.  Provider
failures are returned in the report while the remaining providers are tried.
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
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

import _common as c


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOL_NAME = "reddit_research"
PROVIDER_CHOICES = ("auto", "brave", "serpapi", "duckduckgo")
RECENCY_ALIASES = {
    "": "any",
    "all": "any",
    "any": "any",
    "none": "any",
    "24h": "day",
    "1d": "day",
    "day": "day",
    "daily": "day",
    "7d": "week",
    "week": "week",
    "weekly": "week",
    "30d": "month",
    "month": "month",
    "monthly": "month",
    "365d": "year",
    "year": "year",
    "yearly": "year",
}
RECENCY_PROVIDER_VALUES = {
    "day": ("pd", "d", "d"),
    "week": ("pw", "w", "w"),
    "month": ("pm", "m", "m"),
    "year": ("py", "y", "y"),
}
CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}


class EnvelopeArgumentParser(argparse.ArgumentParser):
    """Make bad CLI usage honor the one-JSON-envelope tool contract."""

    def error(self, message: str) -> None:
        c.fail(message, code="bad_input", exit_code=2)


class DuckDuckGoResultParser(HTMLParser):
    """Extract result links, titles, and snippets from DDG's HTML endpoint."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str | None]] = []
        self._current: dict[str, Any] | None = None
        self._capture: str | None = None
        self._capture_tag: str | None = None
        self._capture_depth = 0

    @staticmethod
    def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
        value = next((value for key, value in attrs if key == "class"), "") or ""
        return set(value.split())

    @staticmethod
    def _href(attrs: list[tuple[str, str | None]]) -> str:
        return next((value for key, value in attrs if key == "href"), "") or ""

    def _finish_current(self) -> None:
        if not self._current:
            return
        title = clean_text("".join(self._current.pop("_title_parts", [])))
        snippet = clean_text("".join(self._current.pop("_snippet_parts", [])))
        self._current["title"] = title or None
        self._current["snippet"] = snippet or None
        self.results.append(self._current)
        self._current = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = self._classes(attrs)
        if tag == "a" and "result__a" in classes:
            self._finish_current()
            self._current = {
                "url": self._href(attrs),
                "_title_parts": [],
                "_snippet_parts": [],
            }
            self._capture = "title"
            self._capture_tag = tag
            self._capture_depth = 1
            return
        if self._current and "result__snippet" in classes:
            self._capture = "snippet"
            self._capture_tag = tag
            self._capture_depth = 1
            return
        if self._capture:
            self._capture_depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self._capture:
            return
        self._capture_depth -= 1
        if self._capture_depth <= 0 and tag == self._capture_tag:
            self._capture = None
            self._capture_tag = None
            self._capture_depth = 0

    def handle_data(self, data: str) -> None:
        if not self._current or not self._capture:
            return
        self._current[f"_{self._capture}_parts"].append(data)

    def close(self) -> None:
        super().close()
        self._finish_current()


def clean_text(value: Any) -> str:
    """Normalize search-engine markup and whitespace without inventing text."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"<[^>]*>", " ", text)
    return " ".join(text.split())


def unwrap_search_url(value: str | None) -> str:
    """Unwrap common search redirect parameters (notably DDG's ``uddg``)."""
    current = html.unescape((value or "").strip())
    if current.startswith("//"):
        current = "https:" + current
    for _ in range(5):
        try:
            parts = urlsplit(current)
        except ValueError:
            break
        query = parse_qs(parts.query)
        nested = next(
            (query[key][0] for key in ("uddg", "url", "u") if query.get(key)),
            None,
        )
        if nested and nested != current:
            current = html.unescape(nested)
            continue
        decoded = unquote(current)
        if decoded == current:
            break
        current = decoded
    return current


def canonical_reddit_permalink(value: str | None) -> str:
    """Return one stable submission URL, dropping slugs/comments/tracking data."""
    raw = unwrap_search_url(value)
    if not raw:
        return ""
    if raw.startswith("www.reddit.com/") or raw.startswith("reddit.com/") or raw.startswith("redd.it/"):
        raw = "https://" + raw
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower().rstrip(".")
    segments = [unquote(segment) for segment in parts.path.split("/") if segment]

    if host == "redd.it":
        if not segments or not re.fullmatch(r"[A-Za-z0-9]+", segments[0]):
            return ""
        return f"https://www.reddit.com/comments/{segments[0].lower()}/"

    if host != "reddit.com" and not host.endswith(".reddit.com"):
        return ""

    # Standard submission: /r/<subreddit>/comments/<post-id>/<optional slug>/...
    if (
        len(segments) >= 4
        and segments[0].lower() == "r"
        and segments[2].lower() == "comments"
        and re.fullmatch(r"[A-Za-z0-9]+", segments[3])
    ):
        subreddit = segments[1].lower()
        post_id = segments[3].lower()
        return f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/"

    # Reddit also serves submission roots without a subreddit in the path.
    if (
        len(segments) >= 2
        and segments[0].lower() in {"comments", "gallery"}
        and re.fullmatch(r"[A-Za-z0-9]+", segments[1])
    ):
        return f"https://www.reddit.com/comments/{segments[1].lower()}/"

    # Share links are accepted for manual provenance, though they cannot be
    # collapsed with a submission URL without following a redirect.
    if (
        len(segments) >= 4
        and segments[0].lower() == "r"
        and segments[2].lower() == "s"
        and re.fullmatch(r"[A-Za-z0-9_-]+", segments[3])
    ):
        return f"https://www.reddit.com/r/{segments[1].lower()}/s/{segments[3]}/"
    return ""


def subreddit_from_permalink(permalink: str | None) -> str | None:
    try:
        segments = [unquote(segment) for segment in urlsplit(permalink or "").path.split("/") if segment]
    except ValueError:
        return None
    if len(segments) >= 2 and segments[0].lower() == "r":
        return segments[1]
    return None


def normalize_subreddit(value: str | None) -> str:
    clean = (value or "").strip().strip("/")
    if clean.lower().startswith("r/"):
        clean = clean[2:]
    if not clean or not re.fullmatch(r"[A-Za-z0-9_]+", clean):
        return ""
    return clean


def normalize_recency(value: str | None) -> str:
    normalized = RECENCY_ALIASES.get((value or "any").strip().lower())
    if not normalized:
        raise ValueError("recency must be one of: any, day, week, month, year (aliases: 24h, 7d, 30d, 365d)")
    return normalized


def search_query(query: str, subreddit: str | None = None) -> str:
    """Build a submission-only web query; this does not query Reddit itself."""
    clean = clean_text(query)
    scope = f"site:reddit.com/r/{subreddit}/comments" if subreddit else "site:reddit.com/r/ inurl:/comments/"
    return f'{scope} "{clean}"'


def parse_brave_results(payload: Mapping[str, Any]) -> list[dict[str, str | None]]:
    results: list[dict[str, str | None]] = []
    web = payload.get("web") if isinstance(payload, Mapping) else None
    rows = web.get("results", []) if isinstance(web, Mapping) else []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        results.append({
            "url": str(row.get("url") or ""),
            "title": clean_text(row.get("title")) or None,
            "snippet": clean_text(row.get("description")) or None,
        })
    return results


def parse_serpapi_results(payload: Mapping[str, Any]) -> list[dict[str, str | None]]:
    rows = payload.get("organic_results", []) if isinstance(payload, Mapping) else []
    results: list[dict[str, str | None]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        results.append({
            "url": str(row.get("link") or ""),
            "title": clean_text(row.get("title")) or None,
            "snippet": clean_text(row.get("snippet")) or None,
        })
    return results


def parse_duckduckgo_results(document: str) -> list[dict[str, str | None]]:
    parser = DuckDuckGoResultParser()
    parser.feed(document)
    parser.close()
    return parser.results


def providers_for(value: str, environ: Mapping[str, str] | None = None) -> list[str]:
    if value != "auto":
        return [value]
    environment = os.environ if environ is None else environ
    providers: list[str] = []
    if environment.get("BRAVE_SEARCH_API_KEY"):
        providers.append("brave")
    if environment.get("SERPAPI_API_KEY") or environment.get("SERP_API_KEY"):
        providers.append("serpapi")
    providers.append("duckduckgo")
    return providers


def _read_json(request: urllib.request.Request, timeout: int) -> dict[str, Any]:
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def brave_search(query: str, timeout: int, count: int, recency: str) -> list[dict[str, str | None]]:
    api_key = os.environ.get("BRAVE_SEARCH_API_KEY")
    if not api_key:
        raise RuntimeError("Missing BRAVE_SEARCH_API_KEY.")
    params: dict[str, str | int] = {
        "q": query,
        "count": max(1, min(count, 20)),
        "country": "US",
        "search_lang": "en",
        "safesearch": "moderate",
    }
    if recency != "any":
        params["freshness"] = RECENCY_PROVIDER_VALUES[recency][0]
    request = urllib.request.Request(
        "https://api.search.brave.com/res/v1/web/search?" + urlencode(params),
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
            "User-Agent": "automatic-ugc-carousels-reddit-research/1.0",
        },
    )
    return parse_brave_results(_read_json(request, timeout))


def serpapi_search(query: str, timeout: int, count: int, recency: str) -> list[dict[str, str | None]]:
    api_key = os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERP_API_KEY")
    if not api_key:
        raise RuntimeError("Missing SERPAPI_API_KEY.")
    params: dict[str, str | int] = {
        "engine": "google",
        "q": query,
        "num": max(1, min(count, 100)),
        "api_key": api_key,
    }
    if recency != "any":
        params["tbs"] = "qdr:" + RECENCY_PROVIDER_VALUES[recency][1]
    request = urllib.request.Request(
        "https://serpapi.com/search.json?" + urlencode(params),
        headers={"User-Agent": "automatic-ugc-carousels-reddit-research/1.0"},
    )
    return parse_serpapi_results(_read_json(request, timeout))


def duckduckgo_search(query: str, timeout: int, count: int, recency: str) -> list[dict[str, str | None]]:
    params = {"q": query}
    if recency != "any":
        params["df"] = RECENCY_PROVIDER_VALUES[recency][2]
    request = urllib.request.Request(
        "https://html.duckduckgo.com/html/?" + urlencode(params),
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        document = response.read().decode("utf-8", errors="replace")
    if "challenge-form" in document or "anomaly.js" in document:
        raise RuntimeError("DuckDuckGo returned an anti-bot challenge page.")
    return parse_duckduckgo_results(document)[:count]


def provider_search(provider: str, query: str, timeout: int, count: int, recency: str) -> list[dict[str, str | None]]:
    if provider == "brave":
        return brave_search(query, timeout, count, recency)
    if provider == "serpapi":
        return serpapi_search(query, timeout, count, recency)
    if provider == "duckduckgo":
        return duckduckgo_search(query, timeout, count, recency)
    raise RuntimeError(f"Unknown provider: {provider}")


def evidence_confidence(provider: str, title: str | None, snippet: str | None) -> str:
    # A search result is useful evidence for discovery, but the underlying post
    # still needs verification.  Never label unvisited source content "high".
    if provider == "manual":
        return "medium"
    return "medium" if title or snippet else "low"


def make_result(
    *,
    url: str,
    title: str | None,
    snippet: str | None,
    query: str | None,
    search_query_value: str | None,
    rank: int,
    provider: str,
    collected_at: str,
) -> dict[str, Any] | None:
    permalink = canonical_reddit_permalink(url)
    if not permalink:
        return None
    clean_title = clean_text(title) or None
    clean_snippet = clean_text(snippet) or None
    provenance = {
        "query": query,
        "search_query": search_query_value,
        "rank": rank,
        "provider": provider,
        "collected_at": collected_at,
    }
    return {
        "canonical_permalink": permalink,
        "subreddit": subreddit_from_permalink(permalink),
        "title": clean_title,
        "snippet": clean_snippet,
        "query": query,
        "rank": rank,
        "provider": provider,
        "collected_at": collected_at,
        "evidence_confidence": evidence_confidence(provider, clean_title, clean_snippet),
        "score": None,
        "comment_count": None,
        "provenance": [provenance],
    }


def merge_results(items: Iterable[dict[str, Any]], max_total: int) -> list[dict[str, Any]]:
    """Deduplicate submissions while retaining every discovery provenance."""
    merged: dict[str, dict[str, Any]] = {}
    for item in items:
        permalink = item.get("canonical_permalink")
        if not permalink:
            continue
        if permalink not in merged:
            if max_total and len(merged) >= max_total:
                continue
            merged[permalink] = dict(item)
            merged[permalink]["provenance"] = list(item.get("provenance") or [])
            continue

        existing = merged[permalink]
        for provenance in item.get("provenance") or []:
            if provenance not in existing["provenance"]:
                existing["provenance"].append(provenance)
        # Keep the first ranking/provider for deterministic ordering, but fill
        # sparse manual records with richer search metadata when available.
        for field in ("title", "snippet", "subreddit", "score", "comment_count"):
            if existing.get(field) is None and item.get(field) is not None:
                existing[field] = item[field]
        if CONFIDENCE_ORDER.get(item.get("evidence_confidence"), -1) > CONFIDENCE_ORDER.get(existing.get("evidence_confidence"), -1):
            existing["evidence_confidence"] = item["evidence_confidence"]
    return list(merged.values())


def read_url_files(paths: Iterable[Path]) -> list[str]:
    urls: list[str] = []
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if value and not value.startswith("#"):
                urls.append(value)
    return urls


def _list_from_payload(payload: Mapping[str, Any], plural: str, singular: str) -> list[str]:
    value = payload.get(plural, payload.get(singular, []))
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    raise ValueError(f"{plural} must be a string or list of strings")


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


def rel(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def write_json(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = EnvelopeArgumentParser(description="Discover Reddit submission permalinks without scraping posts/comments.")
    parser.add_argument("--in", dest="input_path", help="Optional JSON input path, or '-' for stdin.")
    parser.add_argument("--query", action="append", default=[], help="Research query. Repeatable.")
    parser.add_argument("--subreddit", action="append", default=[], help="Limit discovery to a subreddit. Repeatable.")
    parser.add_argument("--provider", choices=PROVIDER_CHOICES, help="Search provider (default: auto).")
    parser.add_argument("--url-file", action="append", default=[], help="Manual Reddit permalink file. Repeatable.")
    parser.add_argument("--recency", help="Search recency hint: any/day/week/month/year (24h/7d/30d/365d aliases).")
    parser.add_argument("--max-results-per-query", type=int, help="Maximum accepted results per query (default: 10).")
    parser.add_argument("--max-total-results", type=int, help="Maximum deduplicated results overall (default: 50).")
    parser.add_argument("--timeout", type=int, help="Provider request timeout in seconds (default: 20).")
    parser.add_argument("--sleep", type=float, help="Delay between query requests (default: 0.5).")
    parser.add_argument("--out", help="Optional path for the JSON data report; stdout still emits one envelope.")
    return parser


def main() -> None:
    c.set_tool(TOOL_NAME)
    args = _build_parser().parse_args()
    payload = c.load_input(args.input_path) or {}
    if not isinstance(payload, Mapping):
        c.fail("JSON input must be an object.", code="bad_input", exit_code=2)

    try:
        payload_queries = _list_from_payload(payload, "queries", "query")
        payload_subreddits = _list_from_payload(payload, "subreddits", "subreddit")
        payload_url_files = _list_from_payload(payload, "url_files", "url_file")
        queries = list(dict.fromkeys(clean_text(value) for value in [*payload_queries, *args.query] if clean_text(value)))
        subreddits_raw = [*payload_subreddits, *args.subreddit]
        subreddits = list(dict.fromkeys(normalize_subreddit(value) for value in subreddits_raw if value.strip()))
        if any(not normalize_subreddit(value) for value in subreddits_raw if value.strip()):
            raise ValueError("subreddit names may contain only letters, numbers, and underscores")
        url_file_values = [*payload_url_files, *args.url_file]
        url_files = [resolve_path(value) for value in url_file_values]
        missing_files = [str(path) for path in url_files if not path.is_file()]
        if missing_files:
            c.fail("One or more --url-file paths do not exist.", code="not_found", files=missing_files)

        provider = args.provider or str(payload.get("provider") or "auto")
        if provider not in PROVIDER_CHOICES:
            raise ValueError(f"provider must be one of: {', '.join(PROVIDER_CHOICES)}")
        recency = normalize_recency(args.recency or str(payload.get("recency") or "any"))
        max_per_query = (
            args.max_results_per_query
            if args.max_results_per_query is not None
            else int(payload.get("max_results_per_query", 10))
        )
        max_total = (
            args.max_total_results
            if args.max_total_results is not None
            else int(payload.get("max_total_results", 50))
        )
        timeout = args.timeout if args.timeout is not None else int(payload.get("timeout", 20))
        sleep_seconds = args.sleep if args.sleep is not None else float(payload.get("sleep", 0.5))
        out_value = args.out or payload.get("out")
    except (TypeError, ValueError) as exc:
        c.fail(str(exc), code="bad_input", exit_code=2)

    if not queries and not url_files:
        c.fail("Pass at least one --query or --url-file.", code="bad_input", exit_code=2)
    if max_per_query < 1 or max_total < 1 or timeout < 1 or sleep_seconds < 0:
        c.fail("Result caps and timeout must be positive; sleep cannot be negative.", code="bad_input", exit_code=2)

    provider_order = providers_for(provider)
    if provider == "brave" and not os.environ.get("BRAVE_SEARCH_API_KEY"):
        c.fail("Missing BRAVE_SEARCH_API_KEY for --provider brave.", code="missing_env", variable="BRAVE_SEARCH_API_KEY")
    if provider == "serpapi" and not (os.environ.get("SERPAPI_API_KEY") or os.environ.get("SERP_API_KEY")):
        c.fail("Missing SERPAPI_API_KEY for --provider serpapi.", code="missing_env", variable="SERPAPI_API_KEY")

    collected_at = datetime.now(timezone.utc).isoformat()
    candidates: list[dict[str, Any]] = []
    invalid_manual_urls: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    attempts: list[dict[str, Any]] = []

    for rank, url in enumerate(read_url_files(url_files), start=1):
        item = make_result(
            url=url,
            title=None,
            snippet=None,
            query=None,
            search_query_value=None,
            rank=rank,
            provider="manual",
            collected_at=collected_at,
        )
        if item:
            candidates.append(item)
        else:
            invalid_manual_urls.append({"url": url, "reason": "not_a_reddit_submission_permalink"})

    scopes: list[str | None] = subreddits or [None]
    for query in queries:
        for subreddit in scopes:
            if len(merge_results(candidates, max_total)) >= max_total:
                break
            provider_query = search_query(query, subreddit)
            # In auto mode, providers are fallbacks: the first provider to
            # yield relevant Reddit submissions wins for this query/scope.
            for attempted_provider in provider_order:
                try:
                    rows = provider_search(attempted_provider, provider_query, timeout, max_per_query, recency)
                    accepted: list[dict[str, Any]] = []
                    for rank, row in enumerate(rows[:max_per_query], start=1):
                        item = make_result(
                            url=str(row.get("url") or ""),
                            title=row.get("title"),
                            snippet=row.get("snippet"),
                            query=query,
                            search_query_value=provider_query,
                            rank=rank,
                            provider=attempted_provider,
                            collected_at=collected_at,
                        )
                        if item:
                            accepted.append(item)
                    candidates.extend(accepted)
                    attempts.append({
                        "query": query,
                        "search_query": provider_query,
                        "subreddit": subreddit,
                        "provider": attempted_provider,
                        "status": "ok",
                        "search_result_count": len(rows),
                        "accepted_result_count": len(accepted),
                    })
                    if accepted or provider != "auto":
                        break
                except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, json.JSONDecodeError) as exc:
                    error = {
                        "provider": attempted_provider,
                        "query": query,
                        "search_query": provider_query,
                        "subreddit": subreddit,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    }
                    errors.append(error)
                    attempts.append({**error, "status": "error"})
                    continue
            if sleep_seconds:
                time.sleep(sleep_seconds)

    results = merge_results(candidates, max_total)
    out_path = resolve_path(str(out_value)) if out_value else None
    data: dict[str, Any] = {
        "requested_provider": provider,
        "provider_order": provider_order,
        "queries": queries,
        "subreddits": subreddits,
        "recency": recency,
        "collected_at": collected_at,
        "collection_policy": "search-discovery-only; no submission, comment, user, or feed scraping",
        "limits": {
            "max_results_per_query": max_per_query,
            "max_total_results": max_total,
        },
        "url_files": [rel(path) for path in url_files],
        "result_count": len(results),
        "results": results,
        "attempts": attempts,
        "errors": errors,
        "error_count": len(errors),
        "invalid_manual_urls": invalid_manual_urls,
        "invalid_manual_url_count": len(invalid_manual_urls),
        "out": rel(out_path),
        "out_abs": str(out_path) if out_path else None,
    }
    if out_path:
        try:
            write_json(out_path, data)
        except OSError as exc:
            c.fail(f"Could not write --out: {exc}", code="write_failed", path=str(out_path))
    c.emit(data)


if __name__ == "__main__":
    main()
