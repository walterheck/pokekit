import unittest
from unittest.mock import patch
from rename import Screen, StopRun, appraisal_species, select_device


def entry(text, y, x=100, height=45, width=200):
    return {'text': text, 'confidence': 1,
            'bbox': {'x': x, 'y': y, 'width': width, 'height': height}}


class RunnerTests(unittest.TestCase):
    def test_device_selection(self):
        cases = [
            ('phone\tdevice product:pixel model:Pixel\n', 'phone', None),
            ('', None, 'No Android devices'),
            ('phone\tunauthorized\n', None, 'unauthorized'),
            ('phone\toffline\n', None, 'offline'),
            ('phone\tdevice\nother\tdevice\n', None, 'Multiple Android devices'),
            ('phone\tdevice\nother\tunauthorized\n', None, 'Multiple Android devices'),
        ]
        for rows, expected, error in cases:
            with self.subTest(rows=rows), patch('rename.subprocess.check_output',
                    return_value='List of devices attached\n' + rows + '\n'):
                if error:
                    with self.assertRaisesRegex(StopRun, error):
                        select_device()
                else:
                    self.assertEqual(select_device(), expected)

    def test_explicit_serial_bypasses_discovery(self):
        with patch('rename.subprocess.check_output') as discovery:
            self.assertEqual(select_device('chosen-phone'), 'chosen-phone')
            discovery.assert_not_called()

    def test_species_comes_from_catch_paragraph_not_nickname_introduction(self):
        s = Screen(None, [entry('Hey, Trainer! Your Eevee?', 2051),
                          entry('This Pikachu was caught on 1/1/2026', 2160)])
        self.assertEqual(appraisal_species(s), 'Pikachu')

    def test_wrapped_species_and_missing_paragraph(self):
        s = Screen(None, [entry('This Mr. Mime', 2150), entry('was caught on 1/1/2026', 2200)])
        self.assertEqual(appraisal_species(s), 'Mr. Mime')
        with self.assertRaises(StopRun):
            appraisal_species(Screen(None, [entry('your Pikachu?', 2150)]))

    def test_cp_case_and_fragmented_saved_nickname(self):
        s = Screen(None, [entry('cp424', 120), entry('Mareep', 968, x=300),
                          entry('♀82', 968, x=510), entry('78 / 78 HP', 1093)])
        name, identity = s.detail()
        self.assertEqual(name['text'], 'Mareep ♀82')
        self.assertEqual(identity[:2], ('CP424', '78/78HP'))

    def test_cp_lookalike_label_is_normalized_without_changing_name(self):
        s = Screen(None, [entry('сP424', 120), entry('Mareep', 968, x=300),
                          entry('78 / 78 HP', 1093)])
        name, identity = s.detail()
        self.assertEqual(name['text'], 'Mareep')
        self.assertEqual(identity[0], 'CP424')

    def test_obscured_cp_label_requires_known_matching_cp_on_appraisal(self):
        entries = [entry('699', 133, x=468, height=70),
                   entry('Glimmet', 961, x=404, height=69), entry('75/75HP', 1095),
                   entry('Attack', 1760), entry('Defense', 1862)]
        screen = Screen(None, entries)
        with self.assertRaises(StopRun):
            screen.detail()
        name, identity = screen.detail(appraisal=True, expected_cp='CP699')
        self.assertEqual(name['text'], 'Glimmet')
        self.assertEqual(identity[:2], ('CP699', '75/75HP'))
        with self.assertRaises(StopRun):
            screen.detail(appraisal=True, expected_cp='CP698')
        for change in ('ambiguous', 'ambiguous_low_confidence', 'wrong_position', 'low_confidence', 'no_appraisal'):
            changed = [{**e, 'bbox': dict(e['bbox'])} for e in entries]
            if change == 'ambiguous':
                changed.append(entry('699', 140, x=480, height=70))
            elif change == 'ambiguous_low_confidence':
                changed.append({**entry('698', 140, x=480, height=70), 'confidence': .5})
            elif change == 'wrong_position':
                changed[0]['bbox']['x'] = 50
            elif change == 'low_confidence':
                changed[0]['confidence'] = .5
            else:
                changed = changed[:-2]
            with self.subTest(change=change), self.assertRaises(StopRun):
                Screen(None, changed).detail(appraisal=True, expected_cp='CP699')

    def detail_entries(self):
        return [entry('CP424', 120), entry('Pikachu', 968, x=300),
                entry('78/78HP', 1093), entry('1.25kg', 1250), entry('0.28m', 1250, x=700)]

    def test_identity_fields_reject_invalid_confidence(self):
        for index in range(5):
            for confidence in (.89, float('nan'), float('inf'), True, '1', None):
                rows = self.detail_entries()
                rows[index]['confidence'] = confidence
                with self.subTest(index=index, confidence=confidence), self.assertRaises(StopRun):
                    Screen(None, rows).detail()

    def test_plain_detail_rejects_appraisal_and_leader_greeting(self):
        for overlay in ([entry('Attack', 1760), entry('Defense', 1860)],
                        [entry('Let us check', 2100), entry('out your Pokémon', 2150)]):
            with self.subTest(overlay=overlay), self.assertRaises(StopRun):
                Screen(None, self.detail_entries() + overlay).detail()

    def test_appraisal_label_as_nickname_is_a_valid_plain_detail(self):
        for name in ('Attack', 'Defense', 'HP'):
            rows = self.detail_entries()
            rows[1]['text'] = name
            with self.subTest(name=name):
                self.assertEqual(Screen(None, rows).detail()[0]['text'], name)

    def test_dimensions_are_order_independent_and_reject_conflicts(self):
        rows = self.detail_entries()
        expected = Screen(None, rows).detail()[1]
        self.assertEqual(Screen(None, list(reversed(rows))).detail()[1], expected)
        for extra in (entry('1.26kg', 1250), entry('0.28m', 1250),
                      entry('Pikachu', 970, x=310)):
            with self.subTest(extra=extra), self.assertRaises(StopRun):
                Screen(None, rows + [extra]).detail()

    def test_appraisal_ignores_dimensions_but_plain_detail_still_validates_them(self):
        cases = [[], [entry('0 27m', 1250, x=700)],
                 [{**entry('1.93kg', 1250), 'confidence': .3}],
                 [entry('0.27m', 1250, x=700), entry('0.28m', 1250, x=700)],
                 [entry('1.93kg', 1250), entry('0.27m', 1250, x=700)]]
        for dimensions in cases:
            rows = self.detail_entries()[:3] + dimensions
            overlay = [entry('Attack', 1760), entry('Defense', 1860)]
            with self.subTest(dimensions=dimensions):
                name, identity = Screen(None, rows + overlay).detail(appraisal=True)
                self.assertEqual(name['text'], 'Pikachu')
                self.assertEqual(identity, ('CP424', '78/78HP', ()))
                if dimensions and dimensions != cases[-1]:
                    with self.assertRaisesRegex(StopRun, 'dimensions'):
                        Screen(None, rows).detail()

    def test_catch_evidence_rejects_low_confidence_and_multiple_matches(self):
        for confidence in (.89, float('nan'), float('inf'), True):
            row = entry('This Pikachu was caught on 1/1/2026', 2160)
            row['confidence'] = confidence
            with self.subTest(confidence=confidence), self.assertRaises(StopRun):
                appraisal_species(Screen(None, [row]))
        for species in ('Eevee', 'Pikachu'):
            with self.subTest(species=species), self.assertRaises(StopRun):
                appraisal_species(Screen(None, [entry('This Pikachu was caught on Monday', 2160),
                    entry(f'This {species} was hatched on Tuesday', 2220)]))


if __name__ == '__main__':
    unittest.main()
