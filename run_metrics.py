"""Small, per-run timing records. Never record call arguments, text or errors."""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
import json
import math
from pathlib import Path
import re
import statistics
import time


class RunMetrics:
    def __init__(self, run_dir: Path):
        self.path = run_dir / 'timings.jsonl'
        self._file = self.path.open('a', encoding='utf-8', buffering=1)

    @contextmanager
    def measure(self, stage: str):
        """Use fixed stage names. A failed operation still contributes time."""
        start = time.monotonic_ns()
        ok = False
        try:
            yield
            ok = True
        finally:
            ms = (time.monotonic_ns() - start) / 1_000_000
            self._file.write(json.dumps({'stage': stage, 'ms': round(ms, 3), 'ok': ok}) + '\n')

    def report(self) -> str:
        return timing_report(self.path)

    def close(self):
        self._file.close()


def records(path: Path):
    """Treat malformed/torn lines as gaps. Do not copy their contents to output."""
    with path.open('rb') as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            yield row if isinstance(row, dict) else {}


def distribution(values):
    """Return mean, median, nearest-rank p95 and total, in the input units."""
    ordered = sorted(values)
    total = sum(ordered)
    return (total / len(ordered), statistics.median(ordered),
            ordered[math.ceil(0.95 * len(ordered)) - 1], total)


def timing_report(path: Path) -> str:
    timings = defaultdict(list)
    failures = Counter()
    invalid = 0
    for row in records(path):
        name, ms, ok = row.get('stage'), row.get('ms'), row.get('ok')
        if (not isinstance(name, str) or not re.fullmatch(r'[\w.-]{1,64}', name)
                or type(ms) not in (int, float) or not 0 <= ms < 1e15
                or type(ok) is not bool):
            invalid += 1
            continue
        timings[name].append(ms)
        if not ok:
            failures[name] += 1
    lines = ['Stage timings (ms, nested stages may overlap)',
             f'{"Stage":<25} {"Count":>6} {"Failed":>6} {"Mean":>9} {"Median":>9} {"P95":>9} {"Total":>12}']
    for name in sorted(timings, key=lambda n: sum(timings[n]), reverse=True):
        values = timings[name]
        mean, median, p95, total = distribution(values)
        lines.append(f'{name:<25} {len(values):>6} {failures[name]:>6} '
                     f'{mean:>9.1f} {median:>9.1f} {p95:>9.1f} {total:>12.1f}')
    if not timings:
        lines.append('No completed timings.')
    if invalid:
        lines.append(f'Ignored {invalid} invalid timing records.')
    return '\n'.join(lines)
