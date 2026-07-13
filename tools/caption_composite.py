#!/usr/bin/env python3
"""caption_composite — composite caption text over a photo with platform-safe margins.

The carousel-conveyor "text is free" step: never regenerate a photo to change
words. Text is drawn deterministically in PIL so it is always correctly spelled,
inside the safe zone, and re-renderable at $0.

Enforces: left/right safe margin = 8.5% of width, top band = 15%, bottom band =
15% (stricter than platform UI), font auto-fit so text never overflows.

Usage:
  python caption_composite.py --image cover.png --out slide_01.png \\
      --text "you don't need more clothes" --position lower --box

Emits the output path + the final geometry used.
"""

import argparse
import json
import os

import _common as c

SAFE_X = 0.085   # left/right safe margin
TOP_BAND = 0.15  # keep text away from the screen edge
BOT_BAND = 0.15  # keep text away from the screen edge
AVOID_GAP = 44


def find_font(size, font_path=None):
    from PIL import ImageFont
    candidates = [font_path] if font_path else []
    candidates += [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/Library/Fonts/Arial.ttf",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def wrap(draw, text, font, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def coerce_box(raw, width, height):
    if isinstance(raw, dict):
        if {"x", "y", "w", "h"}.issubset(raw):
            raw = [raw["x"], raw["y"], raw["w"], raw["h"]]
        elif {"left", "top", "right", "bottom"}.issubset(raw):
            raw = [raw["left"], raw["top"], raw["right"] - raw["left"], raw["bottom"] - raw["top"]]
        else:
            return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        x, y, w, h = [float(value) for value in raw]
    except (TypeError, ValueError):
        return None
    if all(0 <= value <= 1 for value in (x, y, w, h)):
        x, w = x * width, w * width
        y, h = y * height, h * height
    if w <= 0 or h <= 0:
        return None
    return [round(x), round(y), round(w), round(h)]


def load_avoid_boxes(path, width, height):
    if not path:
        return []
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    single = coerce_box(payload, width, height)
    if single:
        return [single]
    if not isinstance(payload, list):
        return []
    boxes = []
    for item in payload:
        box = coerce_box(item, width, height)
        if box:
            boxes.append(box)
    return boxes


def rects_intersect(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and ax + aw > bx and ay < by + bh and ay + ah > by


def choose_y(position, block_h, block_w, width, top_limit, bot_limit, avoid_boxes):
    usable_h = bot_limit - top_limit
    if block_h >= usable_h:
        return top_limit

    def clamp(y):
        return max(top_limit, min(y, bot_limit - block_h))

    base_positions = {
        "upper": top_limit + int(usable_h * 0.05),
        "center": top_limit + (usable_h - block_h) // 2,
        "lower": bot_limit - block_h - int(usable_h * 0.05),
    }
    orders = {
        "upper": ["upper", "lower", "center"],
        "center": ["center", "upper", "lower"],
        "lower": ["lower", "upper", "center"],
        "auto": ["upper", "lower", "center"],
    }
    candidates = []

    def add(y):
        y = clamp(y)
        if y not in candidates:
            candidates.append(y)

    if avoid_boxes:
        for box in sorted(avoid_boxes, key=lambda item: item[1]):
            add(box[1] - AVOID_GAP - block_h)
        for box in sorted(avoid_boxes, key=lambda item: item[1] + item[3]):
            add(box[1] + box[3] + AVOID_GAP)
    for name in orders.get(position, orders["lower"]):
        add(base_positions[name])

    x = (width - block_w) / 2
    for y in candidates:
        rect = [x, y, block_w, block_h]
        if not any(rects_intersect(rect, box) for box in avoid_boxes):
            return y
    return clamp(base_positions.get(position, base_positions["lower"]))


def main():
    p = argparse.ArgumentParser(description="Composite caption text onto a photo (PIL).")
    p.add_argument("--image", required=True, help="Source cover photo.")
    p.add_argument("--out", required=True, help="Output PNG path.")
    p.add_argument("--text", required=True, help="Caption text (kept verbatim).")
    p.add_argument("--position", choices=["upper", "center", "lower", "auto"], default="lower")
    p.add_argument("--avoid-boxes", help="Optional JSON file of [x,y,w,h] boxes to avoid. Values can be pixels or 0-1 normalized.")
    p.add_argument("--font", help="Path to a .ttf/.ttc font.")
    p.add_argument("--font-size", type=int, help="Max font size; auto-fits down.")
    p.add_argument("--color", default="#FFFFFF")
    p.add_argument("--box", action="store_true", help="Draw a translucent panel behind text.")
    p.add_argument("--box-color", default="#000000")
    p.add_argument("--box-opacity", type=int, default=110, help="0-255.")
    args = p.parse_args()
    c.set_tool("caption_composite")

    c.require("PIL", "Pillow")
    from PIL import Image, ImageDraw

    if not os.path.exists(args.image):
        c.fail(f"Image not found: {args.image}", code="not_found", exit_code=1)

    img = Image.open(args.image).convert("RGBA")
    W, H = img.size
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    safe_x = int(W * SAFE_X)
    max_text_w = W - 2 * safe_x
    top_limit = int(H * TOP_BAND)
    bot_limit = int(H * (1 - BOT_BAND))
    usable_h = bot_limit - top_limit
    avoid_boxes = load_avoid_boxes(args.avoid_boxes, W, H)

    # Auto-fit: shrink until wrapped text fits width AND the usable band.
    size = args.font_size or int(W * 0.075)
    while size >= 12:
        font = find_font(size, args.font)
        lines = wrap(draw, args.text, font, max_text_w)
        line_h = int(size * 1.25)
        block_h = line_h * len(lines)
        widest = max((draw.textlength(ln, font=font) for ln in lines), default=0)
        if block_h <= usable_h and widest <= max_text_w:
            break
        size -= 2
    else:
        font = find_font(12, args.font)
        lines = wrap(draw, args.text, font, max_text_w)
        line_h = int(12 * 1.25)
        block_h = line_h * len(lines)

    block_w = max((draw.textlength(ln, font=font) for ln in lines), default=0)
    y0 = choose_y(args.position, block_h, block_w, W, top_limit, bot_limit, avoid_boxes)

    if args.box:
        pad = int(size * 0.4)
        box_rgb = tuple(int(args.box_color.lstrip("#")[i:i+2], 16) for i in (0, 2, 4))
        draw.rounded_rectangle(
            [safe_x - pad, y0 - pad, W - safe_x + pad, y0 + block_h + pad],
            radius=pad, fill=box_rgb + (max(0, min(255, args.box_opacity)),))

    color = tuple(int(args.color.lstrip("#")[i:i+2], 16) for i in (0, 2, 4)) + (255,)
    y = y0
    for ln in lines:
        lw = draw.textlength(ln, font=font)
        x = (W - lw) / 2
        # subtle shadow for readability
        draw.text((x + 2, y + 2), ln, font=font, fill=(0, 0, 0, 140))
        draw.text((x, y), ln, font=font, fill=color)
        y += line_h

    out = Image.alpha_composite(img, overlay).convert("RGB")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    out.save(args.out)

    c.emit({
        "out": args.out, "size": [W, H], "font_size": size, "lines": lines,
        "text_box": [round((W - block_w) / 2), y0, round(block_w), block_h],
        "safe_margins": {"x_px": safe_x, "top_px": top_limit, "bottom_px": H - bot_limit},
        "avoid_boxes": avoid_boxes,
        "position": args.position,
    })


if __name__ == "__main__":
    main()
