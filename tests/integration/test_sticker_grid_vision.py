"""Actual Vision on a generated sticker picker, without any phone access."""
from io import BytesIO
import unittest

from PIL import Image, ImageDraw, ImageFont

from sticker_grid import pick_sticker
from vision_worker import VisionWorker


class StickerGridVisionTests(unittest.TestCase):
    def test_read_largest_stack_from_generated_badges(self):
        image = Image.new('RGB', (1080, 2404), 'white')
        draw = ImageDraw.Draw(image)
        ink = (35, 75, 85)
        for text, x, y in [('Greetings from', 662, 440), ('Featured', 115, 1377),
                           ('Recent', 337, 1377), ('Messages', 563, 1377),
                           ('Recently Received', 182, 1476), ('Recently Used', 149, 1800)]:
            draw.text((x, y), text, anchor='mm', fill=ink, font=ImageFont.load_default(size=28))
        for x, y, count in [(100, 1681, 2), (355, 1681, 0), (610, 2006, 8)]:
            draw.rounded_rectangle((x - 52, y - 26, x + 52, y + 26), radius=25, fill=(225, 246, 245))
            draw.text((x, y), 'x' + str(count), anchor='mm', fill=ink, font=ImageFont.load_default(size=36))
        worker = VisionWorker()
        self.addCleanup(worker.close)
        png = BytesIO()
        image.save(png, 'PNG')
        entries = worker.recognize(png.getvalue())['entries']
        self.assertEqual(pick_sticker(image, entries, worker.recognize), (670, 1931, 8))
