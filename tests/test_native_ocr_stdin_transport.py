"""Large synthetic bytes and CPython stubs only: no PDF/image/model/OCR calls."""
import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import time

import pytest

import document_processing
import pdf_ocr


PAYLOAD = (b'OWNED-not-an-image-0123456789'*170000)[:4_338_994]
READER = ('import hashlib,json,sys,time;time.sleep(.35);'
          'data=sys.stdin.buffer.read();'
          'print(json.dumps({"bytes":len(data),"sha256":hashlib.sha256(data).hexdigest()}))')


def _args(code):
    return [sys.executable, '-I', '-S', '-c', code]


@pytest.fixture
def owned_children(monkeypatch):
    real_spawn, children = subprocess.Popen, []
    def spawn(*args, **kwargs):
        child = real_spawn(*args, **kwargs)
        children.append(child)
        return child
    monkeypatch.setattr(pdf_ocr.subprocess, 'Popen', spawn)
    yield children
    for child in children:
        if child.poll() is None:
            with contextlib.suppress(ProcessLookupError): os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=5)
        assert child.returncode is not None
        with pytest.raises(ProcessLookupError): os.killpg(child.pid, 0)
        if child.stdin is not None:
            assert child.stdin.closed


def test_large_slow_reader_receives_every_byte_after_partial_writes_and_backpressure(tmp_path, monkeypatch, owned_children):
    assert len(PAYLOAD) == 4_338_994
    write = os.write
    sends = []
    def partial(descriptor, data):
        sends.append(len(data))
        if len(sends) == 2:
            raise BlockingIOError()
        return write(descriptor, data[:8192])
    monkeypatch.setattr(pdf_ocr.os, 'write', partial)
    output = tmp_path/'OWNED.json'
    pdf_ocr._limited_run(_args(READER), input_bytes=PAYLOAD, stdout_path=output, seconds=2)
    assert json.loads(output.read_bytes()) == dict(bytes=len(PAYLOAD), sha256=hashlib.sha256(PAYLOAD).hexdigest())
    assert len(sends) > 2 and max(sends) <= 65536


def test_old_timeout_retry_loses_large_stdin_continuation_under_the_same_two_second_cap(tmp_path, owned_children):
    """Retained causal negative: the old retry idiom never sends beyond one pipe."""
    output = tmp_path/'OWNED_OLD.json'
    with output.open('xb') as target:
        child = subprocess.Popen([sys.executable, '-I', '-S', '-c', pdf_ocr._LIMITED_EXEC,
            str(os.getpid()), '2', str(pdf_ocr.MAX_PAGE_OUTPUT_BYTES), *_args(READER)],
            stdin=subprocess.PIPE, stdout=target, stderr=subprocess.DEVNULL,
            env={'PATH': os.defpath, 'LANG': 'C.UTF-8'}, start_new_session=True, close_fds=True)
        until, pending, offsets = time.monotonic()+2, PAYLOAD, []
        try:
            while time.monotonic() < until:
                try:
                    child.communicate(input=pending, timeout=min(.1, until-time.monotonic()))
                    pytest.fail('Legacy continuation unexpectedly completed; recheck causal precondition')
                except subprocess.TimeoutExpired:
                    offsets.append(child._input_offset)
                    pending = None
            assert offsets and 0 < offsets[0] < len(PAYLOAD) and set(offsets) == {offsets[0]}
            assert child.poll() is None and not child.stdin.closed
        finally:
            with contextlib.suppress(ProcessLookupError): os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=5)
            child.stdin.close()
    assert output.read_bytes() == b''


def test_nonreading_child_backpressure_stops_at_the_original_deadline(owned_children):
    started = time.monotonic()
    with pytest.raises(pdf_ocr.BoundExceeded, match='Время'):
        pdf_ocr._limited_run(_args('import time;time.sleep(5)'), input_bytes=PAYLOAD, seconds=.25)
    assert time.monotonic()-started < 2


def test_cancellation_before_all_input_bytes_kills_and_reaps_the_owned_group(monkeypatch, owned_children):
    write, delivered = os.write, []
    def counted(descriptor, data):
        count = write(descriptor, data)
        delivered.append(count)
        return count
    monkeypatch.setattr(pdf_ocr.os, 'write', counted)
    with document_processing.operation(current=lambda: not delivered):
        with pytest.raises(document_processing.Cancelled):
            pdf_ocr._limited_run(_args('import time;time.sleep(5)'), input_bytes=PAYLOAD, seconds=2)
    assert 0 < sum(delivered) < len(PAYLOAD)


@pytest.mark.parametrize('code', [0, 7])
def test_early_exit_cannot_report_success_for_an_unsent_input_tail(owned_children, code):
    with pytest.raises(pdf_ocr.BoundExceeded):
        pdf_ocr._limited_run(_args('import sys;sys.exit('+str(code)+')'), input_bytes=PAYLOAD, seconds=2)


@pytest.mark.parametrize('data', [b'', None])
def test_empty_or_absent_input_delivers_eof_without_waiting_for_more_bytes(tmp_path, owned_children, data):
    output = tmp_path/'OWNED_EMPTY.json'
    pdf_ocr._limited_run(_args(READER), input_bytes=data, stdout_path=output, seconds=2)
    assert json.loads(output.read_bytes()) == dict(bytes=0, sha256=hashlib.sha256(b'').hexdigest())
