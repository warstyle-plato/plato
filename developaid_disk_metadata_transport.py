"""Bounded stdlib-only metadata RPC. The worker imports no application modules."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request

MAX_JSON = 2 * 1024 * 1024
MAX_REQUEST = 8192
MAX_SECONDS = 150
REQUEST_SECONDS = 20
CHILD_TTL = 155


class MetadataProblem(ValueError):
    def __init__(self):
        super().__init__('Metadata transport unavailable')


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise MetadataProblem()
        result[key] = value
    return result


def _json(raw):
    def invalid(_value):
        raise MetadataProblem()
    try:
        return json.loads(raw, object_pairs_hook=_pairs, parse_constant=invalid)
    except (ValueError, UnicodeError):
        raise MetadataProblem() from None


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def _allowed(url, limit):
    if not isinstance(url, str) or len(url) > MAX_REQUEST or type(limit) is not int or not 0 < limit <= MAX_JSON:
        raise MetadataProblem()
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != 'https' or parsed.netloc != 'cloud-api.yandex.net'
            or parsed.path != '/v1/disk/public/resources' or parsed.fragment):
        raise MetadataProblem()
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    if set(query) != {'public_key', 'path', 'limit', 'offset'} or any(len(values) != 1 for values in query.values()):
        raise MetadataProblem()
    source = urllib.parse.urlsplit(query['public_key'][0])
    if (source.scheme != 'https' or source.netloc != 'disk.yandex.ru'
            or not re.fullmatch(r'/d/[A-Za-z0-9_-]{5,160}', source.path) or source.query or source.fragment
            or query['limit'] != ['100'] or not query['offset'][0].isdigit()
            or int(query['offset'][0]) > 2000 or not query['path'][0].startswith('/')
            or len(query['path'][0]) > 1800 or '\x00' in query['path'][0]):
        raise MetadataProblem()


class MetadataRPC:
    """One clean network child per traversal, with parent-owned absolute bounds."""
    def __init__(self, current, *, seconds=MAX_SECONDS, request_seconds=REQUEST_SECONDS):
        self.current = current
        self.deadline = time.monotonic() + min(seconds, MAX_SECONDS)
        self.request_seconds = min(request_seconds, REQUEST_SECONDS)
        self.process, self.selector, self.sequence = None, None, 0

    def _spawn(self):
        # -I -S excludes Python startup hooks, site packages and PYTHON* env.
        # Only stdlib is imported by this script in the child. No source URI,
        # credentials, application state or inherited lock FD is passed in argv.
        return subprocess.Popen(
            [sys.executable, '-I', '-S', '-B', str(Path(__file__).resolve()), '--worker', str(os.getpid())],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}, close_fds=True,
            start_new_session=True,
        )

    def read(self, url, limit, *, download=False):
        self.current()
        if download:
            raise MetadataProblem()
        _allowed(url, limit)
        if time.monotonic() >= self.deadline:
            raise MetadataProblem()
        if self.process is None:
            self.process = self._spawn()
            os.set_blocking(self.process.stdout.fileno(), False)
            self.selector = selectors.DefaultSelector()
            self.selector.register(self.process.stdout, selectors.EVENT_READ)
        self.sequence += 1
        request = _encoded({'id': self.sequence, 'url': url, 'limit': limit}) + b'\n'
        if len(request) > MAX_REQUEST or self.process.poll() is not None:
            raise MetadataProblem()
        deadline = min(self.deadline, time.monotonic() + self.request_seconds)
        self.current()
        try:
            self.process.stdin.write(request)
            self.process.stdin.flush()
            raw = bytearray()
            while True:
                self.current()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MetadataProblem()
                if not self.selector.select(min(.05, remaining)):
                    if self.process.poll() is not None:
                        raise MetadataProblem()
                    continue
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    raise MetadataProblem()
                raw.extend(chunk)
                if len(raw) > MAX_JSON:
                    raise MetadataProblem()
                if b'\n' not in raw:
                    continue
                if not raw.endswith(b'\n') or raw.count(b'\n') != 1:
                    raise MetadataProblem()
                answer = _json(raw)
                if (not isinstance(answer, dict) or set(answer) != {'id', 'ok', 'value'}
                        or type(answer['id']) is not int or answer['id'] != self.sequence
                        or answer['ok'] is not True or not isinstance(answer['value'], dict)):
                    raise MetadataProblem()
                self.current()
                if time.monotonic() >= deadline:
                    raise MetadataProblem()
                return _encoded(answer['value'])
        except (OSError, UnicodeError):
            raise MetadataProblem() from None

    def close(self):
        process, self.process = self.process, None
        if self.selector is not None:
            self.selector.close(); self.selector = None
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=1)
            else:
                process.wait(timeout=1)
            for handle in (process.stdin, process.stdout):
                if handle is not None:
                    try:
                        handle.close()
                    except OSError:
                        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def _parent_lifetime(parent_pid):
    # Native core is Linux. Fail closed if parent-death protection cannot be
    # installed; an independent alarm is a second bounded-lifetime defense.
    signal.signal(signal.SIGALRM, lambda *_args: os._exit(124))
    signal.alarm(CHILD_TTL)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent_pid:
        raise MetadataProblem()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


def _worker(parent_pid, *, opener=None):
    _parent_lifetime(parent_pid)
    opener = opener or urllib.request.build_opener(_NoRedirect())
    sequence = 0
    while True:
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if not raw:
            return
        if len(raw) > MAX_REQUEST or not raw.endswith(b'\n'):
            return
        try:
            request = _json(raw)
            if (not isinstance(request, dict) or set(request) != {'id', 'url', 'limit'}
                    or type(request['id']) is not int or request['id'] != sequence + 1 or sequence >= 400):
                return
            sequence += 1
            _allowed(request['url'], request['limit'])
            query = urllib.request.Request(request['url'], headers={
                'Accept': 'application/json', 'User-Agent': 'DevelopAid-Weekly-Metadata/1'})
            with opener.open(query, timeout=REQUEST_SECONDS) as response:
                size = response.headers.get('Content-Length')
                if size and (not size.isdecimal() or int(size) > request['limit']):
                    raise MetadataProblem()
                body = response.read(request['limit'] + 1)
            if len(body) > request['limit']:
                raise MetadataProblem()
            value = _json(body)
            if not isinstance(value, dict):
                raise MetadataProblem()
            answer = _encoded({'id': sequence, 'ok': True, 'value': value}) + b'\n'
            if len(answer) > MAX_JSON:
                raise MetadataProblem()
        except Exception:
            answer = _encoded({'id': sequence, 'ok': False, 'value': None}) + b'\n'
        sys.stdout.buffer.write(answer)
        sys.stdout.buffer.flush()
        if not _json(answer)['ok']:
            return


if __name__ == '__main__':
    try:
        if len(sys.argv) != 3 or sys.argv[1] != '--worker':
            raise MetadataProblem()
        _worker(int(sys.argv[2]))
    except Exception:
        sys.exit(1)
