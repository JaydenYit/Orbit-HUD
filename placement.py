"""Screen-edge placement in Windows desktop coordinates, including negative origins."""
import ctypes as ct
import json
import os
import tempfile
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WorkArea:
    left: int
    top: int
    right: int
    bottom: int
    dpi: int = 96

    def fit(self, x, y, width, height, *, snap=0):
        """Keep a window in the work area and snap its edges on release."""
        right = max(self.left, self.right - width)
        bottom = max(self.top, self.bottom - height)
        x = min(max(x, self.left), right)
        y = min(max(y, self.top), bottom)
        if x - self.left <= snap:
            x = self.left
        elif right - x <= snap:
            x = right
        if y - self.top <= snap:
            y = self.top
        elif bottom - y <= snap:
            y = bottom
        return x, y

    def panel(self, x, y, strip_width, strip_height, width, height, gap, *, horizontal=False):
        if horizontal:
            px = x + (strip_width - width) // 2
            return self.fit(px, y + strip_height + gap, width, height)
        left_space = x - self.left
        right_space = self.right - x - strip_width
        px = x - gap - width if left_space >= right_space else x + strip_width + gap
        py = y + (strip_height - height) // 2
        return self.fit(px, py, width, height)


class MonitorInfo(ct.Structure):
    _fields_ = [('size', wt.DWORD), ('monitor', wt.RECT), ('work', wt.RECT), ('flags', wt.DWORD)]


def enable_dpi_awareness():
    if os.name == 'nt':
        # Request per-monitor coordinates before Tk creates any windows.
        ct.windll.user32.SetProcessDpiAwarenessContext(ct.c_void_p(-4))


def work_area(root, point):
    if os.name == 'nt':
        user = ct.windll.user32
        user.MonitorFromPoint.restype = wt.HANDLE
        monitor = user.MonitorFromPoint(wt.POINT(*point), 2)  # Nearest display
        info = MonitorInfo(size=ct.sizeof(MonitorInfo))
        if user.GetMonitorInfoW(wt.HANDLE(monitor), ct.byref(info)):
            dpi = wt.UINT()
            vertical = wt.UINT()
            ct.windll.shcore.GetDpiForMonitor(wt.HANDLE(monitor), 0,
                                              ct.byref(dpi), ct.byref(vertical))
            rect = info.work
            return WorkArea(rect.left, rect.top, rect.right, rect.bottom, dpi.value or 96)
    return WorkArea(0, 0, root.winfo_screenwidth(), root.winfo_screenheight())


def move(window, x, y):
    if os.name == 'nt':
        # Tk interprets negative geometry offsets relative to the far edge.
        user = ct.windll.user32
        user.GetParent.restype = wt.HWND
        wrapper = user.GetParent(wt.HWND(window.winfo_id()))
        if wrapper and user.SetWindowPos(wt.HWND(wrapper), None, x, y, 0, 0, 0x15):
            return
    window.geometry(f'{x:+d}{y:+d}')


def round_corners(window, width, height, diameter):
    if os.name != 'nt':
        return
    user = ct.windll.user32
    user.GetParent.restype = wt.HWND
    wrapper = user.GetParent(wt.HWND(window.winfo_id()))
    if not wrapper:
        return
    gdi = ct.windll.gdi32
    gdi.CreateRoundRectRgn.restype = wt.HANDLE
    region = gdi.CreateRoundRectRgn(0, 0, width + 1, height + 1, diameter, diameter)
    if region and not user.SetWindowRgn(wt.HWND(wrapper), wt.HANDLE(region), True):
        gdi.DeleteObject(wt.HANDLE(region))


def position_path():
    base = Path(os.environ.get('LOCALAPPDATA', Path.home() / '.local' / 'share'))
    return base / 'AI Meter HUD' / 'position.json'


def load_position(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        x, y = data['x'], data['y']
        if all(type(n) is int and -100000 <= n <= 100000 for n in (x, y)):
            return x, y
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return None


def save_position(path, x, y):
    temp_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf-8') as temp:
            temp_path = Path(temp.name)
            json.dump({'x': x, 'y': y}, temp)
        temp_path.replace(path)
    except OSError:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
