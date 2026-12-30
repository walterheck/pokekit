#!/usr/bin/env python3
"""Check local and connected-phone readiness without sending UI input."""

import argparse
import hashlib
import importlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
BUILD_OCR = ('swiftc -O -module-cache-path /private/tmp/pokemon-ocr-module-cache '
             'tools/ocr.swift -o tools/ocr')


class Doctor:
    def __init__(self):
        self.failures = 0
        self.warnings = 0

    def check(self, label, action):
        try:
            message = action()
        except Exception as error:
            self.failures += 1
            print('[FAIL] {}: {}'.format(label, error))
            return False
        print('[PASS] {}{}'.format(label, ': ' + message if message else ''))
        return True

    def warn(self, message):
        self.warnings += 1
        print('[WARN] ' + message)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def command(argv, binary=False):
    """Bound every external probe; never echo device output or screenshot text."""
    try:
        result = subprocess.run(argv, capture_output=True, text=not binary, timeout=20)
    except subprocess.TimeoutExpired:
        raise RuntimeError('{} timed out after 20s; check the tool/device connection'.format(argv[0])) from None
    require(result.returncode == 0,
            '{} failed (exit {}); check installation/device access'.format(argv[0], result.returncode))
    return result.stdout


def python_environment():
    require(sys.version_info >= (3, 12), 'Python 3.12+ required. Recreate .venv with a supported Python.')
    require((ROOT / '.venv/bin/python').is_file() and
            Path(sys.prefix).resolve() == (ROOT / '.venv').resolve(),
            'create the runtime: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt')
    return platform.python_version()


def dependencies():
    for line in (ROOT / 'requirements.txt').read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        name, version = line.strip().split('==')
        try:
            installed = importlib.metadata.version(name)
            require(installed == version, '{} must be {} (installed {})'.format(name, version, installed))
            importlib.import_module({'Pillow': 'PIL.Image', 'numpy': 'numpy'}.get(name, name))
        except Exception:
            raise RuntimeError('install the pinned packages: .venv/bin/pip install -r requirements.txt') from None
    importlib.import_module('rename')
    return 'pinned packages and application imports work'


def species_data():
    from species import known_species
    rows = json.loads((ROOT / 'data/species.json').read_text())
    require(len(rows) == 1025 and len({row['id'] for row in rows}) == 1025,
            'restore data/species.json (expected 1,025 unique species)')
    require(all(isinstance(row['name'], str) and row['name'] and
                isinstance(row['gender_rate'], int) and -1 <= row['gender_rate'] <= 8 for row in rows),
            'restore valid species names and gender rates in data/species.json')
    require(known_species('Pikachu') is not None, 'restore the bundled English species catalogue')
    return '1,025 species loaded'


def server_asset():
    from tools.scrcpy_unicode import SERVER_PATH, SERVER_SHA256
    require(hashlib.sha256(SERVER_PATH.read_bytes()).hexdigest() == SERVER_SHA256,
            'restore vendor/scrcpy/scrcpy-server-v4.0 from the pinned release in PROVENANCE.md')
    return 'scrcpy 4.0 checksum verified (no desktop scrcpy install needed)'


def writable_logs():
    path = ROOT / 'runs'
    require(not path.exists() or path.is_dir(), 'runs must be a directory')
    # Probe the actual filesystem and remove our temporary file on exit.
    with tempfile.TemporaryFile(dir=path if path.exists() else ROOT) as stream:
        stream.write(b'doctor')
        stream.flush()
    return 'run logs can be created'


def ocr_image(path):
    result = json.loads(command([str(ROOT / 'tools/ocr'), str(path)]))
    require(isinstance(result.get('entries'), list), 'OCR returned invalid JSON; rebuild tools/ocr')
    return result


def ocr_probe():
    require(platform.system() == 'Darwin', 'Apple Vision OCR requires macOS')
    require(os.access(ROOT / 'tools/ocr', os.X_OK), 'build the OCR helper: ' + BUILD_OCR)
    from PIL import Image, ImageDraw, ImageFont
    from screen_ocr import validate_result
    from vision_worker import VisionWorker
    with tempfile.TemporaryDirectory(prefix='pokemon-doctor-') as directory:
        path = Path(directory) / 'probe.png'
        image = Image.new('RGB', (800, 200), 'white')
        ImageDraw.Draw(image).text((30, 50), 'POKEMON DOCTOR 123', fill='black',
                                  font=ImageFont.load_default(size=48))
        image.save(path)
        worker = VisionWorker()
        try:
            worker_result = validate_result(worker.recognize(path.read_bytes()))
            result = ocr_image(path)
        except Exception:
            raise RuntimeError('OCR execution failed or timed out; try a normal macOS terminal; '
                               'if it persists rebuild: ' + BUILD_OCR) from None
        finally:
            worker.close()
    require(all(any('123' in row['text'] for row in response['entries'])
                for response in (result, worker_result)),
            'OCR could not read the probe; run in a normal macOS terminal or rebuild: ' + BUILD_OCR)
    return 'Apple Vision worker and CLI recognized a generated image'


def selected_device(serial):
    rows = command(['adb', 'devices', '-l']).splitlines()
    devices = {}
    for row in rows:
        if row.startswith(('List of devices attached', '*')) or not row.strip():
            continue
        fields = row.split()
        if len(fields) >= 2:
            devices[fields[0]] = fields[1]
    if serial is None:
        require(bool(devices), 'connect a phone, enable USB debugging, and authorize this computer')
        require(len(devices) == 1, 'multiple devices; use make doctor ARGS="--serial SERIAL" and the same serial for make run')
        serial = next(iter(devices))
    require(serial in devices, 'selected device is absent; check adb devices -l')
    require(devices[serial] == 'device', 'device is {}; unlock, authorize USB debugging, and reconnect'.format(devices[serial]))
    return serial


def phone_checks(doctor, serial, ocr_ready):
    def adb(*args, binary=False):
        return command(['adb', '-s', serial, *args], binary=binary)

    def foreground():
        from rename import pokemon_foreground
        activity = adb('shell', 'dumpsys', 'activity', 'activities')
        require(pokemon_foreground(activity),
                'unlock the phone and open a Pokémon detail screen in Pokémon GO')
        return 'Pokémon GO is foreground'

    def screenshot():
        from PIL import Image
        from rename import SIZE, Screen
        from screen_ocr import read_screen
        png = adb('exec-out', 'screencap', '-p', binary=True)
        image = Image.open(io.BytesIO(png)).convert('RGB')
        require(image.size == SIZE, 'expected {} x {} portrait; got {} x {}; restore calibrated display settings'.format(*SIZE, *image.size))
        if ocr_ready:
            with tempfile.TemporaryDirectory(prefix='pokemon-doctor-') as directory:
                path = Path(directory) / 'screen.png'
                path.write_bytes(png)
                result = read_screen(path)
            try:
                screen = Screen(image, result['entries'])
                screen.detail()
            except RuntimeError:
                raise RuntimeError('open the English Pokémon detail screen at the top, with no menu/dialog') from None
            return '1080 x 2404 screenshot captured; detail screen recognized'
        doctor.warn('Phone detail-screen recognition skipped because local OCR failed')
        return '1080 x 2404 screenshot captured'

    doctor.check('Foreground app', foreground)
    doctor.check('Screenshot and starting screen', screenshot)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', help='device to check (use the same serial for make run)')
    parser.add_argument('--local', action='store_true', help='check local setup only, without ADB/device probes')
    args = parser.parse_args(argv)
    if args.serial is not None and (not args.serial or args.serial.startswith('-')):
        parser.error('serial must be nonempty and must not start with -')
    doctor = Doctor()
    doctor.check('Python virtual environment', python_environment)
    packages_ready = doctor.check('Python dependencies', dependencies)
    doctor.check('Species catalogue', species_data)
    doctor.check('Vendored control server', server_asset)
    doctor.check('Log directory', writable_logs)
    doctor.check('Stop marker', lambda: require(not (ROOT / 'STOP').exists(),
                 'STOP exists; remove it when ready to start: rm -f STOP'))
    ocr_ready = doctor.check('Local OCR', ocr_probe)
    if args.local:
        doctor.warn('Local-only check: connected-phone readiness was not tested')
    elif doctor.check('ADB', lambda: require(shutil.which('adb') is not None,
                      'install Android platform-tools and put adb on PATH')):
        selected = []
        if doctor.check('Authorized device', lambda: selected.append(selected_device(args.serial))):
            if packages_ready:
                phone_checks(doctor, selected[0], ocr_ready)
            else:
                doctor.warn('Screenshot/app checks skipped until Python dependencies are repaired')
    doctor.warn('Control/paste, appraisal transitions, game connectivity and display scaling still need a supervised run; no UI input was sent')
    print('\nDoctor: {} failure(s), {} warning(s).'.format(doctor.failures, doctor.warnings))
    return 1 if doctor.failures else 0


if __name__ == '__main__':
    sys.exit(main())
