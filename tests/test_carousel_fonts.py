from __future__ import annotations

import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import caption_composite  # noqa: E402
from carousel_fonts import TIKTOK_SANS_PATH, tiktok_sans_font  # noqa: E402


class CarouselFontTests(unittest.TestCase):
    def test_bundled_font_contains_named_production_weights(self) -> None:
        self.assertTrue(TIKTOK_SANS_PATH.exists())
        expected = {
            400: "Regular",
            500: "Medium",
            700: "Bold",
            800: "ExtraBold",
        }
        for weight, style in expected.items():
            with self.subTest(weight=weight):
                self.assertEqual(tiktok_sans_font(48, weight).getname(), ("TikTok Sans", style))

    def test_caption_compositor_defaults_to_tiktok_sans_bold(self) -> None:
        self.assertEqual(caption_composite.find_font(48).getname(), ("TikTok Sans", "Bold"))


if __name__ == "__main__":
    unittest.main()
