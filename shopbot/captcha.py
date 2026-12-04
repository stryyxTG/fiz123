from __future__ import annotations

import io
import math
import secrets
from pathlib import Path
from random import SystemRandom

from PIL import Image, ImageDraw, ImageFilter, ImageFont

_WIDTH = 600
_HEIGHT = 180
_DIGITS = 4
_RANDOM = SystemRandom()
_FONT_CANDIDATES = (
    "DejaVuSans-Bold.ttf",
    "arialbd.ttf",
    str(Path("C:/Windows/Fonts/arialbd.ttf")),
)


def _load_font() -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(candidate, 78)
        except OSError:
            continue
    return ImageFont.load_default()


def generate_captcha() -> tuple[str, bytes]:
    """Generate a readable, one-time four-digit CAPTCHA entirely in memory."""
    code = "".join(str(secrets.randbelow(10)) for _ in range(_DIGITS))
    image = Image.new("RGB", (_WIDTH, _HEIGHT), (246, 243, 232))
    draw = ImageDraw.Draw(image)

    for _ in range(900):
        draw.point(
            (_RANDOM.randrange(_WIDTH), _RANDOM.randrange(_HEIGHT)),
            fill=(
                _RANDOM.randint(170, 220),
                _RANDOM.randint(165, 215),
                _RANDOM.randint(150, 205),
            ),
        )

    for _ in range(11):
        points = []
        start_y = _RANDOM.randint(20, _HEIGHT - 20)
        frequency = _RANDOM.uniform(20, 50)
        amplitude = _RANDOM.randint(5, 17)
        for x in range(0, _WIDTH + 1, 15):
            points.append((x, start_y + math.sin(x / frequency) * amplitude + _RANDOM.randint(-7, 7)))
        draw.line(
            points,
            fill=(
                _RANDOM.randint(95, 155),
                _RANDOM.randint(105, 170),
                _RANDOM.randint(100, 165),
            ),
            width=_RANDOM.randint(1, 2),
        )

    font = _load_font()
    colors = ((15, 50, 55), (20, 55, 110), (80, 15, 90), (10, 60, 75))
    for index, digit in enumerate(code):
        layer = Image.new("RGBA", (130, 130), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((25, 10), digit, font=font, fill=colors[index] + (255,))
        layer = layer.rotate(_RANDOM.randint(-20, 20), resample=Image.Resampling.BICUBIC, expand=True)
        image.paste(layer, (68 + index * 120 + _RANDOM.randint(-9, 9), _RANDOM.randint(13, 39)), layer)

    draw = ImageDraw.Draw(image)
    for _ in range(4):
        draw.line(
            (
                _RANDOM.randint(0, 40),
                _RANDOM.randint(40, 140),
                _RANDOM.randint(_WIDTH - 40, _WIDTH),
                _RANDOM.randint(40, 140),
            ),
            fill=(
                _RANDOM.randint(50, 130),
                _RANDOM.randint(80, 150),
                _RANDOM.randint(80, 150),
            ),
            width=_RANDOM.randint(1, 3),
        )

    buffer = io.BytesIO()
    image.filter(ImageFilter.SMOOTH).save(buffer, format="PNG", optimize=True)
    return code, buffer.getvalue()