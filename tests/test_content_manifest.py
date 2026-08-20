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

import content_manifest as manifests  # noqa: E402
import blob_manual_pack as manual_pack  # noqa: E402


class ContentManifestTests(unittest.TestCase):
    def make_deck(self, root: Path) -> Path:
        spec_dir = root / "workspace" / "accounts" / "blob" / "production" / "carousels"
        deck = root / "workspace" / "accounts" / "blob" / "production" / "ready" / "deck"
        spec_dir.mkdir(parents=True)
        deck.mkdir(parents=True)
        spec = {
            "source_idea_file": "workspace/accounts/blob/trendwatch/ideas/2026-07-31.md",
            "idea_number": 3,
            "title": "Stop opening it on autopilot",
            "target_theme": "doomscrolling",
            "reference_trend_or_source": "Pattern: https://www.reddit.com/r/nosurf/comments/abc123/example/",
            "format": "3-slide carousel",
            "cover_text": "you opened it again",
            "slides": [{"slide": 1, "text": "one"}, {"slide": 2, "text": "two"}],
            "caption": "Test caption",
        }
        spec_path = spec_dir / "idea.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")
        for number, data in ((1, b"first"), (2, b"second")):
            (deck / f"slide_{number:02d}.png").write_bytes(data)
        (deck / "caption.txt").write_text("Test caption", encoding="utf-8")
        (deck / "render-manifest.json").write_text(
            json.dumps({
                "source_spec": str(spec_path),
                "title": spec["title"],
                "style": "native",
                "native_text_mode": "tiktok",
                "text_preset": None,
                "font_family": "TikTok Sans",
                "slides": [str(deck / "slide_01.png"), str(deck / "slide_02.png")],
            }),
            encoding="utf-8",
        )
        return deck

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(TOOLS_DIR / "content_manifest.py"), *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_builds_stable_identity_and_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self.make_deck(Path(tmp))
            first = manifests.build_manifest(deck)
            second = manifests.build_manifest(deck)
            self.assertEqual(first["content_id"], second["content_id"])
            self.assertEqual(first["experiment_id"], second["experiment_id"])
            self.assertEqual(first["account"], "blob")
            self.assertEqual(first["angle_tags"], ["doomscrolling"])
            self.assertEqual(
                first["source_urls"],
                ["https://www.reddit.com/r/nosurf/comments/abc123/example"],
            )
            self.assertEqual(len(first["assets"]), 2)
            self.assertEqual(first["typography"]["font_family"], "TikTok Sans")
            self.assertIsNotNone(first["typography_sha256"])

    def test_approval_is_bound_to_asset_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self.make_deck(Path(tmp))
            result = self.run_cli("--in-dir", str(deck), "--approve", "--approved-by", "reviewer")
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            stored = json.loads((deck / "content-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["status"], "approved")
            self.assertEqual(stored["approval"]["asset_bundle_sha256"], stored["asset_bundle_sha256"])
            self.assertEqual(stored["approval"]["caption_sha256"], stored["caption_sha256"])
            self.assertEqual(stored["approval"]["typography_sha256"], stored["typography_sha256"])

            (deck / "slide_02.png").write_bytes(b"changed")
            verify = self.run_cli("--in-dir", str(deck), "--verify")
            self.assertEqual(verify.returncode, 1)
            envelope = json.loads(verify.stdout)
            self.assertEqual(envelope["error"]["code"], "manifest_mismatch")
            self.assertIn("approval_invalid_for_current_assets", envelope["error"]["problems"])

    def test_approval_is_invalidated_when_caption_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self.make_deck(Path(tmp))
            result = self.run_cli("--in-dir", str(deck), "--approve", "--approved-by", "reviewer")
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

            (deck / "caption.txt").write_text("A different caption", encoding="utf-8")
            verify = self.run_cli("--in-dir", str(deck), "--verify")
            self.assertEqual(verify.returncode, 1)
            problems = json.loads(verify.stdout)["error"]["problems"]
            self.assertIn("caption_changed", problems)
            self.assertIn("approval_invalid_for_current_caption", problems)

    def test_approval_rejects_non_tiktok_sans_carousel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self.make_deck(Path(tmp))
            render_path = deck / "render-manifest.json"
            render = json.loads(render_path.read_text(encoding="utf-8"))
            render["font_family"] = "Arial"
            render_path.write_text(json.dumps(render), encoding="utf-8")

            result = self.run_cli("--in-dir", str(deck), "--approve", "--approved-by", "reviewer")
            self.assertEqual(result.returncode, 1)
            envelope = json.loads(result.stdout)
            self.assertEqual(envelope["error"]["code"], "typography_required")

    def test_typography_change_invalidates_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self.make_deck(Path(tmp))
            result = self.run_cli("--in-dir", str(deck), "--approve", "--approved-by", "reviewer")
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

            render_path = deck / "render-manifest.json"
            render = json.loads(render_path.read_text(encoding="utf-8"))
            render["native_text_mode"] = "tiktok-box"
            render_path.write_text(json.dumps(render), encoding="utf-8")

            verify = self.run_cli("--in-dir", str(deck), "--verify")
            self.assertEqual(verify.returncode, 1)
            problems = json.loads(verify.stdout)["error"]["problems"]
            self.assertIn("typography_changed", problems)
            self.assertIn("approval_invalid_for_current_typography", problems)

    def test_live_style_approval_requires_reviewer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            deck = self.make_deck(Path(tmp))
            result = self.run_cli("--in-dir", str(deck), "--approve")
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)["error"]["code"], "approval_required")

    def test_manual_copy_carries_source_and_experiment_lineage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy_file = Path(tmp) / "copy.md"
            markdown = """## Carousel: a sourced test

- **Status**: approved
- **Target theme**: focus / phone friction
- **Source URLs**: https://www.reddit.com/r/nosurf/comments/abc123/example/
- **Parent content ID**: blob-parent-123
- **Variant axis**: cover visual
- **Cover text**: stop opening it

### Slide 1 - Cover
- **Text**: stop opening it
- **Visual**: phone on desk

### Slide 2 - CTA
- **Headline**: add friction
- **Body**: make the reflex harder
- **Visual**: phone away

### Caption

Useful caption.
"""
            copy_file.write_text(markdown, encoding="utf-8")
            specs = manual_pack.parse_decks(markdown, copy_file, "test-campaign")
            self.assertEqual(len(specs), 1)
            spec = specs[0]
            self.assertTrue(spec["content_id"].startswith("blob-a-sourced-test-"))
            self.assertTrue(spec["experiment_id"].startswith("exp-"))
            self.assertEqual(spec["parent_content_id"], "blob-parent-123")
            self.assertEqual(spec["variant_axis"], "cover visual")
            self.assertEqual(
                spec["source_urls"],
                ["https://www.reddit.com/r/nosurf/comments/abc123/example/"],
            )

            running = manual_pack.parse_decks(
                markdown,
                copy_file,
                "test-campaign",
                account="beginner-running",
            )[0]
            self.assertTrue(running["content_id"].startswith("beginner-running-a-sourced-test-"))


if __name__ == "__main__":
    unittest.main()
