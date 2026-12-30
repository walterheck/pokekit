"""Diagnose one local run without controlling a phone or changing run files."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import sys

from PIL import Image

from appraisal import AppraisalError, parse_appraisal
from rename import SIZE, Screen, StopRun, appraisal_species
from run_metrics import distribution, records, timing_report
import screen_ocr
from terminal_log import fallback_label
from vision_worker import VisionWorker


def read_fresh(image, png):
    """Reproduce the live recognition path without issuing any device query."""
    worker = VisionWorker()
    try:
        data = screen_ocr.read_frame(image, png, worker.recognize)
        panel = Screen(image, data['entries']).panel()
        if panel.visible and not panel.complete:
            data = screen_ocr.read_frame(image, png, worker.recognize, focused=True)
        return data
    finally:
        worker.close()


def event_report(path: Path) -> str:
    """Only contiguous rename sequences contribute to cycle times."""
    following = {'renamed': 'proposed', 'proposed': 'save_pending', 'save_pending': 'renamed'}
    counts = Counter()
    routes, checks, fallbacks = Counter(), Counter(), Counter()
    times = defaultdict(list)
    previous = started = pending = None
    unmatched = invalid = 0
    for event in records(path):
        status = event.get('status')
        if not isinstance(status, str):
            invalid += 1
            previous = pending = None
            continue
        counts[status] += 1
        if status == 'proposed' and event.get('appraisal_route') in ('medal', 'menu', 'menu_fallback'):
            routes[event['appraisal_route']] += 1
        if status == 'renamed' and event.get('verification') in ('visual', 'editor', 'editor_fallback'):
            checks[event['verification']] += 1
        if status == 'verification_fallback':
            fallbacks[fallback_label(event.get('reason'))] += 1
            # Like an observation retry, this cannot complete a pending save
            # or interrupt the measured save-to-confirmation interval.
            continue
        if status in ('retry_read', 'retry_appraisal'):
            continue
        key = (event.get('identity'), event.get('old_name'), event.get('new_name'))
        if status == 'renamed' and pending == key:
            unmatched -= 1
        pending = None
        if status == 'save_pending':
            unmatched += 1
            pending = key
        if status not in following:
            previous = None
            continue
        try:
            stamp = datetime.fromisoformat(event['time'].replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                raise ValueError
        except (KeyError, AttributeError, ValueError, TypeError):
            invalid += 1
            previous = None
            continue
        if (previous and following[previous] == status and stamp >= last_stamp
                and (previous == 'renamed' or key == last_key)):
            times[(previous, status)].append((stamp - last_stamp).total_seconds())
        else:
            started = None
        if status == 'renamed':
            if started is not None:
                times[('renamed', 'renamed')].append((stamp - started).total_seconds())
            started = stamp
        previous, last_stamp, last_key = status, stamp, key
    skipped = sum(count for status, count in counts.items() if status.startswith('skipped'))
    lines = [f"Events · {counts['save_pending']} save_pending · {counts['renamed']} verified · "
             f"{unmatched} unverified saves · {skipped} skipped · {counts['retry_read']} read retries"]
    if routes:
        lines.append(f"Proposals · {routes['medal']} medal · {routes['menu']} menu · "
                     f"{routes['menu_fallback']} menu fallback")
    if checks:
        lines.append(f"Verification · {checks['visual']} visual · {checks['editor']} editor · "
                     f"{checks['editor_fallback']} editor fallback")
    for reason, count in fallbacks.most_common():
        lines.append(f'Editor fallback · {count} × {reason}')
    if unmatched:
        lines.append('Check unverified saves manually before resuming.')
    if invalid:
        lines.append(f'Ignored {invalid} invalid event records.')
    for (first, last), values in times.items():
        mean, median, p95, _ = distribution(values)
        lines.append(f'{first} → {last} ({len(values)}) · mean {mean:.2f}s · '
                     f'median {median:.2f}s · p95 {p95:.2f}s')
    return '\n'.join(lines)


def diagnose(image, data):
    """Surface independent gate failures without inferring an earlier identity."""
    screen = Screen(image, data['entries'])
    panel = screen.panel()
    lines = ['Single-frame diagnostics only. No identity history or save eligibility.']
    if panel.visible or panel.greeting:
        lines.append(f'Panel · complete={panel.complete} · greeting={panel.greeting} · '
                     f'close anchors={panel.can_close}')
        lines.append(json.dumps(panel.diagnostics(), ensure_ascii=False))
    try:
        screen.detail(appraisal=panel.visible)
        lines.append('Detail anchors recognized.')
    except StopRun as error:
        lines.append(f'Detail check failed · {error}')
    if panel.visible:
        try:
            species = appraisal_species(screen)
            lines.append(f'Catch species · {species}')
        except StopRun as error:
            lines.append(f'Catch species failed · {error}')
        try:
            ivs = parse_appraisal(image, data).ivs
            lines.append('Diagnostic IVs · ' + '/'.join(map(str, ivs)))
        except AppraisalError as error:
            lines.append(f'Bar check failed · {error}')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--reocr', action='store_true',
                        help='Use local Apple Vision on last.png instead of saved OCR')
    args = parser.parse_args(argv)
    root = args.run_dir
    if not root.is_dir():
        print('Run directory not found.', file=sys.stderr)
        return 1
    image_path = root / 'last.png'
    ocr_path = root / 'last.ocr.json'
    try:
        for name, report in [('events.jsonl', event_report), ('timings.jsonl', timing_report)]:
            if (root / name).is_file():
                print(report(root / name))
        if not image_path.is_file():
            print('No last.png available for frame replay.')
            return int(args.reocr)
        if not args.reocr and not ocr_path.is_file():
            print('No saved OCR. Use --reocr for a local Vision reading.')
            return 0
        png = image_path.read_bytes()
        with Image.open(io.BytesIO(png)) as source:
            if source.size != SIZE:
                print('Unsupported screenshot dimensions.', file=sys.stderr)
                return 1
            image = source.convert('RGB')
        if args.reocr:
            data = read_fresh(image, png)
            if image_path.read_bytes() != png:
                print('Screenshot changed during recognition. Replay again.', file=sys.stderr)
                return 1
            print('Fresh local OCR.')
        else:
            data = screen_ocr.validate_result(json.loads(ocr_path.read_bytes()))
            if 'png_sha256' not in data:
                print('Legacy OCR has no screenshot digest. Pairing is unverified.')
            elif data['png_sha256'] != hashlib.sha256(png).hexdigest():
                print('Saved OCR and screenshot mismatch. Use --reocr.', file=sys.stderr)
                return 1
            else:
                print('Saved OCR matches the screenshot digest.')
        if (data['width'], data['height']) != SIZE:
            print('OCR dimensions do not match the screenshot.', file=sys.stderr)
            return 1
        print(diagnose(image, data))
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        print(f'Could not replay run artifacts ({type(error).__name__}).', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
