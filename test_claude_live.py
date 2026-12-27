"""Test the Claude CLI projection without launching a model or using real credentials."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import claude_live
import claude_status
from providers import claude


class TestLiveQuota(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / '.claude.json'
        self.account = {'accountUuid': 'private-user', 'organizationUuid': 'private-org',
                        'emailAddress': 'user@example.invalid'}
        self.config.write_text(json.dumps({'oauthAccount': self.account}))
        self.now = time.time()
        self.event = {'type': 'control_response', 'response': {
            'request_id': claude_live.REQUEST_ID, 'subtype': 'success',
            'response': {'rate_limits_available': True, 'rate_limits': {
                'five_hour': {'utilization': 0, 'resets_at': self.now + 1000},
                'seven_day': {'utilization': 7, 'resets_at': self.now + 5000},
            }},
        }}
        self.scope = claude_live.account_scope(self.config)

    def parse(self):
        return claude_live.from_stream(json.dumps(self.event).encode(), self.now, self.scope)

    def test_percentage_and_zero_are_valid(self):
        reading = self.parse()
        self.assertEqual([m.remaining for m in reading.meters], [100, 93])
        self.assertEqual(reading.meters[1].reset, self.now + 5000)

    def test_ignore_unrelated_or_invalid_data(self):
        response = self.event['response']
        result = response['response']
        limits = result['rate_limits']
        limits['seven_day']['utilization'] = True
        del limits['five_hour']
        for bad in (101, -1, None, '0.5', float('nan'), True):
            limits['seven_day']['utilization'] = bad
            self.assertFalse(self.parse().meters)
        limits['seven_day']['utilization'] = 10
        result['rate_limits_available'] = False
        self.assertFalse(self.parse().meters)
        result['rate_limits_available'] = True
        response['request_id'] = 'unrelated'
        self.assertFalse(self.parse().meters)

    def test_only_a_usage_request_is_sent(self):
        auth = {'authMethod': 'claude.ai', 'apiProvider': 'firstParty', 'loggedIn': True,
                'subscriptionType': 'team', 'email': self.account['emailAddress'],
                'orgId': self.account['organizationUuid']}
        responses = [json.dumps(auth).encode(), json.dumps(self.event).encode()]
        with patch('claude_live.shutil.which', return_value='claude.exe'), \
             patch('claude_live.run_cli', side_effect=responses) as cli:
            reading = claude_live.check(self.config)
            self.assertEqual(len(reading.meters), 2)
            self.assertEqual(cli.call_count, 2)
            args = cli.call_args.args[1]
            self.assertIn('--safe-mode', args)
            self.assertNotIn('--model', args)
            self.assertNotIn('--system-prompt', args)
            request = json.loads(cli.call_args.kwargs['request'])
            self.assertEqual(request['type'], 'control_request')
            self.assertEqual(request['request'], {'subtype': 'get_usage', 'skip_behaviors': True})

    def test_account_mismatch_blocks_request(self):
        auth = {'authMethod': 'claude.ai', 'apiProvider': 'firstParty', 'loggedIn': True,
                'subscriptionType': 'team', 'email': self.account['emailAddress'], 'orgId': 'other'}
        with patch('claude_live.shutil.which', return_value='claude.exe'), \
             patch('claude_live.run_cli', return_value=json.dumps(auth).encode()) as cli:
            self.assertFalse(claude_live.check(self.config).meters)
            self.assertEqual(cli.call_count, 1)

    def test_projection_is_account_bound_and_local(self):
        path = self.root / 'live.json'
        with patch('claude_status.live_path', return_value=path), \
             patch('claude_status.status_path', return_value=self.root / 'status.json'), \
             patch('claude_live.check') as check:
            claude_status.store_status(path, self.parse())
            self.assertNotIn('private-', path.read_text())
            self.assertEqual(claude_status.read_widget(self.config).meters, self.parse().meters)
            self.account['organizationUuid'] = 'other'
            self.config.write_text(json.dumps({'oauthAccount': self.account}))
            self.assertFalse(claude_status.read_widget(self.config).meters)
            check.assert_not_called()

    def test_activity_coalescing_idle_fallback_and_no_transcript_reads(self):
        auto = claude_status.AutoQuota(self.config)
        project = auto.projects / 'example'
        project.mkdir(parents=True)
        file = project / 'session.jsonl'
        file.write_text('private content')
        with patch('claude_status.refresh_live', return_value=self.parse()) as live, \
             patch('claude_status.read_widget', return_value=self.parse()), \
             patch('claude_status.time.monotonic') as clock:
            clock.return_value = 100
            auto()
            self.assertEqual(live.call_count, 1)
            file.write_text('private content updated')
            clock.return_value = 120
            auto()
            self.assertEqual(live.call_count, 1)
            clock.return_value = 130
            with patch.object(Path, 'open', side_effect=AssertionError('unexpected file read')):
                self.assertTrue(auto.due(130))
                auto()
            self.assertEqual(live.call_count, 2)
            clock.return_value = 200
            auto()
            self.assertEqual(live.call_count, 2)
            clock.return_value = 430
            auto()
            self.assertEqual(live.call_count, 3)
