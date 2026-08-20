from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import research_cycle as cycle  # noqa: E402


def sample_config(account: str = "cycle-test") -> dict:
    return {
        "account": account,
        "research": {
            "reddit_queries": ["phone addiction", "morning doomscrolling", "phone addiction"],
            "subreddits": ["nosurf", "ADHD"],
            "tiktok_queries": ["screen time", "doomscrolling"],
            "reddit_provider": "brave",
            "reddit_recency": "week",
            "reddit_sleep": 0,
            "tiktok_provider": "serpapi",
            "tiktok_sleep": 0,
        },
        "paths": {
            "research_output": f"workspace/accounts/{account}/ops/research",
        },
    }


class ResearchCyclePlanTests(unittest.TestCase):
    def test_builds_deterministic_read_only_collector_commands(self) -> None:
        normalized = cycle.validate_config(sample_config())
        specs = cycle.build_collector_specs(normalized, "2026-07-31", python_executable="python-test")
        self.assertEqual([spec["name"] for spec in specs], ["reddit", "tiktok"])

        reddit_command = specs[0]["command"]
        self.assertEqual(reddit_command[:2], ["python-test", "tools/reddit_research.py"])
        self.assertEqual(
            [reddit_command[index + 1] for index, token in enumerate(reddit_command) if token == "--query"],
            ["phone addiction", "morning doomscrolling"],
        )
        self.assertEqual(
            [reddit_command[index + 1] for index, token in enumerate(reddit_command) if token == "--subreddit"],
            ["nosurf", "ADHD"],
        )
        self.assertIn("workspace/accounts/cycle-test/ops/research/2026-07-31/reddit.json", reddit_command)

        tiktok_command = specs[1]["command"]
        self.assertEqual(tiktok_command[:2], ["python-test", "tools/tiktok_category_discovery.py"])
        self.assertEqual(
            [tiktok_command[index + 1] for index, token in enumerate(tiktok_command) if token == "--query"],
            ["screen time", "doomscrolling"],
        )
        self.assertIn("workspace/accounts/cycle-test/ops/research/2026-07-31/tiktok", tiktok_command)
        self.assertFalse(any("postiz" in token or "schedule" in token for spec in specs for token in spec["command"]))

    def test_rejects_legacy_or_cross_account_output_paths(self) -> None:
        config = sample_config()
        config["paths"]["research_output"] = "workspace/blob-trendwatch/research"
        with self.assertRaisesRegex(ValueError, "workspace/accounts/cycle-test"):
            cycle.validate_config(config)

    def test_dry_run_cli_constructs_plan_without_writing_or_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            account = "cycle-dry-run-test"
            config_path = Path(tmp) / "config.json"
            config_path.write_text(json.dumps(sample_config(account)), encoding="utf-8")
            manifest = REPO_ROOT / "workspace" / "accounts" / account / "ops" / "research" / "2026-07-31-research-cycle.json"
            self.assertFalse(manifest.exists())
            process = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "research_cycle.py"),
                    "--config", str(config_path),
                    "--date", "2026-07-31",
                ],
                cwd=REPO_ROOT,
                input="",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(process.returncode, 0, process.stderr or process.stdout)
            envelope = json.loads(process.stdout)
            self.assertTrue(envelope["ok"])
            data = envelope["data"]
            self.assertTrue(data["dry_run"])
            self.assertEqual(data["mode"], "dry_run")
            self.assertEqual([item["name"] for item in data["collectors"]], ["reddit", "tiktok"])
            self.assertFalse(manifest.exists())


class ResearchCycleAggregationTests(unittest.TestCase):
    def test_aggregates_partial_and_failed_children_without_stopping(self) -> None:
        specs = cycle.build_collector_specs(
            cycle.validate_config(sample_config()),
            "2026-07-31",
            python_executable="python-test",
        )
        calls: list[tuple[list[str], dict]] = []

        def fake_runner(command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
            calls.append((command, kwargs))
            if command[1].endswith("reddit_research.py"):
                envelope = {
                    "ok": True,
                    "tool": "reddit_research",
                    "data": {
                        "result_count": 1,
                        "results": [{"canonical_permalink": "https://www.reddit.com/comments/abc123/"}],
                        "errors": [{"provider": "brave", "error": "quota exceeded"}],
                        "error_count": 1,
                    },
                }
                return subprocess.CompletedProcess(command, 0, json.dumps(envelope), "provider warning")
            envelope = {
                "ok": False,
                "tool": "tiktok_category_discovery",
                "error": {"code": "collector_failed", "message": "search unavailable"},
            }
            return subprocess.CompletedProcess(command, 1, json.dumps(envelope), "network unavailable")

        results = cycle.execute_collectors(specs, runner=fake_runner)
        self.assertEqual(len(calls), 2, "a Reddit partial result must not prevent the TikTok collector")
        self.assertTrue(all(not kwargs.get("shell", False) for _, kwargs in calls))
        self.assertEqual([result["status"] for result in results], ["partial", "failed"])
        self.assertEqual(
            results[0]["envelope"]["data"]["results"][0]["canonical_permalink"],
            "https://www.reddit.com/comments/abc123/",
        )
        self.assertEqual(results[0]["errors"][0]["provider"], "brave")
        self.assertEqual(results[1]["envelope"]["error"]["code"], "collector_failed")
        self.assertEqual(cycle.summarize(results), {
            "status": "partial",
            "ok": 0,
            "partial": 1,
            "failed": 1,
            "total": 2,
        })

    def test_malformed_child_stdout_is_preserved_as_an_error(self) -> None:
        spec = {
            "name": "reddit",
            "tool": "reddit_research",
            "command": ["python-test", "tools/reddit_research.py"],
            "output": "workspace/accounts/cycle-test/ops/research/reddit.json",
        }

        def fake_runner(command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(command, 0, "not json", "trace detail")

        result = cycle.run_collector(spec, runner=fake_runner)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["errors"][0]["code"], "bad_tool_output")
        self.assertEqual(result["stdout"], "not json")
        self.assertEqual(result["stderr"], "trace detail")


if __name__ == "__main__":
    unittest.main()
