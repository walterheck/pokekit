"""Fresh full frames and independent local crops, with no Vision or device."""
from contextlib import contextmanager
import io
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from rename import MissingAnchors, Screen
from screen_ocr import CP_BOX, LABEL_BOX, MARGIN, SIZE, read_frame


def entry(text, x=400, y=135, w=210, h=70, confidence=1):
    return {'text': text, 'confidence': confidence,
            'bbox': {'x': x, 'y': y, 'width': w, 'height': h}}


def crop_word(box, text, x=400, y=135, w=210, h=70, confidence=1):
    return entry(text, MARGIN + (x-box[0])*2, MARGIN + (y-box[1])*2, w*2, h*2, confidence)


CP = entry('CP881')
HEALTH = entry('96 / 96 HP', x=540, y=195, w=450, h=75)
LABELS = [crop_word(LABEL_BOX, text, x=126, y=1645+100*i, w=110, h=32)
          for i, text in enumerate(('Attack', 'Defense', 'HP'))]


class MemoryReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = Image.new('RGB', SIZE, 'white')
        buffer = io.BytesIO()
        cls.image.save(buffer, 'PNG')
        cls.png = buffer.getvalue()

    def read(self, *responses, focused=False):
        self.stages = []
        answers = iter(responses)

        @contextmanager
        def measure(stage):
            self.stages.append(stage)
            yield

        def recognize(data):
            if len(self.stages) == 1:
                self.assertIs(data, self.png)
            with Image.open(io.BytesIO(data)) as decoded:
                self.assertEqual(decoded.format, 'PNG')
                return {'width': decoded.width, 'height': decoded.height, 'entries': next(answers)}

        with patch('screen_ocr.tempfile.TemporaryDirectory', side_effect=AssertionError('disk I/O')), \
                patch('screen_ocr.subprocess.run', side_effect=AssertionError('one-shot command')):
            return read_frame(self.image, self.png, recognize, measure, focused=focused)['entries']

    def test_in_memory_only_including_name_recovery(self):
        full = [CP, entry('Ponyta •', y=960), entry('6/96HP', y=1090)]
        result = self.read(full, [HEALTH], [entry('Ponyta', 120, 120, 450, 180)])
        self.assertEqual([e['text'] for e in result], ['CP881', 'Ponyta', '96/96HP'])
        self.assertEqual(full[1]['text'], 'Ponyta •')
        self.assertEqual(result[-1]['bbox']['y'], 1095)
        self.assertEqual(self.stages, ['ocr.full', 'ocr.health', 'ocr.name'])

    def test_menu_never_runs_crops_even_during_retry(self):
        for text in ('Set Nickname', 'APPRAISE'):
            menu = [entry(text, y=1500)]
            self.assertEqual(self.read(menu, focused=True), menu)
            self.assertEqual(self.stages, ['ocr.full'])

    def test_worker_cannot_supply_visual_verification_evidence(self):
        raw = dict(entry('Froakie♂87', y=960), name_source='inline_glyph')
        result = self.read([CP, raw], [HEALTH])
        self.assertNotIn('name_source', result[1])

    def test_invalid_images_rejected_before_recognition(self):
        recognize = Mock()
        for bad in (Image.new('RGB', (1080, 1920)), Image.new('L', SIZE)):
            with self.assertRaises(ValueError):
                read_frame(bad, self.png, recognize)
        recognize.assert_not_called()

    def test_every_worker_response_is_validated(self):
        for bad in (None, {}, {'width': 1, 'height': 1, 'entries': []},
                    {'width': 1080, 'height': 2404, 'entries': [entry('CP1', x=-10)]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                read_frame(self.image, self.png, Mock(return_value=bad))
        with self.assertRaisesRegex(ValueError, 'confidence'):
            self.read([CP], [entry('96/96HP', confidence=float('nan'))])
        with self.assertRaisesRegex(ValueError, 'crop dimensions'):
            full = {'width': 1080, 'height': 2404, 'entries': [CP]}
            read_frame(self.image, self.png, Mock(return_value=full))

    def test_only_a_complete_confident_cp_crop_can_recover_the_header(self):
        for full in ([], [entry('C 881', confidence=.3)], [entry('CP881', confidence=.5)]):
            with self.subTest(full=full):
                result = self.read(full, [HEALTH], [crop_word(CP_BOX, 'CP881')])
                self.assertEqual(result[0], CP)
                self.assertEqual(self.stages, ['ocr.full', 'ocr.health', 'ocr.cp'])

    def test_unreliable_cp_crop_never_supplies_digits(self):
        original = entry('C 881', confidence=.3)
        good = crop_word(CP_BOX, 'CP881')
        for words in ([], [good, good], [crop_word(CP_BOX, '881')],
                      [crop_word(CP_BOX, 'CP882')], [crop_word(CP_BOX, 'CP881', confidence=.89)],
                      [crop_word(CP_BOX, 'CP881', h=20)], [crop_word(CP_BOX, 'CP0881')],
                      [crop_word(CP_BOX, 'CP８８１')], [crop_word(CP_BOX, '•881')]):
            with self.subTest(words=words):
                self.assertEqual(self.read([original], [HEALTH], words)[0], original)
        with self.assertRaisesRegex(ValueError, 'bounding box'):
            self.read([original], [HEALTH], [entry('CP881', x=0)])
        with self.assertRaisesRegex(ValueError, 'disagrees'):
            self.read([entry('882')], [HEALTH], [good])

    def test_cp_fallback_leaves_duplicates_and_uncertain_digits_alone(self):
        for full in ([CP], [CP, CP], [entry('88?1')], [entry('881'), entry('882')]):
            with self.subTest(full=full):
                self.assertEqual(self.read(full, [HEALTH])[:-1], full)
                self.assertEqual(self.stages, ['ocr.full', 'ocr.health'])
        self.assertEqual(self.read([], []), [])

    def test_split_cp_requires_a_complete_crop_in_either_reading_order(self):
        right = entry('89', 535, 136, 105, 63)
        name = entry('Staraptor', 390, 963, 300, 65)
        for prefix in ('CP1^', 'CP1?', 'CP11', 'сР 11'):
            left = entry(prefix, 363, 136, 161, 70)
            for full in ([left, name, right], [right, name, left]):
                with self.subTest(prefix=prefix, first=full[0]['text']):
                    words = self.read(full, [HEALTH], [crop_word(CP_BOX, 'CP1189', 366, 133, 278)])
                    self.assertEqual(self.stages, ['ocr.full', 'ocr.health', 'ocr.cp'])
                    self.assertEqual([e['text'] for e in words], ['Staraptor', 'CP1189', '96/96HP'])
                    self.assertEqual(Screen(self.image, words).detail()[1][0], 'CP1189')
        # A gender, name or other expectation must never supply the missing digit.
        words = self.read([entry('CP1^', 363, 136, 161), right], [HEALTH],
                          [crop_word(CP_BOX, 'CP1289', 366, 133, 278)])
        self.assertEqual(words[0]['text'], 'CP1289')

    def test_invalid_split_crop_cannot_leave_one_fragment_as_a_usable_cp(self):
        name = entry('Staraptor', 390, 963, 300, 65)
        labels = [entry('Attack', 126, 1645), entry('Defense', 126, 1745)]
        right = entry('89', 535, 136, 105, 63)
        def crop(text, **kw):
            return crop_word(CP_BOX, text, x=366, y=133, w=278, **kw)
        for prefix in ('CP1^', 'CP11'):
            left = entry(prefix, 363, 136, 161)
            for bad in ([], [crop('CP1189'), crop('CP1189')], [crop('CP1189', confidence=.89)],
                        [crop('1189')], [crop('CP2189')], [crop('CP1188')], [crop('CP189')],
                        [crop('CP11189')], [crop('CP0189')], [crop('CP1189', h=35)],
                        [crop_word(CP_BOX, 'CP1189', 399, 133, 278)],
                        [crop_word(CP_BOX, 'CP1189', 366, 191, 278, 55)]):
                with self.subTest(prefix=prefix, crop=bad):
                    rows = self.read([left, right, name], [HEALTH], bad)
                    with self.assertRaises(MissingAnchors):
                        Screen(self.image, rows).detail()
                    # In particular, "89" must not pass the numeric-only
                    # appraisal fallback, nor "CP11" pass as a complete CP.
                    with self.assertRaises(MissingAnchors):
                        Screen(self.image, rows + labels).detail(appraisal=True, expected_cp='CP89')

    def test_unrelated_or_ambiguous_numbers_are_never_combined(self):
        left, right = entry('CP1^', 363, 136, 161), entry('89', 535, 136, 105)
        for full in ([left, right, right], [dict(left, confidence=.89), right],
                     [left, dict(right, confidence=.89)], [left, entry('89', 505, 136, 105)],
                     [left, entry('89', 600, 136, 105)], [left, entry('89', 535, 170, 105)],
                     [left, entry('89', 535, 136, 105, 25)], [left, dict(right, text='CP89')],
                     [dict(left, text='11'), right], [dict(left, text='CP1^^'), right],
                     [left, dict(right, text='８９')]):
            with self.subTest(full=full):
                self.assertEqual(self.read(full, [HEALTH])[:-1], full)
                self.assertEqual(self.stages, ['ocr.full', 'ocr.health'])

    def test_label_strip_is_opt_in_and_respects_existing_anchors(self):
        full = [CP, entry('Attack', x=126, y=1645, w=110, h=32)]
        self.assertEqual(self.read(full, [HEALTH])[:-1], full)
        found = self.read(full, [HEALTH], LABELS, focused=True)
        self.assertEqual(self.stages, ['ocr.full', 'ocr.health', 'ocr.labels'])
        self.assertEqual([r['text'] for r in found[1:-1]], ['Attack', 'Defense', 'HP'])
        self.assertEqual([r['bbox']['y'] for r in found[1:-1]], [1645, 1745, 1845])
        self.assertEqual(self.read(found[:-1], [HEALTH], focused=True), found)
        self.assertEqual(self.stages, ['ocr.full', 'ocr.health'])

    def test_rejects_bad_spacing_duplicates_low_confidence_or_conflicting_labels(self):
        for rows in (LABELS[:2], LABELS + LABELS[:1],
                     [dict(LABELS[0], confidence=.8), *LABELS[1:]],
                     [crop_word(LABEL_BOX, 'Attack', 126, 1580, 110, 32), *LABELS[1:]],
                     [crop_word(LABEL_BOX, 'Attack', 195, 1645, 110, 32), *LABELS[1:]]):
            with self.subTest(rows=rows):
                self.assertEqual(self.read([CP], [HEALTH], rows, focused=True)[:-1], [CP])
        conflict = [CP, entry('Attack', x=126, y=1770)]
        self.assertEqual(self.read(conflict, [HEALTH], LABELS, focused=True)[:-1], conflict)
        self.assertEqual(self.read(conflict * 2, [HEALTH], focused=True)[:-1], conflict * 2)


if __name__ == '__main__':
    unittest.main()
