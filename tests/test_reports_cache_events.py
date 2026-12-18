"""Generated post-commit hook boundaries; no application or SourceData."""
import asyncio
import fcntl
import inspect
from pathlib import Path
import tempfile
import unittest

import developaid_reports_cache_events as events


class EventsTests(unittest.TestCase):
    def tearDown(self):
        events.install(None)

    def test_signature_return_failure_and_explicit_binding(self):
        seen = []
        events.install(seen.append)
        @events.after_source_write(project_position=1, project_keyword='project')
        def write(data, project, *, fail=False):
            if fail:
                raise ValueError('original generated error')
            return data
        self.assertEqual(str(inspect.signature(write)), '(data, project, *, fail=False)')
        value = object()
        self.assertIs(write(value, 'A'), value)
        self.assertIs(write(value, project='B'), value)
        with self.assertRaisesRegex(ValueError, 'original generated error'):
            write(value, 'C', fail=True)
        self.assertEqual(seen, ['A', 'B'])

    def test_nested_writer_flushes_after_real_outer_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'lock'
            seen = []
            def observed(project):
                with path.open('a+b') as check:
                    fcntl.flock(check, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append(project)
            events.install(observed)
            @events.after_source_write(project_position=0, project_keyword='project')
            def inner(project):
                return {'committed': True}
            @events.after_source_write(project_position=0, project_keyword='project',
                                       success=lambda result: result['ok'])
            def outer(project, fail=False):
                previous = list(seen)
                with path.open('a+b') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    inner(project)
                    inner(project)
                    self.assertEqual(seen, previous)
                    if fail:
                        raise ValueError('presentation failed after commit')
                    return {'ok': False}
            self.assertEqual(outer('A'), {'ok': False})
            self.assertEqual(seen, ['A'])
            with self.assertRaises(ValueError):
                outer('B', fail=True)
            self.assertEqual(seen, ['A', 'B'])

    def test_noop_predicate_and_notification_failure_preserve_source_result(self):
        events.install(lambda project: (_ for _ in ()).throw(RuntimeError('generated notifier')))
        @events.after_source_write(project_position=None, project_keyword=None,
                                   success=lambda result: result.get('changed'))
        def write(value):
            return value
        noop, accepted = {'changed': False}, {'changed': True}
        self.assertIs(write(noop), noop)
        self.assertIs(write(accepted), accepted)

    def test_async_writer_is_awaited_before_notification_and_global_coalesces(self):
        seen = []
        events.install(seen.append)
        @events.after_source_write(project_position=0, project_keyword='project')
        async def inner(project):
            await asyncio.sleep(0)
            self.assertFalse(seen)
            return 'committed'
        @events.after_source_write(project_position=None, project_keyword=None)
        async def outer():
            self.assertEqual(await inner('A'), 'committed')
            return 'original'
        self.assertTrue(inspect.iscoroutinefunction(outer))
        self.assertEqual(asyncio.run(outer()), 'original')
        self.assertEqual(seen, [None])


if __name__ == '__main__':
    unittest.main()
