from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import content_ledger as ledger  # noqa: E402
import schedule_batch as batch  # noqa: E402
import schedule_post  # noqa: E402


def write_manifest(
    deck: Path,
    content_id: str,
    *,
    status: str = "rendered",
    cover: bytes = b"cover",
    content_format: str = "carousel",
) -> Path:
    deck.mkdir(parents=True, exist_ok=True)
    media = deck / "slide_01.png"
    media.write_bytes(cover)
    caption = deck / "caption.txt"
    caption.write_text(f"caption for {content_id}\n", encoding="utf-8")
    asset = {
        "path": schedule_post.canonical_asset_path(media),
        "sha256": hashlib.sha256(cover).hexdigest(),
        "bytes": len(cover),
    }
    bundle = hashlib.sha256(f"{asset['path']}\0{asset['sha256']}".encode()).hexdigest()
    caption_hash = hashlib.sha256(caption.read_text(encoding="utf-8").strip().encode()).hexdigest()
    approval = None
    if status == "approved":
        approval = {
            "approved_at": "2026-07-31T12:00:00Z",
            "approved_by": "reviewer",
            "content_id": content_id,
            "asset_bundle_sha256": bundle,
            "caption_sha256": caption_hash,
        }
    payload = {
        "schema_version": "1.0",
        "generated_at": "2026-07-31T12:00:00Z",
        "status": status,
        "content_id": content_id,
        "experiment_id": f"exp-{content_id}",
        "account": "schedule-batch-test",
        "title": content_id,
        "hook": "test hook",
        "format": content_format,
        "caption": schedule_post.canonical_asset_path(caption),
        "caption_sha256": caption_hash,
        "assets": [asset],
        "asset_bundle_sha256": bundle,
        "approval": approval,
    }
    path = deck / "content-manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def normalized(mode: str = "schedule") -> dict:
    return {
        "mode": mode,
        "channels": [{"id": "chan", "platform": "tiktok", "settings": {}}],
        "posting_slots": batch.normalize_slots(["09:00", "10:00"]),
        "zone": ZoneInfo("America/Los_Angeles"),
        "postiz_ledger": Path("/tmp/postiz-test-ledger.jsonl"),
    }


class ScheduleBatchTests(unittest.TestCase):
    def test_tiktok_channel_flags_include_audio_and_commercial_disclosures(self) -> None:
        channels = [{
            "id": "chan",
            "platform": "tiktok",
            "settings": {
                "auto_add_music": "yes",
                "privacy_level": "PUBLIC_TO_EVERYONE",
                "brand_content": True,
                "brand_organic": True,
            },
        }]
        self.assertEqual(
            batch.channel_flags(channels),
            [
                "--channel-id", "chan",
                "--platform", "chan=tiktok",
                "--privacy-level", "PUBLIC_TO_EVERYONE",
                "--auto-add-music", "yes",
                "--brand-content",
                "--brand-organic",
            ],
        )

    def test_config_supports_daily_and_weekday_slots(self) -> None:
        config = {
            "account": "schedule-batch-test",
            "timezone": "America/Los_Angeles",
            "publishing_policy": "approved_schedule",
            "channels": {"tiktok": {"integration_id": "chan"}},
            "posting_slots": ["09:00", {"time": "17:30", "weekdays": ["mon", "fri"]}],
            "paths": {},
        }
        result = batch.normalize_config(config)
        self.assertEqual(result["mode"], "schedule")
        self.assertEqual(result["timing_optimization"]["minimum_confidence"], "high")
        self.assertEqual(result["timing_optimization"]["minimum_samples"], 8)
        self.assertEqual(result["timing_optimization"]["minimum_independent_groups"], 4)
        self.assertEqual(result["posting_slots"][1]["weekdays"], (0, 4))
        slots = batch.generate_slots(
            result["posting_slots"],
            datetime(2026, 7, 31, 8, 0, tzinfo=result["zone"]),
            3,
        )
        self.assertEqual([slot.strftime("%a %H:%M") for slot in slots], ["Fri 09:00", "Fri 17:30", "Sat 09:00"])

    def test_tiktok_platform_draft_rejects_other_enabled_channels(self) -> None:
        config = {
            "account": "schedule-batch-test",
            "timezone": "UTC",
            "publishing_policy": "platform_draft",
            "channels": {
                "tiktok": {"integration_id": "tt"},
                "instagram": {"integration_id": "ig"},
            },
            "posting_slots": [],
        }
        with self.assertRaisesRegex(batch.BatchError, "TikTok-only"):
            batch.normalize_config(config)

    def test_discovery_honors_allowed_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_manifest(
                root / "carousel",
                "carousel-1",
                content_format="8-slide TikTok carousel",
            )
            write_manifest(
                root / "video",
                "video-1",
                content_format="short-form UGC video",
            )
            candidates, skipped = batch.discover_candidates(
                root,
                "draft",
                ("carousel",),
            )
            self.assertEqual([item["content_id"] for item in candidates], ["carousel-1"])
            self.assertEqual(len(skipped), 1)
            self.assertEqual(skipped[0]["content_id"], "video-1")
            self.assertEqual(skipped[0]["reason"], "format_not_allowed")

    def test_timing_optimization_applies_only_qualified_learned_windows(self) -> None:
        config = {
            "account": "schedule-batch-test",
            "timezone": "America/Los_Angeles",
            "publishing_policy": "approved_schedule",
            "channels": {"tiktok": {"integration_id": "chan"}},
            "posting_slots": ["09:00"],
            "timing_optimization": {
                "enabled": True,
                "minimum_confidence": "medium",
                "minimum_samples": 3,
                "top_windows": 2,
            },
        }
        settings = batch.normalize_config(config)
        analysis = {
            "ok": True,
            "tool": "posting_time_analysis",
            "data": {
                "status": "ready",
                "account": "schedule-batch-test",
                "timezone": "America/Los_Angeles",
                "generated_at": "2026-08-01T12:00:00Z",
                "recommendations": {
                    "tiktok": {
                        "status": "ready",
                        "windows": [
                            {"weekday": "mon", "time": "17:30", "sample_size": 8, "independent_groups": 6, "confidence": "high", "score": 1.4},
                            {"weekday": 2, "time": "12:00", "sample_size": 5, "independent_groups": 4, "confidence": "medium", "score": 1.2},
                            {"weekday": "fri", "time": "08:00", "sample_size": 20, "independent_groups": 10, "confidence": "low", "score": 2.0},
                            {"weekday": "thu", "time": "19:00", "sample_size": 2, "independent_groups": 2, "confidence": "high", "score": 1.8},
                            {"weekday": "sun", "time": "10:00", "sample_size": 20, "independent_groups": 8, "confidence": "high", "score": 3.0, "status": "exploratory"},
                            {"weekday": "sat", "time": "11:00", "sample_size": 20, "confidence": "high", "score": 1.8},
                            {"weekday": "tue", "time": "18:00", "sample_size": 20, "independent_groups": 8, "confidence": "high", "score": 0.9},
                        ],
                    }
                },
            },
        }
        slots, result = batch.apply_timing_optimization(
            settings,
            analysis,
            now=datetime(2026, 8, 2, tzinfo=ZoneInfo("UTC")),
        )
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["source"], "learned")
        self.assertEqual(result["platform"], "tiktok")
        self.assertEqual(result["rejected"]["insufficient_independent_groups"], 1)
        self.assertEqual(result["rejected"]["non_positive_effect"], 1)
        self.assertEqual(
            [(slot["time"].strftime("%H:%M"), slot["weekdays"]) for slot in slots],
            [("12:00", (2,)), ("17:30", (0,))],
        )
        future = batch.generate_slots(
            slots,
            datetime(2026, 8, 3, 8, 0, tzinfo=settings["zone"]),
            2,
        )
        self.assertEqual(
            [slot.strftime("%a %H:%M") for slot in future],
            ["Mon 17:30", "Wed 12:00"],
        )

    def test_timing_optimization_falls_back_explicitly_when_analysis_is_not_ready(self) -> None:
        config = {
            "account": "schedule-batch-test",
            "timezone": "UTC",
            "publishing_policy": "approved_schedule",
            "channels": {"tiktok": {"integration_id": "chan"}},
            "posting_slots": ["09:00"],
            "timing_optimization": {"enabled": True},
        }
        settings = batch.normalize_config(config)
        configured = settings["posting_slots"]
        slots, result = batch.apply_timing_optimization(settings, {
            "ok": True,
            "data": {
                "status": "insufficient_data",
                "account": "schedule-batch-test",
                "timezone": "UTC",
            },
        })
        self.assertEqual(slots, configured)
        self.assertEqual(result["status"], "fallback")
        self.assertEqual(result["source"], "configured")
        self.assertEqual(result["fallback"]["code"], "analysis_not_ready")

    def test_timing_optimization_requires_a_platform_for_cross_platform_batches(self) -> None:
        config = {
            "account": "schedule-batch-test",
            "timezone": "UTC",
            "publishing_policy": "approved_schedule",
            "channels": {
                "tiktok": {"integration_id": "tt"},
                "instagram": {"integration_id": "ig"},
            },
            "posting_slots": ["09:00"],
            "timing_optimization": {"enabled": True},
        }
        settings = batch.normalize_config(config)
        slots, result = batch.apply_timing_optimization(settings, {
            "ok": True,
            "data": {
                "status": "ready",
                "account": "schedule-batch-test",
                "timezone": "UTC",
                "generated_at": "2026-08-01T12:00:00Z",
                "recommendations": {},
            },
        }, now=datetime(2026, 8, 2, tzinfo=ZoneInfo("UTC")))
        self.assertEqual(slots, settings["posting_slots"])
        self.assertEqual(
            result["fallback"]["code"],
            "platform_required_for_multiple_channels",
        )

    def test_timing_optimization_rejects_stale_analysis(self) -> None:
        config = {
            "account": "schedule-batch-test",
            "timezone": "UTC",
            "publishing_policy": "approved_schedule",
            "channels": {"tiktok": {"integration_id": "chan"}},
            "posting_slots": ["09:00"],
            "timing_optimization": {"enabled": True, "max_age_days": 7},
        }
        settings = batch.normalize_config(config)
        slots, result = batch.apply_timing_optimization(settings, {
            "status": "ready",
            "account": "schedule-batch-test",
            "timezone": "UTC",
            "generated_at": "2026-07-01T00:00:00Z",
            "recommendations": {},
        }, now=datetime(2026, 8, 1, tzinfo=ZoneInfo("UTC")))
        self.assertEqual(slots, settings["posting_slots"])
        self.assertEqual(result["fallback"]["code"], "analysis_stale")
        self.assertEqual(result["age_days"], 31.0)

    def test_timing_exploration_uses_configured_slots_and_is_reported_per_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            candidate = batch.load_candidate(
                write_manifest(Path(tmp) / "one", "explore-me", status="approved"),
                "schedule",
            )
            settings = normalized("schedule")
            settings["configured_posting_slots"] = batch.normalize_slots(["09:00"])
            settings["posting_slots"] = batch.normalize_slots([
                {"weekday": "mon", "time": "17:00"}
            ])
            settings["timing_optimization_result"] = {
                "status": "applied",
                "exploration": {"ratio": 1.0},
            }
            now = datetime(2026, 8, 3, 8, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
            plan, _ = batch.plan_batch(settings, [candidate], now, 1)
            self.assertEqual(plan[0]["local_when"][:16], "2026-08-03T09:00")
            self.assertEqual(plan[0]["timing_source"], "configured_exploration")
            self.assertEqual(plan[0]["timing_reason"], "deterministic_exploration_sample")

    def test_candidate_requires_exact_assets_caption_and_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_manifest(Path(tmp) / "deck", "approved-1", status="approved")
            candidate = batch.load_candidate(path, "schedule")
            self.assertEqual(candidate["content_id"], "approved-1")
            candidate["media"][0].write_bytes(b"tampered")
            with self.assertRaises(batch.BatchError) as caught:
                batch.load_candidate(path, "schedule")
            self.assertEqual(caught.exception.code, "asset_mismatch")

    def test_plan_is_collision_safe_ordered_and_avoids_same_cover_per_day(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = [
                batch.load_candidate(write_manifest(root / "one", "one", status="approved", cover=b"same"), "schedule"),
                batch.load_candidate(write_manifest(root / "two", "two", status="approved", cover=b"same"), "schedule"),
                batch.load_candidate(write_manifest(root / "three", "three", status="approved", cover=b"other"), "schedule"),
            ]
            now = datetime(2026, 7, 31, 8, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
            occupied = {("chan", batch.canonical_minute("2026-07-31T09:00:00-07:00"))}
            plan, skipped = batch.plan_batch(normalized(), candidates, now, 3, occupied=occupied)
            self.assertEqual(skipped, [])
            local = [datetime.fromisoformat(item["local_when"]) for item in plan]
            self.assertEqual([item.strftime("%Y-%m-%d %H:%M") for item in local], [
                "2026-07-31 10:00", "2026-08-01 09:00", "2026-08-01 10:00",
            ])
            self.assertTrue(all("--dry-run" in item["command"] for item in plan))

    def test_plan_targets_only_channels_missing_a_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            candidate = batch.load_candidate(
                write_manifest(Path(tmp) / "one", "one", status="approved"), "schedule"
            )
            settings = normalized()
            settings["channels"] = [
                {"id": "tt", "platform": "tiktok", "settings": {}},
                {"id": "ig", "platform": "instagram", "settings": {}},
            ]
            now = datetime(2026, 7, 31, 8, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
            plan, _ = batch.plan_batch(settings, [candidate], now, 1, delivered={("one", "tt")})
            self.assertEqual([channel["id"] for channel in plan[0]["channels"]], ["ig"])
            self.assertNotIn("tt", plan[0]["command"])
            self.assertIn("--allow-content-id-reuse", plan[0]["command"])

    def test_cli_dry_run_does_not_create_database_or_call_postiz(self) -> None:
        accounts_root = REPO_ROOT / "workspace" / "accounts"
        accounts_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="schedule-batch-test-", dir=accounts_root) as tmp:
            account_root = Path(tmp)
            account = account_root.name
            ready = account_root / "production" / "ready"
            manifest_path = write_manifest(ready / "deck", "draft-1", status="rendered")
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            payload["account"] = account
            manifest_path.write_text(json.dumps(payload), encoding="utf-8")
            db_path = account_root / "ops" / "content-loop.sqlite3"
            postiz_ledger = account_root / "ops" / "postiz.jsonl"
            config = {
                "account": account,
                "timezone": "America/Los_Angeles",
                "publishing_policy": "draft_only",
                "channels": {"tiktok": {"integration_id": "chan"}},
                "posting_slots": ["09:00"],
                "timing_optimization": {"enabled": True},
                "paths": {
                    "database": batch.repo_path(db_path),
                    "postiz_ledger": batch.repo_path(postiz_ledger),
                    "ready_root": batch.repo_path(ready),
                },
            }
            config_path = Path(tmp) / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(TOOLS_DIR / "schedule_batch.py"), "--config", str(config_path), "--now", "2026-07-31T08:00:00-07:00"],
                cwd=REPO_ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            data = json.loads(result.stdout)["data"]
            self.assertTrue(data["dry_run"])
            self.assertEqual(data["planned"], 1)
            self.assertEqual(data["plan"][0]["mode"], "draft")
            self.assertEqual(data["timing_optimization"]["status"], "not_applicable")
            self.assertFalse(db_path.exists())
            self.assertFalse(postiz_ledger.exists())

    def test_cli_schedule_dry_run_reports_timing_fallback_on_base_and_item(self) -> None:
        accounts_root = REPO_ROOT / "workspace" / "accounts"
        accounts_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="schedule-timing-test-", dir=accounts_root) as tmp:
            account_root = Path(tmp)
            account = account_root.name
            ready = account_root / "production" / "ready"
            manifest_path = write_manifest(ready / "deck", "approved-1", status="approved")
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            payload["account"] = account
            manifest_path.write_text(json.dumps(payload), encoding="utf-8")
            db_path = account_root / "ops" / "content-loop.sqlite3"
            config = {
                "account": account,
                "timezone": "UTC",
                "publishing_policy": "approved_schedule",
                "channels": {"tiktok": {"integration_id": "chan"}},
                "posting_slots": ["09:00"],
                "timing_optimization": {"enabled": True},
                "paths": {
                    "database": batch.repo_path(db_path),
                    "ready_root": batch.repo_path(ready),
                },
            }
            config_path = account_root / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            result = subprocess.run(
                [
                    sys.executable,
                    str(TOOLS_DIR / "schedule_batch.py"),
                    "--config",
                    str(config_path),
                    "--now",
                    "2026-08-01T08:00:00Z",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            data = json.loads(result.stdout)["data"]
            self.assertEqual(data["timing_optimization"]["status"], "fallback")
            self.assertEqual(
                data["timing_optimization"]["fallback"]["code"],
                "analysis_unavailable",
            )
            self.assertEqual(data["plan"][0]["timing_source"], "configured")
            self.assertEqual(data["plan"][0]["timing_reason"], "analysis_unavailable")
            self.assertFalse(db_path.exists())

    def test_execute_records_success_and_continues_after_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidates = [
                batch.load_candidate(write_manifest(root / "one", "one"), "draft"),
                batch.load_candidate(write_manifest(root / "two", "two"), "draft"),
            ]
            settings = normalized("draft")
            settings.update({
                "db": root / "ledger.sqlite3",
                "postiz_ledger": root / "postiz.jsonl",
            })
            plan, _ = batch.plan_batch(settings, candidates, datetime.now(ZoneInfo("UTC")), 2)
            calls = 0

            def fake_runner(command, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 1:
                    body = {"ok": False, "tool": "schedule_post", "error": {"code": "api_error", "message": "down"}}
                    return subprocess.CompletedProcess(command, 1, json.dumps(body), "down")
                body = {"ok": True, "tool": "schedule_post", "data": {"response": [{"postId": "pz-2", "integration": "chan"}]}}
                return subprocess.CompletedProcess(command, 0, json.dumps(body), "")

            results = batch.execute_plan(settings, plan, runner=fake_runner)
            self.assertEqual([item["status"] for item in results], ["failed", "created"])
            conn = ledger.connect_db(settings["db"])
            self.assertEqual(ledger.show(conn, content_id="one")["publications"][0]["status"], "failed")
            self.assertEqual(ledger.show(conn, content_id="two")["publications"][0]["postiz_post_id"], "pz-2")
            conn.close()

    def test_execute_can_fill_a_missing_channel_without_lifecycle_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            candidate = batch.load_candidate(
                write_manifest(root / "one", "one", status="approved"), "schedule"
            )
            settings = normalized("schedule")
            settings.update({
                "db": root / "ledger.sqlite3",
                "postiz_ledger": root / "postiz.jsonl",
                "channels": [
                    {"id": "tt", "platform": "tiktok", "settings": {}},
                    {"id": "ig", "platform": "instagram", "settings": {}},
                ],
            })
            conn = ledger.connect_db(settings["db"])
            ledger.initialize_schema(conn)
            ledger.register_content(conn, candidate["manifest"])
            ledger.record_publication(conn, {
                "content_id": "one", "provider": "postiz", "channel": "tt",
                "platform": "tiktok", "mode": "schedule", "status": "scheduled",
                "postiz_post_id": "pz-tt", "scheduled_at": "2026-07-31T16:00:00Z",
            })
            conn.close()
            now = datetime(2026, 7, 31, 8, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
            plan, _ = batch.plan_batch(settings, [candidate], now, 1, delivered={("one", "tt")})

            def fake_runner(command, **kwargs):
                body = {"ok": True, "tool": "schedule_post", "data": {"response": [{"postId": "pz-ig", "integration": "ig"}]}}
                return subprocess.CompletedProcess(command, 0, json.dumps(body), "")

            result = batch.execute_plan(settings, plan, runner=fake_runner)
            self.assertEqual(result[0]["status"], "created")
            conn = ledger.connect_db(settings["db"])
            shown = ledger.show(conn, content_id="one")
            self.assertEqual(shown["content"]["status"], "scheduled")
            self.assertEqual({row["channel"] for row in shown["publications"]}, {"tt", "ig"})
            conn.close()


if __name__ == "__main__":
    unittest.main()
