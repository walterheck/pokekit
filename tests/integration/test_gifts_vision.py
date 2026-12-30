"""Real Apple Vision recognition of generated English postcards, without ADB."""
from io import BytesIO
import unittest

from PIL import Image, ImageDraw, ImageFont

from gifts import recognize_postcard
from screen_ocr import validate_result
from vision_worker import VisionWorker


def generated_card(sticker_label):
    image = Image.new('RGB', (1080, 2404), 'white')
    draw = ImageDraw.Draw(image)
    top = 890 if sticker_label else 1066
    for x, y, text in [(660, top, 'Greetings from'), (715, top + 64, 'Botanical Garden'),
                       (695, top + 144, 'Example City')]:
        draw.text((x, y), text, anchor='mm', fill='black', font=ImageFont.load_default(size=42))
    if sticker_label:
        draw.rounded_rectangle((225, 1792, 855, 1912), radius=60, fill=(198, 250, 220))
        draw.text((589, 1852), sticker_label, anchor='mm', fill=(30, 90, 90), font=ImageFont.load_default(size=42))
    y, text = (2062, 'SEND') if sticker_label else (2081, 'OPEN')
    draw.rounded_rectangle((290, y - 60, 790, y + 60), radius=60, fill=(130, 215, 155))
    draw.text((540, y), text, anchor='mm', fill='white', font=ImageFont.load_default(size=46))
    return image


class GiftVisionTests(unittest.TestCase):
    def test_generated_postcards_and_sticker_state(self):
        worker = VisionWorker()
        self.addCleanup(worker.close)
        for label, tool, sticker, action, x, y in [(None, 'open', False, 'open', 540, 2081),
                                                  ('ADD STICKER', 'send', True, 'add sticker', 589, 1852),
                                                  ('CHANGE STICKER', 'send', True, 'send', 540, 2062)]:
            with self.subTest(label=label):
                image = generated_card(label)
                png = BytesIO()
                image.save(png, 'PNG')
                entries = validate_result(worker.recognize(png.getvalue()))['entries']
                card = recognize_postcard(image, entries, tool, sticker)
                self.assertEqual(card.action, action)
                self.assertAlmostEqual(card.point[0], x, delta=12)
                self.assertAlmostEqual(card.point[1], y, delta=12)
