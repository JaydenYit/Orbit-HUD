import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import claude_status
from providers import claude


class TestClaudeStatus(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name) / '.claude.json'
        self.path = Path(temp.name) / 'claude-usage.json'
        self.now = time.time()
        self.payload = {
            'session_id': 'private session',
            'cwd': 'private folder',
            'rate_limits': {
                'five_hour': {'used_percentage': 42, 'resets_at': self.now + 3600},
                'spend_limit': {'used_percentage': 12},
            },
        }

    def store(self, when):
        reading = claude.from_status_line(self.payload, when)
        claude_status.store_status(self.path, reading)

    def test_only_quota_fields_and_unchanged_age(self):
        self.store(self.now - 600)
        self.store(self.now)
        saved = json.loads(self.path.read_text())
        self.assertEqual(list(saved), ['five_hour'])
        self.assertEqual(set(saved['five_hour']), {'used', 'observed', 'reset'})
        self.assertEqual(saved['five_hour']['observed'], self.now - 600)
        self.payload['rate_limits']['five_hour']['used_percentage'] = 45
        self.store(self.now)
        self.assertEqual(claude_status.read_status(self.path).meters[0].observed, self.now)

    def test_cache_fallback_and_no_account_guess(self):
        self.store(self.now - 60)
        with patch('claude_status.status_path', return_value=self.path):
            reading = claude_status.read_widget(self.config)
            self.assertEqual(reading.meters[0].remaining, 58)
            self.assertIsNone(reading.scope)
            self.config.write_text(json.dumps({
                'oauthAccount': {'accountUuid': 'fixture'},
                'cachedUsageUtilization': {
                    'accountUuid': 'fixture', 'fetchedAtMs': self.now * 1000,
                    'utilization': {'five_hour': {'utilization': 12}},
                },
            }))
            self.assertEqual(claude_status.read_widget(self.config).meters[0].remaining, 88)
            self.path.write_text('{')
            self.assertEqual(claude_status.read_widget(self.config).meters[0].remaining, 88)

    def test_missing_limits_do_not_create_data(self):
        del self.payload['rate_limits']
        self.store(self.now)
        self.assertFalse(self.path.exists())
        self.assertFalse(claude_status.read_status(self.path).meters)
