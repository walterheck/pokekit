"""Re-read missing labels and CP from generated pixels with the real worker."""
from io import BytesIO
from pathlib import Path
import unittest

from PIL import Image, ImageDraw, ImageFont, ImageOps

from appraisal_layout import locate_panel
from appraisal import parse_appraisal
from rename import Screen, StopRun, appraisal_species, visual_name_match
from replay import read_fresh
from screen_ocr import read_frame
from vision_worker import VisionWorker


class MemoryIntegrationTests(unittest.TestCase):
    def test_visual_save_confirmation_uses_focused_pixels_on_a_plain_card(self):
        worker = VisionWorker()
        self.addCleanup(worker.close)
        for symbol, fixture in (('♂', 'male'), ('♀', 'female'), ('', None)):
            with self.subTest(symbol=symbol):
                image = Image.new('RGB', (1080, 2404), 'white')
                draw = ImageDraw.Draw(image)
                ink = (65, 110, 112)
                for x, y, text, size in [
                        (420, 115, 'CP881', 84), (415, 1080, '96 / 96 HP', 40),
                        (125, 1240, '17.82kg', 42), (760, 1240, '1.47m', 42),
                        (355, 1720, 'POWER UP', 40)]:
                    draw.text((x, y), text, font=ImageFont.load_default(size=size), fill=ink)
                font = ImageFont.load_default(size=64)
                if fixture:
                    proposed = 'Froakie' + symbol + '87'
                    draw.text((330, 970), 'Froakie', font=font, fill=ink)
                    draw.text((656, 970), '87', font=font, fill=ink)
                    path = Path(__file__).parents[1] / 'fixtures' / f'nickname_{fixture}.png'
                    with Image.open(path) as mask:
                        image.paste(ink, (590, 965), ImageOps.invert(mask))
                else:
                    proposed = 'Magnemite87'
                    draw.text((330, 970), proposed, font=font, fill=ink)
                png = BytesIO()
                image.save(png, 'PNG')
                data = read_frame(image, png.getvalue(), worker.recognize)
                screen = Screen(image, data['entries'])
                entry, identity = screen.detail()
                self.assertEqual(identity, ('CP881', '96/96HP', ('17.82kg', '1.47m')))
                self.assertTrue(screen.has_card_action())
                self.assertTrue(visual_name_match(entry, proposed))
                self.assertFalse(visual_name_match(entry, proposed[:-1] + '2'))

    def test_complete_upward_shifted_panel_with_real_vision_and_bar_pixels(self):
        image = Image.new('RGB', (1080, 2404), 'white')
        draw = ImageDraw.Draw(image)
        for x, y, text, size in [
                (100, 25, 'Status', 42), (420, 115, 'CP881', 84),
                (335, 950, 'Sudowoodo', 67), (415, 1080, '96 / 96 HP', 40),
                (75, 1990, 'This Sudowoodo was caught on', 48)]:
            draw.text((x, y), text, font=ImageFont.load_default(size=size), fill='black')
        for index, label in enumerate(('Attack', 'Defense', 'HP')):
            y = 1640 + 100 * index
            draw.text((126, y), label, font=ImageFont.load_default(size=40), fill='black')
            for segment in range(3):
                x = 126 + 128 * segment
                draw.rectangle((x, y + 54, x + 122, y + 66), fill=(226, 226, 224))
                pixels = 123 if segment < 2 else (98 if index == 2 else 0)
                if pixels:
                    draw.rectangle((x, y + 54, x + pixels - 1, y + 66), fill=(242, 166, 74))
        png = BytesIO()
        image.save(png, 'PNG')
        result = read_fresh(image, png.getvalue())
        screen = Screen(image, result['entries'])
        self.assertTrue(screen.panel().complete)
        self.assertFalse(screen.has('Status'))
        self.assertLess(screen.panel().labels[0]['bbox']['y'], 1700)
        with self.assertRaises(StopRun):
            screen.detail()
        self.assertEqual(screen.detail(appraisal=True)[1][:2], ('CP881', '96/96HP'))
        self.assertEqual(appraisal_species(screen), 'Sudowoodo')
        self.assertEqual(parse_appraisal(image, result).ivs, (10, 10, 14))

    def test_focused_reads_use_real_pixels_and_restore_original_geometry(self):
        image = Image.new('RGB', (1080, 2404), 'white')
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 1080, 390), fill=(34, 74, 89))
        draw.text((385, 112), 'CP881', fill='white', font=ImageFont.load_default(size=84))
        draw.text((400, 1080), '96 / 96 HP', fill='black', font=ImageFont.load_default(size=40))
        for index, word in enumerate(('Attack', 'Defense', 'HP')):
            draw.text((126, 1638 + 100 * index), word, fill='black', font=ImageFont.load_default(size=39))
        data = BytesIO()
        image.save(data, 'PNG')
        frame = data.getvalue()
        worker = VisionWorker()
        self.addCleanup(worker.close)

        def recognize(png):
            result = worker.recognize(png)
            if png is frame:
                # Simulate full-screen OCR missing the header and most labels.
                result['entries'] = [e for e in result['entries'] if e['text'] == 'Defense']
            return result

        entries = read_frame(image, frame, recognize, focused=True)['entries']
        self.assertTrue(locate_panel(entries).complete)
        coords = {e['text']: e['bbox']['y'] for e in entries}
        self.assertTrue(115 < coords['CP881'] < 165)
        self.assertTrue(1070 < coords['96/96HP'] < 1120)
        self.assertTrue(1620 < coords['Attack'] < 1670)


if __name__ == '__main__':
    unittest.main()
