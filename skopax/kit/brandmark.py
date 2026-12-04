import functools
import re
import struct
import zlib

from skopax import brand

SITE = brand.SITE
ACCENT = '#3cc8f0'
BACKGROUND = (15, 23, 32)
WHITE = (255, 255, 255)
SAMPLES = 3
PATH = re.compile(r'<path d="([^"]+)" fill="(#[0-9a-fA-F]{6})"')
NUMBER = re.compile(r'-?\d+(?:\.\d+)?')
MARK_BOX = 24.0


def rgb(text: str) -> tuple[int, int, int]:
    return int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16)


def shapes(svg: str) -> tuple[tuple[tuple[tuple[float, float], ...], tuple[int, int, int]], ...]:
    found = []
    for d, fill in PATH.findall(svg):
        if set(re.findall(r'[A-Za-z]', d)) - {'M', 'Z'}:
            raise ValueError('the brand mark may use only the M and Z path commands')
        for sub in d.split('M')[1:]:
            numbers = [float(n) for n in NUMBER.findall(sub)]
            if len(numbers) < 6 or len(numbers) % 2:
                raise ValueError('a brand mark shape needs whole points and at least three of them')
            found.append((tuple(zip(numbers[0::2], numbers[1::2])), rgb(fill)))
    return tuple(found)


@functools.cache
def mark() -> tuple[tuple[tuple[tuple[float, float], ...], tuple[int, int, int]], ...]:
    return shapes(brand.asset('mark.svg'))


def inside(x: float, y: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    hit = False
    j = len(polygon) - 1
    for i, (xi, yi) in enumerate(polygon):
        xj, yj = polygon[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def png(width: int, height: int, rows: list[bytes]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b''.join(b'\x00' + row for row in rows)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')


@functools.cache
def icon(size: int, outline: bool) -> bytes:
    scale = size * (0.9 if outline else 0.6) / MARK_BOX
    offset = (size - MARK_BOX * scale) / 2
    shapes = mark()
    total = SAMPLES * SAMPLES
    rows = []
    for py in range(size):
        row = bytearray()
        for px in range(size):
            covered: dict = {}
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    x = (px + (sx + 0.5) / SAMPLES - offset) / scale
                    y = (py + (sy + 0.5) / SAMPLES - offset) / scale
                    top = next((fill for polygon, fill in reversed(shapes) if inside(x, y, polygon)), None)
                    covered[top] = covered.get(top, 0) + 1
            drawn = total - covered.get(None, 0)
            if outline:
                row += bytes((*WHITE, round(255 * drawn / total)))
                continue
            mixed = [sum(c[i] * n for c, n in covered.items() if c is not None) + BACKGROUND[i] * (total - drawn) for i in range(3)]
            row += bytes((*(round(v / total) for v in mixed), 255))
        rows.append(bytes(row))
    return png(size, size, rows)
