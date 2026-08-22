from __future__ import annotations

import sys
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS_DIR))

from PIL import Image, ImageDraw  # noqa: E402

import blob_render_carousel as renderer  # noqa: E402


class TikTokBoxRendererTests(unittest.TestCase):
    def test_native_white_box_preset_is_version_locked(self) -> None:
        self.assertEqual(renderer.TIKTOK_BOX_PRESET, "tiktok-native-white-box-v3")
        self.assertEqual(renderer.TIKTOK_BOX_FONT_WEIGHT, 600)
        self.assertEqual(renderer.TIKTOK_BOX_MASK_SCALE, 4)

    def test_busy_dad_canvas_can_use_three_by_four_with_lower_text(self) -> None:
        try:
            renderer.configure_canvas("3:4", 0.14)
            self.assertEqual((renderer.W, renderer.H), (1080, 1440))
            self.assertEqual(renderer.CANVAS_ASPECT_RATIO, "3:4")
            y = renderer.choose_tiktok_box_y(0, 600, 200, {"role": "cover"})
            self.assertGreaterEqual(y, round(renderer.H * 0.14))
        finally:
            renderer.configure_canvas("9:16")

    def test_native_box_avoids_an_explicit_subject_head_region(self) -> None:
        try:
            renderer.configure_canvas("3:4", 0.14)
            head_region = [0.34, 0.40, 0.32, 0.14]
            slide = {"role": "cover", "subject_boxes": [head_region]}
            block_w, block_h = 760, 220

            y = renderer.choose_tiktok_box_y(
                round(renderer.H * 0.14),
                block_w,
                block_h,
                slide,
            )
            text_region = renderer.text_rect(renderer.W // 2, y, block_w, block_h)
            protected_region = renderer.coerce_box(head_region)

            self.assertIsNotNone(protected_region)
            self.assertFalse(renderer.rects_intersect(text_region, protected_region))
        finally:
            renderer.configure_canvas("9:16")

    def test_account_policy_selects_canvas_and_top_margin(self) -> None:
        accounts_root = REPO_ROOT / "workspace" / "accounts"
        accounts_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="render-policy-", dir=accounts_root) as tmp:
            account_root = Path(tmp)
            config = account_root / "ops" / "content-loop.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({
                "carousel_aspect_ratio": "3:4",
                "carousel_text_safe_top_ratio": 0.14,
                "carousel_photo_filter": {
                    "name": "Cinefilm",
                    "strength": 0.5,
                    "preset": renderer.CINEFILM_50_PRESET,
                },
            }), encoding="utf-8")
            spec = account_root / "production" / "carousels" / "sample.json"
            spec.parent.mkdir(parents=True)
            spec.write_text("{}", encoding="utf-8")

            policy = renderer.account_render_policy([spec])

            self.assertEqual(policy["aspect_ratio"], "3:4")
            self.assertEqual(policy["text_safe_top_ratio"], 0.14)
            self.assertEqual(policy["photo_filter"]["preset"], renderer.CINEFILM_50_PRESET)

    def test_cinefilm_50_v2_matches_calibrated_neutral_midtone(self) -> None:
        source = Image.new("RGB", (1, 1), (128, 128, 128))
        filtered = renderer.apply_photo_filter(source, {
            "name": "Cinefilm",
            "strength": 0.5,
            "preset": renderer.CINEFILM_50_PRESET,
        })

        self.assertEqual(filtered.getpixel((0, 0)), (110, 107, 97))

    def test_cinefilm_50_v2_refines_color_selectively(self) -> None:
        policy = {"name": "Cinefilm", "strength": 0.5}
        neutral = Image.new("RGB", (1, 1), (128, 128, 128))
        warm = Image.new("RGB", (1, 1), (200, 120, 30))

        neutral_v1 = renderer.apply_photo_filter(
            neutral, {**policy, "preset": renderer.CINEFILM_50_LEGACY_PRESET}
        ).getpixel((0, 0))
        neutral_v2 = renderer.apply_photo_filter(
            neutral, {**policy, "preset": renderer.CINEFILM_50_PRESET}
        ).getpixel((0, 0))
        warm_v1 = renderer.apply_photo_filter(
            warm, {**policy, "preset": renderer.CINEFILM_50_LEGACY_PRESET}
        ).getpixel((0, 0))
        warm_v2 = renderer.apply_photo_filter(
            warm, {**policy, "preset": renderer.CINEFILM_50_PRESET}
        ).getpixel((0, 0))

        self.assertLess(neutral_v2[0] - neutral_v2[2], neutral_v1[0] - neutral_v1[2])
        self.assertGreater(warm_v2[0] - warm_v2[2], warm_v1[0] - warm_v1[2])

    def test_cinefilm_50_rejects_a_different_strength(self) -> None:
        with self.assertRaisesRegex(ValueError, "calibrated only for strength 0.5"):
            renderer.normalize_photo_filter_policy({
                "name": "Cinefilm",
                "strength": 0.75,
                "preset": renderer.CINEFILM_50_PRESET,
            })

    def test_account_copy_policy_rejects_generic_follow_cta(self) -> None:
        accounts_root = REPO_ROOT / "workspace" / "accounts"
        accounts_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="copy-policy-", dir=accounts_root) as tmp:
            account_root = Path(tmp)
            config = account_root / "ops" / "content-loop.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({
                "creative_policy": {
                    "forbidden_carousel_phrases": ["follow for more"],
                },
            }), encoding="utf-8")
            spec_path = account_root / "production" / "carousels" / "sample.json"
            spec_path.parent.mkdir(parents=True)
            spec = {
                "cover_text": "A useful hook",
                "slides": [{"slide": 1, "role": "cta", "text": "Follow for more"}],
            }

            with self.assertRaisesRegex(ValueError, "may not contain"):
                renderer.validate_account_carousel_copy(spec, spec_path)

    def test_all_renderer_font_roles_use_tiktok_sans(self) -> None:
        self.assertEqual(renderer.font(64).getname(), ("TikTok Sans", "Regular"))
        self.assertEqual(renderer.font(64, bold=True).getname(), ("TikTok Sans", "Bold"))
        self.assertEqual(renderer.native_font(64).getname(), ("TikTok Sans", "ExtraBold"))
        self.assertEqual(renderer.native_font(64, bold=False).getname(), ("TikTok Sans", "Regular"))

    def test_uses_tiktok_sans_semibold_for_native_white_boxes(self) -> None:
        fnt = renderer.tiktok_box_font(64)
        self.assertEqual(fnt.getname(), ("TikTok Sans", "SemiBold"))

    def test_native_box_accepts_per_slide_text_size_scale(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (24, 32, 40, 255))
        with patch.object(renderer, "tiktok_box_layout", wraps=renderer.tiktok_box_layout) as layout:
            renderer.render_tiktok_box_slide(
                {},
                {
                    "role": "cover",
                    "text": "A long cover hook that needs to leave the subject's head unobstructed",
                    "text_size_scale": 0.75,
                },
                canvas,
            )

        self.assertEqual(layout.call_args.kwargs["start"], round(renderer.W * 0.073 * 0.75))
        self.assertEqual(layout.call_args.kwargs["minimum"], round(renderer.W * 0.043 * 0.75))

    def test_native_box_rejects_invalid_text_size_scale(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (24, 32, 40, 255))
        with self.assertRaisesRegex(ValueError, "text_size_scale"):
            renderer.render_tiktok_box_slide(
                {},
                {"role": "cover", "text": "A hook", "text_size_scale": 0.5},
                canvas,
            )

    def test_headline_and_body_become_separate_blocks(self) -> None:
        slide = {
            "role": "body",
            "headline": "Handle the big decisions.",
            "text": "Then enjoy some of your money.",
        }
        self.assertEqual(
            renderer.tiktok_box_text_blocks({}, slide),
            ["Handle the big decisions.", "Then enjoy some of your money."],
        )

    def test_explicit_blocks_preserve_multiline_groups(self) -> None:
        slide = {
            "role": "body",
            "text_blocks": ["These matter a lot:", "Housing\nDebt\nInvesting", "A random purchase usually doesn't."],
        }
        self.assertEqual(
            renderer.tiktok_box_text_blocks({}, slide),
            ["These matter a lot:", "Housing\nDebt\nInvesting", "A random purchase usually doesn't."],
        )

    def test_cover_double_line_break_separates_label_from_hook(self) -> None:
        slide = {
            "role": "cover",
            "text": "Unpopular personal finance opinion:\n\nTake the family trip.",
        }
        self.assertEqual(
            renderer.tiktok_box_text_blocks({}, slide),
            ["Unpopular personal finance opinion:", "Take the family trip."],
        )

    def test_native_wrap_avoids_a_single_word_final_line(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (24, 32, 40, 255))
        draw = ImageDraw.Draw(canvas, "RGBA")
        fnt = renderer.tiktok_box_font(64)
        text = "alpha beta gamma delta epsilon"
        max_width = renderer.text_size(draw, "alpha beta gamma delta", fnt)[0]

        lines = renderer.wrap_tiktok_box_lines(draw, text, fnt, max_width)

        self.assertGreater(len(lines), 1)
        self.assertNotEqual(len(lines[-1].split()), 1)
        self.assertEqual(lines[-1], "delta epsilon")

    def test_native_layout_reduces_type_when_an_orphan_remains(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (24, 32, 40, 255))
        draw = ImageDraw.Draw(canvas, "RGBA")
        with patch.object(renderer, "tiktok_box_has_orphan", side_effect=[True, False]):
            layout = renderer.tiktok_box_layout(
                draw,
                ["Short cover text"],
                max_box_width=900,
                max_height=500,
                start=64,
                minimum=60,
            )

        self.assertEqual(layout["font_size"], 63)
        self.assertFalse(layout["orphaned"])

    def test_short_auto_cover_prefers_upper_third_axis(self) -> None:
        try:
            renderer.configure_canvas("3:4", 0.14)
            layout = {
                "blocks": [["Take the family trip."]],
                "height": 100,
            }

            y, owns_priority = renderer.tiktok_box_preferred_y(
                {"role": "cover"},
                layout,
            )

            self.assertTrue(owns_priority)
            self.assertEqual(y, round(renderer.H / 3 - layout["height"] / 2))
        finally:
            renderer.configure_canvas("9:16")

    def test_body_and_long_cover_do_not_force_upper_third_axis(self) -> None:
        try:
            renderer.configure_canvas("3:4", 0.14)
            body_y, body_priority = renderer.tiktok_box_preferred_y(
                {"role": "body"},
                {"blocks": [["Short body copy"]], "height": 100},
            )
            long_y, long_priority = renderer.tiktok_box_preferred_y(
                {"role": "cover"},
                {"blocks": [["one", "two", "three", "four"]], "height": 260},
            )

            self.assertFalse(body_priority)
            self.assertFalse(long_priority)
            self.assertEqual(body_y, round(renderer.H * 0.14))
            self.assertEqual(long_y, round(renderer.H * 0.14))
        finally:
            renderer.configure_canvas("9:16")

    def test_layout_fits_and_draws_opaque_white_boxes(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (24, 32, 40, 255))
        draw = ImageDraw.Draw(canvas, "RGBA")
        layout = renderer.tiktok_box_layout(
            draw,
            ["Being good with money doesn't mean cutting out all of life's joys.", "Know which decisions matter."],
            max_box_width=round(renderer.W * 0.87),
            max_height=round(renderer.W * 0.56),
            start=round(renderer.W * 0.052),
            minimum=round(renderer.W * 0.037),
        )
        self.assertLessEqual(layout["width"], round(renderer.W * 0.87))
        self.assertLessEqual(layout["height"], round(renderer.W * 0.56))

        renderer.draw_tiktok_box_text(canvas, 220, layout)
        colors = {color for _, color in canvas.getcolors(maxcolors=renderer.W * renderer.H) or []}
        self.assertIn((255, 255, 255, 255), colors)
        self.assertIn((0, 0, 0, 255), colors)

    def test_native_box_uses_reference_matched_vertical_padding(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (24, 32, 40, 255))
        draw = ImageDraw.Draw(canvas, "RGBA")
        layout = renderer.tiktok_box_layout(
            draw,
            ["Vertical breathing room"],
            max_box_width=round(renderer.W * 0.87),
            max_height=round(renderer.W * 0.56),
            start=64,
            minimum=64,
        )

        self.assertEqual(layout["pad_y"], round(renderer.W * renderer.TIKTOK_BOX_PAD_Y_RATIO))
        self.assertEqual(layout["line_box_h"], layout["font_size"] + layout["pad_y"] * 2)
        self.assertEqual(layout["overlap"], round(renderer.W * renderer.TIKTOK_BOX_OVERLAP_RATIO))

    def test_equal_width_lines_form_one_connected_background(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (24, 32, 40, 255))
        draw = ImageDraw.Draw(canvas, "RGBA")
        fnt = renderer.tiktok_box_font(64)
        line = "same width"
        line_box_h = 96
        overlap = 10
        pad_x = 30
        layout = {
            "font": fnt,
            "blocks": [[line, line]],
            "pad_x": pad_x,
            "radius": 20,
            "overlap": overlap,
            "block_gap": 30,
            "line_box_h": line_box_h,
        }

        start_y = 220
        renderer.draw_tiktok_box_text(canvas, start_y, layout)
        box_w = renderer.text_size(draw, line, fnt)[0] + pad_x * 2
        left = renderer.W // 2 - box_w // 2
        second_y = start_y + line_box_h - overlap

        self.assertEqual(canvas.getpixel((left + 1, second_y + 1)), (255, 255, 255, 255))

    def test_near_equal_line_widths_snap_to_one_edge(self) -> None:
        self.assertEqual(
            renderer.snap_close_tiktok_box_widths([500, 520, 760, 748], threshold=24),
            [520, 520, 760, 760],
        )

    def test_rounded_background_edges_are_antialiased(self) -> None:
        canvas = Image.new("RGB", (renderer.W, renderer.H), (24, 32, 40))
        draw = ImageDraw.Draw(canvas)
        fnt = renderer.tiktok_box_font(64)
        line = "smooth corners"
        pad_x = 30
        box_w = renderer.text_size(draw, line, fnt)[0] + pad_x * 2
        start_y = 220
        layout = {
            "font": fnt,
            "blocks": [[line]],
            "pad_x": pad_x,
            "radius": 20,
            "overlap": 10,
            "edge_snap": 40,
            "block_gap": 30,
            "line_box_h": 96,
        }

        renderer.draw_tiktok_box_text(canvas, start_y, layout)
        left = renderer.W // 2 - box_w // 2
        corner_colors = {
            canvas.getpixel((x, y))
            for x in range(left, left + 24)
            for y in range(start_y, start_y + 24)
        }
        self.assertTrue(any((24, 32, 40) < color < (255, 255, 255) for color in corner_colors))

    def test_stepped_background_rounds_concave_inner_corners(self) -> None:
        background = (24, 32, 40)
        canvas = Image.new("RGB", (renderer.W, renderer.H), background)
        line_box_h = 96
        radius = 20
        upper_left = 400
        lower_y = 296
        placements = [
            (0, "upper", upper_left, 220, 280),
            (0, "lower", 300, lower_y, 480),
        ]

        renderer.draw_smooth_tiktok_box_background(canvas, placements, line_box_h, radius)

        # The original hard union left this entire upper-left notch dark. A
        # native inverse-radius join adds white nearest the re-entrant corner
        # while leaving the farther part of the notch transparent.
        self.assertEqual(canvas.getpixel((upper_left - 3, lower_y - 3)), (255, 255, 255))
        self.assertEqual(canvas.getpixel((upper_left - 12, lower_y - 12)), background)
        corner_colors = {
            canvas.getpixel((x, y))
            for x in range(upper_left - radius, upper_left)
            for y in range(lower_y - radius, lower_y)
        }
        self.assertTrue(any(background < color < (255, 255, 255) for color in corner_colors))

    def test_cohesive_pool_prefers_theme_matched_scene_set(self) -> None:
        body = [
            *(Path("ordinary/grocery-store-aug") / f"grocery-{index}.jpg" for index in range(6)),
            *(Path("travel/lisbon-aug") / f"lisbon-{index}.jpg" for index in range(6)),
        ]
        spec = {"title": "More income can buy your family travel freedom", "slides": []}

        pool, scene = renderer.cohesive_image_pool(spec, body, required=6, seed=1)

        self.assertEqual(scene, "lisbon-aug")
        self.assertEqual({path.parent.name for path in pool[:6]}, {"lisbon-aug"})

    def test_cohesive_pool_uses_other_sets_only_as_fallback(self) -> None:
        body = [
            *(Path("ordinary/library-day") / f"library-{index}.jpg" for index in range(3)),
            *(Path("travel/beach-day") / f"beach-{index}.jpg" for index in range(6)),
        ]
        spec = {"title": "Ordinary family budgeting habits", "slides": []}

        pool, scene = renderer.cohesive_image_pool(spec, body, required=6, seed=0)

        self.assertEqual(scene, "library-day")
        self.assertEqual({path.parent.name for path in pool[:3]}, {"library-day"})
        self.assertEqual(len(pool), 9)

    def test_cohesive_pool_honors_an_explicit_scene_folder(self) -> None:
        body = [
            *(Path("ordinary/2026-07-06-southern-california") / f"first-{index}.jpg" for index in range(6)),
            *(Path("ordinary/2026-07-20-southern-california") / f"requested-{index}.jpg" for index in range(6)),
        ]
        spec = {
            "title": "Ordinary family budgeting",
            "photo_scene": "2026-07-20-southern-california",
            "slides": [],
        }

        pool, scene = renderer.cohesive_image_pool(spec, body, required=6, seed=0)

        self.assertEqual(scene, "2026-07-20-southern-california")
        self.assertEqual(
            {path.parent.name for path in pool[:6]},
            {"2026-07-20-southern-california"},
        )

    def test_cover_matches_body_scene_when_available(self) -> None:
        hooks = [
            Path("hooks/grocery-store-aug/cover.jpg"),
            Path("hooks/beach-day/cover.jpg"),
        ]
        self.assertEqual(renderer.hooks_for_scene(hooks, "beach-day"), [hooks[1]])

    def test_outlined_text_uses_one_fixed_advance_for_every_line(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (0, 0, 0, 0))
        with patch.object(renderer, "draw_scaled_stroked_line") as draw_line:
            end_y = renderer.draw_tiktok_text_block(
                canvas,
                240,
                "ALL CAPS\ngypq descenders\nplain text.",
                max_width=900,
                max_height=400,
                start=48,
                minimum=48,
                stroke_width=3,
            )

        self.assertEqual(draw_line.call_count, 3)
        slot_ys = [call.args[2] for call in draw_line.call_args_list]
        advances = [call.kwargs["line_advance"] for call in draw_line.call_args_list]
        self.assertEqual(len(set(advances)), 1)
        self.assertEqual(slot_ys, [240, 240 + advances[0], 240 + 2 * advances[0]])
        self.assertEqual(end_y, 240 + 3 * advances[0])

    def test_fixed_baseline_ignores_individual_line_glyphs(self) -> None:
        canvas = Image.new("RGBA", (renderer.W, renderer.H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas, "RGBA")
        fnt = renderer.tiktok_box_font(64)
        offset = renderer.fixed_baseline_offset(draw, fnt, 92)

        baselines = []
        for line in ("ALL CAPS", "gypq descenders", "plain text."):
            bbox = draw.textbbox((0, 0), line, font=fnt, anchor="ls")
            baselines.append((220 + offset + bbox[1]) - bbox[1])
        self.assertEqual(baselines, [220 + offset] * 3)


if __name__ == "__main__":
    unittest.main()
