"""Generated inputs only: persistence, complete freshness and kernel leases."""
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from developaid_reports_inputs import DERIVED_PROJECT_PATHS, Ineligible, Manifest, Root
from developaid_reports_saved import Cache, SavedProblem, Uncacheable


def params(project='Generated', date='2026-12-15'):
    return {'project': project, 'namespace': '/generated/' + project, 'date': date,
            'period': 'week', 'producer': 'test:' + 'a' * 40}


def fixture_cache(root, *, started=None, proceed=None, changed_again=None, clock=time.time,
                  max_bytes=1024 * 1024, max_artifact=4096):
    root = Path(root)
    manifest = Manifest()
    source = root / 'source'
    def capture(request):
        return manifest.capture([Root('project', source)], {'producer': request['producer']})
    def build(request):
        with (root / 'builds').open('a') as handle:
            handle.write('build\n')
        if started:
            started.set()
        if proceed:
            if not proceed.wait(5):
                raise RuntimeError('generated test rendezvous')
        value = (source / 'value').read_text()
        if changed_again is not None:
            changed_again(value)
        return {'project': request['project'], 'date': request['date'],
                'built_at': 'original-generated-time', 'value': value}
    return Cache(root / 'cache', capture=capture, build=build, clock=clock,
                 max_bytes=max_bytes, max_artifact=max_artifact)


def process_request(root, output):
    try:
        store = fixture_cache(root)
        value = store.wait(params())
        output.put(store.read(value['_saved_core'], params=params())['value'])
    except Exception as exc:
        output.put(type(exc).__name__)


class InputsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / 'project'
        self.project.mkdir()
        self.manifest = Manifest()

    def tearDown(self):
        self.tmp.cleanup()

    def capture(self):
        return self.manifest.capture([Root('project', self.project,
                                          exclusions=DERIVED_PROJECT_PATHS)], {'commit': 'a' * 40})

    def test_every_local_authority_family_changes_digest(self):
        for family in ('baseline', 'schedule', 'budget', 'sales', 'credit', 'daily',
                       'legal', 'notes', 'photos', 'cumulative', 'finance_allocations',
                       'contracts', 'funding', 'finance_history'):
            with self.subTest(family=family):
                path = self.project / family / 'input'
                path.parent.mkdir(exist_ok=True)
                before = self.capture()
                path.write_bytes(b'first')
                self.assertNotEqual(before.digest, self.capture().digest)
                before = self.capture()
                path.write_bytes(b'later')
                self.assertNotEqual(before.digest, self.capture().digest)
        before = self.capture()
        (self.project / 'legal' / '.seeded').touch()
        self.assertNotEqual(before.digest, self.capture().digest)

    def test_same_size_preserved_mtime_and_aba_have_mutation_stamp(self):
        path = self.project / 'source'
        path.write_bytes(b'AAAA')
        before = self.capture()
        info = path.stat()
        path.write_bytes(b'BBBB')
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        middle = self.capture()
        self.assertNotEqual(before.digest, middle.digest)
        path.write_bytes(b'AAAA')
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        after = self.capture()
        # Native original-source qualification treats inode/ctime as semantic.
        self.assertNotEqual(before.digest, after.digest)
        self.assertNotEqual(before.stamp, after.stamp)

    def test_same_bytes_new_workbook_date_is_a_semantic_change(self):
        path = self.project / 'baseline' / 'finance.xlsx'
        path.parent.mkdir()
        path.write_bytes(b'generated same workbook')
        os.utime(path, (1704067200, 1704067200))
        before = self.capture()
        os.utime(path, (1704153600, 1704153600))
        self.assertNotEqual(before.digest, self.capture().digest)

    def test_empty_directory_width_and_depth_are_bounded(self):
        for index in range(7):
            (self.project / str(index)).mkdir()
        with self.assertRaises(Ineligible):
            Manifest(max_files=2).capture([Root('source', self.project)], {})

    def test_failed_overbound_captures_do_not_grow_digest_memo(self):
        manifest = Manifest(max_files=1)
        for index in range(6):
            root = self.root / ('overbound-' + str(index))
            root.mkdir()
            (root / 'a').write_text('a')
            (root / 'b').write_text('b')
            with self.assertRaises(Ineligible):
                manifest.capture([Root('source', root)], {})
            self.assertLessEqual(len(manifest._memo), 2)

    def test_exact_derived_paths_are_excluded_but_originals_are_not(self):
        for relative in DERIVED_PROJECT_PATHS:
            (self.project / relative).mkdir(parents=True)
        before = self.capture()
        for relative in DERIVED_PROJECT_PATHS:
            (self.project / relative / 'derived').write_bytes(b'generated cache')
        self.assertEqual(before, self.capture())
        (self.project / 'cumulative' / 'original.zip').write_bytes(b'original')
        self.assertNotEqual(before.digest, self.capture().digest)

    def test_global_files_linked_sales_legal_seed_absence_and_config_are_inputs(self):
        monitor = self.root / 'monitor'
        monitor.mkdir()
        other = monitor / 'unselected-project'
        other.mkdir()
        selected = self.root / 'cabinet' / 'selected.json'
        selected.parent.mkdir()
        seed = self.root / 'external-legal.json'
        roots = [Root('project', self.project), Root('global', monitor, recursive=False),
                 Root('sales', selected), Root('legal_seed', seed)]
        def capture(policy='a' * 40):
            return self.manifest.capture(roots, {'producer': policy})
        before = capture()
        (other / 'unrelated').write_bytes(b'other project')
        self.assertEqual(before.digest, capture().digest)
        for path in (monitor / '.aliases.json', selected, seed):
            before = capture()
            path.write_text('{}')
            self.assertNotEqual(before.digest, capture().digest)
        self.assertNotEqual(capture().digest, capture('b' * 40).digest)

    def test_add_rename_delete_and_unsafe_source_are_closed(self):
        initial = self.capture()
        path = self.project / 'a'
        path.write_bytes(b'x')
        added = self.capture()
        path.rename(self.project / 'b')
        self.assertNotEqual(added.digest, self.capture().digest)
        (self.project / 'b').unlink()
        self.assertEqual(initial.digest, self.capture().digest)
        (self.project / 'link').symlink_to(self.root / 'outside')
        with self.assertRaises(Ineligible):
            self.capture()

    def test_bounds_never_become_empty_current_manifest(self):
        (self.project / 'a').write_bytes(b'12345')
        with self.assertRaises(Ineligible):
            Manifest(max_bytes=4).capture([Root('source', self.project)], {})


class SavedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'source').mkdir()
        (self.root / 'source' / 'value').write_text('A')

    def tearDown(self):
        # wait() establishes publication; daemon workers may still close leases.
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                self.tmp.cleanup()
                return
            except OSError:
                threading.Event().wait(.01)
        self.tmp.cleanup()

    def builds(self):
        path = self.root / 'builds'
        return len(path.read_text().splitlines()) if path.exists() else 0

    def test_cold_source_event_never_creates_cache_or_starts_worker(self):
        store = fixture_cache(self.root)
        for project in ('Unknown', None):
            store.changed(project)
            self.assertFalse(store.root.exists())
        with store._locked():
            store._save(store._load())
        index = store.root / 'index.json'
        before = index.read_bytes() if index.exists() else None
        def unexpected_worker():
            self.fail('empty hot index started a worker')
        store._kick_locked = unexpected_worker
        for project in ('Unknown', None):
            store.changed(project)
        self.assertEqual(index.read_bytes() if index.exists() else None, before)
        self.assertEqual(self.builds(), 0)

    def test_saved_hit_and_restart_do_not_recalculate_or_relabel_time(self):
        first = fixture_cache(self.root)
        ref = first.wait(params())['_saved_core']
        second = fixture_cache(self.root)
        ref2 = second.wait(params())['_saved_core']
        self.assertEqual(ref, ref2)
        self.assertEqual(self.builds(), 1)
        self.assertEqual(second.read(ref2, params=params())['built_at'], 'original-generated-time')

    def test_missed_hook_and_old_ticket_are_rejected_then_rebuilt(self):
        store = fixture_cache(self.root)
        ref = store.wait(params())['_saved_core']
        (self.root / 'source' / 'value').write_text('B')
        with self.assertRaisesRegex(SavedProblem, 'Сохранённый'):
            store.read(ref, params=params())
        new_ref = store.wait(params())['_saved_core']
        self.assertNotEqual(ref, new_ref)
        self.assertEqual(store.read(new_ref, params=params())['value'], 'B')
        self.assertEqual(self.builds(), 2)

    def test_real_processes_share_one_kernel_build(self):
        ctx = multiprocessing.get_context('fork')
        output = ctx.Queue()
        children = [ctx.Process(target=process_request, args=(str(self.root), output)) for _ in range(2)]
        for child in children:
            child.start()
        for child in children:
            child.join(8)
            self.assertFalse(child.is_alive())
            self.assertEqual(child.exitcode, 0)
        self.assertEqual([output.get(timeout=1) for _ in children], ['A', 'A'])
        self.assertEqual(self.builds(), 1)

    def test_latest_event_during_second_build_is_drained_without_read(self):
        source = self.root / 'source' / 'value'
        seen = []
        store = None
        def change_during_build(value):
            seen.append(value)
            if value == 'A':
                source.write_text('B')
                for _ in range(20):
                    store.changed()
            elif value == 'B':
                source.write_text('C')
                store.changed()
        store = fixture_cache(self.root, changed_again=change_during_build)
        store.admit(params())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with store._locked():
                data = store._load()
                entry = data['hot'][store._key(params())]
                ready = entry.get('ready') if entry['state'] == 'ready' else None
            if ready:
                break
            threading.Event().wait(.01)
        self.assertEqual(seen, ['A', 'B', 'C'])
        self.assertEqual(store.read(ready, params=params())['value'], 'C')
        self.assertEqual(entry['epoch'], entry['completed'])

    def test_source_aba_during_build_cannot_publish_mixed_generation(self):
        source = self.root / 'source' / 'value'
        calls = []
        def aba(value):
            calls.append(value)
            if len(calls) == 1:
                source.write_text('B')
                source.write_text('A')
        store = fixture_cache(self.root, changed_again=aba)
        ref = store.wait(params())['_saved_core']
        self.assertEqual(self.builds(), 2)
        self.assertEqual(store.read(ref, params=params())['value'], 'A')

    def test_failed_build_does_not_make_historical_artifact_current(self):
        store = fixture_cache(self.root)
        old = store.wait(params())['_saved_core']
        (self.root / 'source' / 'value').write_text('B')
        def fail(_):
            raise RuntimeError('generated transient failure')
        store.build = fail
        store.changed()
        with self.assertRaises(SavedProblem):
            store.wait(params())
        with self.assertRaises(SavedProblem):
            store.read(old, params=params())
        self.assertTrue((self.root / 'cache' / (old['artifact'] + '.core')).exists())

    def test_useful_partial_response_is_not_adopted_as_reusable_ready(self):
        store = fixture_cache(self.root)
        build = store.build
        store.build = lambda request: Uncacheable({**build(request), 'finance_model': {'state': 'missing'}})
        first = store.wait(params())
        self.assertEqual(store.read(first['_saved_core'], params=params())['value'], 'A')
        with store._locked():
            data = store._load()
            self.assertEqual(data['hot'][store._key(params())]['state'], 'uncached')
            self.assertFalse(data['artifacts'][first['_saved_core']['artifact']]['reusable'])
        store.wait(params())
        self.assertEqual(self.builds(), 2)

    def test_authoritative_read_side_write_has_two_attempt_bound_without_new_event(self):
        path = self.root / 'source' / 'changed-each-build'
        store = fixture_cache(self.root)
        native = store.build
        def mutating(request):
            result = native(request)
            path.write_text(str(self.builds()))
            return result
        store.build = mutating
        with self.assertRaises(SavedProblem) as error:
            store.wait(params())
        self.assertEqual(error.exception.code, 'source_changed')
        self.assertEqual(self.builds(), 2)

    def test_seed_normalization_events_are_adopted_before_the_first_build(self):
        store = fixture_cache(self.root)
        marker = self.root / 'source' / 'legal.seeded'
        def normalize(request):
            if not marker.exists():
                marker.write_text('generated authoritative seed')
                for _ in range(20):
                    store.changed(request['project'])
        store.normalize = normalize
        store.wait(params())
        self.assertEqual(self.builds(), 1)

    def test_new_server_producer_retires_already_ineligible_old_pins(self):
        store = fixture_cache(self.root, max_bytes=8192)
        store.wait(params(date='2026-12-15'))
        store.wait(params(date='2026-12-14'))
        current = {**params(), 'producer': 'new-generated-' + 'b' * 40}
        result = store.wait(current)
        self.assertEqual(store.read(result['_saved_core'], params=current)['value'], 'A')
        with store._locked():
            data = store._load()
            self.assertTrue(all(item['params']['producer'] == current['producer'] for item in data['hot'].values()))

    def test_pinned_capacity_refuses_new_build_and_keeps_valid_reference(self):
        store = fixture_cache(self.root, max_bytes=4096)
        ref = store.wait(params())['_saved_core']
        with self.assertRaises(SavedProblem) as error:
            store.wait(params(date='2026-12-14'))
        self.assertEqual(error.exception.code, 'capacity')
        self.assertEqual(self.builds(), 1)
        self.assertEqual(store.read(ref, params=params())['value'], 'A')

    def test_wrong_project_cut_reference_and_clock_rollback_are_closed(self):
        clock = [1000.]
        store = fixture_cache(self.root, clock=lambda: clock[0])
        ref = store.wait(params())['_saved_core']
        for wrong in (params('Other'), params(date='2026-12-14')):
            with self.assertRaises(SavedProblem):
                store.read(ref, params=wrong)
        with self.assertRaises(SavedProblem):
            store.read({**ref, 'artifact': '../outside'}, params=params())
        clock[0] = 999.
        with self.assertRaises(SavedProblem):
            store.read(ref, params=params())
        with self.assertRaises(SavedProblem) as error:
            store.wait(params())
        self.assertEqual(error.exception.code, 'clock_changed')

    def test_orphan_crash_output_counts_toward_disk_bound(self):
        store = fixture_cache(self.root, max_bytes=4096)
        store.root.mkdir(mode=0o700)
        (store.root / ('f' * 64 + '.core')).write_bytes(b'x' * 8192)
        (store.root / '.write-interrupted').write_bytes(b'y' * 8192)
        store.wait(params())
        self.assertLessEqual(sum(path.stat().st_size for path in store.root.glob('*.core')), 4096)
        self.assertFalse((store.root / '.write-interrupted').exists())

    def test_capacity_refusal_does_not_delete_indexed_artifacts(self):
        store = fixture_cache(self.root, max_bytes=128, max_artifact=128)
        first, second = 'a' * 64, 'b' * 64
        with store._locked():
            data = store._load()
            for name, size, expiry in ((first, 50, 0), (second, 70, 2000)):
                store._atomic(name + '.core', b'x' * size)
                data['artifacts'][name] = {'bytes': size, 'used': 1, 'created': 1,
                                           'pinned_until': expiry}
            store._save(data)
            with self.assertRaises(SavedProblem):
                store._prune(data, 1000, reserve=100)
            persisted = store._load()
            self.assertTrue(all((store.root / (name + '.core')).exists()
                                for name in persisted['artifacts']))

    def test_missing_ready_file_is_rebuilt_not_left_ready(self):
        store = fixture_cache(self.root, max_bytes=4096)
        ref = store.wait(params())['_saved_core']
        (store.root / (ref['artifact'] + '.core')).unlink()
        again = store.wait(params())['_saved_core']
        self.assertEqual(store.read(again, params=params())['value'], 'A')
        self.assertEqual(self.builds(), 2)

    def test_corrupt_ready_file_is_invalidated_and_rebuilt(self):
        for corruption in ('truncate', 'same_size'):
            with self.subTest(corruption=corruption):
                store = fixture_cache(self.root)
                ref = store.wait(params())['_saved_core']
                path = store.root / (ref['artifact'] + '.core')
                before = self.builds()
                size = path.stat().st_size
                path.write_bytes(b'x' if corruption == 'truncate' else b'x' * size)
                again = store.wait(params())['_saved_core']
                self.assertEqual(store.read(again, params=params())['value'], 'A')
                self.assertEqual(self.builds(), before + 1)

    def test_corrupt_other_key_does_not_block_new_project(self):
        store = fixture_cache(self.root)
        old = store.wait(params())['_saved_core']
        (store.root / (old['artifact'] + '.core')).write_bytes(b'broken')
        new = store.wait(params('Other'))['_saved_core']
        self.assertEqual(store.read(new, params=params('Other'))['project'], 'Other')

    def test_reference_is_pinned_before_reader_can_be_evicted(self):
        clock = [1000.]
        store = fixture_cache(self.root, clock=lambda: clock[0], max_bytes=4096)
        store.wait(params())
        clock[0] += 4000
        captured, release = threading.Event(), threading.Event()
        native_read = store.read
        def pause(ref, **kwargs):
            result = native_read(ref, **kwargs)
            if kwargs.get('pin'):
                captured.set()
                self.assertTrue(release.wait(3))
            return result
        store.read = pause
        result = {}
        worker = threading.Thread(target=lambda: result.update(store.wait(params())))
        worker.start()
        self.assertTrue(captured.wait(3))
        try:
            with self.assertRaises(SavedProblem):
                store.wait(params('Other'))
        finally:
            release.set()
            worker.join(3)
        self.assertIn('_saved_core', result)


if __name__ == '__main__':
    unittest.main()
