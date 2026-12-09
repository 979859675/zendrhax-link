"""Genera Assets/muse.ico (16 a 256 px) sin dependencias: `python tools/make_icon.py`."""

import struct
import zlib
from pathlib import Path

SIZES = (16, 20, 24, 32, 48, 64, 256)
SAMPLES = 4
START, END = (124, 58, 237), (217, 70, 239)      # violeta a fucsia
# La M, como trazo grueso entre estos puntos (coordenadas de 0 a 1).
STROKE = [(0.27, 0.72), (0.27, 0.30), (0.50, 0.58), (0.73, 0.30), (0.73, 0.72)]
THICKNESS = 0.062
RADIUS = 0.22


def inside_square(x: float, y: float) -> bool:
    dx, dy = max(abs(x - 0.5) - (0.5 - RADIUS), 0.0), max(abs(y - 0.5) - (0.5 - RADIUS), 0.0)
    return dx * dx + dy * dy <= RADIUS * RADIUS


def on_stroke(x: float, y: float) -> bool:
    for (ax, ay), (bx, by) in zip(STROKE, STROKE[1:]):
        vx, vy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy)))
        if (x - ax - t * vx) ** 2 + (y - ay - t * vy) ** 2 <= THICKNESS * THICKNESS:
            return True
    return False


def render(size: int) -> bytes:
    rows = bytearray()
    for py in range(size):
        rows.append(0)
        for px in range(size):
            r = g = b = a = 0.0
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    x, y = (px + (sx + 0.5) / SAMPLES) / size, (py + (sy + 0.5) / SAMPLES) / size
                    if not inside_square(x, y):
                        continue
                    if on_stroke(x, y):
                        color = (255, 255, 255)
                    else:
                        t = (x + y) / 2
                        color = tuple(s + (e - s) * t for s, e in zip(START, END))
                    r, g, b, a = r + color[0], g + color[1], b + color[2], a + 1
            n = SAMPLES * SAMPLES
            rows += bytes((round(r / a), round(g / a), round(b / a), round(255 * a / n)) if a else (0, 0, 0, 0))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def main() -> None:
    images = [render(size) for size in SIZES]
    out = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    offset = 6 + 16 * len(images)
    for size, image in zip(SIZES, images):
        out += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset)
        offset += len(image)
    for image in images:
        out += image
    target = Path(__file__).resolve().parents[1] / "Assets" / "muse.ico"
    target.write_bytes(out)
    print(f"{target}: {len(out)} bytes")


if __name__ == "__main__":
    main()
