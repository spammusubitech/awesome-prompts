from __future__ import annotations

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import export_to_photos as photos  # noqa: E402


ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class ExportToPhotosTests(unittest.TestCase):
    def make_carousel(self, root: Path, slide_numbers: tuple[int, ...] = (1, 2, 3)) -> Path:
        carousel = root / "sample-carousel"
        carousel.mkdir(parents=True)
        for number in slide_numbers:
            (carousel / f"slide_{number:02d}.png").write_bytes(ONE_PIXEL_PNG)
        (carousel / "caption.txt").write_text("A useful caption #adhd\n", encoding="utf-8")
        return carousel

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(TOOLS_DIR / "export_to_photos.py"), *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_discovers_slides_in_numeric_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            carousel = self.make_carousel(Path(tmp), slide_numbers=(3, 1, 2))
            self.assertEqual(
                [path.name for path in photos.discover_slides(carousel)],
                ["slide_01.png", "slide_02.png", "slide_03.png"],
            )

    def test_resolves_account_type_from_config(self) -> None:
        source = Path("/tmp/workspace/accounts/blob/production/ready/a-carousel")
        content_type, account = photos.resolve_type(
            source,
            explicit_type=None,
            config={"account_types": {"blob": "blob/adhd"}},
        )
        self.assertEqual(content_type, "blob/adhd")
        self.assertEqual(account, "blob")

    def test_parses_photos_verification_output(self) -> None:
        result = photos.parse_applescript_result(
            "album_id=abc/123\nimported_count=7\nfirst_item_id=xyz\ncaption_saved=true\n"
        )
        self.assertEqual(result["album_id"], "abc/123")
        self.assertEqual(result["imported_count"], "7")
        self.assertEqual(result["caption_saved"], "true")

    def test_cli_is_dry_run_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            carousel = self.make_carousel(Path(tmp))
            result = self.run_cli(
                "--in-dir",
                str(carousel),
                "--type",
                "running",
                "--config",
                str(Path(tmp) / "missing.json"),
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            envelope = json.loads(result.stdout)
            data = envelope["data"]
            self.assertTrue(data["dry_run"])
            self.assertEqual(data["album"], "TikTok Queue — running")
            self.assertEqual(data["slide_count"], 3)
            self.assertEqual(data["caption_destination"], "description of slide_01 in Photos")

    def test_live_requires_visual_approval_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            carousel = self.make_carousel(Path(tmp))
            result = self.run_cli(
                "--in-dir",
                str(carousel),
                "--type",
                "running",
                "--live",
            )
            self.assertEqual(result.returncode, 2)
            envelope = json.loads(result.stdout)
            self.assertEqual(envelope["error"]["code"], "approval_required")

    def test_rejects_missing_slide_number(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            carousel = self.make_carousel(Path(tmp), slide_numbers=(1, 3))
            result = self.run_cli("--in-dir", str(carousel), "--type", "running")
            self.assertEqual(result.returncode, 1)
            envelope = json.loads(result.stdout)
            self.assertEqual(envelope["error"]["code"], "bad_input")


if __name__ == "__main__":
    unittest.main()
