from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "frontend" / "public" / "icons"


def _chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    checksum = zlib.crc32(body) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + body + struct.pack(">I", checksum)


def _segment_distance(x: float, y: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx = x2 - x1
    dy = y2 - y1
    length_squared = dx * dx + dy * dy
    if not length_squared:
        return math.hypot(x - x1, y - y1)
    amount = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length_squared))
    return math.hypot(x - x1 - amount * dx, y - y1 - amount * dy)


def _sample(x: float, y: float, size: int, maskable: bool) -> tuple[int, int, int, int]:
    scale = float(size)
    cx = cy = scale / 2
    radius = scale * 0.29
    distance = math.hypot(x - cx, y - cy)
    corner_radius = scale * 0.28
    if not maskable:
        qx = abs(x - cx) - (cx - corner_radius)
        qy = abs(y - cy) - (cy - corner_radius)
        outside = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - corner_radius
        if outside > 0:
            return 0, 0, 0, 0

    # Deep blue-black base with a restrained teal halo behind the mark.
    halo = max(0.0, 1.0 - distance / (scale * 0.49))
    base = (11, 17, 23)
    color = tuple(round(channel + glow * halo * halo) for channel, glow in zip(base, (4, 13, 15), strict=True))

    ring_width = scale * 0.023
    if abs(distance - radius) <= ring_width:
        t = max(0.0, min(1.0, (x - (cx - radius)) / (2 * radius)))
        start = (102, 223, 239)
        end = (126, 225, 172)
        color = tuple(round(a * (1 - t) + b * t) for a, b in zip(start, end, strict=True))

    arm = scale * 0.19
    stroke = scale * 0.034
    diagonal_segments = (
        (cx - arm * 0.58, cy - arm * 0.58, cx + arm * 0.58, cy + arm * 0.58),
        (cx + arm * 0.58, cy - arm * 0.58, cx - arm * 0.58, cy + arm * 0.58),
    )
    if any(_segment_distance(x, y, *segment) <= stroke for segment in diagonal_segments):
        t = max(0.0, min(1.0, x / scale))
        color = tuple(round(a * (1 - t) + b * t) for a, b in zip((102, 223, 239), (126, 225, 172), strict=True))

    if distance <= scale * 0.052:
        color = (241, 250, 250)
    if min(math.hypot(x - scale * 0.235, y - cy), math.hypot(x - scale * 0.765, y - cy)) <= scale * 0.016:
        color = (121, 224, 237)

    alpha = 255
    if not maskable:
        qx = abs(x - cx) - (cx - corner_radius)
        qy = abs(y - cy) - (cy - corner_radius)
        edge = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - corner_radius
        alpha = round(255 * max(0.0, min(1.0, 0.5 - edge)))
    return (*color, alpha)


def make_png(size: int, maskable: bool = False) -> bytes:
    samples = 2
    raw = bytearray()
    for y in range(size):
        raw.append(0)  # PNG filter: None.
        for x in range(size):
            pixels = [
                _sample(x + (sx + 0.5) / samples, y + (sy + 0.5) / samples, size, maskable)
                for sy in range(samples)
                for sx in range(samples)
            ]
            pixel = tuple(round(sum(sample[channel] for sample in pixels) / len(pixels)) for channel in range(4))
            raw.extend(pixel)
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _chunk(b"IEND", b"")


def main() -> None:
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    for size in (192, 512):
        (ICON_DIR / f"icon-{size}.png").write_bytes(make_png(size))
    (ICON_DIR / "maskable-512.png").write_bytes(make_png(512, maskable=True))
    print("Generated 192px, 512px, and maskable PNG launcher icons.")


if __name__ == "__main__":
    main()
