"""Continuous status output needs no phone or OCR provider."""
import unittest

from terminal_log import format_event


class ContinuousLoggingTests(unittest.TestCase):
    def started(self, **options):
        return format_event(dict(status='started', apply=True, serial='test-device',
                                 run_dir='runs/example', **options))

    def test_continuous_start_explains_unbounded_waiting(self):
        output = self.started(continuous=True)
        self.assertIn('continuous until stopped', output)
        self.assertNotIn('until the end', output)

    def test_continuous_limit_applies_across_batches(self):
        output = self.started(continuous=True, limit=10)
        self.assertIn('10 Pokémon maximum across batches', output)

    def test_normal_start_preserves_end_semantics(self):
        self.assertIn('until the end', self.started())
        self.assertIn('10 Pokémon maximum', self.started(limit=10))
        self.assertNotIn('continuous', self.started())

    def test_wait_event_has_reason_without_completion_counters(self):
        output = format_event(dict(status='waiting_detail', reason='Open another Pokémon', visited=3))
        self.assertIn('WAIT', output)
        self.assertIn('Open another Pokémon', output)
        self.assertNotIn('Batch complete', output)
        self.assertNotIn('renamed', output)

    def test_ready_event_identifies_pokemon(self):
        output = format_event(dict(status='detail_ready', name='Pikachu'))
        self.assertIn('READY', output)
        self.assertIn('Pikachu', output)
        self.assertNotIn('Batch complete', output)

    def test_continuous_preview_is_explicit(self):
        output = format_event(dict(status='started', apply=False, continuous=True,
                                   run_dir='runs/example'))
        self.assertIn('Previewing', output)
        self.assertIn('continuous until stopped', output)


if __name__ == '__main__':
    unittest.main()
