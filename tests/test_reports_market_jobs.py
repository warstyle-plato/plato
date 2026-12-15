"""Only generated waiting callables; no provider/network or business runtime."""
import concurrent.futures
import tempfile
import threading
import unittest
from pathlib import Path

import developaid_reports_market_jobs as market


class MarketLeaseTests(unittest.TestCase):
    def test_distinct_worker_pools_share_two_actual_calls_even_after_deadline(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            release = threading.Event()
            entered = [threading.Event(), threading.Event()]
            def slow(index):
                entered[index].set()
                release.wait(3)
                return {'generated': index}
            with concurrent.futures.ThreadPoolExecutor(2) as first, concurrent.futures.ThreadPoolExecutor(2) as second:
                one = market.submit(first, slow, 0, root)
                two = market.submit(second, slow, 1, root)
                self.assertTrue(entered[0].wait(1) and entered[1].wait(1))
                try:
                    with self.assertRaises(concurrent.futures.TimeoutError):
                        one.result(timeout=.01)
                    self.assertFalse(one.cancel())
                    self.assertIsNone(market.submit(second, lambda _: 'must not start', None, root))
                finally:
                    release.set()
                self.assertEqual(one.result(timeout=2), {'generated': 0})
                self.assertEqual(two.result(timeout=2), {'generated': 1})
                self.assertEqual(market.submit(second, lambda _: 'recovered slot', None, root).result(timeout=1), 'recovered slot')


if __name__ == '__main__':
    unittest.main()
