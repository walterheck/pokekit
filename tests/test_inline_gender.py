import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from inline_gender import detect_nickname_gender


FIXTURES = Path(__file__).parent / "fixtures"
NAME_BBOX = {"x": 300, "y": 960, "width": 500, "height": 70}


def fixture(symbol=None, *, dx=0, dy=0):
    image = Image.new("RGB", (1080, 2404), "white")
    draw = ImageDraw.Draw(image)
    # Anonymous name/percentage placeholders; the original names are not stored.
    draw.text((315, 985), "Anonymous", fill=(65, 110, 112))
    draw.text((710, 985), "87", fill=(65, 110, 112))
    if symbol:
        name = "male" if symbol == "♂" else "female"
        with Image.open(FIXTURES / f"nickname_{name}.png") as binary:
            mask = ImageOps.invert(binary)
            image.paste((65, 110, 112), (590 + dx, 965 + dy), mask)
    return image, dict(NAME_BBOX)


class InlineGenderTests(unittest.TestCase):
    def test_real_anonymized_inline_glyphs(self):
        for symbol, width, height in (("♂", 53, 54), ("♀", 46, 63)):
            with self.subTest(symbol=symbol):
                image, bbox = fixture(symbol)
                self.assertEqual(detect_nickname_gender(image, bbox), (
                    symbol, {"x": 590, "y": 965, "width": width, "height": height},
                ))

    def test_small_translations_and_anchor_movement(self):
        for symbol in ("♂", "♀"):
            for dx, dy in ((-3, -3), (3, 2), (-60, 0)):
                with self.subTest(symbol=symbol, dx=dx, dy=dy):
                    image, bbox = fixture(symbol, dx=dx, dy=dy)
                    self.assertEqual(detect_nickname_gender(image, bbox)[0], symbol)
        image, bbox = fixture("♂", dy=-80)
        bbox["y"] -= 80
        self.assertEqual(detect_nickname_gender(image, bbox)[1]["y"], 885)

    def test_blank_letters_and_digits_do_not_supply_gender(self):
        image, bbox = fixture()
        self.assertIsNone(detect_nickname_gender(image, bbox))
        draw = ImageDraw.Draw(image)
        # Confusable O/0-like shapes with the glyph's approximate dimensions.
        draw.ellipse((590, 965, 642, 1018), outline=(65, 110, 112), width=5)
        self.assertIsNone(detect_nickname_gender(image, bbox))
        self.assertIsNone(detect_nickname_gender(Image.new("RGB", image.size, "white"), bbox))

    def test_multiple_glyphs_are_ambiguous(self):
        for second in ("male", "female"):
            image, bbox = fixture("♂")
            with Image.open(FIXTURES / f"nickname_{second}.png") as binary:
                image.paste((65, 110, 112), (660, 965), ImageOps.invert(binary))
            with self.subTest(second=second):
                self.assertIsNone(detect_nickname_gender(image, bbox))

    def test_rejects_faded_clipped_and_resized_glyphs(self):
        image, bbox = fixture("♂")
        draw = ImageDraw.Draw(image)
        draw.rectangle((590, 965, 642, 980), fill="white")
        self.assertIsNone(detect_nickname_gender(image, bbox))
        for color in ((220, 230, 230), (80, 80, 230)):
            image, bbox = fixture()
            with Image.open(FIXTURES / "nickname_male.png") as binary:
                image.paste(color, (590, 965), ImageOps.invert(binary))
            with self.subTest(color=color):
                self.assertIsNone(detect_nickname_gender(image, bbox))
        image, bbox = fixture()
        with Image.open(FIXTURES / "nickname_male.png") as binary:
            mask = ImageOps.invert(binary.resize((44, 45)))
            image.paste((65, 110, 112), (590, 965), mask)
        self.assertIsNone(detect_nickname_gender(image, bbox))

    def test_overlap_and_margin_are_required(self):
        image, bbox = fixture("♂")
        for scores in ((0.89, 0.5), (0.95, 0.88)):
            with self.subTest(scores=scores), patch("inline_gender._best_iou", side_effect=scores):
                self.assertIsNone(detect_nickname_gender(image, bbox))

    def test_invalid_input_returns_none(self):
        image, bbox = fixture("♂")
        for other_image, other_bbox in (
            (image.resize((540, 1202)), bbox), (None, bbox), (image, None),
            (image, {}), (image, dict(bbox, x=-1)),
            (image, dict(bbox, y=200)), (image, dict(bbox, height=0)),
            (image, dict(bbox, width=1000)), (image, dict(bbox, y=float("nan"))),
            (image, dict(bbox, width=float("inf"))), (image, dict(bbox, x="invalid")),
        ):
            with self.subTest(bbox=other_bbox):
                self.assertIsNone(detect_nickname_gender(other_image, other_bbox))

    def test_fixtures_are_only_binary_glyph_masks(self):
        for name, size in (("male", (53, 54)), ("female", (46, 63))):
            with Image.open(FIXTURES / f"nickname_{name}.png") as image:
                self.assertEqual(image.mode, "L")
                self.assertEqual(image.size, size)
                self.assertEqual(set(np.unique(np.asarray(image))), {0, 255})


if __name__ == "__main__":
    unittest.main()
