from __future__ import annotations

import io

from PIL import Image

from shopbot.captcha import generate_captcha


def main() -> None:
    first_code, first_image = generate_captcha()
    second_code, second_image = generate_captcha()
    assert len(first_code) == 4 and first_code.isdigit()
    assert len(second_code) == 4 and second_code.isdigit()
    assert first_image and second_image
    with Image.open(io.BytesIO(first_image)) as image:
        assert image.format == "PNG"
        assert image.size == (600, 180)
    print("captcha generator tests passed")


if __name__ == "__main__":
    main()