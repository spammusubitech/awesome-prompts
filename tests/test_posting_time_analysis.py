from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
ACCOUNTS_ROOT = REPO_ROOT / "workspace" / "accounts"
sys.path.insert(0, str(TOOLS_DIR))

import content_ledger as ledger  # noqa: E402
import posting_time_analysis as timing  # noqa: E402
import schedule_batch  # noqa: E402


class PostingTimeAnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        ACCOUNTS_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ACCOUNTS_ROOT)
        self.account_root = Path(self.tmp.name)
        self.account = self.account_root.name
        self.db_path = self.account_root / "ops" / "content-loop.sqlite3"
        self.conn = ledger.connect_db(self.db_path)
        ledger.initialize_schema(self.conn)
        self.config = {
            "account": self.account,
            "timezone": "America/Los_Angeles",
            "channels": {"tiktok": {"integration_id": "test"}},
            "posting_time_analysis": {
                "checkpoint_hours": 72,
                "checkpoint_tolerance_hours": 24,
                "time_bucket_minutes": 120,
                "minimum_samples_per_window": 3,
                "minimum_distinct_weeks": 2,
                "minimum_independent_groups": 2,
                "automatic_minimum_samples_per_window": 8,
                "automatic_minimum_independent_groups": 4,
                "prior_strength": 4,
                "cohort_prior_strength": 3,
                "lookback_days": 90,
                "top_windows": 5,
            },
            "paths": {"database": str(self.db_path)},
        }

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def normalized(self) -> dict:
        return timing.normalize_config(self.config)

    def add_content(self, content_id: str, experiment_id: str | None = None) -> None:
        ledger.register_content(self.conn, {
            "content_id": content_id,
            "experiment_id": experiment_id or f"exp-{content_id}",
            "account": self.account,
            "title": content_id,
            "hook": "hook",
            "format": "carousel",
            "status": "published",
        })

    def add_post(
        self,
        content_id: str,
        published_at: datetime,
        views: int,
        *,
        age_hours: float = 72,
        channel: str | None = None,
    ) -> str:
        self.add_content(content_id)
        publication = ledger.record_publication(self.conn, {
            "content_id": content_id,
            "provider": "postiz",
            "channel": channel or f"channel-{content_id}",
            "platform": "tiktok",
            "mode": "now",
            "status": "published",
            "published_at": published_at.isoformat(),
        })["publication"]
        observed = published_at + timedelta(hours=age_hours)
        ledger.record_metrics(self.conn, {
            "content_id": content_id,
            "publication_id": publication["publication_id"],
            "platform": "tiktok",
            "observed_at": observed.isoformat(),
            "age_hours": age_hours,
            "checkpoint_hours": 72,
            "views": views,
            "saves": max(1, views // 100),
            "data_confidence": "high",
        })
        return publication["publication_id"]

    def test_recommends_only_repeated_high_window_in_account_timezone(self) -> None:
        # 17:15 UTC is 10:15 PDT.  Eight independent Tuesday observations meet
        # the automatic threshold; the Friday comparison window establishes a
        # lower platform+format baseline.
        first_tuesday = datetime(2026, 6, 2, 17, 15, tzinfo=timezone.utc)
        first_friday = datetime(2026, 6, 5, 22, 45, tzinfo=timezone.utc)
        for index in range(8):
            self.add_post(f"high-{index}", first_tuesday + timedelta(weeks=index), 2000)
            self.add_post(f"low-{index}", first_friday + timedelta(weeks=index), 800)

        result = timing.build_analysis(
            self.conn,
            self.normalized(),
            datetime(2026, 8, 1, tzinfo=timezone.utc),
        )

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["timezone"], "America/Los_Angeles")
        windows = result["recommendations"]["tiktok"]["windows"]
        self.assertEqual(len(windows), 1)
        window = windows[0]
        self.assertEqual((window["weekday"], window["weekday_name"]), (1, "Tuesday"))
        self.assertEqual(window["time"], "10:15")
        self.assertEqual((window["bucket_start"], window["bucket_end"]), ("10:00", "12:00"))
        self.assertEqual(window["sample_size"], 8)
        self.assertEqual(window["independent_groups"], 8)
        self.assertEqual(window["confidence"], "high")
        self.assertGreater(window["score_lower_bound"], 1.0)
        self.assertEqual(result["date_range"]["local_date_start"], "2026-06-02")
        self.assertEqual(result["generated_at"], "2026-08-01T00:00:00+00:00")

        scheduler_config = {
            "account": self.account,
            "timezone": "America/Los_Angeles",
            "publishing_policy": "approved_schedule",
            "channels": {"tiktok": {"integration_id": "test"}},
            "posting_slots": ["09:00"],
            "timing_optimization": {
                "enabled": True,
                "minimum_samples": 8,
                "minimum_independent_groups": 4,
                "exploration_ratio": 0,
            },
        }
        scheduler = schedule_batch.normalize_config(scheduler_config)
        learned, applied = schedule_batch.apply_timing_optimization(
            scheduler,
            result,
            now=datetime(2026, 8, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(
            [(slot["weekdays"], slot["time"].strftime("%H:%M")) for slot in learned],
            [((1,), "10:15")],
        )

    def test_directional_window_is_reported_but_not_automatic(self) -> None:
        first_tuesday = datetime(2026, 7, 7, 17, 10, tzinfo=timezone.utc)
        first_friday = datetime(2026, 7, 10, 22, 30, tzinfo=timezone.utc)
        for index in range(3):
            self.add_post(f"directional-high-{index}", first_tuesday + timedelta(weeks=index), 1800)
            self.add_post(f"directional-low-{index}", first_friday + timedelta(weeks=index), 600)
        result = timing.build_analysis(
            self.conn,
            self.normalized(),
            datetime(2026, 8, 1, tzinfo=timezone.utc),
        )
        recommendation = result["recommendations"]["tiktok"]
        self.assertEqual(recommendation["status"], "insufficient_data")
        self.assertEqual(recommendation["windows"], [])
        self.assertEqual(recommendation["directional_windows"][0]["confidence"], "medium")

    def test_uses_first_snapshot_at_or_after_checkpoint(self) -> None:
        published = datetime(2026, 7, 7, 17, 0, tzinfo=timezone.utc)
        self.add_content("checkpoint")
        publication = ledger.record_publication(self.conn, {
            "content_id": "checkpoint", "provider": "postiz", "channel": "checkpoint-channel",
            "platform": "tiktok", "mode": "now", "status": "published",
            "published_at": published.isoformat(),
        })["publication"]
        for age, views in ((71, 9000), (73, 500), (80, 1000)):
            ledger.record_metrics(self.conn, {
                "content_id": "checkpoint",
                "publication_id": publication["publication_id"],
                "platform": "tiktok",
                "observed_at": (published + timedelta(hours=age)).isoformat(),
                "age_hours": age,
                "checkpoint_hours": 72,
                "views": views,
            })
        selected, coverage, _ = timing.select_observations(
            self.conn,
            self.normalized(),
            datetime(2026, 8, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(coverage["usable_observations"], 1)
        self.assertEqual(selected[0]["reach"], 500)
        self.assertEqual(selected[0]["snapshot_age_hours"], 73)
        self.assertEqual(selected[0]["checkpoint_lateness_hours"], 1)

    def test_excludes_snapshot_when_recorded_age_disagrees_with_timestamps(self) -> None:
        published = datetime(2026, 7, 7, 17, 0, tzinfo=timezone.utc)
        self.add_content("bad-age")
        publication = ledger.record_publication(self.conn, {
            "content_id": "bad-age", "provider": "postiz", "channel": "bad-age-channel",
            "platform": "tiktok", "mode": "now", "status": "published",
            "published_at": published.isoformat(),
        })["publication"]
        ledger.record_metrics(self.conn, {
            "content_id": "bad-age",
            "publication_id": publication["publication_id"],
            "platform": "tiktok",
            "observed_at": (published + timedelta(hours=60)).isoformat(),
            "age_hours": 72,
            "checkpoint_hours": 72,
            "views": 5000,
        })
        selected, coverage, _ = timing.select_observations(
            self.conn,
            self.normalized(),
            datetime(2026, 8, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(selected, [])
        self.assertEqual(
            coverage["excluded_by_reason"]["snapshot_age_timestamp_mismatch"],
            1,
        )

    def test_legacy_snapshot_is_not_duplicated_across_multiple_publications(self) -> None:
        published = datetime(2026, 7, 7, 17, 0, tzinfo=timezone.utc)
        self.add_content("ambiguous")
        for suffix in ("one", "two"):
            ledger.record_publication(self.conn, {
                "content_id": "ambiguous", "provider": "postiz", "channel": suffix,
                "platform": "tiktok", "mode": "now", "status": "published",
                "published_at": (published + timedelta(hours=2 if suffix == "two" else 0)).isoformat(),
            })
        # Deliberately omit publication_id to model a legacy snapshot.
        ledger.record_metrics(self.conn, {
            "content_id": "ambiguous", "platform": "tiktok",
            "observed_at": (published + timedelta(hours=72)).isoformat(),
            "age_hours": 72, "views": 1000,
        })
        selected, coverage, _ = timing.select_observations(
            self.conn,
            self.normalized(),
            datetime(2026, 8, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(selected, [])
        self.assertEqual(coverage["excluded_by_reason"]["ambiguous_unattributed_snapshot"], 2)

    def test_multiple_publications_use_their_attributed_snapshots(self) -> None:
        self.add_content("republished")
        publication_times = (
            datetime(2026, 7, 7, 17, 5, tzinfo=timezone.utc),
            datetime(2026, 7, 10, 22, 35, tzinfo=timezone.utc),
        )
        expected: dict[str, int] = {}
        for index, published in enumerate(publication_times):
            publication = ledger.record_publication(self.conn, {
                "content_id": "republished", "provider": "postiz", "channel": f"repeat-{index}",
                "platform": "tiktok", "mode": "now", "status": "published",
                "published_at": published.isoformat(),
            })["publication"]
            views = 1000 + index * 500
            expected[publication["publication_id"]] = views
            ledger.record_metrics(self.conn, {
                "content_id": "republished",
                "publication_id": publication["publication_id"],
                "platform": "tiktok",
                "observed_at": (published + timedelta(hours=72)).isoformat(),
                "age_hours": 72,
                "checkpoint_hours": 72,
                "views": views,
            })
        selected, coverage, _ = timing.select_observations(
            self.conn,
            self.normalized(),
            datetime(2026, 8, 1, tzinfo=timezone.utc),
        )
        self.assertEqual(coverage["usable_observations"], 2)
        self.assertEqual(
            {row["publication_id"]: row["reach"] for row in selected},
            expected,
        )
        self.assertEqual({row["snapshot_attribution"] for row in selected}, {"publication_id"})

    def test_small_format_cohort_baseline_is_shrunk_toward_platform(self) -> None:
        rows = [
            {"platform": "tiktok", "format": "video", "reach": 1000},
            {"platform": "tiktok", "format": "video", "reach": 1000},
            {"platform": "tiktok", "format": "rare-carousel", "reach": 4000},
        ]
        normalized = timing.normalize_reach(rows, cohort_prior_strength=3)
        rare = next(row for row in normalized if row["format"] == "rare-carousel")
        self.assertEqual(rare["cohort_sample_size"], 1)
        self.assertNotEqual(rare["cohort_baseline_reach"], 4000)
        self.assertGreater(rare["normalized_reach"], 1)

    def test_cli_is_read_only_and_out_is_explicit_and_workspace_scoped(self) -> None:
        config_path = self.account_root / "content-loop.json"
        config_path.write_text(json.dumps(self.config), encoding="utf-8")
        self.conn.commit()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        process = subprocess.run(
            [
                sys.executable, str(TOOLS_DIR / "posting_time_analysis.py"),
                "--config", str(config_path), "--now", "2026-08-01T00:00:00Z",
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
        self.assertEqual(envelope["tool"], "posting_time_analysis")
        self.assertEqual(hashlib.sha256(self.db_path.read_bytes()).hexdigest(), before)

        output = self.account_root / "ops" / "posting-time-analysis.json"
        written = subprocess.run(
            [
                sys.executable, str(TOOLS_DIR / "posting_time_analysis.py"),
                "--config", str(config_path), "--now", "2026-08-01T00:00:00Z",
                "--out", str(output),
            ],
            cwd=REPO_ROOT,
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(written.returncode, 0, written.stderr or written.stdout)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["account"], self.account)

        unsafe = subprocess.run(
            [
                sys.executable, str(TOOLS_DIR / "posting_time_analysis.py"),
                "--config", str(config_path), "--out", "/tmp/posting-time-analysis.json",
            ],
            cwd=REPO_ROOT,
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(unsafe.returncode, 1)
        self.assertEqual(json.loads(unsafe.stdout)["error"]["code"], "unsafe_path")

        protected = subprocess.run(
            [
                sys.executable, str(TOOLS_DIR / "posting_time_analysis.py"),
                "--config", str(config_path), "--out", str(config_path),
            ],
            cwd=REPO_ROOT,
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(protected.returncode, 1)
        self.assertEqual(json.loads(protected.stdout)["error"]["code"], "unsafe_path")
        self.assertEqual(json.loads(config_path.read_text(encoding="utf-8"))["account"], self.account)


if __name__ == "__main__":
    unittest.main()
