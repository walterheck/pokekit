import unittest

from PIL import Image, ImageDraw

from appraisal_button import medal_center


TEAL = (28, 134, 148)
MINT = (110, 225, 180)


def button(*, rim=True, medal=True, ribbons=(-1, 1)):
    image = Image.new('RGB', (1080, 2404), 'white')
    draw = ImageDraw.Draw(image)
    x, y = 931, 2033
    draw.ellipse((x - 72, y - 72, x + 72, y + 72), fill=TEAL)
    if rim:
        draw.ellipse((x - 62, y - 62, x + 62, y + 62), outline=MINT, width=4)
    if medal:
        draw.ellipse((x - 16, y - 28, x + 16, y + 4), outline=MINT, width=5)
    for side in ribbons:
        draw.line([(x + side * dx, y + dy) for dx, dy in
                   [(9, 1), (17, 19), (3, 19), (3, 2)]], fill=MINT, width=4)
    return image


class AppraisalButtonTests(unittest.TestCase):
    def test_rgb_and_opaque_rgba(self):
        for mode in ('RGB', 'RGBA'):
            with self.subTest(mode=mode):
                self.assertEqual(medal_center(button().convert(mode)), (931, 2033))

    def test_requires_both_rings_and_both_ribbons(self):
        for options in ({'rim': False}, {'medal': False}, {'ribbons': ()},
                        {'ribbons': (-1,)}, {'ribbons': (1,)}):
            with self.subTest(options=options):
                self.assertIsNone(medal_center(button(**options)))

    def test_similar_menu_button(self):
        image = button(medal=False, ribbons=())
        for y in (2018, 2033, 2048):
            ImageDraw.Draw(image).line((908, y, 954, y), fill=MINT, width=5)
        self.assertIsNone(medal_center(image))

    def test_obscured_or_changed_button(self):
        for box, color in [((925, 2016, 937, 2028), MINT),
                           ((890, 1990, 970, 2025), 'white'),
                           ((920, 2039, 942, 2050), MINT)]:
            image = button()
            ImageDraw.Draw(image).rectangle(box, fill=color)
            self.assertIsNone(medal_center(image))
        self.assertIsNone(medal_center(button().point(lambda v: v * .75)))

    def test_missing_invalid_or_uncalibrated(self):
        image = button()
        transparent = image.convert('RGBA')
        transparent.putalpha(0)
        closed = image.copy()
        closed.close()
        for candidate in (None, object(), closed, transparent, image.convert('L'),
                          Image.new('RGB', image.size, 'white'), image.crop((0, 0, 1080, 2300)),
                          image.crop((0, 12, 1080, 2416))):
            self.assertIsNone(medal_center(candidate))
