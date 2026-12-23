"""Actual executive routes and private ACL/jobs; only generated Source stubs.

No engine/main, business calculations, provider, Original/Reader or real inputs
are imported. Source collaborators return declared generated DTOs.
"""
import concurrent.futures
import contextlib
import contextvars
import hashlib
import importlib.util
import json
import datetime as dt
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from fastapi import FastAPI, APIRouter, Request
from fastapi.testclient import TestClient

import developaid_management_report_jobs as jobs
import developaid_reports_access as access
import developaid_reports_cache_events as events


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.monitor_root = self.root / 'monitor'
        self.monitor_root.mkdir()
        self.aliases = self.monitor_root / '.aliases.json'
        self.aliases.write_text('{}')
        self.roots = {}
        for name in ('Generated', 'Other'):
            root = self.monitor_root / name.lower()
            (root / 'baseline').mkdir(parents=True)
            (root / 'baseline' / 'finance.xlsx').write_bytes(b'generated workbook ' + name.encode())
            self.roots[name] = root
        self.resolve_root = lambda project: self.roots[next(name for name in self.roots if name.casefold() == project.casefold())]
        self.market_root = self.root / 'market'
        self.market_root.mkdir()
        self.env = patch.dict(os.environ, {'DEVELOPAID_REPORTS_DIR': str(self.root / 'reports')})
        self.env.start()
        self.calls = 0
        self.finance_failure = False
        self.provider_calls = 0
        self.provider_source_date = '2026-11-30'
        self.provider_release = threading.Event()
        self.provider_release.set()
        pinned_project = contextvars.ContextVar('generated_native_namespace', default=None)
        @contextlib.contextmanager
        def namespace(project):
            current = pinned_project.get()
            if current is not None and current != project:
                raise ValueError('generated native display/slug scope mismatch')
            token = pinned_project.set(project)
            try:
                yield
            finally:
                pinned_project.reset(token)
        def context(project):
            with namespace(project):
                return {'namespace': self.resolve_root(project).name,
                        'generation': hashlib.sha256(self.aliases.read_bytes()).hexdigest()}
        def validate(value):
            with namespace(value['namespace']):
                if value['generation'] != hashlib.sha256(self.aliases.read_bytes()).hexdigest():
                    raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        def source_pin(project):
            return {'source_sha256': hashlib.sha256((self.resolve_root(project) / 'baseline' / 'finance.xlsx').read_bytes()).hexdigest(),
                    'metadata_sha256': hashlib.sha256(self.aliases.read_bytes()).hexdigest()}
        def build(project, period, date, **kwargs):
            self.calls += 1
            return {'project': project, 'kind': period, 'end': date, 'built': {'at': '2026-12-15T10:00:00+03:00'}}
        def finance_snapshot(*args, **kwargs):
            if self.finance_failure:
                raise RuntimeError('generated transient workbook failure')
            return {'state': 'ok', 'html': '<p>Generated finance</p>'}
        def provider(project, **kwargs):
            self.provider_calls += 1
            if not self.provider_release.wait(5):
                raise RuntimeError('generated provider rendezvous')
            return {'subject': {'project_id': 1, 'project_name': project},
                    'city': {'observed_at': self.provider_source_date}}
        self.provider = provider
        self.stubs = {
            'developaid_management_report': types.SimpleNamespace(build=build, sales_link=lambda project: None),
            'developaid_monitor': types.SimpleNamespace(_SNAPSHOT_DIR=self.monitor_root,
                _resolved_slug=lambda project: self.resolve_root(project).name),
            'developaid_contract_identity_store': types.SimpleNamespace(namespace=namespace,
                project_root=self.resolve_root, assert_namespace=lambda project: None),
            'developaid_monitor_ledgers': types.SimpleNamespace(snapshot_job_context=context, validate_snapshot_job_context=validate),
            'developaid_legal_cases': types.SimpleNamespace(ensure_seed=lambda project: None,
                _seed_file=lambda: self.root / 'absent-legal-seed.json'),
            'developaid_reports_finance': types.SimpleNamespace(source_pin=source_pin, snapshot=finance_snapshot,
                missing=lambda reason: {'state': 'missing', 'html': '<p>Generated finance unavailable</p>'},
                file_for_result=lambda result: b'generated owned workbook bytes'),
            'developaid_reports_results': types.SimpleNamespace(sections=lambda report: {
                key: {'state': 'ok', 'html': '<p>Generated ' + key + '</p>'} for key in ('report', 'gpr', 'budget', 'sales')},
                market=lambda report: '<p>Generated market</p>'),
            'developaid_reports_commentary': types.SimpleNamespace(native_findings=lambda report: [], install=lambda *args: None),
            'market_search': types.SimpleNamespace(sales_store=types.SimpleNamespace(default_dir=lambda: self.market_root),
                                                  cabinet=types.SimpleNamespace(SECTIONS=[('generated', '', '')])),
            'market_search.cabinet': types.SimpleNamespace(SECTIONS=[('generated', '', '')]),
            'developaid_contract_document_delivery': types.SimpleNamespace(PROFILE='generated-other-document'),
            'developaid_contract_wire': types.SimpleNamespace(PROFILE='generated-other-wire', FORMAT='generated-wire'),
        }
        self.modules = patch.dict(sys.modules, self.stubs)
        self.modules.start()
        path = Path(__file__).resolve().parents[1] / 'developaid_reports_executive.py'
        spec = importlib.util.spec_from_file_location('generated_saved_executive', path)
        self.executive = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.executive)
        self.executive.today = lambda: '2026-12-15'
        self.core = types.SimpleNamespace(VERSION='generated', COMMIT='a' * 40,
            _monitor_report_projects=lambda: {'projects': [{'project': name} for name in self.roots]},
            profile_read=lambda chat: {'name': 'Generated viewer'})
        self.app = FastAPI()
        self.app.state.market_discovery_service = types.SimpleNamespace(build_report=provider)
        self.executive.install(self.app, self.core)
        self.client = self.viewer(101)

    def viewer(self, chat):
        access.set_account_permission(chat, True, by=999)
        cookie, _ = access.issue_session(chat)
        client = TestClient(self.app, base_url='https://testserver')
        client.cookies.set(access.COOKIE, cookie, path='/reports')
        return client

    def tearDown(self):
        self.provider_release.set()
        self.executive._MARKET_POOL.shutdown(wait=True)
        self.client.close()
        events.install(None)
        self.modules.stop()
        self.env.stop()
        self.tmp.cleanup()

    def ready(self, client=None, **value):
        client = client or self.client
        request = {'project': 'Generated', 'date': '2026-12-15', 'period': 'week', **value}
        response = client.post('/reports/api/snapshot', json=request)
        self.assertIn(response.status_code, (200, 202), response.text)
        data = response.json()
        deadline = time.monotonic() + 5
        while data['pending'] and time.monotonic() < deadline:
            threading.Event().wait(.01)
            response = client.post('/reports/api/result', json={'ticket': data['ticket']})
            self.assertIn(response.status_code, (200, 202), response.text)
            data = response.json()
        self.assertFalse(data['pending'])
        return data

    def test_recorded_source_failure_is_conflict_but_builder_and_owner_errors_keep_status(self):
        native = jobs.Store(self.root / 'recorded-failures')
        ticket, profile = 'c' * 32, 'generated-recorded-failure'
        owner = access.require(self.client.cookies.get(access.COOKIE))['owner']
        router = APIRouter(route_class=self.executive.PrivateRoute)
        @router.post('/reports/api/generated-recorded-failure')
        def result(request: Request):
            viewer = access.require(request.cookies.get(access.COOKIE, ''))
            return native.poll(ticket, viewer['owner'], profile)
        self.app.include_router(router)
        # A completed worker can persist its failure before the first consumer
        # poll. This deterministically covers that race without changing files
        # during the assertion or weakening the ordinary Source checks.
        for code, expected in (('source_changed', 409), ('builder_failed', 500)):
            with self.subTest(code=code):
                with native._locked():
                    native._save({'ticket': ticket, 'owner': owner, 'profile': profile,
                        'request': 'generated', 'created': time.time(), 'state': 'error',
                        'result_limit_bytes': jobs.MAX_EXTENDED_RESULT_BYTES,
                        'failure_code': code})
                    native._write(native._path(ticket, 'result'), b'{"html":"GENERATED_REJECTED_OUTPUT"}')
                response = self.client.post('/reports/api/generated-recorded-failure', json={})
                self.assertEqual(response.status_code, expected, response.text)
                self.assertEqual(response.json()['code'], code)
                self.assertNotIn('GENERATED_REJECTED_OUTPUT', response.text)
        other = self.viewer(102)
        try:
            response = other.post('/reports/api/generated-recorded-failure', json={})
            self.assertEqual(response.status_code, 404)
            self.assertNotIn('GENERATED_REJECTED_OUTPUT', response.text)
        finally:
            other.close()

    def test_cold_ready_hit_second_owner_and_finance_keep_normal_gates(self):
        first = self.ready()
        self.assertEqual(first['sections']['market']['state'], 'loading')
        self.assertEqual(self.provider_calls, 0)
        other = self.viewer(102)
        second = self.ready(other)
        self.assertEqual(self.calls, 1)
        self.assertNotEqual(first['ticket'], second['ticket'])
        self.assertEqual(other.post('/reports/api/result', json={'ticket': first['ticket']}).status_code, 404)
        self.assertEqual(self.client.post('/reports/api/finance/file', json={'ticket': first['ticket']}).status_code, 200)
        access.set_account_permission(101, False, by=999)
        self.assertEqual(self.client.post('/reports/api/result', json={'ticket': first['ticket']}).status_code, 401)
        self.assertEqual(self.client.post('/reports/api/finance/file', json={'ticket': first['ticket']}).status_code, 401)
        other.close()

    def test_missed_direct_write_invalidates_old_source_and_download(self):
        first = self.ready()
        (self.roots['Generated'] / 'baseline' / 'finance.xlsx').write_bytes(b'changed generated workbook')
        self.assertEqual(self.client.post('/reports/api/result', json={'ticket': first['ticket']}).status_code, 409)
        self.assertEqual(self.client.post('/reports/api/finance/file', json={'ticket': first['ticket']}).status_code, 409)
        self.ready()
        self.assertEqual(self.calls, 2)

    def test_transient_finance_failure_preserves_sections_but_retries_next_request(self):
        self.finance_failure = True
        first = self.ready()
        self.assertEqual(first['finance_model']['state'], 'missing')
        self.assertEqual(first['sections']['report']['state'], 'ok')
        self.finance_failure = False
        second = self.ready()
        self.assertEqual(second['finance_model']['state'], 'ok')
        self.assertEqual(self.calls, 2)
        self.ready()
        self.assertEqual(self.calls, 2)

    def test_lazy_market_is_owner_core_bound_and_does_not_rebuild_finance(self):
        self.provider_source_date = dt.date(2026, 11, 30)
        core = self.ready()
        response = self.client.post('/reports/api/market', json={'core_ticket': core['ticket']})
        self.assertIn(response.status_code, (200, 202), response.text)
        value = response.json()
        deadline = time.monotonic() + 5
        while value['pending'] and time.monotonic() < deadline:
            threading.Event().wait(.01)
            response = self.client.post('/reports/api/market/result', json={'ticket': value['ticket'], 'core_ticket': core['ticket']})
            self.assertIn(response.status_code, (200, 202), response.text)
            value = response.json()
        self.assertFalse(value['pending'])
        self.assertEqual(value['market']['source_as_of']['city'], '2026-11-30')
        self.assertNotIn('_core_binding', value)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.provider_calls, 1)
        other = self.viewer(102)
        self.assertEqual(other.post('/reports/api/market/result', json={'ticket': value['ticket'], 'core_ticket': core['ticket']}).status_code, 404)
        other_core = self.ready(project='Other')
        self.assertEqual(self.client.post('/reports/api/market/result', json={'ticket': value['ticket'], 'core_ticket': other_core['ticket']}).status_code, 409)
        other.close()

    def test_market_uses_latest_server_publication_on_refresh_and_rejects_old_job(self):
        base = self.app.state.market_discovery_service
        month = ['2026-10']
        calls = []
        def active():
            pinned = month[0]
            def provider(project, **kwargs):
                calls.append(pinned)
                return {'subject': {'project_id': 1, 'project_name': project}, 'city': {'observed_at': pinned}}
            return types.SimpleNamespace(build_report=provider, dynamics=types.SimpleNamespace(last_month=pinned))
        self.app.state.market_snapshot_reader = types.SimpleNamespace(
            base=base, imports=types.SimpleNamespace(current_month=lambda: month[0]), get=active)
        core = self.ready()
        def load():
            response = self.client.post('/reports/api/market', json={'core_ticket': core['ticket']})
            self.assertIn(response.status_code, (200, 202), response.text)
            value = response.json()
            deadline = time.monotonic() + 5
            while value['pending'] and time.monotonic() < deadline:
                threading.Event().wait(.01)
                response = self.client.post('/reports/api/market/result', json={'ticket': value['ticket'], 'core_ticket': core['ticket']})
                self.assertIn(response.status_code, (200, 202), response.text)
                value = response.json()
            self.assertFalse(value['pending'])
            return value
        october = load()
        self.assertEqual(october['market']['source_as_of']['pulse_month'], '2026-10')
        month[0] = '2026-11'
        stale = self.client.post('/reports/api/market/result', json={'ticket': october['ticket'], 'core_ticket': core['ticket']})
        self.assertEqual(stale.status_code, 409)
        november = load()
        self.assertEqual(november['market']['source_as_of']['pulse_month'], '2026-11')
        self.assertEqual(calls, ['2026-10', '2026-11'])
        self.assertEqual(self.provider_calls, 0)  # bundled base never used
        self.assertEqual(self.calls, 1)  # refresh market, not whole finance/GPR

    def test_private_api_rejects_origin_and_client_paths(self):
        self.assertEqual(self.client.post('/reports/api/snapshot', json={'project': 'Generated', 'date': '2026-12-15',
            'period': 'week', 'artifact': '/private/path'}).status_code, 422)
        self.assertEqual(self.client.post('/reports/api/snapshot', headers={'Origin': 'https://foreign.invalid'},
            json={'project': 'Generated', 'date': '2026-12-15', 'period': 'week'}).status_code, 403)

    def test_source_event_fences_legacy_cache_without_automatic_rebuild(self):
        before = {str(path.relative_to(self.monitor_root)): path.read_bytes()
                  for path in self.monitor_root.rglob('*') if path.is_file()}
        events.notify_source_changed('generated')
        events.notify_source_changed(None)
        index = self.root / 'reports' / 'saved-core' / 'index.json'
        data = json.loads(index.read_text()) if index.exists() else {}
        self.assertEqual(data.get('hot', {}), {})
        self.assertEqual(self.calls, 0)
        self.assertEqual({str(path.relative_to(self.monitor_root)): path.read_bytes()
                          for path in self.monitor_root.rglob('*') if path.is_file()}, before)
        first = self.ready()
        self.assertEqual(self.calls, 1)
        (self.roots['Generated'] / 'baseline' / 'finance.xlsx').write_bytes(b'changed generated workbook')
        events.notify_source_changed('generated')
        data = json.loads(index.read_text())
        self.assertTrue(all(entry['state'] == 'error' for entry in data['hot'].values()))
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.client.post('/reports/api/result', json={'ticket': first['ticket']}).status_code, 409)
        self.ready()
        self.assertEqual(self.calls, 2)

    def test_corrupt_derived_index_does_not_prevent_app_install(self):
        directory = self.root / 'broken-reports' / 'saved-core'
        directory.mkdir(parents=True)
        (directory / 'index.json').write_text('generated corrupted derivative')
        with patch.dict(os.environ, {'DEVELOPAID_REPORTS_DIR': str(directory.parent)}):
            app = FastAPI()
            self.executive.install(app, self.core)
            self.assertTrue(app.state._reports_executive_installed)


if __name__ == '__main__':
    unittest.main()
