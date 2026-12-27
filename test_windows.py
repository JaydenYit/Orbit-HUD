"""Windows integration tests use a temporary directory, never the actual Startup folder."""
import os
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from windows import SingleInstance, Startup, offer_desktop_shortcut


@unittest.skipUnless(os.name == 'nt', 'Windows integration')
class TestWindows(unittest.TestCase):
    def test_desktop_shortcut_created_once_after_consent(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'Test Desktop'
            state = Path(temp) / 'State'
            script = Path(temp) / 'Test Orbit.py'
            script.write_text('# test only')
            ask = Mock(return_value=True)
            with patch('windows.desktop_folder', return_value=folder):
                offer_desktop_shortcut(state, script, ask)
                link = folder / 'Orbit.lnk'
                result = subprocess.run(
                    ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                     '$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:TEST_ORBIT_LINK); '
                     '$link.TargetPath; $link.WorkingDirectory; $link.Arguments'],
                    env={**os.environ, 'TEST_ORBIT_LINK': str(link)}, check=True, timeout=15,
                    creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, text=True,
                )
                target, directory, arguments = result.stdout.splitlines()
                self.assertEqual(Path(target), Path(sys.executable).with_name('pythonw.exe'))
                self.assertEqual(Path(directory), Path(temp))
                self.assertEqual(arguments, f'"{script.resolve()}"')
                link.unlink()
                offer_desktop_shortcut(state, script, ask)
                ask.assert_called_once_with()
                self.assertFalse(link.exists())

    def test_decline_and_existing_desktop_shortcut(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            script = folder / 'test.py'
            ask = Mock(return_value=False)
            with patch('windows.desktop_folder', return_value=folder):
                offer_desktop_shortcut(folder / 'state', script, ask)
                offer_desktop_shortcut(folder / 'state', script, ask)
                ask.assert_called_once_with()
                link = folder / 'Orbit.lnk'
                self.assertFalse(link.exists())
                link.write_bytes(b'existing')
                offer_desktop_shortcut(folder / 'other', script, ask)
                ask.assert_called_once_with()
                self.assertEqual(link.read_bytes(), b'existing')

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
