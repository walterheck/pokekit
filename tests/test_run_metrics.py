"""Metrics stay useful on error and never contain screenshot or exception text."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from run_metrics import RunMetrics, distribution


class RunMetricsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.metrics = RunMetrics(Path(directory.name))
        self.addCleanup(self.metrics.close)

    def test_stage_duration_and_exception_propagation(self):
        ticks = [1_000_000, 3_000_000, 3_500_000, 9_000_000]
        with patch('run_metrics.time.monotonic_ns', side_effect=ticks):
            with self.metrics.measure('capture'):
                pass
            with self.assertRaisesRegex(RuntimeError, 'secret'):
                with self.metrics.measure('ocr.full'):
                    raise RuntimeError('secret')
        log = self.metrics.path.read_text()
        self.assertNotIn('secret', log)
        self.assertEqual([json.loads(line) for line in log.splitlines()], [
            {'stage': 'capture', 'ms': 2.0, 'ok': True},
            {'stage': 'ocr.full', 'ms': 5.5, 'ok': False}])
        self.metrics.close()
        self.metrics.close()
        report = self.metrics.report()
        self.assertIn('Median', report)
        self.assertEqual(report.splitlines()[2].split(), ['ocr.full', '1', '1', '5.5',
                                                          '5.5', '5.5', '5.5'])

    def test_percentile_is_nearest_rank_not_extrapolated(self):
        self.assertEqual(distribution([4]), (4, 4, 4, 4))
        self.assertEqual(distribution(range(20, 0, -1)), (10.5, 10.5, 19, 210))

    def test_invalid_or_torn_records_do_not_spoil_prior_data(self):
        self.assertIn('No completed', self.metrics.report())
        with self.metrics.measure('valid'):
            pass
        self.metrics.close()
        with self.metrics.path.open('ab') as stream:
            stream.write(b'{"stage":"foo","ms":NaN,"ok":true}\n')
            stream.write(b'{"stage":"foo","ms":true,"ok":true}\n')
            stream.write(b'{"stage":"foo","ms":-1,"ok":true}\n')
            stream.write(b'[0]\n\xff\n{"stage":"private')
        report = self.metrics.report()
        self.assertIn('valid ', report)
        self.assertIn('6 invalid', report)
        self.assertNotIn('private', report)
