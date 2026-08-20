from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import busydadfinance_make_pack as builder  # noqa: E402


class BusyDadFinanceDefaultsTests(unittest.TestCase):
    def test_uses_its_own_photo_banks(self) -> None:
        expected_root = builder.PRODUCTION_ROOT / "photo-banks"
        self.assertEqual(builder.DEFAULT_HOOK_BANK, expected_root / "hooks" / "back-facing-dad-and-daughter")
        self.assertEqual(builder.DEFAULT_IMAGE_BANK, expected_root / "lifestyle" / "approved")

    def test_private_static_scene_policy_is_versioned(self) -> None:
        self.assertEqual(builder.PHOTO_POLICY_VERSION, "busy-dad-private-static-scenes-v1")
        self.assertIn(".mov", builder.MOTION_EXTENSIONS)

    def test_native_white_box_treatment_remains_the_cli_default(self) -> None:
        source = (TOOLS_DIR / "busydadfinance_make_pack.py").read_text(encoding="utf-8")
        self.assertIn('default="tiktok-box"', source)

    def test_render_command_locks_three_by_four_and_lower_text(self) -> None:
        source = (TOOLS_DIR / "busydadfinance_make_pack.py").read_text(encoding="utf-8")
        self.assertIn('"--aspect-ratio", "3:4"', source)
        self.assertIn('"--text-safe-top-ratio", "0.14"', source)

    def test_generated_caption_has_no_disclaimer_or_unvetted_hashtags(self) -> None:
        spec = builder.spec_for(
            builder.IDEAS[0],
            1,
            Path("ideas.md"),
            "2026-08-15",
            True,
        )
        caption = spec["caption"].casefold()
        self.assertNotIn("educational only", caption)
        self.assertNotIn("not financial advice", caption)
        self.assertNotIn("#", caption)

    def test_generated_decks_close_the_thesis_without_a_generic_follow_cta(self) -> None:
        for index, idea in enumerate(builder.IDEAS, start=1):
            spec = builder.spec_for(idea, index, Path("ideas.md"), "2026-08-15", True)
            final_slide = spec["slides"][-1]
            all_copy = "\n".join([
                spec["final_cta"],
                final_slide["headline"],
                final_slide["text"],
            ]).casefold()
            self.assertEqual(final_slide["headline"], idea["closing"])
            self.assertNotIn("follow", all_copy)

    def test_default_hooks_are_concise_and_each_slide_advances_one_point(self) -> None:
        for idea in builder.IDEAS:
            self.assertLessEqual(len(idea["hook"].split()), 16)
            for headline, body in idea["slides"]:
                self.assertLessEqual(len(f"{headline} {body}".split()), 30)

    def test_generated_covers_protect_dad_and_daughter_heads(self) -> None:
        spec = builder.spec_for(
            builder.IDEAS[0],
            1,
            Path("ideas.md"),
            "2026-08-15",
            True,
        )
        cover = spec["slides"][0]

        self.assertTrue(cover["protect_subject_heads"])
        self.assertIn("Never place carousel text over Dad's head", cover["design_notes"])

    def test_optional_scroll_stop_label_is_a_separate_cover_block(self) -> None:
        idea = dict(builder.IDEAS[0])
        idea["hook_label"] = "Unpopular personal finance opinion:"
        spec = builder.spec_for(idea, 1, Path("ideas.md"), "2026-08-16", True)
        cover = spec["slides"][0]

        self.assertEqual(spec["hook_label"], idea["hook_label"])
        self.assertEqual(cover["text_blocks"], [idea["hook_label"], idea["hook"]])
        self.assertIn("main hook must still work without the label", cover["design_notes"])

    def test_cover_has_no_label_block_when_one_is_not_authored(self) -> None:
        spec = builder.spec_for(builder.IDEAS[0], 1, Path("ideas.md"), "2026-08-16", True)
        cover = spec["slides"][0]

        self.assertIsNone(spec["hook_label"])
        self.assertNotIn("text_blocks", cover)


    def test_motion_companions_are_detected_in_approved_banks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bank = Path(tmp)
            (bank / "still.jpg").write_bytes(b"still")
            live_photo = bank / "IMG_0001.MOV"
            live_photo.write_bytes(b"motion")

            self.assertEqual(builder.motion_files(bank), [live_photo])

    def test_custom_banks_must_stay_inside_the_approved_roots(self) -> None:
        approved_scene = builder.DEFAULT_IMAGE_BANK / "ordinary" / "library-day"
        rejected_inbox = builder.PHOTO_BANK_ROOT / "inbox"

        self.assertTrue(builder.is_within(approved_scene, builder.DEFAULT_IMAGE_BANK))
        self.assertFalse(builder.is_within(rejected_inbox, builder.DEFAULT_IMAGE_BANK))


if __name__ == "__main__":
    unittest.main()
