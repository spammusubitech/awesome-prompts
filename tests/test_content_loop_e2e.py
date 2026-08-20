from __future__ import annotations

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

import content_ledger  # noqa: E402
import content_manifest  # noqa: E402
import metrics_cycle  # noqa: E402
import next_batch_plan  # noqa: E402
import schedule_batch  # noqa: E402


class LoopClient:
    def __init__(self, posts):
        self.posts = posts

    def list_posts(self, **kwargs):
        return {"posts": self.posts}

    def request(self, method, path, **kwargs):
        post_id = path.rsplit("/", 1)[-1]
        views, saves = (1000, 10) if post_id == "pz-baseline" else (2000, 50)
        return [
            {"label": "Views", "data": [{"total": str(views), "date": "2026-07-30"}]},
            {"label": "Likes", "data": [{"total": "100", "date": "2026-07-30"}]},
            {"label": "Comments", "data": [{"total": "20", "date": "2026-07-30"}]},
            {"label": "Shares", "data": [{"total": "30", "date": "2026-07-30"}]},
            {"label": "Saves", "data": [{"total": str(saves), "date": "2026-07-30"}]},
        ]


class ContentLoopEndToEndTests(unittest.TestCase):
    def make_deck(self, account_root: Path, name: str) -> Path:
        spec_dir = account_root / "production" / "carousels"
        deck = account_root / "production" / "ready" / name
        spec_dir.mkdir(parents=True, exist_ok=True)
        deck.mkdir(parents=True, exist_ok=True)
        spec = {
            "title": name,
            "format": "carousel",
            "cover_text": f"hook {name}",
            "caption": f"caption {name}",
            "slides": [{"slide": 1, "text": f"hook {name}"}],
            "source_urls": [f"https://www.reddit.com/r/test/comments/{name}/"],
        }
        spec_path = spec_dir / f"{name}.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")
        media = deck / "slide_01.png"
        media.write_bytes(f"image-{name}".encode())
        (deck / "caption.txt").write_text(f"caption {name}\n", encoding="utf-8")
        (deck / "render-manifest.json").write_text(json.dumps({
            "source_spec": content_manifest.repo_relative(spec_path),
            "title": name,
            "font_family": "TikTok Sans",
            "native_text_mode": "tiktok-box",
            "text_preset": "tiktok-native-white-box-v1",
            "slides": [content_manifest.repo_relative(media)],
        }), encoding="utf-8")
        manifest = content_manifest.approve_manifest(content_manifest.build_manifest(deck), "reviewer")
        content_manifest.write_manifest(deck / "content-manifest.json", manifest)
        return deck

    def test_research_ready_identity_delivery_metrics_and_next_variants_join(self) -> None:
        accounts_root = REPO_ROOT / "workspace" / "accounts"
        accounts_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="content-loop-e2e-", dir=accounts_root) as tmp:
            account_root = Path(tmp)
            account = account_root.name
            self.make_deck(account_root, "baseline")
            self.make_deck(account_root, "winner")
            db_path = account_root / "ops" / "content-loop.sqlite3"
            config = {
                "account": account,
                "timezone": "America/Los_Angeles",
                "publishing_policy": "approved_schedule",
                "channels": {"tiktok": {"integration_id": "channel-1", "privacy_level": "SELF_ONLY"}},
                "posting_slots": ["09:00", "10:00"],
                "metric_checkpoints_hours": [24, 72, 168],
                "decision_thresholds": {"minimum_age_hours": 72, "minimum_views": 500},
                "weekly_mix": {
                    "owned_winner_variants": 0.6,
                    "adjacent_external_patterns": 0.25,
                    "new_reddit_tiktok_bets": 0.15,
                },
                "research": {
                    "reddit_queries": ["audience pain"],
                    "tiktok_queries": ["category pattern"],
                },
                "paths": {
                    "database": schedule_batch.repo_path(db_path),
                    "postiz_ledger": schedule_batch.repo_path(account_root / "ops" / "postiz.jsonl"),
                    "research_output": schedule_batch.repo_path(account_root / "ops" / "research"),
                    "ready_root": schedule_batch.repo_path(account_root / "production" / "ready"),
                },
            }
            normalized = schedule_batch.normalize_config(config)
            candidates, skipped = schedule_batch.discover_candidates(normalized["manifests_root"], "schedule")
            self.assertEqual(skipped, [])
            start = datetime(2026, 7, 26, 8, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
            delivery_plan, _ = schedule_batch.plan_batch(normalized, candidates, start, 2)

            def fake_postiz(command, **kwargs):
                content_id = command[command.index("--content-id") + 1]
                suffix = "baseline" if "baseline" in content_id else "winner"
                body = {
                    "ok": True,
                    "tool": "schedule_post",
                    "data": {"response": [{"postId": f"pz-{suffix}", "integration": "channel-1"}]},
                }
                return subprocess.CompletedProcess(command, 0, json.dumps(body), "")

            delivered = schedule_batch.execute_plan(normalized, delivery_plan, runner=fake_postiz)
            self.assertEqual([item["status"] for item in delivered], ["created", "created"])

            conn = content_ledger.connect_db(db_path)
            client = LoopClient([
                {
                    "id": f"pz-{name}",
                    "publishDate": delivery_plan[index]["when"],
                    "releaseURL": f"https://www.tiktok.com/@test/video/{name}",
                }
                for index, name in enumerate(("baseline", "winner"))
            ])
            now = metrics_cycle.parse_time("2026-07-30T18:00:00Z")
            reconciliation = metrics_cycle.reconcile_publications(conn, account, now, client)
            self.assertEqual(len(reconciliation["reconciled"]), 2)
            metric_config = metrics_cycle.normalize_config(config)
            measured = metrics_cycle.run_cycle(conn, metric_config, now, live=True, client=client)
            self.assertEqual(measured["summary"]["succeeded"], 2)
            decisions = {
                item["content_id"]: item["decision"]["verdict"]
                for item in measured["items"] if item["status"] == "recorded"
            }
            winner_id = next(content_id for content_id in decisions if "winner" in content_id)
            self.assertEqual(decisions[winner_id], "SCALE")

            allocation = next_batch_plan.build_plan(
                conn, next_batch_plan.validate_config(config), size=5
            )
            self.assertEqual(allocation["allocation"], {
                "owned_winner_variants": 3,
                "adjacent_external_patterns": 1,
                "new_reddit_tiktok_bets": 1,
            })
            variants = [item for item in allocation["items"] if item["type"] == "owned_winner_variant"]
            self.assertEqual(len(variants), 3)
            self.assertTrue(all(item["parent_content_id"] == winner_id for item in variants))
            self.assertEqual(len({item["variant_axis"] for item in variants}), 3)
            conn.close()


if __name__ == "__main__":
    unittest.main()
