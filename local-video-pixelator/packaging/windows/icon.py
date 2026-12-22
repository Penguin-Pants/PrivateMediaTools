"""Generate a small Windows icon from the pixel motif in the page header."""

import struct
from pathlib import Path


def icon(dest: Path):
    size = 32
    pixels = bytearray()
    for y in reversed(range(size)):
        for x in range(size):
            color = (135, 45, 232, 255)  # Blue, green, red: --ui-primary
            if (max(abs(x - 15.5) - 8, 0) ** 2 + max(abs(y - 15.5) - 8, 0) ** 2) > 64:
                color = (0, 0, 0, 0)
            col, dx = divmod(x - 6, 7)
            row, dy = divmod(y - 6, 7)
            if 0 <= row < 3 and 0 <= col < (1 if row == 2 else 3) and max(dx, dy) < 6:
                color = (25, 16, 21, 255) if col < 2 else (221, 240, 255, 255)
            pixels.extend(color)
    header = struct.pack(
        "<IiiHH6I", 40, size, 2 * size, 1, 32, 0, len(pixels), 0, 0, 0, 0
    )
    body = header + pixels + bytes(size * size // 8)
    dest.write_bytes(
        struct.pack("<HHHBBBBHHII", 0, 1, 1, size, size, 0, 0, 1, 32, len(body), 22)
        + body
    )
