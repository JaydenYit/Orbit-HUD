"""Windows integration tests use a temporary directory, never the actual Startup folder."""
import os
import tempfile
import unittest
from pathlib import Path

from windows import SingleInstance, Startup


@unittest.skipUnless(os.name == 'nt', 'Windows integration')
class TestWindows(unittest.TestCase):
    def test_duplicate_launch_and_release(self):
        first = SingleInstance()
        self.addCleanup(first.close)
        if first.duplicate:
            self.skipTest('A live widget is already running')
        second = SingleInstance()
        self.addCleanup(second.close)
        self.assertTrue(second.duplicate)
        second.close()
        first.close()
        third = SingleInstance()
        self.addCleanup(third.close)
        self.assertFalse(third.duplicate)

    def test_startup_shortcut_with_spaces(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'Test Startup'
            script = Path(temp) / 'AI Meter HUD.py'
            script.write_text('# test only')
            startup = Startup(folder, script)
            self.assertFalse(startup.enabled())
            startup.set_enabled(True)
            self.assertTrue(startup.enabled())
            original = startup.path.read_bytes()
            self.assertTrue(original.startswith(b'L\x00\x00\x00'))
            startup.set_enabled(True)
            self.assertEqual(startup.path.read_bytes(), original)
            other = Startup(folder, Path(temp) / 'not the HUD.py')
            with self.assertRaises(OSError):
                other.set_enabled(False)
            self.assertEqual(startup.path.read_bytes(), original)
            startup.set_enabled(False)
            self.assertFalse(startup.enabled())
