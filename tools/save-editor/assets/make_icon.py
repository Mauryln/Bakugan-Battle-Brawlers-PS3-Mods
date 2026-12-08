#!/usr/bin/env python3
"""Generate assets/icon.ico and assets/icon.png. Pure standard library."""

import math
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZES = (16, 24, 32, 48, 64, 128, 256)
SUPERSAMPLE = 4

BG = (0x10, 0x14, 0x1C)
BG_LOW = (0x18, 0x1E, 0x2A)
SPHERE = (0x22, 0x2C, 0x3C)
ACCENT = (0xF5, 0xA6, 0x23)
ACCENT_DIM = (0xB8, 0x7A, 0x18)
INK = (0x1A, 0x12, 0x06)


def rounded_rect_distance(x, y, cx, cy, half, radius):
    dx = abs(x - cx) - (half - radius)
    dy = abs(y - cy) - (half - radius)
    dx = max(dx, 0.0)
    dy = max(dy, 0.0)
    return math.hypot(dx, dy) - radius


def shade(size, x, y):
    cx = cy = size / 2.0
    unit = size / 256.0

    if rounded_rect_distance(x, y, cx, cy, size * 0.47, size * 0.20) > 0:
        return None

    blend = y / size
    color = tuple(int(BG[i] + (BG_LOW[i] - BG[i]) * blend) for i in range(3))

    dist = math.hypot(x - cx, y - cy) / size
    ring_outer = 0.345
    ring_inner = 0.285
    sphere = 0.285
    if ring_inner <= dist <= ring_outer:
        color = ACCENT
    elif dist < sphere:
        t = dist / sphere
        base = tuple(int(SPHERE[i] + (BG[i] - SPHERE[i]) * (t ** 1.7) * 0.55) for i in range(3))
        highlight = math.hypot(x - (cx - 0.085 * size), y - (cy - 0.095 * size)) / size
        glow = max(0.0, 1.0 - highlight / 0.17)
        base = tuple(min(255, int(base[i] + (255 - base[i]) * glow * 0.16 * (0.0 if i == 2 else 1.0)))
                     for i in range(3))
        color = base

    orbit_radius = 0.415 * size
    angle = math.degrees(math.atan2(y - cy, x - cx)) % 360
    if 205 <= angle <= 335:
        orbit_distance = abs(math.hypot(x - cx, y - cy) - orbit_radius)
        if orbit_distance < max(1.0, 0.018 * size):
            color = ACCENT_DIM

    if math.hypot(x - (cx + 0.415 * size * math.cos(math.radians(205))),
                  y - (cy + 0.415 * size * math.sin(math.radians(205)))) < 0.045 * size:
        color = ACCENT

    if math.hypot(x - cx, y - cy) < 0.085 * size:
        color = tuple(int(color[i] * 0.35 + INK[i] * 0.65) for i in range(3))

    return color


def render(size):
    scale = size * SUPERSAMPLE
    pixels = []
    for py in range(size):
        row = []
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SUPERSAMPLE):
                for sx in range(SUPERSAMPLE):
                    x = (px * SUPERSAMPLE + sx + 0.5) * (size / scale)
                    y = (py * SUPERSAMPLE + sy + 0.5) * (size / scale)
                    color = shade(size, x, y)
                    if color is None:
                        continue
                    acc[0] += color[0]
                    acc[1] += color[1]
                    acc[2] += color[2]
                    acc[3] += 255
            if acc[3] == 0:
                row.append((0, 0, 0, 0))
            else:
                samples = SUPERSAMPLE * SUPERSAMPLE
                row.append((acc[0] // (acc[3] // 255) if acc[3] else 0,
                            acc[1] // (acc[3] // 255) if acc[3] else 0,
                            acc[2] // (acc[3] // 255) if acc[3] else 0,
                            acc[3] // samples))
        pixels.append(row)
    return pixels


def png_bytes(pixels):
    height = len(pixels)
    width = len(pixels[0])
    raw = bytearray()
    for row in pixels:
        raw.append(0)
        for r, g, b, a in row:
            raw.extend((r, g, b, a))

    def chunk(tag, payload):
        data = tag + payload
        return struct.pack(">I", len(payload)) + data + struct.pack(">I", zlib.crc32(data) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def ico_bytes(images):
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = b""
    blobs = b""
    for size, blob in images:
        entries += struct.pack("<BBBBHHII", size if size < 256 else 0,
                               size if size < 256 else 0, 0, 0, 1, 32,
                               len(blob), offset + len(blobs))
        blobs += blob
    return header + entries + blobs


def main():
    images = []
    for size in SIZES:
        blob = png_bytes(render(size))
        images.append((size, blob))
    (HERE / "icon.ico").write_bytes(ico_bytes(images))
    (HERE / "icon.png").write_bytes(images[-1][1])
    print(f"wrote {HERE / 'icon.ico'} ({len(ico_bytes(images))} bytes) and icon.png")


if __name__ == "__main__":
    main()
