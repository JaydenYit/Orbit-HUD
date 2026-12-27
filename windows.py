"""Small Windows integrations for the HUD, with no third-party packages."""
import ctypes as ct
import os
import subprocess
import sys
from ctypes import wintypes as wt
from pathlib import Path
from tempfile import TemporaryDirectory


class SingleInstance:
    """Hold a kernel handle for the lifetime of the real widget."""
    def __init__(self):
        self.handle = None
        self.duplicate = False
        if os.name != 'nt':
            return
        kernel = ct.WinDLL('kernel32', use_last_error=True)
        kernel.CreateMutexW.restype = wt.HANDLE
        ct.set_last_error(0)
        self.handle = kernel.CreateMutexW(None, False, 'Local\\AI Meter HUD')
        if not self.handle:
            raise ct.WinError(ct.get_last_error())
        self.duplicate = ct.get_last_error() == 183  # ERROR_ALREADY_EXISTS

    def close(self):
        if self.handle:
            ct.windll.kernel32.CloseHandle(wt.HANDLE(self.handle))
            self.handle = None


def _user_folder(folder_id):
    if os.name != 'nt':
        return None
    path = ct.create_unicode_buffer(260)
    if ct.windll.shell32.SHGetFolderPathW(None, folder_id, None, 0, path) != 0:
        return None
    return Path(path.value)


def startup_folder():
    return _user_folder(7)  # CSIDL_STARTUP


def desktop_folder():
    return _user_folder(16)  # CSIDL_DESKTOPDIRECTORY, including redirected desktops


class Shortcut:
    """Create a Windows shortcut without replacing an existing file."""
    def __init__(self, folder, script, name, description):
        self.path = folder / name if folder else None
        self.description = description
        self.script = script.resolve()
        self.executable = Path(sys.executable).with_name('pythonw.exe')

    def enabled(self):
        return self.path is not None and self.path.is_file()

    def set_enabled(self, enabled):
        if self.path is None:
            raise OSError('Shortcut folder unavailable')
        if enabled == self.enabled():
            return
        if enabled and not (self.script.is_file() and self.executable.is_file()):
            raise OSError('Python or widget unavailable')
        # Let Windows Script Host write a real Shell Link. Paths are passed as data.
        shell = Path(os.environ['SystemRoot']) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
        command = """
$ErrorActionPreference = 'Stop'
$ws = New-Object -ComObject WScript.Shell
$link = $ws.CreateShortcut($env:HUD_LINK)
if ($env:HUD_CREATE -eq '1') {
    $link.TargetPath = $env:HUD_PYTHON
    $link.WorkingDirectory = $env:HUD_DIRECTORY
    $link.Arguments = $env:HUD_ARGUMENTS
    $link.Description = $env:HUD_DESCRIPTION
    $link.Save()
} elseif ($link.Description -ne $env:HUD_DESCRIPTION -or $link.Arguments -ne $env:HUD_ARGUMENTS) {
    exit 2
}
"""
        if enabled:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.path.parent) as temp:
            link = Path(temp) / self.path.name if enabled else self.path
            env = {**os.environ, 'HUD_LINK': str(link), 'HUD_CREATE': str(int(enabled)),
                   'HUD_PYTHON': str(self.executable), 'HUD_DIRECTORY': str(self.script.parent),
                   'HUD_ARGUMENTS': f'"{self.script}"', 'HUD_DESCRIPTION': self.description}
            result = subprocess.run(
                [str(shell), '-NoProfile', '-NonInteractive', '-Command', command],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10,
            )
            if result.returncode:
                raise OSError('Shortcut could not be verified')
            if enabled:
                # On Windows rename is atomic and refuses to overwrite any existing file.
                link.rename(self.path)
            else:
                self.path.unlink()


class Startup(Shortcut):
    def __init__(self, folder, script):
        super().__init__(folder, script, 'AI Meter HUD.lnk', 'AI Meter HUD startup')


def offer_desktop_shortcut(state_dir, script, ask):
    """Offer once per Windows user, including when the user declines."""
    desktop = desktop_folder()
    if desktop is None:
        return
    shortcut = Shortcut(desktop, script, 'Orbit.lnk', 'Open Orbit')
    if shortcut.path.exists():
        return
    marker = state_dir / 'desktop-shortcut-prompted'
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        marker.touch(exist_ok=False)
    except FileExistsError:
        return
    if ask():
        shortcut.set_enabled(True)


class NotifyIconData(ct.Structure):
    _fields_ = [
        ('cbSize', wt.DWORD), ('hWnd', wt.HWND), ('uID', wt.UINT),
        ('uFlags', wt.UINT), ('uCallbackMessage', wt.UINT), ('hIcon', wt.HICON),
        ('szTip', wt.WCHAR * 128), ('dwState', wt.DWORD), ('dwStateMask', wt.DWORD),
        ('szInfo', wt.WCHAR * 256), ('uVersion', wt.UINT), ('szInfoTitle', wt.WCHAR * 64),
        ('dwInfoFlags', wt.DWORD), ('guidItem', ct.c_byte * 16), ('hBalloonIcon', wt.HICON),
    ]


class Notifications:
    """Show silent Windows notifications using a temporary notification-area icon."""
    def __init__(self, root):
        self.root = root
        self.icon = None
        self.timer = None

    def send(self, message):
        if os.name != 'nt':
            return False
        notify = ct.windll.shell32.Shell_NotifyIconW
        if self.icon is None:
            data = NotifyIconData(cbSize=ct.sizeof(NotifyIconData), hWnd=self.root.winfo_id(), uID=1)
            load_icon = ct.windll.user32.LoadIconW
            load_icon.restype = wt.HICON
            data.hIcon = load_icon(None, ct.c_void_p(32516))  # IDI_INFORMATION
            data.szTip = 'Orbit'
            data.uFlags = 0x02 | 0x04  # NIF_ICON | NIF_TIP
            if not data.hIcon or not notify(0, ct.byref(data)):  # NIM_ADD
                return False
            self.icon = data
        self.icon.uFlags = 0x10  # NIF_INFO
        self.icon.szInfoTitle = 'Orbit'
        self.icon.szInfo = message[:200]
        self.icon.dwInfoFlags = 0x01 | 0x10  # NIIF_INFO | NIIF_NOSOUND
        if not notify(1, ct.byref(self.icon)):  # NIM_MODIFY
            self.close()
            return False
        if self.timer is not None:
            self.root.after_cancel(self.timer)
        self.timer = self.root.after(30000, self.close)
        return True

    def close(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.icon is not None:
            ct.windll.shell32.Shell_NotifyIconW(2, ct.byref(self.icon))  # NIM_DELETE
            self.icon = None
