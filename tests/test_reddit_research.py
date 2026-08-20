from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import reddit_research as reddit  # noqa: E402


class RedditResearchPureFunctionTests(unittest.TestCase):
    def test_canonical_permalink_removes_slug_comment_and_tracking(self) -> None:
        original = (
            "https://old.reddit.com/r/ADHD/comments/Ab12Cd/my_story/xy987/"
            "?utm_source=share&utm_medium=web2x"
        )
        self.assertEqual(
            reddit.canonical_reddit_permalink(original),
            "https://www.reddit.com/r/adhd/comments/ab12cd/",
        )

    def test_canonical_permalink_unwraps_ddg_and_shortlinks(self) -> None:
        target = "https://www.reddit.com/r/productivity/comments/Z9X8Y7/a_title/?utm_source=x"
        redirect = "https://duckduckgo.com/l/?uddg=" + quote(target, safe="")
        self.assertEqual(
            reddit.canonical_reddit_permalink(redirect),
            "https://www.reddit.com/r/productivity/comments/z9x8y7/",
        )
        self.assertEqual(
            reddit.canonical_reddit_permalink("https://redd.it/Z9X8Y7"),
            "https://www.reddit.com/comments/z9x8y7/",
        )

    def test_non_submission_reddit_urls_are_rejected(self) -> None:
        self.assertEqual(reddit.canonical_reddit_permalink("https://reddit.com/r/ADHD/"), "")
        self.assertEqual(reddit.canonical_reddit_permalink("https://example.com/comments/abc"), "")

    def test_duckduckgo_parser_keeps_search_metadata(self) -> None:
        target = "https://www.reddit.com/r/nosurf/comments/a1b2c3/example/"
        document = f"""
        <div class="result results_links">
          <h2><a class="result__a" href="//duckduckgo.com/l/?uddg={quote(target, safe='')}">
            A <b>useful</b> discussion
          </a></h2>
          <a class="result__snippet">People discuss <b>practical</b> limits &amp; routines.</a>
        </div>
        """
        rows = reddit.parse_duckduckgo_results(document)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "A useful discussion")
        self.assertEqual(rows[0]["snippet"], "People discuss practical limits & routines.")
        self.assertEqual(
            reddit.canonical_reddit_permalink(rows[0]["url"]),
            "https://www.reddit.com/r/nosurf/comments/a1b2c3/",
        )

    def test_api_payload_parsers_are_pure_and_normalize_markup(self) -> None:
        brave = reddit.parse_brave_results({
            "web": {"results": [{
                "url": "https://reddit.com/r/adhd/comments/abc123/title/",
                "title": "Why &amp; <strong>how</strong>",
                "description": "A <b>real</b> discussion",
            }]},
        })
        serp = reddit.parse_serpapi_results({
            "organic_results": [{
                "link": "https://reddit.com/r/nosurf/comments/def456/title/",
                "title": "A result",
                "snippet": "A snippet",
            }],
        })
        self.assertEqual(brave[0]["title"], "Why & how")
        self.assertEqual(brave[0]["snippet"], "A real discussion")
        self.assertEqual(serp[0]["url"], "https://reddit.com/r/nosurf/comments/def456/title/")

    def test_deduplication_preserves_all_provenance_and_richer_metadata(self) -> None:
        collected_at = "2026-07-31T12:00:00+00:00"
        manual = reddit.make_result(
            url="https://redd.it/abc123",
            title=None,
            snippet=None,
            query=None,
            search_query_value=None,
            rank=1,
            provider="manual",
            collected_at=collected_at,
        )
        discovered = reddit.make_result(
            url="https://www.reddit.com/comments/abc123/a_slug/?utm_source=search",
            title="A source title",
            snippet="A source snippet",
            query="screen time",
            search_query_value='site:reddit.com "screen time"',
            rank=2,
            provider="brave",
            collected_at=collected_at,
        )
        self.assertIsNotNone(manual)
        self.assertIsNotNone(discovered)
        merged = reddit.merge_results([manual, discovered], max_total=10)  # type: ignore[list-item]
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["provider"], "manual")
        self.assertEqual(merged[0]["title"], "A source title")
        self.assertEqual(len(merged[0]["provenance"]), 2)
        self.assertIsNone(merged[0]["score"])
        self.assertIsNone(merged[0]["comment_count"])

    def test_auto_provider_order_prefers_configured_apis(self) -> None:
        self.assertEqual(
            reddit.providers_for("auto", {
                "BRAVE_SEARCH_API_KEY": "brave",
                "SERPAPI_API_KEY": "serp",
            }),
            ["brave", "serpapi", "duckduckgo"],
        )
        self.assertEqual(reddit.providers_for("auto", {}), ["duckduckgo"])
        self.assertEqual(reddit.providers_for("serpapi", {}), ["serpapi"])

    def test_recency_aliases_and_subreddit_scoping(self) -> None:
        self.assertEqual(reddit.normalize_recency("7d"), "week")
        self.assertEqual(
            reddit.search_query("phone addiction", "nosurf"),
            'site:reddit.com/r/nosurf/comments "phone addiction"',
        )
        with self.assertRaises(ValueError):
            reddit.normalize_recency("fortnight")


class RedditResearchCliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(TOOLS_DIR / "reddit_research.py"), *args],
            cwd=REPO_ROOT,
            input="",
            capture_output=True,
            text=True,
            check=False,
        )

    def test_manual_url_file_writes_report_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            urls = root / "urls.txt"
            out = root / "results.json"
            urls.write_text(
                "\n".join([
                    "https://www.reddit.com/r/ADHD/comments/abc123/first_slug/",
                    "https://old.reddit.com/r/adhd/comments/abc123/another_slug/?utm_source=x",
                    "https://www.reddit.com/user/example/",
                ]) + "\n",
                encoding="utf-8",
            )
            result = self.run_cli("--url-file", str(urls), "--out", str(out))
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            envelope = json.loads(result.stdout)
            self.assertTrue(envelope["ok"])
            self.assertEqual(envelope["tool"], "reddit_research")
            data = envelope["data"]
            self.assertEqual(data["result_count"], 1)
            self.assertEqual(data["invalid_manual_url_count"], 1)
            item = data["results"][0]
            self.assertEqual(item["canonical_permalink"], "https://www.reddit.com/r/adhd/comments/abc123/")
            self.assertEqual(item["subreddit"], "adhd")
            self.assertEqual(item["provider"], "manual")
            self.assertEqual(len(item["provenance"]), 2)
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["results"], data["results"])

    def test_bad_cap_uses_json_error_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            urls = Path(tmp) / "urls.txt"
            urls.write_text("https://redd.it/abc123\n", encoding="utf-8")
            result = self.run_cli("--url-file", str(urls), "--max-total-results", "0")
            self.assertEqual(result.returncode, 2)
            envelope = json.loads(result.stdout)
            self.assertFalse(envelope["ok"])
            self.assertEqual(envelope["error"]["code"], "bad_input")


if __name__ == "__main__":
    unittest.main()
