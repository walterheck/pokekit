import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from gender import GenderError, detect_gender


FIXTURES = Path(__file__).parent / "fixtures"
NAME_BBOX = {"x": 373.651, "y": 962.590, "width": 336.192, "height": 66.507}


def fixture(symbol=None, *, dx=0, dy=0, name_shift=0):
    image = Image.new("RGB", (1080, 2404), (254, 254, 252))
    draw = ImageDraw.Draw(image)
    # Anonymous placeholder ink proves that the provided name anchor is visible.
    draw.rectangle((390, 975 + name_shift, 685, 1005 + name_shift), fill=(65, 110, 112))
    if symbol:
        name = "male" if symbol == "♂" else "female"
        with Image.open(FIXTURES / f"gender_{name}.png") as mask:
            x = 926 if symbol == "♂" else 937
            image.paste((186, 203, 207), (x + dx, 1029 + dy + name_shift), mask)
    bbox = dict(NAME_BBOX, y=NAME_BBOX["y"] + name_shift)
    return image, bbox


class GenderTests(unittest.TestCase):
    def test_actual_anonymized_symbol_masks(self):
        for symbol in ("♂", "♀"):
            with self.subTest(symbol=symbol):
                image, bbox = fixture(symbol)
                self.assertEqual(detect_gender(image, bbox), symbol)

    def test_small_translations_and_name_anchor_movement(self):
        for symbol in ("♂", "♀"):
            for dx, dy, name_shift in ((-3, 3, 0), (3, -3, 0), (0, 0, -80), (0, 0, 90)):
                with self.subTest(symbol=symbol, dx=dx, dy=dy, name_shift=name_shift):
                    image, bbox = fixture(symbol, dx=dx, dy=dy, name_shift=name_shift)
                    self.assertEqual(detect_gender(image, bbox), symbol)

    def test_valid_blank_region(self):
        image, bbox = fixture()
        self.assertIsNone(detect_gender(image, bbox))

    def test_female_raster_at_observed_right_position_boundary(self):
        image, bbox = fixture()
        with Image.open(FIXTURES / 'gender_female.png') as source:
            # A one-pixel edge variation centers this synthetic raster at
            # x=968 (68 within the calibrated gender crop).
            mask = Image.new('L', (40, 61))
            mask.paste(source, (0, 0))
            edge_y = next(y for y in range(61) if source.getpixel((38, y)))
            mask.putpixel((39, edge_y), 255)
            image.paste((186, 203, 207), (948, 1030), mask)
        self.assertEqual(detect_gender(image, bbox), '♀')

    def test_symbol_beyond_right_position_boundary_still_rejected(self):
        image, bbox = fixture('♀', dx=13)
        with self.assertRaisesRegex(GenderError, 'expected position'):
            detect_gender(image, bbox)

    def test_blank_screen_is_not_a_genderless_pokemon(self):
        image = Image.new("RGB", (1080, 2404), "white")
        with self.assertRaisesRegex(GenderError, "visible detail text"):
            detect_gender(image, NAME_BBOX)

    def test_rejects_unknown_shapes(self):
        image, bbox = fixture()
        ImageDraw.Draw(image).rectangle((926, 1029, 986, 1089), fill=(186, 203, 207))
        with self.assertRaisesRegex(GenderError, "Ambiguous"):
            detect_gender(image, bbox)

    def test_rejects_unknown_colors_and_faded_content(self):
        for color in ((190, 190, 190), (220, 100, 100), (245, 248, 249)):
            image, bbox = fixture()
            ImageDraw.Draw(image).rectangle((926, 1029, 986, 1089), fill=color)
            with self.subTest(color=color), self.assertRaises(GenderError):
                detect_gender(image, bbox)

    def test_rejects_clipped_or_obscured_symbol(self):
        for symbol in ("♂", "♀"):
            image, bbox = fixture(symbol)
            ImageDraw.Draw(image).rectangle((900, 1029, 1010, 1050), fill=(254, 254, 252))
            with self.subTest(symbol=symbol), self.assertRaises(GenderError):
                detect_gender(image, bbox)

    def test_rejects_extra_content_beside_valid_symbol(self):
        image, bbox = fixture("♀")
        ImageDraw.Draw(image).rectangle((903, 1030, 911, 1040), fill=(40, 40, 40))
        with self.assertRaisesRegex(GenderError, "additional content"):
            detect_gender(image, bbox)

    def test_rejects_wrong_dimensions_and_anchor(self):
        image, bbox = fixture("♂")
        for candidate_image, candidate_bbox in (
            (image.resize((540, 1202)), bbox),
            (image, dict(bbox, x=900)),
            (image, dict(bbox, y=float("nan"))),
            (image, dict(bbox, height=0)),
        ):
            with self.subTest(bbox=candidate_bbox), self.assertRaises(GenderError):
                detect_gender(candidate_image, candidate_bbox)

    def test_accepts_pil_style_name_box(self):
        image, bbox = fixture("♂")
        box = (bbox["x"], bbox["y"], bbox["x"] + bbox["width"], bbox["y"] + bbox["height"])
        self.assertEqual(detect_gender(image, box), "♂")

    def test_fixtures_contain_only_binary_glyph_masks(self):
        for name, size in (("male", (61, 61)), ("female", (39, 61))):
            with Image.open(FIXTURES / f"gender_{name}.png") as image:
                self.assertEqual(image.size, size)
                self.assertEqual(set(np.unique(np.array(image))), {0, 255})


if __name__ == "__main__":
    unittest.main()
