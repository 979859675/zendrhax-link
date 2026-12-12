"""Genera Assets/zendrhax-link.ico (16 a 256 px) sin dependencias: `python tools/make_icon.py`.

Es el icono propio de Zendrhax Link, con los colores de Zendrhax: una Z en cian y
verde sobre un cuadrado oscuro redondeado, cuya diagonal son dos eslabones enlazados.
"""

import math
import struct
import zlib
from pathlib import Path

SIZES = (16, 20, 24, 32, 48, 64, 256)
SAMPLES = 4
RADIUS = 0.22
BACK_TOP, BACK_BOTTOM = (22, 24, 28), (10, 11, 13)
CYAN_LEFT, CYAN_RIGHT = (0, 229, 255), (0, 150, 232)
GREEN_LEFT, GREEN_RIGHT = (5, 150, 105), (38, 232, 160)

# La diagonal de la Z va de TOP a BOTTOM; cada eslabón cubre el 60 % y se solapan en el centro.
TOP, BOTTOM = (0.69, 0.335), (0.31, 0.665)
DX, DY = BOTTOM[0] - TOP[0], BOTTOM[1] - TOP[1]
UPPER_END = (TOP[0] + DX * 0.60, TOP[1] + DY * 0.60)
LOWER_START = (TOP[0] + DX * 0.40, TOP[1] + DY * 0.40)
LINK_RADIUS, LINK_WIDTH, GAP = 0.062, 0.046, 0.016
BAR_WIDTH = 0.105
TOP_BAR = (0.285, 0.305, TOP[0], 0.305)
BOTTOM_BAR = (BOTTOM[0], 0.695, 0.715, 0.695)


def mix(a, b, t: float):
    t = min(1.0, max(0.0, t))
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def inside_square(x: float, y: float) -> bool:
    dx, dy = max(abs(x - 0.5) - (0.5 - RADIUS), 0.0), max(abs(y - 0.5) - (0.5 - RADIUS), 0.0)
    return dx * dx + dy * dy <= RADIUS * RADIUS


def distance(x: float, y: float, ax: float, ay: float, bx: float, by: float) -> float:
    """Distancia del punto al segmento a-b."""
    vx, vy = bx - ax, by - ay
    t = min(1.0, max(0.0, ((x - ax) * vx + (y - ay) * vy) / (vx * vx + vy * vy)))
    return math.hypot(x - ax - vx * t, y - ay - vy * t)


def color_at(x: float, y: float):
    """Color del dibujo en ese punto, o None si ahí se ve el fondo."""
    upper = distance(x, y, *TOP, *UPPER_END)
    lower = distance(x, y, *LOWER_START, *BOTTOM)
    on_upper = abs(upper - LINK_RADIUS) <= LINK_WIDTH / 2
    on_lower = abs(lower - LINK_RADIUS) <= LINK_WIDTH / 2
    cyan = mix(CYAN_LEFT, CYAN_RIGHT, (x - 0.25) / 0.5)
    green = mix(GREEN_LEFT, GREEN_RIGHT, (x - 0.25) / 0.5)
    # A un lado de la diagonal pasa por encima el eslabón de arriba; al otro, el de abajo.
    upper_over = (x - TOP[0]) * DY - (y - TOP[1]) * DX > 0
    if on_upper and on_lower:
        return cyan if upper_over else green
    if on_upper:
        hidden = not upper_over and abs(lower - LINK_RADIUS) <= LINK_WIDTH / 2 + GAP
        return None if hidden else cyan
    if on_lower:
        hidden = upper_over and abs(upper - LINK_RADIUS) <= LINK_WIDTH / 2 + GAP
        return None if hidden else green
    if distance(x, y, *TOP_BAR) <= BAR_WIDTH / 2:
        return cyan
    if distance(x, y, *BOTTOM_BAR) <= BAR_WIDTH / 2:
        return green
    return None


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
                    color = color_at(x, y) or mix(BACK_TOP, BACK_BOTTOM, y)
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
    target = Path(__file__).resolve().parents[1] / "Assets" / "zendrhax-link.ico"
    target.write_bytes(out)
    print(f"{target}: {len(out)} bytes")


if __name__ == "__main__":
    main()
