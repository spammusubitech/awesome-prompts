from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


OUT = Path("work/native-font-compare.png")
W, H = 1200, 1600
TEXT = "If you wouldn't date the\nfemale version of yourself,\nyou need to lower your\nstandards"
STICKER = "things i do to stay productive\nwhile working from home\n👩‍💻 ☕️ 📚"

CANDIDATES = [
    ("Arial Bold", "/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
    ("Helvetica Neue Bold", "/System/Library/Fonts/HelveticaNeue.ttc", 1),
    ("Helvetica Bold", "/System/Library/Fonts/Helvetica.ttc", 1),
    ("SF Pro Text Heavy", "/Library/Fonts/SF-Pro-Text-Heavy.otf", 0),
    ("SF Pro Text Bold", "/Library/Fonts/SF-Pro-Text-Bold.otf", 0),
    ("SF Compact Text Heavy", "/Library/Fonts/SF-Compact-Text-Heavy.otf", 0),
]


def text_size(draw, text, font):
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def draw_centered_stroke(draw, x, y, lines, font, line_h):
    for line in lines:
        tw, _ = text_size(draw, line, font)
        draw.text(
            (x - tw / 2, y),
            line,
            font=font,
            fill="white",
            stroke_width=4,
            stroke_fill="black",
        )
        y += line_h


def draw_sticker(draw, x, y, lines, font, line_h):
    pad_x, pad_y, radius, gap = 18, 6, 8, -4
    for line in lines:
        tw, th = text_size(draw, line, font)
        box_w = tw + pad_x * 2
        box_h = line_h + pad_y * 2
        draw.rounded_rectangle(
            [x - box_w / 2, y, x + box_w / 2, y + box_h],
            radius=radius,
            fill="white",
        )
        draw.text((x - tw / 2, y + pad_y - 1), line, font=font, fill="black")
        y += box_h + gap


img = Image.new("RGB", (W, H), "#c8c1ad")
draw = ImageDraw.Draw(img)
for idx, (name, path, font_index) in enumerate(CANDIDATES):
    col = idx % 2
    row = idx // 2
    x0 = col * (W // 2)
    y0 = row * (H // 3)
    draw.rectangle([x0, y0, x0 + W // 2 - 1, y0 + H // 3 - 1], outline="#6b655a")
    draw.text((x0 + 24, y0 + 18), name, font=ImageFont.truetype(path, 24, index=font_index), fill="#2b2924")

    f = ImageFont.truetype(path, 44, index=font_index)
    draw_centered_stroke(draw, x0 + W // 4, y0 + 72, TEXT.splitlines(), f, 54)

    sf = ImageFont.truetype(path, 34, index=font_index)
    draw_sticker(draw, x0 + W // 4, y0 + 320, STICKER.splitlines(), sf, 42)

img.save(OUT, "PNG", optimize=True)
print(OUT)
