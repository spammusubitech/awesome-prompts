from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest
import uuid
from decimal import Decimal
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
ACCOUNTS_ROOT = REPO_ROOT / "workspace" / "accounts"
sys.path.insert(0, str(TOOLS_DIR))

import content_ledger as ledger  # noqa: E402
import next_batch_plan as planner  # noqa: E402


class NextBatchPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.account = f"next-plan-test-{uuid.uuid4().hex[:8]}"
        self.account_root = ACCOUNTS_ROOT / self.account
        self.account_root.mkdir()
        self.db_path = self.account_root / "ops" / "content-loop.sqlite3"
        self.conn = ledger.connect_db(self.db_path)
        ledger.initialize_schema(self.conn)
        self.config = {
            "account": self.account,
            "weekly_mix": {
                "owned_winner_variants": 0.6,
                "adjacent_external_patterns": 0.25,
                "new_reddit_tiktok_bets": 0.15,
            },
            "research": {
                "reddit_queries": ["phone addiction stories"],
                "tiktok_queries": ["screen time reset", "doomscrolling habit"],
            },
            "paths": {
                "database": str(self.db_path.relative_to(REPO_ROOT)),
                "research_output": str((self.account_root / "ops" / "research").relative_to(REPO_ROOT)),
            },
        }
        self.config_path = self.account_root / "content-loop.json"
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")

    def tearDown(self) -> None:
        self.conn.close()
        # Avoid a broad removal command; every test owns this unique subtree.
        for path in sorted(self.account_root.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        self.account_root.rmdir()

    def add_content(
        self,
        content_id: str,
        *,
        parent: str | None = None,
        axis: str | None = None,
        message: str | None = None,
    ) -> None:
        ledger.register_content(self.conn, {
            "content_id": content_id,
            "experiment_id": f"exp-{content_id}",
            "account": self.account,
            "title": f"Title {content_id}",
            "hook": f"Hook {content_id}",
            "format": "carousel",
            "message": message,
            "parent_content_id": parent,
            "variant_axis": axis,
            "status": "rendered",
        })

    def add_decision(
        self,
        content_id: str,
        *,
        verdict: str = "SCALE",
        reach: float = 2.0,
        intent: float = 0.03,
        decided_at: str = "2026-07-30T00:00:00+00:00",
        is_final: bool = True,
        suffix: str = "1",
    ) -> None:
        snapshot_id = f"snapshot-{content_id}-{suffix}"
        decision_id = f"decision-{content_id}-{suffix}"
        self.conn.execute(
            """INSERT INTO metric_snapshots(
                   snapshot_id,content_id,platform,observed_at,age_hours,views,
                   data_confidence,created_at
               ) VALUES(?,?,?,?,?,?,?,?)""",
            (snapshot_id, content_id, "tiktok", decided_at, 72, 1000, "high", decided_at),
        )
        self.conn.execute(
            """INSERT INTO decisions(
                   decision_id,content_id,snapshot_id,decided_at,verdict,is_final,
                   baseline_n,baseline_median_views,reach_ratio,reach_bucket,
                   save_rate,intent_rate,intent_bucket,rationale,config_json
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (decision_id, content_id, snapshot_id, decided_at, verdict, int(is_final),
             3, 500, reach, "high", intent, intent, "high", "test", "{}"),
        )
        self.conn.commit()

    def normalized(self) -> dict:
        return planner.validate_config(self.config)

    def test_largest_remainder_allocates_exact_60_25_15_batch(self) -> None:
        allocation = planner.largest_remainder(20, {
            "owned_winner_variants": Decimal("0.60"),
            "adjacent_external_patterns": Decimal("0.25"),
            "new_reddit_tiktok_bets": Decimal("0.15"),
        })
        self.assertEqual(allocation, {
            "owned_winner_variants": 12,
            "adjacent_external_patterns": 5,
            "new_reddit_tiktok_bets": 3,
        })
        self.assertEqual(sum(allocation.values()), 20)

    def test_ranks_latest_scale_decisions_and_changes_one_unused_axis(self) -> None:
        self.add_content("winner-a", message="Keep the useful payoff")
        self.add_decision("winner-a", reach=2.0, intent=0.03)
        self.add_content("winner-b", message="Keep this message")
        # The older result must not outrank using stale performance.
        self.add_decision(
            "winner-b", reach=9.0, intent=0.09,
            decided_at="2026-07-20T00:00:00+00:00", suffix="old",
        )
        self.add_decision(
            "winner-b", reach=2.0, intent=0.04,
            decided_at="2026-07-31T00:00:00+00:00", suffix="new",
        )
        self.add_content("winner-b-cover-child", parent="winner-b", axis="cover_visual")
        research_dir = self.account_root / "ops" / "research"
        research_dir.mkdir(parents=True)
        old_manifest = research_dir / "2026-07-20-research-cycle.json"
        old_manifest.write_text(json.dumps({"run_date": "2026-07-20"}), encoding="utf-8")
        latest_manifest = research_dir / "2026-07-31-research-cycle.json"
        latest_manifest.write_text(json.dumps({"run_date": "2026-07-31"}), encoding="utf-8")

        # Size 5 allocates 3 owned, 1 adjacent, and 1 new-research slot.
        plan = planner.build_plan(self.conn, self.normalized(), size=5)
        self.assertEqual(plan["allocation"], {
            "owned_winner_variants": 3,
            "adjacent_external_patterns": 1,
            "new_reddit_tiktok_bets": 1,
        })
        first, second, third = plan["items"][:3]
        self.assertEqual(first["parent_content_id"], "winner-b")
        self.assertEqual(first["variant_axis"], "thumb_stop")
        self.assertEqual(first["previously_used_variant_axes"], ["cover_visual"])
        self.assertEqual(first["locked_fields"], {
            "hook": "Hook winner-b",
            "format": "carousel",
            "message": "Keep this message",
        })
        self.assertEqual(second["parent_content_id"], "winner-a")
        self.assertEqual(second["variant_axis"], "cover_visual")
        self.assertEqual(third["parent_content_id"], "winner-b")
        self.assertEqual(third["variant_axis"], "setting")
        self.assertEqual(len(plan["items"]), 5)
        self.assertEqual(plan["latest_research_manifest"], str(latest_manifest.relative_to(REPO_ROOT)))
        self.assertEqual(plan["items"][3]["focus"], {
            "platform": "tiktok",
            "query": "screen time reset",
        })
        self.assertEqual(plan["items"][4]["focus"], {
            "platform": "reddit",
            "query": "phone addiction stories",
        })
        self.assertEqual(plan["items"][3]["source_urls"], [])

    def test_no_winner_state_keeps_all_owned_slots_explicit(self) -> None:
        self.add_content("killed")
        self.add_decision("killed", verdict="KILL", reach=0.4, intent=0.001)
        plan = planner.build_plan(self.conn, self.normalized(), size=20)
        owned = [item for item in plan["items"] if item["allocation"] == "owned_winner_variants"]
        self.assertEqual(len(owned), 12)
        self.assertTrue(all(item["type"] == "needs_winner" for item in owned))
        self.assertEqual(plan["winner_summary"]["unfilled_owned_slots"], 12)
        self.assertEqual(len(plan["items"]), 20)

    def test_cli_is_read_only_without_out_and_writes_only_explicit_out(self) -> None:
        self.conn.close()
        before = self.db_path.read_bytes()
        process = subprocess.run(
            [
                sys.executable,
                str(TOOLS_DIR / "next_batch_plan.py"),
                "--config", str(self.config_path),
                "--size", "20",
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
        self.assertEqual(envelope["data"]["allocation"]["owned_winner_variants"], 12)
        self.assertEqual(self.db_path.read_bytes(), before)

        output = self.account_root / "ops" / "next-batch.json"
        with_out = subprocess.run(
            [
                sys.executable,
                str(TOOLS_DIR / "next_batch_plan.py"),
                "--config", str(self.config_path),
                "--out", str(output),
            ],
            cwd=REPO_ROOT,
            input="",
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(with_out.returncode, 0, with_out.stderr or with_out.stdout)
        self.assertTrue(output.is_file())
        self.conn = sqlite3.connect(self.db_path)


if __name__ == "__main__":
    unittest.main()
