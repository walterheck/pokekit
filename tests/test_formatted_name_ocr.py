"""Inline glyphs come from pixels; OCR is used only for name and percentage."""
import unittest
from unittest.mock import patch

from PIL import Image

from rename import Screen, visual_fallback_reason, visual_name_match
from screen_ocr import _recover_formatted_name
from terminal_log import FALLBACK_REASONS


def entry(text, confidence=1):
    return {'text': text, 'confidence': confidence,
            'bbox': {'x': 300, 'y': 960, 'width': 500, 'height': 80}}


class FormattedNameOCRTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new('RGB', (1080, 2404), 'white')
        self.glyph = {'x': 600, 'y': 970, 'width': 53, 'height': 54}

    def recover(self, original, prefix='Froakie', percentage='87', symbol='♂', confidence=1):
        pieces = iter((prefix, percentage))
        def recognize(path):
            with Image.open(path) as crop:
                return {'width': crop.width, 'height': crop.height,
                        'entries': [{'text': next(pieces), 'confidence': confidence,
                                     'bbox': {'x': 120, 'y': 120, 'width': 120, 'height': 150}}]}
        with patch('screen_ocr.detect_nickname_gender', return_value=(symbol, self.glyph)), \
                patch('screen_ocr._recognize', side_effect=recognize) as reader:
            result = _recover_formatted_name(self.image, original)
        return result, reader.call_count

    def test_symbol_comes_from_pixels_despite_varying_ocr_lookalikes(self):
        for raw in ("Froakieo'87", 'Froakied 87', 'Froakie 7 87', 'Froakie♂87'):
            with self.subTest(raw=raw):
                result, calls = self.recover(entry(raw))
                self.assertEqual(result['text'], 'Froakie♂87')
                self.assertTrue(visual_name_match(result, 'Froakie♂87'))
                self.assertEqual(calls, 2)
                self.assertEqual(result['bbox'], {'x': 300, 'y': 960, 'width': 403, 'height': 64})

    def test_conflicting_prefix_gender_or_percentage_requires_editor(self):
        for raw in ('Fr0akie♂87', 'Froakie♀87', 'Froakie♂82', 'Froakie187',
                    'Froakie♂87 ', 'FroakieXY87', 'Froakie9 87'):
            with self.subTest(raw=raw):
                result, _ = self.recover(entry(raw))
                self.assertEqual(result['text'], 'Froakie♂87')
                self.assertFalse(visual_name_match(result, 'Froakie♂87'))

    def test_genderless_requires_independent_agreement_on_every_character(self):
        for word, confidence, expected in [('Magnemite87', 1, True), ('Magnemite87', .89, False),
                                            ('Magnemite87 ', 1, False), ('Magnemite82', 1, False)]:
            with self.subTest(word=word, confidence=confidence), patch(
                    'screen_ocr.detect_nickname_gender', return_value=None), patch(
                    'screen_ocr._focused_name', return_value=entry(word, confidence)):
                actual = _recover_formatted_name(self.image, entry('Magnemite87'))
                self.assertEqual(visual_name_match(actual, 'Magnemite87'), expected)
                self.assertFalse(visual_name_match(actual, 'Magnemite87 '))

    def test_positive_glyph_with_failed_split_must_not_confirm_genderless_name(self):
        original = entry('Magnemite87')
        with patch('screen_ocr.detect_nickname_gender', return_value=('♂', self.glyph)), patch(
                'screen_ocr._focused_name', side_effect=[None, original]) as crop:
            actual = _recover_formatted_name(self.image, original)
        crop.assert_called_once()
        self.assertFalse(visual_name_match(actual, 'Magnemite87'))

    def test_visual_fallback_explains_each_uncertain_crop_without_logging_raw_text(self):
        screen = Screen(self.image, [dict(entry('POWER UP'), bbox={'y': 1740})])
        identity = ('CP424', '78/78HP', ('2kg', '0.5m'))
        prefix, percent = entry('Froakie'), entry('87')
        for raw, parts, expected in [
                ('Froakie♂87', [None], 'prefix_unreadable'),
                ('Froakie♂87', [prefix, None, None], 'percentage_unreadable'),
                ('Froakie♂87', [prefix, entry('007')], 'percentage_invalid'),
                ('Froakie♂82', [prefix, percent], 'percentage_disagrees'),
                ('Fr0akie♂87', [prefix, percent], 'prefix_disagrees'),
                ('Froakie♀87', [prefix, percent], 'glyph_disagrees')]:
            with self.subTest(reason=expected), patch(
                    'screen_ocr.detect_nickname_gender', return_value=('♂', self.glyph)), patch(
                    'screen_ocr._focused_name', side_effect=parts):
                diagnostics = {}
                actual = _recover_formatted_name(self.image, entry(raw), diagnostics=diagnostics)
                self.assertEqual(diagnostics, {'name_issue': expected})
                self.assertIn(expected, FALLBACK_REASONS)
                screen.name_issue = diagnostics['name_issue']
                self.assertEqual(visual_fallback_reason(screen, actual, identity, 'Froakie♂87'), expected)

    def test_genderless_fallback_explains_missing_text_evidence_without_requiring_a_glyph(self):
        screen = Screen(self.image, [dict(entry('POWER UP'), bbox={'y': 1740})])
        identity = ('CP424', '78/78HP', ('2kg', '0.5m'))
        for raw, proposal, crop, expected in [
                ('Kyurem91', 'Kyurem91', None, 'name_crop_unreadable'),
                ('Kyurem91', 'Kyurem91', entry('Kyurem81'), 'name_crop_disagrees'),
                ('Porygon2100', 'Porygon2100', None, 'name_crop_unconfirmed'),
                ('Kyurem9?', 'Kyurem91', None, 'name_mismatch')]:
            with self.subTest(reason=expected), patch(
                    'screen_ocr.detect_nickname_gender', return_value=None), patch(
                    'screen_ocr._focused_name', return_value=crop):
                diagnostics = {}
                actual = _recover_formatted_name(self.image, entry(raw), diagnostics=diagnostics)
                screen.name_issue = diagnostics.get('name_issue')
                self.assertIn(expected, FALLBACK_REASONS)
                self.assertEqual(visual_fallback_reason(screen, actual, identity, proposal), expected)

    def test_identity_and_action_requirements_take_priority_over_an_exact_name(self):
        screen = Screen(self.image, [])
        identity = ('CP424', '78/78HP', ('2kg', '0.5m'))
        actual = dict(entry('Froakie♂87'), name_source='inline_glyph')
        self.assertEqual(visual_fallback_reason(screen, actual, identity, actual['text']), 'missing_card_action')
        screen.entries = [dict(entry('POWER UP'), bbox={'y': 1740})]
        self.assertEqual(visual_fallback_reason(screen, actual, (*identity[:2], ()), actual['text']),
                         'incomplete_dimensions')
        self.assertIsNone(visual_fallback_reason(screen, actual, identity, actual['text']))

    def test_female_and_truncated_names_and_percentage_boundaries(self):
        for prefix, symbol, percentage in (('Electrike', '♀', '53'), ('Charmande', '♂', '91'),
                                            ('Mr. Mime', '♂', '100'), ('Pikachu', '♀', '0')):
            with self.subTest(prefix=prefix, symbol=symbol, percentage=percentage):
                result, _ = self.recover(entry('uncertain 7 '+percentage), prefix, percentage, symbol)
                self.assertEqual(result['text'], prefix+symbol+percentage)

    def test_does_not_guess_gender_when_no_unique_pixel_match(self):
        original = entry('Froakie7 87')
        with patch('screen_ocr.detect_nickname_gender', return_value=None), \
                patch('screen_ocr._recognize') as reader:
            self.assertIs(_recover_formatted_name(self.image, original), original)
        reader.assert_not_called()

    def test_original_species_names_and_uncertain_entries_need_no_extra_reads(self):
        for original in (entry('Froakie'), entry('Nidoran♀'), entry("Froakieo'87", .89)):
            with self.subTest(original=original), patch('screen_ocr.detect_nickname_gender') as detector:
                self.assertIs(_recover_formatted_name(self.image, original), original)
                detector.assert_not_called()

    def test_rejects_uncertain_text_and_invalid_percentages_without_rewriting(self):
        for percentage in ('101', '-1', '087', '8?', '8O', '8.7', ''):
            original = entry('Froakie7 87')
            with self.subTest(percentage=percentage):
                result, _ = self.recover(original, percentage=percentage)
                self.assertIs(result, original)
        for prefix in ('', ' Froakie', 'Froakie '):
            original = entry('Froakie7 87')
            self.assertIs(self.recover(original, prefix=prefix)[0], original)
        original = entry('Froakie7 87')
        self.assertIs(self.recover(original, confidence=.89)[0], original)

    def test_unreadable_percentage_retries_actual_pixels_at_another_scale(self):
        prefix = {'text': 'Froakie', 'confidence': 1,
                  'bbox': {'x': 300, 'y': 960, 'width': 250, 'height': 60}}
        percentage = {'text': '87', 'confidence': 1,
                      'bbox': {'x': 660, 'y': 960, 'width': 80, 'height': 60}}
        with patch('screen_ocr.detect_nickname_gender', return_value=('♂', self.glyph)), \
                patch('screen_ocr._focused_name', side_effect=[prefix, None, percentage]) as reader:
            result = _recover_formatted_name(self.image, entry("Froakieo'87"))
        self.assertEqual(result['text'], 'Froakie♂87')
        self.assertEqual(reader.call_args.kwargs, {'scale': 2})


if __name__ == '__main__':
    unittest.main()
