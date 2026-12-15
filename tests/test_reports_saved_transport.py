"""Generated reports only; exercise actual native owner/ticket transport."""
import contextlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

import developaid_management_report_jobs as jobs
from developaid_reports_inputs import Manifest, Root
from developaid_reports_saved import Cache
from developaid_reports_saved_transport import Store


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        (self.source / 'input').write_text('A')
        self.calls = 0
        self.manifest = Manifest()
        def build(params):
            self.calls += 1
            return {'project': params['project'], 'date': params['date'], 'period': params['period'],
                    'value': (self.source / 'input').read_text(), 'sections': {'market': {'state': 'loading'}}}
        capture = lambda params: self.manifest.capture([Root('source', self.source)], {'producer': params['producer']})
        self.cache = Cache(self.root / 'saved', capture=capture, build=build, max_artifact=4096, max_bytes=16384)
        self.sources = types.SimpleNamespace(params=lambda value: {**value, 'namespace': 'generated', 'producer': 'a' * 64})
        self.native = jobs.Store(self.root / 'jobs')
        self.store = Store(self.native, self.cache, self.sources)
        self.stubs = patch.dict(sys.modules, {
            'developaid_contract_document_delivery': types.SimpleNamespace(PROFILE='generated-unrelated-document'),
            'developaid_contract_wire': types.SimpleNamespace(PROFILE='generated-unrelated-wire', FORMAT='generated-wire')})
        self.stubs.start()

    def tearDown(self):
        self.stubs.stop()
        self.tmp.cleanup()

    def request(self, owner='owner-A', date='2026-12-15'):
        result = self.store.start(owner, 'generated-executive',
            {'project': 'Generated', 'date': date, 'period': 'week'}, context={'generated': True})
        deadline = time.monotonic() + 5
        while result['pending'] and time.monotonic() < deadline:
            threading.Event().wait(.01)
            result = self.store.poll(result['ticket'], owner, 'generated-executive')
        self.assertFalse(result['pending'])
        return result

    def test_two_owners_share_calculation_but_not_tickets_or_full_payload_copies(self):
        first, second = self.request(), self.request('owner-B')
        self.assertEqual(self.calls, 1)
        self.assertNotEqual(first['ticket'], second['ticket'])
        self.assertEqual(first['value'], 'A')
        for owner, ticket in (('owner-B', first['ticket']), ('owner-A', second['ticket'])):
            with self.assertRaises(jobs.JobProblem) as error:
                self.store.poll(ticket, owner, 'generated-executive')
            self.assertEqual(error.exception.status, 404)
        for path in (self.root / 'jobs').glob('*.result'):
            payload = json.loads(path.read_text())
            self.assertEqual(set(payload), {'_saved_core', '_saved_params'})
            self.assertLess(path.stat().st_size, 8192)

    def test_old_ticket_does_not_retarget_after_source_change(self):
        before = self.request()
        (self.source / 'input').write_text('B')
        with self.assertRaises(jobs.JobProblem) as error:
            self.store.poll(before['ticket'], 'owner-A', 'generated-executive')
        self.assertEqual((error.exception.status, error.exception.code), (409, 'source_changed'))
        after = self.request()
        self.assertEqual(after['value'], 'B')
        self.assertEqual(self.calls, 2)

    def test_wrong_profile_ticket_and_client_selected_cache_fields_are_closed(self):
        before = self.request()
        for ticket, profile in ((before['ticket'], 'other-profile'), ('../outside', 'generated-executive')):
            with self.assertRaises(jobs.JobProblem):
                self.store.poll(ticket, 'owner-A', profile)
        with self.assertRaises(ValueError):
            self.store.start('owner-A', 'generated-executive', {'project': 'Generated', 'date': '2026-12-15',
                'period': 'week', 'namespace': '/client-selected'})

    def test_failed_job_context_is_source_checked_before_failure_is_reported(self):
        ticket = 'f' * 32
        with self.native._locked():
            self.native._save({'ticket': ticket, 'owner': 'owner-A', 'profile': 'generated-executive',
                'request': 'generated', 'created': time.time(), 'state': 'error',
                'context': {'generated': 'old-source'}, 'failure_code': 'source_changed'})
        def changed(context):
            self.assertEqual(context, {'generated': 'old-source'})
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        self.store.context_validator = changed
        with self.assertRaises(jobs.JobProblem) as error:
            self.store.poll(ticket, 'owner-A', 'generated-executive')
        self.assertEqual((error.exception.status, error.exception.code), (409, 'source_changed'))
        with self.assertRaises(jobs.JobProblem) as error:
            self.native.context(ticket, 'owner-B', 'generated-executive')
        self.assertEqual(error.exception.status, 404)

    def test_source_read_and_decode_are_outside_native_jobs_lock(self):
        self.request()
        local = threading.local()
        locked = self.native._locked
        @contextlib.contextmanager
        def observe_lock():
            with locked():
                local.depth = getattr(local, 'depth', 0) + 1
                try:
                    yield
                finally:
                    local.depth -= 1
        self.native._locked = observe_lock
        original = self.cache.capture
        checked = []
        def capture(params):
            self.assertEqual(getattr(local, 'depth', 0), 0)
            checked.append(True)
            return original(params)
        self.cache.capture = capture
        validations = []
        def validate(context):
            self.assertEqual(getattr(local, 'depth', 0), 0)
            validations.append(True)
        self.store.context_validator = validate
        result = self.request('owner-B')
        self.assertTrue(checked)
        self.assertGreaterEqual(len(validations), 2)
        self.assertEqual(result['value'], 'A')


if __name__ == '__main__':
    unittest.main()
