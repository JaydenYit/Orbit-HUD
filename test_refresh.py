"""Countdown boundaries and independent background refreshes."""
import threading
import unittest
from unittest.mock import patch

from providers.model import Meter, Reading, describe
from refresh import Refresh


class TestCountdown(unittest.TestCase):
    def test_final_seconds_and_exact_reset(self):
        now = 1_800_000_000
        window = Meter('5 hour', 20, now + 60, now)
        self.assertIn('1m 00s', describe(window, now)[1])
        self.assertIn('1s', describe(window, now + 59.9)[1])
        self.assertEqual(describe(window, now + 60)[0], None)
        self.assertIn('Reset passed', describe(window, now + 60)[1])

    def test_staleness_missing_reset_and_cache_end(self):
        now = 1_800_000_000
        window = Meter('Weekly', 40, None, now)
        self.assertIn('reset unknown', describe(window, now)[1])
        self.assertNotIn('stale', describe(window, now + 3599)[1])
        self.assertIn('stale', describe(window, now + 3600)[1])
        self.assertEqual(describe(window, now + 86399)[0], 60)
        self.assertIsNone(describe(window, now + 86400)[0])
        self.assertIn('Clock mismatch', describe(window, now - 61)[1])
        cached = Meter('Weekly', 30, None, now, expires=now + 60)
        self.assertIn('Cache expired', describe(cached, now + 60)[1])


class TestRefresh(unittest.TestCase):
    def test_slow_provider_keeps_other_reads_independent(self):
        blocked = threading.Event()
        self.addCleanup(blocked.set)
        slow = Reading((Meter('Weekly', 60, 150, 100),), provider='slow')
        fast = Reading((Meter('5 hour', 25, 200, 100),), provider='fast')

        def read_slow():
            blocked.wait(3)
            return slow

        state = Refresh({'slow': read_slow, 'fast': lambda: fast})
        state.advance(100)
        state.request(100)
        first = state.results.get(timeout=2)
        self.assertEqual(first, ('fast', fast))
        state.results.put(first)
        state.advance(105)
        self.assertEqual(state.slow_sources(105), {'slow'})
        self.assertEqual(state.readings['fast'], fast)
        self.assertEqual(state.pending, {'slow': 100})
        state.request(110)
        self.assertEqual(state.pending['slow'], 100)
        blocked.set()
        for _ in range(2):
            result = state.results.get(timeout=2)
            state.results.put(result)
            state.advance(111)
            if not state.pending:
                break
        self.assertFalse(state.pending)
        self.assertEqual(state.readings['slow'], slow)
        self.assertIsNone(describe(state.readings['slow'].meters[0], 150)[0])

    def test_normal_interval_and_resume_without_catch_up_burst(self):
        snapshot = Reading((Meter('Weekly', 30, None, 100),), provider='source')
        state = Refresh({'source': lambda: snapshot})
        with patch('refresh.Thread') as worker:
            state.advance(100)
            self.assertEqual(worker.call_count, 1)
            state.results.put(('source', snapshot))
            for now in range(101, 160):
                state.advance(now)
            self.assertEqual(worker.call_count, 1)
            state.advance(160)
            self.assertEqual(worker.call_count, 2)
            state.results.put(('source', snapshot))
            state.advance(161)
            state.advance(180)
            self.assertEqual(worker.call_count, 3)
            state.results.put(('source', snapshot))
            state.advance(181)
            state.advance(90000)
            state.advance(90001)
            self.assertEqual(worker.call_count, 4)
            self.assertEqual(state.readings['source'].meters[0].observed, 100)
            self.assertIsNone(describe(state.readings['source'].meters[0], 90001)[0])
            state.results.put(('source', snapshot))
            state.advance(90002)
            state.advance(90)
            self.assertEqual(worker.call_count, 5)
