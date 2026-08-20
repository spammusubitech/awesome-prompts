from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import content_ledger as ledger  # noqa: E402
import metrics_cycle as cycle  # noqa: E402
from postiz_client import PostizAPIError  # noqa: E402


ANALYTICS = [
    {"label": "Views", "data": [{"total": "2000", "date": "2026-07-30"}]},
    {"label": "Likes", "data": [{"total": "100", "date": "2026-07-30"}]},
    {"label": "Comments", "data": [{"total": "20", "date": "2026-07-30"}]},
    {"label": "Shares", "data": [{"total": "40", "date": "2026-07-30"}]},
    {"label": "Saves", "data": [{"total": "50", "date": "2026-07-30"}]},
]


class FakeClient:
    def __init__(self, failures: set[str] | None = None):
        self.failures = failures or set()
        self.calls: list[str] = []

    def request(self, method, path, **kwargs):
        post_id = path.rsplit("/", 1)[-1]
        self.calls.append(post_id)
        if post_id in self.failures:
            raise PostizAPIError("boom", method=method, url="https://api.test" + path, status=503, body={"error": "boom"})
        return ANALYTICS


class ReconcileClient(FakeClient):
    def __init__(self, posts):
        super().__init__()
        self.posts = posts

    def list_posts(self, **kwargs):
        self.list_kwargs = kwargs
        return {"posts": self.posts}


def content_manifest(content_id: str, account: str) -> dict:
    return {
        "content_id": content_id, "experiment_id": "exp-cycle", "account": account,
        "title": content_id, "hook": "hook", "format": "carousel", "status": "published",
    }


class MetricsCycleTests(unittest.TestCase):
    def setUp(self) -> None:
        accounts = REPO_ROOT / "workspace" / "accounts"
        accounts.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=accounts)
        self.account = Path(self.tmp.name).name
        self.db_path = Path(self.tmp.name) / "ops" / "ledger.sqlite3"
        self.conn = ledger.connect_db(self.db_path)
        ledger.initialize_schema(self.conn)
        self.config = cycle.normalize_config({
            "account": self.account,
            "metric_checkpoints_hours": [24, 72, 168],
            "decision_thresholds": {},
            "paths": {"database": str(self.db_path)},
        })

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def add_publication(self, content_id: str, post_id: str, published_at: str) -> None:
        ledger.register_content(self.conn, content_manifest(content_id, self.account))
        ledger.record_publication(self.conn, {
            "content_id": content_id, "provider": "postiz", "channel": f"channel-{content_id}",
            "platform": "tiktok", "postiz_post_id": post_id, "mode": "now",
            "status": "published", "published_at": published_at,
        })

    def test_due_selection_uses_only_largest_missed_checkpoint(self) -> None:
        self.add_publication("one", "post-one", "2026-07-27T00:00:00Z")
        plan = cycle.plan_cycle(self.conn, self.account, [24, 72, 168], cycle.parse_time("2026-07-31T04:00:00Z"))
        self.assertEqual([item["checkpoint_hours"] for item in plan["due"]], [72])
        ledger.record_metrics(self.conn, {
            "content_id": "one", "platform": "tiktok", "observed_at": "2026-07-30T00:00:00Z",
            "age_hours": 72, "views": 1000, "saves": 20,
        })
        repeated = cycle.plan_cycle(self.conn, self.account, [24, 72, 168], cycle.parse_time("2026-07-31T04:00:00Z"))
        self.assertEqual(repeated["due"], [])
        self.assertEqual(len(repeated["not_due"]), 1)

    def test_dry_run_uses_read_only_db_and_reports_reconciliation(self) -> None:
        self.add_publication("published", "post-published", "2026-07-27T00:00:00Z")
        ledger.register_content(self.conn, content_manifest("scheduled", self.account) | {"status": "approved"})
        ledger.record_publication(self.conn, {
            "content_id": "scheduled", "provider": "postiz", "channel": "channel-scheduled",
            "platform": "tiktok", "postiz_post_id": "post-scheduled", "mode": "schedule",
            "status": "scheduled", "scheduled_at": "2026-07-30T00:00:00Z",
        })
        self.conn.commit()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        config_path = Path(self.tmp.name) / "config.json"
        config_path.write_text(json.dumps({
            "account": self.account, "metric_checkpoints_hours": [24, 72, 168],
            "decision_thresholds": {}, "paths": {"database": str(self.db_path)},
        }), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "metrics_cycle.py"), "--config", str(config_path),
             "--now", "2026-07-31T04:00:00Z"],
            cwd=REPO_ROOT, capture_output=True, text=True, check=False,
            env={key: value for key, value in os.environ.items() if key != "POSTIZ_API_KEY"},
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        data = json.loads(result.stdout)["data"]
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["summary"]["planned"], 1)
        self.assertEqual(data["summary"]["needs_reconciliation"], 1)
        self.assertEqual(hashlib.sha256(self.db_path.read_bytes()).hexdigest(), before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM metric_snapshots").fetchone()[0], 0)

    def test_live_continues_after_partial_failure(self) -> None:
        self.add_publication("good", "post-good", "2026-07-27T00:00:00Z")
        self.add_publication("bad", "post-bad", "2026-07-27T00:00:00Z")
        client = FakeClient({"post-bad"})
        result = cycle.run_cycle(
            self.conn, self.config, cycle.parse_time("2026-07-31T04:00:00Z"), live=True, client=client,
        )
        self.assertEqual(result["summary"]["processed"], 2)
        self.assertEqual(result["summary"]["succeeded"], 1)
        self.assertEqual(result["summary"]["failed"], 1)
        self.assertEqual({item["status"] for item in result["items"]}, {"recorded", "error"})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM metric_snapshots").fetchone()[0], 1)
        recorded_age = self.conn.execute("SELECT age_hours FROM metric_snapshots").fetchone()[0]
        self.assertEqual(recorded_age, 100.0)

    def test_same_platform_channels_have_independent_checkpoints(self) -> None:
        ledger.register_content(self.conn, content_manifest("shared", self.account))
        publication_ids = []
        for channel, post_id in (("main", "post-main"), ("shadow", "post-shadow")):
            publication = ledger.record_publication(self.conn, {
                "content_id": "shared", "provider": "postiz", "channel": channel,
                "platform": "tiktok", "postiz_post_id": post_id, "mode": "now",
                "status": "published", "published_at": "2026-07-27T00:00:00Z",
            })["publication"]
            publication_ids.append(publication["publication_id"])

        now = cycle.parse_time("2026-07-31T04:00:00Z")
        plan = cycle.plan_cycle(self.conn, self.account, [24, 72, 168], now)
        self.assertEqual(len(plan["due"]), 2)
        self.assertEqual({item["checkpoint_hours"] for item in plan["due"]}, {72})

        result = cycle.run_cycle(self.conn, self.config, now, live=True, client=FakeClient())
        self.assertEqual(result["summary"]["succeeded"], 2)
        snapshots = self.conn.execute(
            """SELECT publication_id,checkpoint_hours,observed_at FROM metric_snapshots
               WHERE content_id='shared'"""
        ).fetchall()
        self.assertEqual(len(snapshots), 2)
        self.assertEqual({row["publication_id"] for row in snapshots}, set(publication_ids))
        self.assertEqual({row["checkpoint_hours"] for row in snapshots}, {72.0})
        self.assertEqual(len({row["observed_at"] for row in snapshots}), 1)

        repeated = cycle.plan_cycle(self.conn, self.account, [24, 72, 168], now)
        self.assertEqual(repeated["due"], [])
        self.assertEqual(len(repeated["not_due"]), 2)

    def test_ambiguous_legacy_snapshot_does_not_suppress_channels(self) -> None:
        ledger.register_content(self.conn, content_manifest("legacy-shared", self.account))
        for channel in ("main", "shadow"):
            ledger.record_publication(self.conn, {
                "content_id": "legacy-shared", "provider": "postiz", "channel": channel,
                "platform": "tiktok", "postiz_post_id": f"post-{channel}", "mode": "now",
                "status": "published", "published_at": "2026-07-27T00:00:00Z",
            })
        ledger.record_metrics(self.conn, {
            "content_id": "legacy-shared", "platform": "tiktok",
            "observed_at": "2026-07-30T00:00:00Z", "age_hours": 72, "views": 1000,
        })

        plan = cycle.plan_cycle(
            self.conn, self.account, [24, 72, 168],
            cycle.parse_time("2026-07-31T04:00:00Z"),
        )
        self.assertEqual(len(plan["due"]), 2)
        self.assertTrue(all(not item["legacy_snapshot_used"] for item in plan["due"]))

    def test_threshold_aliases_map_to_ledger_names(self) -> None:
        thresholds = cycle.normalize_thresholds({
            "minimum_age_hours": 48, "minimum_views": 800,
            "scale_reach_ratio": 2, "kill_reach_ratio": 0.5, "intent_rate": 0.03,
            "age_window_hours": 12, "min_baseline": 3,
        })
        self.assertEqual(thresholds, {
            "min_age_hours": 48.0, "min_views": 800, "save_rate_target": 0.03,
            "high_reach_ratio": 2.0, "low_reach_ratio": 0.5,
            "age_window_hours": 12.0, "min_baseline": 3,
        })

    def test_reconcile_requires_a_real_postiz_release_url(self) -> None:
        ledger.register_content(self.conn, content_manifest("scheduled", self.account) | {"status": "approved"})
        ledger.record_publication(self.conn, {
            "content_id": "scheduled", "provider": "postiz", "channel": "channel-scheduled",
            "platform": "tiktok", "postiz_post_id": "post-scheduled", "mode": "schedule",
            "status": "scheduled", "scheduled_at": "2026-07-30T00:00:00Z",
        })
        now = cycle.parse_time("2026-07-31T04:00:00Z")
        unresolved = cycle.reconcile_publications(
            self.conn, self.account, now,
            ReconcileClient([{"id": "post-scheduled", "publishDate": "2026-07-30T00:00:00Z", "releaseURL": ""}]),
        )
        self.assertEqual(len(unresolved["unresolved"]), 1)
        self.assertEqual(ledger.show(self.conn, content_id="scheduled")["publications"][0]["status"], "scheduled")

        reconciled = cycle.reconcile_publications(
            self.conn, self.account, now,
            ReconcileClient([{
                "id": "post-scheduled", "publishDate": "2026-07-30T00:00:00Z",
                "releaseURL": "https://www.tiktok.com/@blob/video/123",
            }]),
        )
        self.assertEqual(len(reconciled["reconciled"]), 1)
        publication = ledger.show(self.conn, content_id="scheduled")["publications"][0]
        self.assertEqual(publication["status"], "published")
        self.assertEqual(publication["url"], "https://www.tiktok.com/@blob/video/123")

    def test_reconcile_manually_published_postiz_draft(self) -> None:
        ledger.register_content(
            self.conn,
            content_manifest("manual-draft", self.account) | {"status": "rendered"},
        )
        ledger.record_publication(self.conn, {
            "content_id": "manual-draft",
            "provider": "postiz",
            "channel": "channel-manual-draft",
            "platform": "tiktok",
            "postiz_post_id": "post-manual-draft",
            "mode": "draft",
            "status": "draft",
        }, now="2026-07-29T12:00:00Z")
        now = cycle.parse_time("2026-07-31T04:00:00Z")

        plan = cycle.plan_cycle(self.conn, self.account, [24, 72, 168], now)
        self.assertEqual(len(plan["needs_reconciliation"]), 1)
        self.assertIn("published manually", plan["needs_reconciliation"][0]["reason"])

        missing_time = cycle.reconcile_publications(
            self.conn,
            self.account,
            now,
            ReconcileClient([{
                "id": "post-manual-draft",
                "releaseURL": "https://www.tiktok.com/@runner/video/456",
            }]),
        )
        self.assertEqual(len(missing_time["unresolved"]), 1)
        publication = ledger.show(self.conn, content_id="manual-draft")["publications"][0]
        self.assertEqual(publication["status"], "draft")

        reconciled = cycle.reconcile_publications(
            self.conn,
            self.account,
            now,
            ReconcileClient([{
                "id": "post-manual-draft",
                "publishDate": "2026-07-30T18:30:00Z",
                "releaseURL": "https://www.tiktok.com/@runner/video/456",
            }]),
        )
        self.assertEqual(len(reconciled["reconciled"]), 1)
        shown = ledger.show(self.conn, content_id="manual-draft")
        publication = shown["publications"][0]
        self.assertEqual(publication["status"], "published")
        self.assertEqual(publication["published_at"], "2026-07-30T18:30:00+00:00")
        self.assertEqual(publication["published_at_source"], "postiz_publish_date")
        self.assertEqual(publication["published_at_confidence"], "high")
        self.assertEqual(shown["content"]["status"], "published")
        history = self.conn.execute(
            "SELECT from_status,to_status,reason FROM status_history WHERE content_id=? ORDER BY event_id",
            ("manual-draft",),
        ).fetchall()
        self.assertEqual(history[-1]["from_status"], "rendered")
        self.assertEqual(history[-1]["to_status"], "published")
        self.assertIn("observed external publication", history[-1]["reason"])

    def test_reconcile_rejects_invalid_or_future_draft_publish_time(self) -> None:
        ledger.register_content(
            self.conn,
            content_manifest("bad-time", self.account) | {"status": "approved"},
        )
        ledger.record_publication(self.conn, {
            "content_id": "bad-time",
            "provider": "postiz",
            "channel": "channel-bad-time",
            "platform": "tiktok",
            "postiz_post_id": "post-bad-time",
            "mode": "draft",
            "status": "draft",
        }, now="2026-07-29T12:00:00Z")
        now = cycle.parse_time("2026-07-31T04:00:00Z")

        for publish_date, expected_reason in (
            ("not-a-date", "ISO-8601"),
            ("2026-08-01T04:00:00Z", "future"),
        ):
            with self.subTest(publish_date=publish_date):
                result = cycle.reconcile_publications(
                    self.conn,
                    self.account,
                    now,
                    ReconcileClient([{
                        "id": "post-bad-time",
                        "publishDate": publish_date,
                        "releaseURL": "https://www.tiktok.com/@runner/video/789",
                    }]),
                )
                self.assertEqual(len(result["unresolved"]), 1)
                self.assertIn(expected_reason, result["unresolved"][0]["reason"])
                publication = ledger.show(self.conn, content_id="bad-time")["publications"][0]
                self.assertEqual(publication["status"], "draft")

    def test_rejects_database_outside_account_workspace(self) -> None:
        with self.assertRaisesRegex(cycle.CycleError, f"workspace/accounts/{self.account}"):
            cycle.resolve_db_path(self.config, "/tmp/not-allowed.sqlite3")


if __name__ == "__main__":
    unittest.main()
