"""Real Apple Vision worker tests on generated images only."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image, ImageDraw, ImageFont

from gifts import gift_limit_reason
from vision_worker import VisionWorker


def generated(size):
    image = Image.new('RGB', size, 'white')
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=48)
    draw.text((100, 25), 'Status', font=font, fill='black')
    draw.text((380, 130), 'CP1234', font=font, fill='black')
    data = BytesIO()
    image.save(data, format='PNG')
    return data.getvalue()


class WorkerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.worker = VisionWorker()
        self.addCleanup(self.worker.close)

    def test_small_gift_notifications_on_generated_pixel_frames(self):
        examples = [('open', 'Daily limit reached.\nYou can open more Gifts tomorrow.', 'daily_limit'),
                    ('send', "You don't have any Gifts to send.", 'out_of_gifts')]
        for action, text, expected in examples:
            with self.subTest(action=action):
                image = Image.new('RGB', (1080, 2404), 'white')
                draw = ImageDraw.Draw(image)
                draw.rounded_rectangle((56, 155, 1024, 292), 42, fill=(44, 98, 114))
                draw.multiline_text((540, 216), text, font=ImageFont.load_default(size=26),
                                    fill='white', anchor='mm', align='center', spacing=7)
                data = BytesIO()
                image.save(data, format='PNG')
                rows = self.worker.recognize(data.getvalue())['entries']
                self.assertEqual(gift_limit_reason(rows, action), expected)
                self.assertIsNone(gift_limit_reason(rows, 'send' if action == 'open' else 'open'))

    def test_status_bar_mask_only_on_calibrated_full_frame(self):
        for size in ((1080, 2404), (1000, 400), (1080, 2404)):
            with self.subTest(size=size):
                result = self.worker.recognize(generated(size))
                self.assertEqual((result['width'], result['height']), size)
                entries = {item['text']: item['bbox'] for item in result['entries']}
                self.assertIn('CP1234', entries)
                self.assertTrue(125 < entries['CP1234']['y'] < 160)
                self.assertEqual('Status' in entries, size != (1080, 2404))

    def test_cli_also_masks_status_without_moving_cp(self):
        helper = Path(__file__).resolve().parents[2] / 'tools' / 'ocr'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'frame.png'
            path.write_bytes(generated((1080, 2404)))
            result = json.loads(subprocess.check_output([str(helper), str(path)], timeout=45))
            self.assertEqual([e['text'] for e in result['entries']], ['CP1234'])
            self.assertTrue(125 < result['entries'][0]['bbox']['y'] < 160)

    def test_invalid_image_drops_connection_and_next_image_restarts(self):
        with self.assertRaisesRegex(ValueError, 'response'):
            self.worker.recognize(b'not an image')
        self.assertIsNone(self.worker._process)
        result = self.worker.recognize(generated((1080, 2404)))
        self.assertIn('CP1234', [entry['text'] for entry in result['entries']])


if __name__ == '__main__':
    unittest.main()
