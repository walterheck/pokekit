#!/usr/bin/env python3
"""Local web interface to the Pixel tools. No device input on launch."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser

from app_history import CombinedVisits, read_run, recent_runs
from doctor import command, require, selected_device
from gift_log import BATCH_TOOLS, gift_progress
from gifts import Review
from nickname import make_nickname
from rename import ROOT, Runner, StopRun, parse_args
from run_lock import DeviceLock

WEB = ROOT / 'web'
FILES = {'/': ('index.html', 'text/html'), '/app.css': ('app.css', 'text/css'),
         '/app.js': ('app.js', 'text/javascript'), '/art.svg': ('art.svg', 'image/svg+xml'),
         '/icons.svg': ('icons.svg', 'image/svg+xml')}


def devices():
    result = []
    for line in command(['adb', 'devices', '-l']).splitlines():
        if line.startswith(('List of devices', '*')) or not line.strip():
            continue
        parts = line.split()
        if len(parts) >= 2:
            model = next((p[6:].replace('_', ' ') for p in parts if p.startswith('model:')), 'Android')
            result.append(dict(serial=parts[0], state=parts[1], model=model))
    return result


def device(data):
    serial = data.get('serial')
    require(isinstance(serial, str) and serial and not serial.startswith('-'),
            'Select an authorized phone first.')
    return selected_device(serial)


def rename_options(data, serial):
    preview = data.get('preview')
    limit = data.get('limit')
    verify = data.get('verify')
    continuous = data.get('continuous')
    require(type(preview) is bool and type(continuous) is bool and verify in ('visual', 'editor'),
            'Check the rename settings.')
    require('limit' in data and (limit is None or (type(limit) is int and 1 <= limit <= 10000)),
            'Choose a limit from 1 to 10,000 or turn off the limit.')
    require(preview or data.get('confirm') is True, 'Confirm saving nicknames first.')
    argv = ['--serial', serial, '--dry-run' if preview else '--apply', '--verify', verify]
    if limit is not None:
        argv.extend(['--limit', str(limit)])
    if continuous:
        argv.append('--continuous')
    args = parse_args(argv)[1]
    args.tool = 'rename'
    args.sticker = False
    return args


def gift_intent(data, *, batch=False):
    tool, sticker = data.get('tool'), data.get('sticker')
    allowed = BATCH_TOOLS if batch else ('open', 'send')
    require(tool in allowed and type(sticker) is bool and not (tool == 'open' and sticker),
            'Check the gift mode and sticker setting.')
    return tool, sticker


def gift_options(data):
    tool, sticker = gift_intent(data, batch=True)
    limit = data.get('limit')
    require('limit' in data and (limit is None or (type(limit) is int and 1 <= limit <= 1000)),
            'Choose a friend limit from 1 to 1,000 or turn off the limit.')
    require(data.get('confirm') is True, 'Confirm the gift batch first.')
    return argparse.Namespace(serial=device(data), tool=tool, sticker=sticker, limit=limit)


def gift_runner(args):
    from gift_batch import GiftBatch
    return GiftBatch(args)


class RunJob:
    """Run one tool under its device lock and publish only the progress fields."""

    def __init__(self, args):
        self.args = args
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.start = time.monotonic()
        renaming = args.tool == 'rename'
        self.visits = CombinedVisits(limit=50) if args.tool == 'combined' else None
        self.visit_log_id = None
        self.data = dict(id=secrets.token_hex(12), active=True, tool=args.tool, sticker=args.sticker,
                         preview=renaming and not args.apply, limit=args.limit,
                         continuous=renaming and args.continuous, verify=args.verify if renaming else None,
                         status='starting',
                         counts={}, pending=False, events=[])
        self.thread = threading.Thread(target=self.run, name=args.tool)

    def snapshot(self):
        with self.lock:
            return dict(self.data, stopping=self.cancel.is_set() and self.data['active'],
                        seconds=self.data.get('duration', int(time.monotonic() - self.start)))

    def observe(self, record):
        status = record['status']
        fields = ('time', 'status')
        if self.args.tool == 'rename':
            fields += ('old_name', 'new_name', 'ivs', 'verification')
        event = {k: record[k] for k in fields if k in record}
        if self.args.tool in BATCH_TOOLS:
            event.update(gift_progress(self.args.tool, record))
        with self.lock:
            if self.visits is not None:
                self.visits.observe(event)
                self.data['items'] = list(self.visits.items)
            if status in ('save_pending', 'gift_pending'):
                self.data['pending'] = True
            elif status == 'gift_limited' and 'reason' in event:
                self.data['pending'] = False
                action = event.get('action', self.args.tool)
                self.data['limits'] = [*self.data.get('limits', ()), action]
                if record.get('reason') == 'out_of_gifts':
                    self.data['out_of_gifts'] = True
            elif status in ('renamed', 'gift_verified', 'gift_unverified'):
                self.data['pending'] = False
            counts = dict(self.runner.counter)
            if status == 'proposed' and self.data['preview']:
                # The CLI increments this counter immediately after emitting the proposal.
                counts['previewed'] += 1
            self.data.update(status=status, counts=counts,
                             events=[event, *self.data['events'][:49]])
            if status in ('stopped', 'batch_complete', 'paused'):
                self.data['message'] = record.get('reason', '')
            else:
                self.data.pop('message', None)

    def run(self):
        try:
            with DeviceLock(ROOT / 'runs' / '.locks', self.args.serial):
                self.runner = Runner(self.args) if self.args.tool == 'rename' else gift_runner(self.args)
                if self.visits is not None:
                    self.visit_log_id = self.runner.run_dir.name
                self.runner.on_event = self.observe
                self.runner.cancelled = self.cancel
                with self.runner.log:
                    try:
                        self.runner.run()
                    except Exception as error:
                        reason = str(error) if isinstance(error, StopRun) else 'Device or tool error. Check setup before restarting.'
                        fields = dict(self.runner.counter)
                        if self.args.tool == 'rename':
                            fields['apply'] = self.args.apply
                        self.runner.event('stopped', reason=reason, **fields)
        except Exception as error:
            with self.lock:
                self.data.update(status='stopped', message=str(error) if isinstance(error, RuntimeError)
                                 else 'Could not start the run. Check the app setup.')
        finally:
            with self.lock:
                self.data.update(active=False, duration=int(time.monotonic() - self.start))


class App:
    def __init__(self):
        self.operation = threading.Lock()
        self.job = None
        self.review = None
        self.closing = threading.Event()

    @contextmanager
    def idle(self):
        require(self.operation.acquire(blocking=False), 'Another phone check is in progress.')
        try:
            require(not self.closing.is_set() and not (self.job and self.job.thread.is_alive()),
                    'Stop the active run first.')
            yield
        finally:
            self.operation.release()

    def close(self):
        self.closing.set()
        with self.operation:
            self.review = None
            if self.job:
                self.job.cancel.set()
                self.job.thread.join()

    def expire_review(self):
        if self.operation.acquire(blocking=False):
            try:
                if self.review and not self.review.valid():
                    self.review = None
            finally:
                self.operation.release()

    def state(self):
        job = self.job
        return dict(job=job.snapshot() if job else None, stop=(ROOT / 'STOP').exists())

    def start(self, data, *, gift=False):
        with self.idle():
            self.review = None
            require(not (ROOT / 'STOP').exists(), 'Remove the STOP file when you are ready.')
            args = gift_options(data) if gift else rename_options(data, device(data))
            require(not self.closing.is_set() and not (ROOT / 'STOP').exists(), 'The app is stopping.')
            job = RunJob(args)
            self.job = job
            job.thread.start()
            return job.snapshot()

    def stop(self, data):
        job = self.job
        require(job and job.data['id'] == data.get('id'), 'That run is no longer active.')
        job.cancel.set()
        return job.snapshot()

    def scan(self, data):
        with self.idle():
            self.review = None
            tool, sticker = gift_intent(data)
            review = Review.scan(device(data), tool, sticker)
            self.review = review
            return dict(token=review.token, action=review.card.action, image=review.card.thumbnail())

    def confirm(self, data):
        with self.idle():
            review, self.review = self.review, None
            require(review and review.valid() and data.get('token') == review.token
                    and data.get('confirm') is True and data.get('action') == review.card.action
                    and data.get('sticker') is review.sticker and data.get('tool') == review.tool,
                    'This preview is no longer valid. Scan the postcard again.')
            require(device(data) == review.serial, 'Device changed. Scan the postcard again.')
            return dict(outcome=review.apply(self.closing))

    def discard(self, data):
        with self.idle():
            if self.review and data.get('token') == self.review.token:
                self.review = None
        return {}

    def check(self, data):
        with self.idle():
            self.review = None
            args = ['--serial', device(data)] if data.get('serial') else ['--local']
            result = subprocess.run([sys.executable, str(ROOT / 'doctor.py'), *args],
                                    capture_output=True, text=True, timeout=100)
            rows = []
            for line in result.stdout.splitlines():
                match = re.fullmatch(r'\[(PASS|FAIL|WARN)\] (.*)', line)
                if match:
                    rows.append(dict(status=match[1], text=match[2]))
            require(rows, 'Setup check failed. Run make doctor from the project directory.')
            return dict(ok=result.returncode == 0, checks=rows)

    def history_status(self, run):
        # A combined visit can be between actions or waiting for confirmation.
        # Only the running job can distinguish that from an interrupted log.
        job = self.job
        if job and job.visit_log_id == run['id'] and job.thread.is_alive():
            run['status'] = 'active'
        return run

    def api(self, path, data):
        if path == '/api/state':
            return self.state()
        if path == '/api/devices':
            return devices()
        if path == '/api/history':
            return [self.history_status(run) for run in recent_runs(ROOT / 'runs', limit=100)]
        if path == '/api/history/friends':
            run = read_run(ROOT / 'runs', data.get('id'), all_friends=True)
            require(run and run['tool'] in BATCH_TOOLS, 'This gift log is unavailable.')
            return self.history_status(run)
        if path == '/api/examples':
            rows = [('Eevee', '♀', 15, 14, 15), ('Dragonite', '♂', 15, 15, 15),
                    ('Magnemite', None, 12, 14, 10), ('Bulbasaur', '♂', 14, 12, 15),
                    ('Fletchinder', '♀', 13, 14, 12), ('Gengar', '♀', 15, 10, 15)]
            return [dict(name=name, after=make_nickname(name, sex, *ivs), ivs=ivs)
                    for name, sex, *ivs in rows]
        routes = {'/api/rename': self.start, '/api/stop': self.stop, '/api/check': self.check,
                  '/api/gift/batch': lambda request: self.start(request, gift=True),
                  '/api/gift/scan': self.scan, '/api/gift/confirm': self.confirm,
                  '/api/gift/discard': self.discard}
        require(path in routes, 'Unknown action.')
        return routes[path](data)


class Handler(BaseHTTPRequestHandler):
    """Fixed static files only. Require a same-origin JSON POST for all private data."""
    def log_message(self, *args):
        pass

    timeout = 10

    def valid_host(self):
        return self.headers.get_all('Host') == [self.server.host]

    def respond(self, code, body, mime='application/json'):
        if mime == 'application/json':
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-PokeKit', '1')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.valid_host() or self.path not in FILES:
            return self.respond(404, {})
        name, mime = FILES[self.path]
        self.respond(200, (WEB / name).read_bytes(), mime)

    def do_POST(self):
        if (not self.valid_host() or self.headers.get_all('Origin') != ['http://' + self.server.host]
                or self.headers.get_content_type() != 'application/json'
                or self.headers.get('X-PokeKit') != '1'):
            return self.respond(403, dict(error='Use the local app to perform this action.'))
        try:
            length = int(self.headers.get('Content-Length', '-1'))
            require(0 < length <= 4096, 'Invalid request size.')
            data = json.loads(self.rfile.read(length))
            require(isinstance(data, dict), 'Expected a JSON object.')
            result = self.server.app.api(self.path, data)
        except RuntimeError as error:
            return self.respond(400, dict(error=str(error)))
        except (ValueError, RecursionError, OSError, subprocess.SubprocessError):
            return self.respond(400, dict(error='Could not complete the request. Check the phone and local setup.'))
        self.respond(200, result)


class Server(ThreadingHTTPServer):
    def __init__(self, port):
        super().__init__(('127.0.0.1', port), Handler)
        self.host = f'127.0.0.1:{self.server_port}'
        self.app = App()

    def service_actions(self):
        # Also expire screenshots after the user closes the browser tab.
        self.app.expire_review()


def already_running(port):
    connection = HTTPConnection('127.0.0.1', port, timeout=1)
    try:
        connection.request('GET', '/')
        return connection.getresponse().getheader('X-PokeKit') == '1'
    except (OSError, HTTPException):
        return False
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', default=8765, type=int)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    try:
        http = Server(args.port)
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        if not already_running(args.port):
            parser.error('Port is busy. Choose a different port with --port NUMBER.')
        url = f'http://127.0.0.1:{args.port}/'
        print(f'PokéKit is already running at {url}')
        if not args.no_browser:
            webbrowser.open(url)
        return
    with http:
        url = f'http://{http.host}/'
        print(f'PokéKit is running at {url}  •  Ctrl+C to stop', flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            http.app.close()


if __name__ == '__main__':
    main()
