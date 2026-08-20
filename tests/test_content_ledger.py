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


def manifest(content_id: str, status: str = "published") -> dict:
    return {
        "status": status,
        "content_id": content_id,
        "experiment_id": "exp-hook-01",
        "account": "blob",
        "title": f"Title {content_id}",
        "hook": "I stopped losing my keys",
        "format": "carousel",
        "angle_tags": ["pain", "adhd"],
        "source_tags": ["reddit"],
        "source_urls": ["https://www.reddit.com/r/adhd/example"],
        "parent_content_id": None,
        "variant_axis": "cover",
        "assets": ["slide_01.png"],
        "asset_bundle_sha256": "abc123",
        "approval": {"approved": True, "manifest_sha256": "def456"},
    }


class ContentLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "ledger.sqlite3"
        self.conn = ledger.connect_db(self.db_path)
        ledger.initialize_schema(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_register_is_idempotent_and_preserves_manifest_fields(self) -> None:
        first = ledger.register_content(self.conn, manifest("c1"), now="2026-07-01T00:00:00Z")
        second = ledger.register_content(self.conn, manifest("c1"), now="2026-07-01T01:00:00Z")
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        shown = ledger.show(self.conn, content_id="c1")["content"]
        self.assertEqual(shown["angle_tags"], ["pain", "adhd"])
        self.assertEqual(shown["source_urls"], ["https://www.reddit.com/r/adhd/example"])
        self.assertEqual(shown["assets"], ["slide_01.png"])
        count = self.conn.execute("SELECT COUNT(*) FROM contents").fetchone()[0]
        self.assertEqual(count, 1)

    def test_illegal_lifecycle_transition_is_rejected(self) -> None:
        ledger.register_content(self.conn, manifest("c1", status="approved"))
        changed = manifest("c1", status="researched")
        with self.assertRaisesRegex(ledger.LedgerError, "Illegal content lifecycle"):
            ledger.register_content(self.conn, changed)

    def test_publication_upsert_and_metric_snapshots_are_append_only(self) -> None:
        ledger.register_content(self.conn, manifest("c1", status="approved"))
        publication = {
            "content_id": "c1", "provider": "postiz", "channel": "blob-tiktok",
            "platform": "tiktok", "mode": "schedule", "status": "scheduled",
            "postiz_post_id": "pz-1", "scheduled_at": "2026-07-01T12:00:00Z",
        }
        first = ledger.record_publication(self.conn, publication, now="2026-07-01T00:00:00Z")
        second = ledger.record_publication(self.conn, publication, now="2026-07-01T01:00:00Z")
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        published = dict(publication, status="published", platform_post_id="tt-1", url="https://tiktok.test/tt-1")
        ledger.record_publication(self.conn, published, now="2026-07-01T12:00:00Z")
        snapshot = {
            "content_id": "c1", "platform": "tiktok", "observed_at": "2026-07-04T12:00:00Z",
            "age_hours": 72, "views": 1000, "likes": 100, "comments": 10,
            "shares": 20, "saves": 30, "data_confidence": "high",
        }
        self.assertTrue(ledger.record_metrics(self.conn, snapshot)["created"])
        self.assertFalse(ledger.record_metrics(self.conn, snapshot)["created"])
        with self.assertRaisesRegex(ledger.LedgerError, "append-only"):
            ledger.record_metrics(self.conn, dict(snapshot, views=1001))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM metric_snapshots").fetchone()[0], 1)

    def test_cancelled_schedule_can_be_recreated_with_a_new_postiz_id(self) -> None:
        ledger.register_content(self.conn, manifest("reschedule", status="approved"))
        original = {
            "content_id": "reschedule", "provider": "postiz", "channel": "main",
            "platform": "tiktok", "mode": "schedule", "status": "scheduled",
            "postiz_post_id": "old-post", "scheduled_at": "2026-08-13T18:30:00Z",
        }
        ledger.record_publication(self.conn, original)
        ledger.record_publication(self.conn, dict(original, status="cancelled"))
        recreated = ledger.record_publication(self.conn, {
            **original,
            "status": "scheduled",
            "postiz_post_id": "new-post",
            "scheduled_at": "2026-08-12T20:30:00Z",
        })["publication"]
        self.assertEqual(recreated["status"], "scheduled")
        self.assertEqual(recreated["postiz_post_id"], "new-post")
        self.assertEqual(recreated["scheduled_at"], "2026-08-12T20:30:00+00:00")

    def test_metrics_are_attributed_to_same_platform_publications_independently(self) -> None:
        ledger.register_content(self.conn, manifest("multi-channel"))
        publications = []
        for channel in ("blob-main", "blob-shadow"):
            result = ledger.record_publication(self.conn, {
                "content_id": "multi-channel", "provider": "postiz", "channel": channel,
                "platform": "tiktok", "mode": "now", "status": "published",
                "postiz_post_id": f"post-{channel}",
                "published_at": "2026-07-01T12:00:00Z",
            })
            publications.append(result["publication"])

        with self.assertRaisesRegex(ledger.LedgerError, "publication_id is required"):
            ledger.record_metrics(self.conn, {
                "content_id": "multi-channel", "platform": "tiktok",
                "observed_at": "2026-07-04T12:00:00Z", "views": 999,
            })

        for index, publication in enumerate(publications, start=1):
            ledger.record_metrics(self.conn, {
                "content_id": "multi-channel",
                "publication_id": publication["publication_id"],
                "platform": "tiktok", "observed_at": "2026-07-04T12:00:00Z",
                "checkpoint_hours": 72, "views": index * 1000,
            })
        rows = self.conn.execute(
            """SELECT publication_id,checkpoint_hours,views FROM metric_snapshots
               WHERE content_id='multi-channel' ORDER BY views"""
        ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["publication_id"] for row in rows}, {
            publication["publication_id"] for publication in publications
        })
        self.assertEqual({row["checkpoint_hours"] for row in rows}, {72.0})

    def test_publication_timestamp_provenance_is_recorded(self) -> None:
        ledger.register_content(self.conn, manifest("timestamp-source"))
        provided = ledger.record_publication(self.conn, {
            "content_id": "timestamp-source", "provider": "postiz", "channel": "main",
            "platform": "tiktok", "mode": "now", "status": "published",
            "published_at": "2026-07-01T12:00:00Z",
            "published_at_source": "postiz_publish_date",
            "published_at_confidence": "high",
        })["publication"]
        self.assertEqual(provided["published_at_source"], "postiz_publish_date")
        self.assertEqual(provided["published_at_confidence"], "high")

    def test_v1_snapshot_schema_migrates_without_breaking_decision_foreign_keys(self) -> None:
        ledger.register_content(self.conn, manifest("legacy"))
        snapshot = ledger.record_metrics(self.conn, {
            "content_id": "legacy", "platform": "tiktok",
            "observed_at": "2026-07-04T00:00:00Z", "age_hours": 72, "views": 1000,
        })["snapshot"]
        decision = ledger.decide(self.conn, "legacy", "tiktok")["decision"]

        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        with self.conn:
            self.conn.executescript(
                """
                CREATE TABLE metric_snapshots_v1 (
                    snapshot_id TEXT PRIMARY KEY,
                    content_id TEXT NOT NULL REFERENCES contents(content_id),
                    platform TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    age_hours REAL NOT NULL,
                    views INTEGER, likes INTEGER, comments INTEGER, shares INTEGER,
                    saves INTEGER, follows INTEGER, installs INTEGER, impressions INTEGER,
                    completion_rate REAL, data_confidence TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(content_id, platform, observed_at)
                );
                INSERT INTO metric_snapshots_v1(
                    snapshot_id,content_id,platform,observed_at,age_hours,views,likes,
                    comments,shares,saves,follows,installs,impressions,completion_rate,
                    data_confidence,created_at
                ) SELECT snapshot_id,content_id,platform,observed_at,age_hours,views,likes,
                    comments,shares,saves,follows,installs,impressions,completion_rate,
                    data_confidence,created_at FROM metric_snapshots;
                DROP TABLE metric_snapshots;
                ALTER TABLE metric_snapshots_v1 RENAME TO metric_snapshots;
                """
            )
        self.conn.execute("PRAGMA foreign_keys = ON")

        ledger.initialize_schema(self.conn)
        columns = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(metric_snapshots)")
        }
        self.assertTrue({"publication_id", "checkpoint_hours"}.issubset(columns))
        self.assertEqual(
            self.conn.execute("SELECT publication_id FROM metric_snapshots").fetchone()[0], None
        )
        self.assertEqual(
            self.conn.execute("SELECT snapshot_id FROM decisions WHERE decision_id=?", (decision["decision_id"],)).fetchone()[0],
            snapshot["snapshot_id"],
        )
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_postiz_draft_can_be_recorded_before_visual_approval(self) -> None:
        ledger.register_content(self.conn, manifest("draft-1", status="rendered"))
        result = ledger.record_publication(self.conn, {
            "content_id": "draft-1",
            "provider": "postiz",
            "channel": "blob-tiktok",
            "platform": "tiktok",
            "mode": "draft",
            "status": "draft",
            "postiz_post_id": "pz-draft-1",
        })
        self.assertEqual(result["publication"]["status"], "draft")
        self.assertEqual(result["content_status"], "rendered")

    def test_publication_metadata_can_be_completed_after_metrics(self) -> None:
        ledger.register_content(self.conn, manifest("measured-1"))
        ledger.record_publication(self.conn, {
            "content_id": "measured-1", "provider": "postiz", "channel": "blob-tiktok",
            "platform": "tiktok", "mode": "now", "status": "published",
            "postiz_post_id": "pz-1", "published_at": "2026-07-01T00:00:00Z",
        })
        ledger.record_metrics(self.conn, {
            "content_id": "measured-1", "platform": "tiktok",
            "observed_at": "2026-07-02T00:00:00Z", "age_hours": 24, "views": 100,
        })
        result = ledger.record_publication(self.conn, {
            "content_id": "measured-1", "provider": "postiz", "channel": "blob-tiktok",
            "platform": "tiktok", "mode": "now", "status": "published",
            "postiz_post_id": "pz-1", "platform_post_id": "tt-1",
            "url": "https://www.tiktok.com/@blob/video/tt-1",
        })
        self.assertEqual(result["content_status"], "measured")
        self.assertEqual(result["publication"]["platform_post_id"], "tt-1")

    def test_decision_matrix_and_like_aged_baseline(self) -> None:
        baseline_views = (1000, 1100, 900)
        for index, views in enumerate(baseline_views, start=1):
            content_id = f"baseline-{index}"
            ledger.register_content(self.conn, manifest(content_id))
            ledger.record_metrics(self.conn, {
                "content_id": content_id, "platform": "tiktok",
                "observed_at": f"2026-07-04T0{index}:00:00Z", "age_hours": 72,
                "views": views, "saves": 10, "data_confidence": "high",
            })
        ledger.register_content(self.conn, manifest("winner"))
        ledger.record_metrics(self.conn, {
            "content_id": "winner", "platform": "tiktok", "observed_at": "2026-07-04T10:00:00Z",
            "age_hours": 72, "views": 2000, "saves": 50, "data_confidence": "high",
        })
        result = ledger.decide(self.conn, "winner", "tiktok", min_baseline=3)
        self.assertEqual(result["decision"]["verdict"], "SCALE")
        self.assertTrue(result["decision"]["is_final"])
        self.assertEqual(result["baseline"]["median_views"], 1000)

    def test_early_low_view_post_waits(self) -> None:
        ledger.register_content(self.conn, manifest("baseline"))
        ledger.record_metrics(self.conn, {
            "content_id": "baseline", "platform": "tiktok", "observed_at": "2026-07-01T01:00:00Z",
            "age_hours": 24, "views": 300, "saves": 3,
        })
        ledger.register_content(self.conn, manifest("new"))
        ledger.record_metrics(self.conn, {
            "content_id": "new", "platform": "tiktok", "observed_at": "2026-07-01T02:00:00Z",
            "age_hours": 24, "views": 400, "saves": 12,
        })
        self.assertEqual(ledger.decide(self.conn, "new", "tiktok")["decision"]["verdict"], "WAIT")

    def test_impressions_are_used_when_a_platform_omits_views(self) -> None:
        for content_id, impressions, saves in (("ig-baseline", 1000, 5), ("ig-winner", 2000, 50)):
            ledger.register_content(self.conn, manifest(content_id))
            ledger.record_metrics(self.conn, {
                "content_id": content_id,
                "platform": "instagram",
                "observed_at": "2026-07-04T00:00:00Z",
                "age_hours": 72,
                "impressions": impressions,
                "saves": saves,
            })
        result = ledger.decide(self.conn, "ig-winner", "instagram")
        self.assertEqual(result["decision"]["verdict"], "SCALE")
        self.assertEqual(result["decision"]["reach_ratio"], 2.0)

    def test_cli_emits_json_and_exports_markdown(self) -> None:
        manifest_path = Path(self.tmp.name) / "manifest.json"
        manifest_path.write_text(json.dumps(manifest("cli-1")), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "content_ledger.py"), "--db", str(self.db_path),
             "register-content", "--in", str(manifest_path)],
            cwd=REPO_ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        envelope = json.loads(result.stdout)
        self.assertTrue(envelope["ok"])
        export = ledger.export_experiments(self.conn)
        self.assertIn("## exp-hook-01", export)
        self.assertIn("cli-1", export)
        self.assertIn("Latest metrics", export)


if __name__ == "__main__":
    unittest.main()
