from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import caption_policy  # noqa: E402
import content_manifest  # noqa: E402


HASHTAGS = [
    "#adhd",
    "#adhdinwomen",
    "#screentime",
    "#productivity",
    "#productivitytips",
]
SUFFIX = " ".join(HASHTAGS)


class CaptionPolicyTests(unittest.TestCase):
    def write_config(
        self,
        root: Path,
        account: str,
        value: object,
        *,
        required: bool = False,
        hashtag_mode: str = "append",
        forbidden_phrases: list[str] | None = None,
    ) -> Path:
        path = root / "workspace" / "accounts" / account / "ops" / "content-loop.json"
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({
                "caption_hashtags": value,
                "caption_required": required,
                "caption_hashtag_mode": hashtag_mode,
                "caption_forbidden_phrases": forbidden_phrases or [],
            }),
            encoding="utf-8",
        )
        return path

    def test_appends_required_hashtags_after_one_blank_line(self) -> None:
        self.assertEqual(
            caption_policy.append_hashtags("Useful caption.", HASHTAGS),
            f"Useful caption.\n\n{SUFFIX}",
        )

    def test_reapplying_policy_is_idempotent(self) -> None:
        caption = f"Useful caption.\n\n{SUFFIX}\n"
        once = caption_policy.append_hashtags(caption, HASHTAGS)
        twice = caption_policy.append_hashtags(once, HASHTAGS)
        self.assertEqual(once, f"Useful caption.\n\n{SUFFIX}")
        self.assertEqual(twice, once)
        self.assertEqual(twice.count("#adhd "), 1)

    def test_deduplicates_exact_trailing_tags_and_preserves_unrelated_tags(self) -> None:
        caption = "Useful caption.\n\n#ADHD #other #productivity #adhdtips #ADHDINWOMEN"
        self.assertEqual(
            caption_policy.append_hashtags(caption, HASHTAGS),
            f"Useful caption.\n\n#other #adhdtips\n\n{SUFFIX}",
        )

    def test_empty_caption_becomes_suffix(self) -> None:
        self.assertEqual(caption_policy.append_hashtags(" \n", HASHTAGS), SUFFIX)

    def test_replace_mode_removes_all_unapproved_trailing_hashtag_blocks(self) -> None:
        caption = "Useful caption.\n\n#tiny #niche\n\n#ADHD #other"
        self.assertEqual(
            caption_policy.replace_trailing_hashtags(caption, HASHTAGS),
            f"Useful caption.\n\n{SUFFIX}",
        )

    def test_unconfigured_account_is_byte_identical(self) -> None:
        caption = "Running caption with trailing whitespace. \n"
        self.assertEqual(caption_policy.append_hashtags(caption, []), caption)

    def test_loads_and_applies_account_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_config(root, "blob", HASHTAGS)
            output = root / "workspace" / "accounts" / "blob" / "production" / "ready" / "deck"
            self.assertEqual(
                caption_policy.apply_account_policy("Caption", output, repo_root=root),
                f"Caption\n\n{SUFFIX}",
            )
            running = root / "workspace" / "accounts" / "beginner-running" / "production" / "ready" / "deck"
            self.assertEqual(
                caption_policy.apply_account_policy("Running", running, repo_root=root),
                "Running",
            )

    def test_rejects_malformed_account_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_config(root, "blob", "#adhd #productivity")
            with self.assertRaisesRegex(caption_policy.CaptionPolicyError, "JSON array"):
                caption_policy.load_account_hashtags("blob", repo_root=root)

    def test_required_caption_rejects_hashtag_only_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_config(root, "busydadfinance", HASHTAGS, required=True)
            output = root / "workspace" / "accounts" / "busydadfinance" / "production" / "ready" / "deck" / "caption.txt"
            with self.assertRaisesRegex(caption_policy.CaptionPolicyError, "substantive caption"):
                caption_policy.apply_account_policy(" \n", output, repo_root=root)
            with self.assertRaisesRegex(caption_policy.CaptionPolicyError, "substantive caption"):
                caption_policy.apply_account_policy("#finance #dadlife", output, repo_root=root)

    def test_account_replace_mode_and_forbidden_phrase_are_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_config(
                root,
                "busydadfinance",
                HASHTAGS,
                required=True,
                hashtag_mode="replace",
                forbidden_phrases=["not financial advice"],
            )
            output = root / "workspace" / "accounts" / "busydadfinance" / "production" / "ready" / "deck" / "caption.txt"
            self.assertEqual(
                caption_policy.apply_account_policy("Useful caption.\n\n#tiny", output, repo_root=root),
                f"Useful caption.\n\n{SUFFIX}",
            )
            with self.assertRaisesRegex(caption_policy.CaptionPolicyError, "may not contain"):
                caption_policy.apply_account_policy(
                    "Useful caption. Not financial advice.\n\n#tiny",
                    output,
                    repo_root=root,
                )

    def test_post_ready_caption_is_written_and_hashed_with_account_hashtags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_config(root, "blob", HASHTAGS)
            spec_path = root / "adhd-tip.json"
            spec_path.write_text(
                json.dumps({
                    "title": "ADHD tip",
                    "caption": "A useful ADHD caption.",
                    "slides": [{"slide": 1, "role": "cover", "text": "Try this"}],
                }),
                encoding="utf-8",
            )
            deck_dir = root / "workspace" / "accounts" / "blob" / "production" / "ready" / "adhd-tip"
            deck_dir.mkdir(parents=True)
            slide_path = deck_dir / "slide_01.png"
            slide_path.write_bytes(b"fake-png")
            (deck_dir / "render-manifest.json").write_text(
                json.dumps({"source_spec": str(spec_path), "slides": [str(slide_path)]}),
                encoding="utf-8",
            )

            expected = f"A useful ADHD caption.\n\n{SUFFIX}"
            caption_policy.write_account_caption(
                "A useful ADHD caption.",
                deck_dir / "caption.txt",
                repo_root=root,
            )
            self.assertEqual((deck_dir / "caption.txt").read_text(encoding="utf-8"), expected)
            manifest = content_manifest.build_manifest(deck_dir)
            expected_hash = hashlib.sha256(expected.encode("utf-8")).hexdigest()
            self.assertEqual(manifest["caption_sha256"], expected_hash)


if __name__ == "__main__":
    unittest.main()
