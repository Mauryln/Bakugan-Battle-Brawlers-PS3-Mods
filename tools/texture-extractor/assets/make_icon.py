#!/usr/bin/env python3
"""Generate assets/icon.png and assets/icon.ico for the texture extractor."""
from pathlib import Path
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent


def render(size=256):
    scale = 4
    n = size * scale
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bg = (18, 22, 32, 255)
    panel = (30, 38, 54, 255)
    accent = (245, 166, 35, 255)
    d.rounded_rectangle((8 * scale, 8 * scale, n - 8 * scale, n - 8 * scale),
                        radius=44 * scale, fill=bg)
    # picture tiles (2x2)
    colors = [(232, 93, 117, 255), (76, 201, 240, 255),
              (80, 220, 150, 255), (245, 200, 66, 255)]
    for i, color in enumerate(colors):
        x = (42 + (i % 2) * 82) * scale
        y = (40 + (i // 2) * 76) * scale
        d.rounded_rectangle((x, y, x + 68 * scale, y + 62 * scale),
                            radius=12 * scale, fill=color)
        d.rounded_rectangle((x + 7 * scale, y + 7 * scale, x + 61 * scale, y + 55 * scale),
                            radius=7 * scale, outline=(255, 255, 255, 110), width=3 * scale)
    # magnifier over lower-right tile
    cx, cy, r = 174 * scale, 170 * scale, 42 * scale
    d.line((cx + 30 * scale, cy + 30 * scale, cx + 62 * scale, cy + 62 * scale),
           fill=accent, width=18 * scale)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=panel, outline=accent, width=12 * scale)
    # hash-like marks inside lens
    for i, w in enumerate((30, 44, 26)):
        y = cy - 18 * scale + i * 16 * scale
        d.line((cx - w // 2 * scale, y, cx + w // 2 * scale, y), fill=(230, 236, 248, 255),
               width=5 * scale)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def main():
    icon = render(256)
    icon.save(HERE / "icon.png")
    icon.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    main()
