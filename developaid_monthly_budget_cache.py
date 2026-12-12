"""Bounded worker-local reuse of the pure native budget parser.

Only parsed JSON DTOs are retained, never workbook bytes or source selections.
Callers still read and validate their current source before calling the parser.
"""
from __future__ import annotations

from collections import OrderedDict
import functools
import hashlib
import json
import math
import threading

MAX_ENTRIES = 32
MAX_BYTES = 8 * 1024 * 1024


def _json_dto(value):
    """JSON must preserve types; unsupported/nonfinite results stay uncached."""
    if value is None or type(value) in (str, bool, int):
        return True
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is list:
        return all(_json_dto(item) for item in value)
    if type(value) is dict:
        return all(type(key) is str and _json_dto(item) for key, item in value.items())
    return False


def cached(parser):
    entries = OrderedDict()
    retained = 0
    lock = threading.RLock()

    @functools.wraps(parser)
    def read(data):
        nonlocal retained
        # A caller's mutable buffer cannot establish an immutable content key.
        if type(data) is not bytes:
            return parser(data)
        digest = hashlib.sha256(data).digest()
        # Serialize cache misses too: two snapshot threads must not parse the
        # same workbook twice or multiply the parser's peak working memory.
        with lock:
            payload = entries.get(digest)
            if payload is not None:
                entries.move_to_end(digest)
                return json.loads(payload)
            result = parser(data)
            try:
                if not _json_dto(result):
                    return result
                payload = json.dumps(result, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')).encode('utf-8')
            except (TypeError, ValueError, OverflowError, RecursionError):
                return result
            if len(payload) <= MAX_BYTES and MAX_ENTRIES > 0:
                while entries and (len(entries) >= MAX_ENTRIES or retained + len(payload) > MAX_BYTES):
                    _, evicted = entries.popitem(last=False)
                    retained -= len(evicted)
                entries[digest] = payload
                retained += len(payload)
            return result

    def clear():
        nonlocal retained
        with lock:
            entries.clear()
            retained = 0

    read.cache_clear = clear
    return read
