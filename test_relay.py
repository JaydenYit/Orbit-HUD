import json
import os
import threading
import unittest
from unittest.mock import patch

from providers import relay


class Process:
    def __init__(self, output, cancel=None):
        self.output = output
        self.cancel = cancel
        self.returncode = None
        self.inputs = []
        self.killed = False
        self.released = threading.Event()

    def communicate(self, input=None, timeout=None):
        self.inputs.append(input)
        if self.cancel:
            self.cancel.set()
            self.released.wait(2)
        self.returncode = 0
        return self.output, None

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.released.set()
        self.returncode = -1


class RelayTests(unittest.TestCase):
    @patch.object(relay.shutil, 'which', return_value='cli.exe')
    @patch.object(relay.subprocess, 'Popen')
    def test_unicode_and_final(self, popen, which):
        for provider, output in (
            ('Claude', json.dumps({'result': '你好', 'is_error': False})),
            ('Codex', '\n'.join(json.dumps(x) for x in [
                {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '你好'}},
                {'type': 'turn.completed'},
            ])),
        ):
            process = Process(output.encode())
            popen.return_value = process
            with patch.dict(os.environ, {'OPENAI_API_KEY': 'secret'}):
                self.assertEqual(relay.reply(provider, ' café\n你好 ', threading.Event()), '你好')
            self.assertEqual(process.inputs[0], ' café\n你好 '.encode())
            self.assertNotIn('OPENAI_API_KEY', popen.call_args.kwargs['env'])
            self.assertFalse(os.path.exists(popen.call_args.kwargs['cwd']))

    @patch.object(relay.shutil, 'which', return_value='cli.exe')
    @patch.object(relay.subprocess, 'Popen')
    def test_cancel_kills(self, popen, which):
        cancel = threading.Event()
        process = Process(b'', cancel)
        popen.return_value = process
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            relay.reply('Claude', 'hello', cancel)
        self.assertTrue(process.killed)

    @patch.object(relay.shutil, 'which')
    def test_blank_and_precancel(self, which):
        cancel = threading.Event()
        with self.assertRaises(RuntimeError):
            relay.reply('Codex', '  ', cancel)
        cancel.set()
        with self.assertRaises(RuntimeError):
            relay.reply('Claude', 'hello', cancel)
        which.assert_not_called()

    @patch.object(relay.shutil, 'which', return_value='cli.exe')
    @patch.object(relay.subprocess, 'Popen')
    def test_invalid_output_sanitized(self, popen, which):
        popen.return_value = Process(b'secret error')
        with self.assertRaisesRegex(RuntimeError, '^Provider request failed[.]$'):
            relay.reply('Claude', 'hello', threading.Event())


if __name__ == '__main__':
    unittest.main()
