"""Sanitized regression fixtures for provider formats observed on Windows."""
import base64
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_meter

from providers import claude, codex, grok
from providers.model import describe, meter


class TestCodex(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.session = self.root / 'sessions' / '2026' / '12' / '27'
        self.session.mkdir(parents=True)
        self.now = time.time()

    @unittest.skipUnless(os.name == 'nt', 'Windows app package')
    def test_desktop_cli_without_path(self):
        cli = self.root / 'app' / 'resources' / 'codex.exe'
        cli.parent.mkdir(parents=True)
        cli.touch()
        with patch('providers.codex.shutil.which', return_value=None), \
                patch('providers.codex.subprocess.run') as lookup:
            lookup.return_value.stdout = (str(self.root) + '\r\n').encode()
            self.assertEqual(codex.cli_path(), str(cli))
            lookup.return_value.stdout = b''
            self.assertIsNone(codex.cli_path())
            lookup.side_effect = subprocess.TimeoutExpired('lookup', 8)
            self.assertIsNone(codex.cli_path())

    def event(self, observed, bucket='codex'):
        return {
            'type': 'event_msg', 'timestamp': observed,
            'payload': {'type': 'token_count', 'rate_limits': {
                'limit_id': bucket, 'plan_type': 'plus',
                'primary': {'window_minutes': 300, 'used_percent': 12.5,
                            'resets_at': self.now + 600},
                'secondary': {'window_minutes': 10080, 'used_percent': 40,
                              'resets_at': self.now + 10000},
            }},
        }

    def test_incomplete_tail_and_model_specific_limits(self):
        rows = [self.event(self.now - 60), self.event(self.now, 'codex_spark')]
        log = self.session / 'rollout-test.jsonl'
        log.write_text('\n'.join(map(json.dumps, rows)) + '\n{"type":"event_msg","payload":',
                       encoding='utf-8')
        reading = codex.read_codex(self.root)
        self.assertEqual([m.label for m in reading.meters], ['5 hour', '7 day'])
        self.assertEqual(reading.meters[0].observed, self.now - 60)
        self.assertEqual(reading.meters[0].remaining, 87.5)

    def test_newer_snapshot_wins_even_if_older_file_was_touched_last(self):
        (self.session / 'rollout-new.jsonl').write_text(json.dumps(self.event(self.now)))
        (self.session / 'rollout-old.jsonl').write_text(json.dumps(self.event(self.now - 90000)))
        self.assertEqual(codex.read_codex(self.root).meters[0].observed, self.now)

    def test_missing_window_and_invalid_values(self):
        event = self.event(self.now)
        limits = event['payload']['rate_limits']
        limits['secondary'] = None
        self.assertEqual(len(codex.codex_from_event(event)), 1)
        limits['primary']['used_percent'] = True
        self.assertFalse(codex.codex_from_event(event))

    def test_saved_resets_distinguish_missing_and_zero(self):
        self.assertIsNone(codex.saved_resets({}))
        self.assertIsNone(codex.saved_resets({'rateLimitResetCredits': None}))
        for invalid in (True, -1, '0', None):
            self.assertIsNone(codex.saved_resets({'rateLimitResetCredits': {'availableCount': invalid}}))
        balance = codex.saved_resets({'rateLimitResetCredits': {'availableCount': 0, 'credits': []}})
        self.assertEqual(balance.lines(self.now), ['0 available'])

    def test_saved_resets_project_only_available_dates(self):
        result = {'rateLimitResetCredits': {'availableCount': 3, 'credits': [
            {'id': 'private', 'status': 'available', 'expiresAt': self.now + 7200},
            {'status': 'used', 'expiresAt': self.now + 300},
            {'status': 'available', 'expiresAt': self.now + 600},
        ]}}
        balance = codex.saved_resets(result)
        self.assertEqual(balance.count, 3)
        self.assertEqual(balance.expirations, (self.now + 600, self.now + 7200))
        self.assertNotIn('private', repr(balance))
        lines = balance.lines(self.now + 600)
        self.assertTrue(lines[1].startswith('Expired ·'))
        self.assertTrue(lines[2].startswith('Expires ·'))
        self.assertIn('unavailable', lines[3])

    def test_saved_resets_without_expiry_information(self):
        result = {'rateLimitResetCredits': {'availableCount': 1, 'credits': None}}
        self.assertEqual(codex.saved_resets(result).lines(self.now),
                         ['1 available', 'Expiration dates unavailable'])
        result['rateLimitResetCredits']['credits'] = [{'status': 'available', 'expiresAt': None}]
        self.assertEqual(codex.saved_resets(result).lines(self.now),
                         ['1 available', 'Expiration unavailable'])

    def test_server_prefers_codex_bucket(self):
        limits = {'limitId': 'codex', 'primary': {
            'windowDurationMins': 300, 'usedPercent': 24, 'resetsAt': self.now + 1000}}
        other = dict(limits, limitId='codex_spark')
        result = {'rateLimits': other, 'rateLimitsByLimitId': {'codex': limits}}
        self.assertEqual(codex.server_windows(result, self.now)[0].remaining, 76)
        result['rateLimitsByLimitId'] = {'codex_spark': other}
        self.assertFalse(codex.server_windows(result, self.now))
        self.assertFalse(codex.server_windows({'rateLimits': other}, self.now))


class TestSnapshot(unittest.TestCase):
    def test_missing_reset_is_distinct_from_malformed_reset(self):
        now = time.time()
        self.assertIsNone(meter('Weekly', 20, 'invalid', now))
        self.assertIsNone(meter('Weekly', 20, None, float('nan')))
        self.assertIsNone(meter('Weekly', 20, None, True))
        self.assertEqual(describe(meter('Weekly', 20, None, now), now)[0], 80)
        self.assertIsNone(describe(meter('Weekly', 20, now, now), now)[0])


class TestGrokBot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = time.time()
        self.usage = {
            'percentUsed': 23.4, 'nextResetMs': int((self.now + 3600) * 1000),
            'grokPlanLabel': 'Grok Bot Plan', 'unifiedPlanName': 'Premium',
            'readForTeamId': None, 'hasNonZeroIncludedLimit': True,
        }
        self.value = {
            'kind': 'present', 'selectedTeamId': None,
            'expiresAtMs': int((self.now + 1200) * 1000),
            'reading': {'usage': self.usage, 'readAtMs': int((self.now - 200) * 1000)},
        }

    def write_blob(self, key='test.weekly-usage.cache'):
        name = base64.b32encode(key.encode()).decode().rstrip('=').lower() + '.blob'
        data = {'schemaVersion': 3, 'value': self.value}
        (self.root / name).write_text(json.dumps(data))
        return name

    def test_observation_and_expiry_come_from_cache(self):
        self.write_blob()
        weekly = grok.read_grok(self.root).meters[0]
        self.assertAlmostEqual(weekly.observed, self.now - 200, places=2)
        self.assertAlmostEqual(weekly.remaining, 76.6)
        self.assertIsNone(describe(weekly, self.now + 1201)[0])

    def test_grok_plan_is_reported_only_when_explicit(self):
        self.write_blob()
        self.assertEqual(grok.read_grok(self.root).plan, 'Premium')
        self.usage['unifiedPlanName'] = 'Super'
        self.write_blob()
        self.assertEqual(grok.read_grok(self.root).plan, 'Super')
        self.usage['unifiedPlanName'] = None
        self.write_blob()
        self.assertEqual(grok.read_grok(self.root).plan, '')
        self.usage['grokPlanLabel'] = 'SuperGrok'
        self.write_blob()
        self.assertEqual(grok.read_grok(self.root).plan, 'SuperGrok')

    def test_ignore_unrelated_pairs_and_reject_build(self):
        self.value['other'] = {'percentUsed': 100, 'nextResetMs': 9999999999999}
        self.write_blob('build.weekly-usage.cache')
        self.assertFalse(grok.read_grok(self.root).meters)
        self.write_blob()
        self.assertEqual(grok.read_grok(self.root).meters[0].used, 23.4)
        self.usage['grokPlanLabel'] = 'Grok Build'
        self.write_blob()
        self.assertFalse(grok.read_grok(self.root).meters)

    def test_ambiguous_and_mismatched_accounts(self):
        selected = self.write_blob()
        self.write_blob('other.weekly-usage.cache')
        self.assertFalse(grok.read_grok(self.root).meters)
        self.assertTrue(grok.read_grok(self.root, selected).meters)
        self.value['selectedTeamId'] = 'different'
        self.write_blob()
        self.assertFalse(grok.read_grok(self.root, selected).meters)

    def test_invalid_blob_and_missing_quota(self):
        name = self.write_blob()
        (self.root / name).write_text('{')
        self.assertFalse(grok.read_grok(self.root).meters)
        del self.usage['percentUsed']
        self.write_blob()
        self.assertFalse(grok.read_grok(self.root).meters)


class TestClaudeCode(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / '.claude.json'
        self.now = time.time()
        self.cache = {
            'accountUuid': 'fixture', 'fetchedAtMs': int(self.now * 1000),
            'utilization': {
                'five_hour': {'utilization': 10, 'resets_at': None},
                'seven_day': {'utilization': 30, 'resets_at': '2099-01-01T00:00:00Z'},
            },
        }

    def read(self, account='fixture'):
        data = {'oauthAccount': {'accountUuid': account}, 'cachedUsageUtilization': self.cache}
        self.path.write_text(json.dumps(data))
        return claude.read_claude(self.path)

    def test_matching_account_and_missing_reset(self):
        short, long = self.read().meters
        self.assertEqual(describe(short, self.now)[0], 90)
        self.assertIsNone(short.reset)
        self.assertEqual(long.remaining, 70)
        self.assertFalse(self.read('changed').meters)
        self.assertFalse(self.read(None).meters)

    def test_stale_cache_and_expired_window(self):
        self.cache['fetchedAtMs'] = int((self.now - 136 * 3600) * 1000)
        self.cache['utilization']['seven_day']['resets_at'] = self.now - 100
        short, long = self.read().meters
        self.assertEqual(describe(short, self.now)[0], None)
        self.assertIn('too old', describe(short, self.now)[1])
        self.assertIn('Reset passed', describe(long, self.now)[1])

    def test_independent_windows_and_malformed_cache(self):
        self.assertFalse(claude.read_claude(self.path).meters)
        self.cache['utilization']['five_hour']['utilization'] = '0'
        self.assertEqual([m.label for m in self.read().meters], ['7 day'])
        self.cache['fetchedAtMs'] = None
        self.assertFalse(self.read().meters)
        self.path.write_text('[]')
        self.assertFalse(claude.read_claude(self.path).meters)

    def test_status_line_uses_only_rate_limits(self):
        payload = {'context_window': {'used_percentage': 99}, 'rate_limits': {
            'five_hour': {'used_percentage': 11, 'resets_at': self.now + 3600},
            'spend_limit': {'used_percentage': 2},
        }}
        reading = claude.from_status_line(payload, self.now)
        self.assertEqual([m.remaining for m in reading.meters], [89])
        del payload['rate_limits']
        self.assertFalse(claude.from_status_line(payload, self.now).meters)


class TestProviderIsolation(unittest.TestCase):
    def test_failed_provider_does_not_disclose_details_or_block_others(self):
        missing = Path('missing-fixture')
        with patch('ai_meter.read_codex', side_effect=OSError('private fixture details')):
            readings = ai_meter.collect((missing, missing, missing))
        self.assertEqual([r.provider for r in readings], [codex.NAME, grok.NAME, claude.NAME])
        self.assertNotIn('private fixture details', readings[0].note)
        self.assertTrue(all(not r.meters for r in readings))
