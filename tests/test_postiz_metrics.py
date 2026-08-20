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

import content_ledger as ledger  # noqa: E402
import postiz_metrics as metrics  # noqa: E402


SAMPLE = [
    {"label": "Likes", "data": [{"total": "175", "date": "2025-01-02"}, {"total": "150", "date": "2025-01-01"}]},
    {"label": "Video Views", "data": [{"total": "2,000", "date": "2025-01-02"}]},
    {"label": "Comments", "data": [{"total": "30", "date": "2025-01-02"}]},
    {"label": "Shares", "data": [{"total": "40", "date": "2025-01-02"}]},
    {"label": "Bookmarks", "data": [{"total": "50", "date": "2025-01-02"}]},
    {"label": "Clicks", "data": [{"total": "99", "date": "2025-01-02"}]},
]


def manifest(content_id: str) -> dict:
    return {
        "content_id": content_id, "experiment_id": "exp-1", "account": "blob",
        "title": content_id, "hook": "hook", "format": "carousel", "status": "published",
    }


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        return self.response


class PostizMetricsTests(unittest.TestCase):
    def test_parser_accepts_wrapped_and_single_series(self) -> None:
        self.assertEqual(len(metrics.parse_postiz_analytics({"analytics": SAMPLE})), len(SAMPLE))
        parsed = metrics.parse_postiz_analytics(SAMPLE[0])
        self.assertEqual(parsed[0]["label"], "Likes")

    def test_normalizer_uses_latest_cumulative_values_and_preserves_raw(self) -> None:
        result = metrics.normalize_postiz_analytics(SAMPLE)
        self.assertEqual(result["metrics"]["views"], 2000)
        self.assertEqual(result["metrics"]["likes"], 175)
        self.assertEqual(result["metrics"]["saves"], 50)
        self.assertEqual(result["data_confidence"], "high")
        self.assertEqual(result["unmapped"][0]["label"], "Clicks")
        self.assertIs(result["raw"], SAMPLE)

    def test_validation_rejects_path_injection_and_bad_days(self) -> None:
        with self.assertRaises(metrics.MetricsError):
            metrics.endpoint_for("../posts", 7)
        with self.assertRaises(metrics.MetricsError):
            metrics.endpoint_for("post-1", 0)

    def test_collect_records_snapshot_and_decision_with_fake_client(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            conn = ledger.connect_db(Path(tmp) / "ledger.sqlite3")
            ledger.initialize_schema(conn)
            ledger.register_content(conn, manifest("baseline"))
            ledger.record_metrics(conn, {
                "content_id": "baseline", "platform": "tiktok",
                "observed_at": "2026-07-04T00:00:00Z", "age_hours": 72,
                "views": 1000, "saves": 10, "data_confidence": "high",
            })
            ledger.register_content(conn, manifest("winner"))
            publication = ledger.record_publication(conn, {
                "content_id": "winner", "provider": "postiz", "channel": "blob-main",
                "platform": "tiktok", "postiz_post_id": "post-123", "mode": "now",
                "status": "published", "published_at": "2026-07-01T01:00:00Z",
            })["publication"]
            client = FakeClient(SAMPLE)
            result = metrics.collect_and_record(
                conn, client, content_id="winner", publication_id=publication["publication_id"],
                platform="tiktok", post_id="post-123", days=7,
                observed_at="2026-07-04T01:00:00Z", age_hours=72, checkpoint_hours=72,
            )
            self.assertEqual(client.calls, [(
                "GET", "/public/v1/analytics/post/post-123",
                {"retry_safe": True, "params": {"date": 7}},
            )])
            self.assertTrue(result["recorded"]["created"])
            self.assertEqual(result["decision"]["decision"]["verdict"], "SCALE")
            stored = ledger.show(conn, content_id="winner")
            self.assertEqual(stored["metrics"][0]["views"], 2000)
            self.assertEqual(stored["metrics"][0]["saves"], 50)
            self.assertEqual(stored["metrics"][0]["publication_id"], publication["publication_id"])
            self.assertEqual(stored["metrics"][0]["checkpoint_hours"], 72.0)
            conn.close()

    def test_dry_run_needs_no_key_network_or_database_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "does-not-exist.sqlite3"
            result = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "postiz_metrics.py"),
                 "--db", str(db_path), "--content-id", "winner", "--platform", "tiktok",
                 "--post-id", "post-123", "--days", "7"],
                cwd=REPO_ROOT, capture_output=True, text=True, check=False,
                env={key: value for key, value in __import__("os").environ.items() if key != "POSTIZ_API_KEY"},
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            envelope = json.loads(result.stdout)
            self.assertTrue(envelope["data"]["dry_run"])
            self.assertEqual(envelope["data"]["request"]["endpoint"], "/public/v1/analytics/post/post-123?date=7")
            self.assertFalse(db_path.exists())


if __name__ == "__main__":
    unittest.main()
