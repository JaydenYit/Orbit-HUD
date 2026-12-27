import tempfile
import unittest
from pathlib import Path

from history import History, RETENTION, forecast
from providers.model import Meter, Reading, SavedResets


class TestHistory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'usage.sqlite3'
        self.history = History(self.path)
        self.addCleanup(lambda: self.history.close())
        self.now = 1_800_000_000

    def record(self, elapsed, used, *, scope=('fixture',), reset=3600, age=0):
        now = self.now + elapsed
        deadline = self.now + reset if reset is not None else None
        meter = Meter('5 hour', used, deadline, now - age)
        reading = Reading((meter,), provider='test', scope=scope)
        self.history.record(reading, now)
        return self.history.trend(reading, meter, now)

    def test_distinct_samples_and_restart(self):
        self.record(0, 40)
        self.record(0, 40)
        self.history.close()
        self.history = History(self.path)
        trend = self.record(600, 60)
        self.assertEqual(len(trend.samples), 2)
        self.assertEqual(trend.rate, 120)
        self.assertEqual(trend.exhausted_at, self.now + 1800)
        self.assertNotIn(b'fixture', self.path.read_bytes())
        self.history.clear()
        self.assertEqual(len(self.record(900, 65).samples), 1)

    def test_age_retention_and_expiry(self):
        self.assertFalse(self.record(0, 30, age=3600).samples)
        self.assertFalse(self.record(30, 40, reset=30).samples)
        self.assertFalse(self.record(60, 50, age=-1).samples)
        self.record(120, 40)
        self.record(RETENTION + 120, 10, reset=RETENTION + 4000)
        count = self.history.db.execute('SELECT count(*) FROM samples').fetchone()[0]
        self.assertEqual(count, 1)

    def test_separate_accounts_and_cycles(self):
        self.record(0, 40)
        other = self.record(600, 60, scope=('other',))
        self.assertEqual(len(other.samples), 1)
        self.assertIsNone(other.rate)
        self.assertIsNone(self.record(900, 70, reset=5000).rate)
        self.assertIsNone(self.record(1200, 75, reset=None).rate)
        self.record(1500, 50, scope=None)
        self.assertIsNone(self.record(1800, 80, scope=None).rate)

    def test_rate_without_projected_exhaustion(self):
        self.record(0, 10)
        self.assertIsNone(self.record(60, 11).rate)
        trend = self.record(600, 12)
        self.assertEqual(trend.rate, 12)
        self.assertIsNone(trend.exhausted_at)
        self.assertIsNone(self.record(900, 5).rate)
        self.assertIsNone(self.record(1200, 5).rate)
        self.assertEqual(self.record(1500, 15).rate, 60)

    def test_never_project_past_reset(self):
        trend = forecast(((0, 40), (600, 60)), 1800)
        self.assertIsNone(trend.exhausted_at)
        self.assertEqual(trend.rate, 120)
        self.assertIsNone(forecast(((0, 20), (25000, 90)), 30000).rate)

    def test_alerts_are_opt_in_and_persist_across_restart(self):
        self.assertFalse(self.history.alerts_enabled)
        self.assertEqual(self.history.threshold, 15)
        self.alert(0, 80)
        self.alert(5, 90)
        self.assertEqual(self.history.db.execute('SELECT count(*) FROM alerts').fetchone()[0], 0)
        self.history.set_alerts(True, 20)
        self.alert(10, 75)
        self.history.close()
        self.history = History(self.path)
        self.assertTrue(self.history.alerts_enabled)
        self.assertEqual(self.history.threshold, 20)
        self.assertEqual(self.alert(15, 80), ['test · Weekly · 20.0% left'])
        self.assertFalse(self.alert(15, 80))
        self.history.close()
        self.history = History(self.path)
        self.assertFalse(self.alert(20, 70))
        self.assertFalse(self.alert(25, 86))
        self.assertFalse(self.alert(30, 60, reset=4000))
        self.assertTrue(self.alert(35, 85, reset=4000))

    def alert(self, elapsed, used, *, reset=3600, age=0, scope=('fixture',)):
        now = self.now + elapsed
        meter = Meter('Weekly', used, self.now + reset, now - age)
        reading = Reading((meter,), provider='test', scope=scope)
        return self.history.record(reading, now)

    def test_no_alert_for_missing_baseline_expired_or_stale_reading(self):
        self.history.set_alerts(True, 15)
        self.assertFalse(self.alert(0, 95))
        self.assertFalse(self.alert(1, 50))
        self.assertFalse(self.alert(2, 90, age=3600))
        self.assertFalse(self.alert(3, 90, scope=('other',)))
        self.assertFalse(self.alert(4, 90, reset=4))
        self.assertTrue(self.alert(5, 90))
        self.assertFalse(self.alert(6, 92))
        self.assertFalse(self.alert(7, 50, scope=('other',)))
        self.assertTrue(self.alert(8, 92, scope=('other',)))

    def test_saved_reset_notifications_survive_restarts(self):
        messages = []
        def send(text):
            messages.append(text)
            return True

        def check(elapsed, balance):
            reading = Reading(provider='Codex', scope=('account',), saved_resets=balance)
            self.history.notify_resets(reading, self.now + elapsed, send)

        grant = SavedResets(1, (self.now + 90000,), ('grant-a',))
        check(0, SavedResets(0))
        check(1, grant)
        check(2, grant)
        self.assertEqual(len(messages), 1)
        self.assertIn('available', messages[0])
        self.history.close()
        self.history = History(self.path)
        check(3600, grant)
        check(4000, grant)
        self.assertEqual(len(messages), 2)
        self.assertIn('expires', messages[-1])
        check(86400, grant)
        check(89900, grant)
        check(90000, SavedResets(0))
        self.assertEqual(len(messages), 3)

    def test_reset_replacement_and_failed_notification(self):
        messages = []
        def send(text):
            messages.append(text)
            return True

        first = Reading(provider='Codex', scope=('a',), saved_resets=SavedResets(1, (None,), ('a',)))
        second = Reading(provider='Codex', scope=('a',), saved_resets=SavedResets(1, (None,), ('b',)))
        self.assertFalse(self.history.notify_resets(first, self.now, lambda text: False))
        self.history.notify_resets(first, self.now, send)
        self.history.notify_resets(Reading(provider='Codex', scope=('a',)), self.now, send)
        self.history.notify_resets(first, self.now, send)
        self.history.notify_resets(second, self.now, send)
        self.assertEqual(len(messages), 2)
        self.history.set_reset_alerts(False)
        self.history.notify_resets(first, self.now, send)
        self.assertEqual(len(messages), 2)
        self.history.close()
        self.history = History(self.path)
        self.assertFalse(self.history.reset_alerts)

    def test_ring_choices_are_independent_and_survive_clear_and_restart(self):
        self.history.set_ring_choice('Codex', '5 hour')
        self.history.set_ring_choice('Claude', '7 day')
        self.history.clear()
        self.history.close()
        self.history = History(self.path)
        self.assertEqual(self.history.ring_choices, {'Codex': '5 hour', 'Claude': '7 day'})
        self.history.set_ring_choice('Codex', None)
        self.assertEqual(self.history.ring_choices, {'Claude': '7 day'})
