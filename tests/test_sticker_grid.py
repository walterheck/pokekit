"""No phone, real OCR or run images. The worker receives generated PNG crops."""
from io import BytesIO
import unittest
from unittest.mock import Mock

from PIL import Image, ImageDraw

from rename import StopRun
from sticker_grid import pick_sticker


def row(text, x, y, confidence=1):
    return dict(text=text, confidence=confidence,
                bbox=dict(x=x - 30, y=y - 14, width=60, height=28))


def result(*texts, confidence=1):
    return dict(width=390, height=186, entries=[row(text, 165, 96, confidence) for text in texts])


class StickerGridTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new('RGB', (1080, 2404), 'white')
        self.rows = [row('Greetings from', 662, 440), row('Featured', 115, 1377),
                     row('Recent', 337, 1377), row('Messages', 563, 1377),
                     row('Recently Received', 182, 1476), row('Recently Used', 149, 1800)]

    def test_exact_crops_largest_stack_and_row_major_tiebreak(self):
        counts = ['x2', '×0', 'x5', 'x10', '×10', 'x8', 'x4', 'x1']
        colors = [(10 * i, 50, 80) for i in range(8)]
        draw = ImageDraw.Draw(self.image)
        for i, color in enumerate(colors):
            x = [100, 355, 610, 863][i % 4]
            y = [1681, 2006][i // 4]
            draw.rectangle((x - 55, y - 32, x + 74, y + 29), fill=color)

        def recognize(png):
            with Image.open(BytesIO(png)) as image:
                self.assertEqual(image.size, (390, 186))
                self.assertEqual(image.getpixel((0, 0)), image.getpixel((389, 185)))
                return result(counts[colors.index(image.getpixel((0, 0)))])

        worker = Mock(side_effect=recognize)
        self.rows.append(row('×10', 863, 1681))
        self.assertEqual(pick_sticker(self.image, self.rows, worker), (923, 1606, 10))
        self.assertEqual(worker.call_count, 8)

    def test_missing_full_count_and_messages_still_allow_a_clear_crop(self):
        self.rows.pop(3)
        worker = Mock(side_effect=[result()] * 6 + [result('×2'), result()])
        self.assertEqual(pick_sticker(self.image, self.rows, worker), (670, 1931, 2))

    def test_missing_ambiguous_or_zero_crop_never_uses_full_frame_alone(self):
        self.rows.append(row('×5', 100, 1681))
        worker = Mock(side_effect=[result(), result('x0'), result('×0'), result('x5', 'x5'),
                                   result('x2', confidence=.89), result('2'), result('x1?'), result('x05')])
        with self.assertRaises(StopRun):
            pick_sticker(self.image, self.rows, worker)

    def test_conflicting_main_labels_exclude_only_the_unclear_slot(self):
        for bad in ([row('×0', 100, 1681)], [row('x3', 100, 1681)],
                    [row('×8', 100, 1681)] * 2, [row('×8', 100, 1681, .5)]):
            worker = Mock(side_effect=[result('x8'), result('×2')] + [result()] * 6)
            with self.subTest(bad=bad):
                self.assertEqual(pick_sticker(self.image, self.rows + bad, worker), (415, 1606, 2))

    def test_dialog_shop_wrong_screen_or_uncertain_heading_prevents_crops(self):
        worker = Mock()
        for bad in (self.rows[1:], self.rows[:-1], self.rows + [self.rows[2]],
                    self.rows + [row('Visit the Shop', 512, 1950)], self.rows + [row('OK', 530, 1620)],
                    self.rows + [row('Buy more stickers', 412, 1780)],
                    self.rows[:-1] + [row('Recently Used', 149, 1675)],
                    self.rows[:-1] + [row('Recently Used', 149, 1800, .89)],
                    self.rows[:3] + [row('Messages', 120, 1320)] + self.rows[4:]):
            with self.subTest(rows=bad), self.assertRaises(StopRun):
                pick_sticker(self.image, bad, worker)
        for image in (self.image.resize((720, 1600)), Image.new('RGB', self.image.size, 'grey')):
            with self.assertRaises(StopRun):
                pick_sticker(image, self.rows, worker)
        worker.assert_not_called()

    def test_invalid_worker_result_stops_even_after_one_clear_badge(self):
        for bad in (dict(result('x8'), width=420), result('x8', confidence=float('nan')),
                    dict(result(), entries=[row('x8', 620, 90)]), ValueError('bad OCR')):
            with self.subTest(bad=bad), self.assertRaises(StopRun):
                pick_sticker(self.image, self.rows, Mock(side_effect=[result('x2'), bad]))
