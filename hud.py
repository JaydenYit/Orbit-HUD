"""Compact Orbit HUD. Tk owns the windows and all drawing on the main thread."""
import math
import queue
import sqlite3
import subprocess
import threading
import time
import tkinter as tk
import webbrowser
from functools import lru_cache
from pathlib import Path
from tkinter import messagebox

import claude_status
import chat
import placement
import windows
from history import History
from providers import claude, codex, grok
from providers.model import MAX_AGE, STALE_AFTER, describe
from refresh import Refresh


BG = '#151B25'
LINE = '#2C3544'
TEXT = '#F1F5FA'
MUTED = '#A7B4C6'
TRACK = '#344051'
RING_OPTIONS = (('Auto', None), ('5h', '5 hour'), ('7d', '7 day'))
PROVIDERS = (
    (codex.NAME, 'Codex', '#5DDEBD'),
    (grok.NAME, 'Grok Bot', '#B6A4FF'),
    (claude.NAME, 'Claude', '#FFB384'),
)


def summary(reading, now, choice=None):
    """Honor a pinned window, or select the lowest available percentage in Auto."""
    valid = []
    for meter in reading.meters:
        if choice is not None and meter.label != choice:
            continue
        remaining, detail = describe(meter, now)
        if remaining is not None:
            valid.append((remaining, meter.label, detail))
    return min(valid, key=lambda item: item[0], default=None)


def color_for(value, accent):
    if value is None:
        return MUTED
    if value <= 15:
        return '#FF8991'
    if value <= 35:
        return '#FFD080'
    return accent


@lru_cache(maxsize=24)
def ring_pixels(size, value, color):
    """Draw a smooth ring into a small Tk-compatible RGB image without extra packages."""
    def rgb(hex_color):
        return bytes.fromhex(hex_color[1:])

    background, track, active = map(rgb, (BG, TRACK, color))
    radius = size / 2 - 1
    thickness = size * 0.082
    center = size / 2
    pixels = bytearray(f'P6\n{size} {size}\n255\n', 'ascii')
    for y in range(size):
        dy = y + 0.5 - center
        for x in range(size):
            dx = x + 0.5 - center
            distance = math.hypot(dx, dy)
            coverage = min(1, radius - distance + 0.5, distance - radius + thickness + 0.5)
            if coverage <= 0:
                pixels.extend(background)
                continue
            fraction = (math.atan2(dx, -dy) / math.tau) % 1
            ink = active if value is not None and fraction < value / 100 else track
            pixels.extend(round(b + (a - b) * coverage) for a, b in zip(ink, background))
    return bytes(pixels)


class Hud:
    def __init__(self, root, sources, demo=False, *, reset_reader=None):
        self.root = root
        self.demo = demo
        self.chat = None
        self.refresh_state = Refresh(sources)
        self.reset_state = None
        if reset_reader and not demo:
            self.reset_state = Refresh({codex.NAME: reset_reader}, interval=300)
        self.reset_view = False
        self.readings = self.refresh_state.readings.copy()
        self.live_quota = None
        self.timer = None
        self.pinned = True
        self.drag = None
        self.dragged = False
        self.expanded = False
        self.hover_job = None
        self.images = {}
        self.position_file = placement.position_path()
        self.history_view = False
        self.settings_view = False
        self.confirm_clear = False
        self.alert_error = False
        self.startup_busy = False
        self.startup_error = False
        self.startup_results = queue.Queue()
        self.startup = windows.Startup(windows.startup_folder(), Path(__file__).with_name('ai_meter.py'))
        self.notifications = windows.Notifications(root)
        self.history = None
        if not demo:
            try:
                self.history = History(self.position_file.with_name('usage.sqlite3'))
            except (OSError, sqlite3.Error):
                pass
        self.ring_choices = self.history.ring_choices if self.history else {}
        self.panel = tk.Toplevel(root)
        for window, title in ((root, 'Orbit'), (self.panel, 'Orbit details')):
            window.withdraw()
            window.title(title + (' · DEMO' if demo else ''))
            window.overrideredirect(True)
            window.attributes('-topmost', True)
            window.configure(bg=BG)
            window.bind('<Enter>', self.enter)
            window.bind('<Leave>', self.leave)
            window.bind('<Escape>', self.collapse)
            window.bind('<Alt-F4>', self.close)

        self.strip = tk.Canvas(root, bg=BG, highlightthickness=0, cursor='fleur')
        self.strip.pack(fill='both', expand=True)
        self.strip.bind('<ButtonPress-1>', self.start_drag)
        self.strip.bind('<B1-Motion>', self.drag_strip)
        self.strip.bind('<ButtonRelease-1>', self.end_drag)
        self.strip.bind('<Button-3>', self.context_menu)
        self.details = tk.Canvas(self.panel, bg=BG, highlightthickness=0)
        self.details.pack(fill='both', expand=True)
        self.details.bind('<Button-3>', self.context_menu)
        actions = {
            'chat': self.open_chat,
            'close': self.close, 'refresh': self.refresh, 'pin': self.toggle_pin,
            'resets': self.show_resets, 'reset-alerts': self.toggle_reset_alerts,
            'claude-resets': lambda: webbrowser.open('https://claude.ai/settings/usage'),
            'grok-resets': lambda: webbrowser.open('https://grok.com/dashboard/usage'),
            'history': self.show_history, 'clear': self.clear_history, 'cancel': self.cancel_clear,
            'settings': self.show_settings, 'alerts': self.set_alerts, 'startup': self.toggle_startup,
            'less': lambda: self.set_alerts(-5), 'more': lambda: self.set_alerts(5),
        }
        for name in (codex.NAME, claude.NAME):
            for index, (_, window) in enumerate(RING_OPTIONS):
                actions[f'ring-{name}-{index}'] = lambda p=name, w=window: self.choose_ring(p, w)
        for tag, callback in actions.items():
            self.details.tag_bind(tag, '<Enter>', lambda event: self.details.configure(cursor='hand2'))
            self.details.tag_bind(tag, '<Leave>', lambda event: self.details.configure(cursor=''))
            self.details.tag_bind(tag, '<Button-1>', lambda event, action=callback: root.after_idle(action))

        saved = placement.load_position(self.position_file)
        self.area = placement.work_area(root, saved or (0, 0))
        self.horizontal = saved is not None and saved[1] == self.area.top
        self.resize()
        if saved is None:
            saved = (self.area.right - self.width - self.px(12),
                     (self.area.top + self.area.bottom - self.height) // 2)
        self.x, self.y = self.area.fit(*saved, self.width, self.height)
        root.deiconify()
        root.update_idletasks()
        self.place_strip()
        self.draw_strip()
        self.tick()
        self.root.after(2000, self.check_display)
        if isinstance(sources[claude.NAME], claude_status.AutoQuota):
            self.root.after(5000, self.check_claude_activity)

    def px(self, value):
        return round(value * self.area.dpi / 96)

    def font(self, size, bold=False):
        return ('Segoe UI Semibold' if bold else 'Segoe UI', -self.px(size))

    def resize(self):
        if self.horizontal:
            self.width = self.px(270 if self.demo else 226)
            self.height = self.px(84)
        else:
            self.width = self.px(84)
            self.height = self.px(247 if self.demo else 226)
        self.root.geometry(f'{self.width}x{self.height}')
        self.root.update_idletasks()
        placement.round_corners(self.root, self.width, self.height, self.px(28))

    def place_strip(self):
        placement.move(self.root, self.x, self.y)

    def draw_strip(self):
        c = self.strip
        c.delete('all')
        self.images.clear()
        self.rings = []
        for offset in (-6, 0, 6):
            x, y = (10, 42 + offset) if self.horizontal else (42 + offset, 10)
            x, y = self.px(x), self.px(y)
            r = self.px(1.5)
            c.create_oval(x - r, y - r, x + r, y + r, fill='#7D899D', outline='')
        for index, (_, label, _) in enumerate(PROVIDERS):
            if self.horizontal:
                x, y = self.px(50 + index * 70), self.px(32)
            else:
                x, y = self.px(42), self.px(43 + index * 68)
            image = c.create_image(x, y)
            text = c.create_text(x, y)
            self.rings.append((image, text))
            c.create_text(x, y + self.px(32), text=label, fill=MUTED, font=self.font(11, True))
        if self.demo:
            x, y = (243, 42) if self.horizontal else (42, 232)
            c.create_text(self.px(x), self.px(y), text='DEMO', fill='#FFD080', font=self.font(11, True))
        self.ring_values = {}
        self.update_strip(time.time())

    def update_strip(self, now):
        for (name, _, accent), (image, text) in zip(PROVIDERS, self.rings):
            selected = summary(self.readings[name], now, self.ring_choices.get(name))
            value = selected[0] if selected else None
            if name in self.ring_values and self.ring_values[name] == value:
                continue
            self.ring_values[name] = value
            color = color_for(value, accent)
            size = self.px(48)
            picture = tk.PhotoImage(master=self.strip, data=ring_pixels(size, value, color), format='PPM')
            self.strip.itemconfigure(image, image=picture)
            self.images[name] = picture
            label = '—' if value is None else f'{value:.0f}%'
            font = self.font(12 if value is not None and value >= 99.5 else 13, True)
            self.strip.itemconfigure(text, text=label, fill=TEXT if selected else MUTED, font=font)

    def detail_layout(self):
        return tuple((tuple(m.label for m in r.meters), r.note if not r.meters else '')
                     for r in self.readings.values())

    def draw_details(self):
        c = self.details
        c.delete('all')
        self.layout = self.detail_layout()
        self.rows = {}
        self.row_values = {}
        width = self.px(324)
        margin = self.px(18)
        end = width - margin
        c.create_text(margin, self.px(24), text='Orbit', fill=TEXT, anchor='w',
                      font=self.font(17, True))
        if self.demo:
            c.create_text(self.px(110), self.px(25), text='DEMO', fill='#FFD080',
                          font=self.font(11, True))
        self.action('close', '×', end - self.px(12), self.px(24), 24, size=21)
        if not self.demo:
            self.action('resets', 'Usage' if self.reset_view else 'Resets',
                        end - self.px(206), self.px(24), 62)
        self.action('history', 'Usage' if self.history_view else 'History',
                    end - self.px(133), self.px(24), 66)
        self.action('settings', 'Usage' if self.settings_view else 'Settings',
                    end - self.px(58), self.px(24), 70)
        if self.reset_view:
            height = self.draw_resets(margin, end)
        elif self.settings_view:
            height = self.draw_settings(margin, end)
        elif self.history_view:
            try:
                height = self.draw_history(time.time(), margin, end)
            except sqlite3.Error:
                self.disable_history()
                self.draw_details()
                return
        else:
            height = self.draw_usage(margin, end)
        # Keep the header under the cursor when a shorter tab replaces Usage.
        if self.panel.winfo_ismapped():
            height = max(height, self.panel.winfo_height())
        self.panel.geometry(f'{width}x{height}')
        self.panel.update_idletasks()
        placement.round_corners(self.panel, width, height, self.px(28))
        point = self.area.panel(self.x, self.y, self.width, self.height, width, height, self.px(6),
                                horizontal=self.horizontal)
        placement.move(self.panel, *point)

    def draw_usage(self, margin, end):
        c = self.details
        y = self.px(47)
        for name, _, accent in PROVIDERS:
            reading = self.readings[name]
            c.create_line(margin, y, end, y, fill=LINE)
            y += self.px(21)
            c.create_oval(margin, y - self.px(4), margin + self.px(8), y + self.px(4),
                          fill=accent, outline='')
            c.create_text(margin + self.px(16), y, text=name, anchor='w',
                          fill=TEXT, font=self.font(14, True))
            if name == grok.NAME:
                c.create_text(end, y, anchor='e', fill='#FFD080', font=self.font(11), tags=name)
            else:
                self.draw_ring_options(name, y, end, accent)
            y += self.px(17)
            if not reading.meters:
                note = c.create_text(margin, y, text=reading.note, fill=MUTED, anchor='nw',
                                     font=self.font(12), width=end - margin)
                y = c.bbox(note)[3] + self.px(14)
                continue
            for index, meter in enumerate(reading.meters):
                title = c.create_text(margin, y, text=meter.label, anchor='nw', fill=TEXT)
                marker = c.create_text(margin + self.px(70), y + self.px(1), text='On ring',
                                       anchor='nw', fill=MUTED, font=self.font(11))
                quota = c.create_text(end, y, anchor='ne', font=self.font(13, True))
                detail = c.create_text(margin, y + self.px(19), anchor='nw',
                                       fill=MUTED, font=self.font(12))
                self.rows[name, index] = (title, marker, quota, detail)
                y += self.px(43)
            y += self.px(5)
        c.create_line(margin, y, end, y, fill=LINE)
        self.action('refresh', 'Refresh', margin + self.px(46), y + self.px(27), 92)
        if not self.demo:
            self.action('chat', 'Chat', margin + self.px(142), y + self.px(27), 76)
        self.action('pin', 'On top ✓' if self.pinned else 'On top',
                    end - self.px(48), y + self.px(27), 96)
        self.update_details(time.time())
        return y + self.px(54)

    def draw_ring_options(self, name, y, end, accent):
        choice = self.ring_choices.get(name)
        for index, (label, window) in enumerate(RING_OPTIONS):
            x = end - self.px(120 - index * 48)
            tag = f'ring-{name}-{index}'
            active = choice == window
            self.action(tag, label, x, y, 44)
            self.details.itemconfigure(tag, fill=accent if active else LINE)
            self.details.itemconfigure(tag + '-label', fill=BG if active else TEXT)

    def choose_ring(self, name, window):
        if self.history:
            try:
                self.history.set_ring_choice(name, window)
            except sqlite3.Error:
                self.disable_history()
        if not self.history:
            if window is None:
                self.ring_choices.pop(name, None)
            else:
                self.ring_choices[name] = window
        self.update_strip(time.time())
        if self.expanded:
            self.draw_details()

    def check_claude_activity(self):
        reader = self.refresh_state.sources[claude.NAME]
        if claude.NAME not in self.refresh_state.pending and reader.due(time.monotonic()):
            self.refresh_state.request_one(claude.NAME, reader, time.time())
        self.root.after(5000, self.check_claude_activity)

    def show_resets(self):
        self.settings_view = False
        self.history_view = False
        self.confirm_clear = False
        self.reset_view = not self.reset_view
        if self.reset_view and self.reset_state:
            self.reset_state.request(time.time())
            self.reset_state.last_tick = time.time()
        self.draw_details()

    def draw_resets(self, margin, end):
        c = self.details
        y = self.px(53)
        c.create_text(margin, y, text='Free one-time resets', fill=TEXT, anchor='nw',
                      font=self.font(14, True))
        y += self.px(28)
        c.create_line(margin, y, end, y, fill=LINE)
        y += self.px(14)
        c.create_text(margin, y, text=codex.NAME, anchor='nw', fill=TEXT, font=self.font(13, True))
        y += self.px(23)
        state = self.reset_state or self.refresh_state
        reading = state.readings[codex.NAME]
        if codex.NAME in state.pending:
            lines = ['Checking saved resets…']
        elif reading.saved_resets is None:
            lines = ['Reset balance unavailable']
        else:
            lines = reading.saved_resets.lines(time.time())
        for index, line in enumerate(lines):
            c.create_text(margin, y, text=line, anchor='nw',
                          fill=PROVIDERS[0][2] if index == 0 and reading.saved_resets else MUTED,
                          font=self.font(13 if index == 0 else 12, index == 0))
            y += self.px(20)
        y += self.px(10)
        for name, tag in ((grok.NAME, 'grok-resets'), (claude.NAME, 'claude-resets')):
            c.create_line(margin, y, end, y, fill=LINE)
            y += self.px(25)
            c.create_text(margin, y, text=name, anchor='w', fill=TEXT, font=self.font(13, True))
            self.action(tag, 'View usage ↗', end - self.px(55), y, 110)
            y += self.px(24)
        if self.history:
            y += self.px(12)
            c.create_line(margin, y, end, y, fill=LINE)
            y += self.px(25)
            c.create_text(margin, y, text='Codex reset alerts', anchor='w', fill=TEXT,
                          font=self.font(13, True))
            self.action('reset-alerts', 'On' if self.history.reset_alerts else 'Off',
                        end - self.px(30), y, 60)
            note = 'New resets · reminders at 24h and 1h'
            if self.alert_error:
                note = 'Windows could not deliver the alert.'
            c.create_text(margin, y + self.px(20), text=note, anchor='nw', fill=MUTED,
                          font=self.font(12))
            y += self.px(40)
        return y + self.px(6)

    def toggle_reset_alerts(self):
        if self.history:
            try:
                self.history.set_reset_alerts(not self.history.reset_alerts)
            except sqlite3.Error:
                self.disable_history()
            self.draw_details()

    def show_settings(self):
        self.reset_view = False
        self.settings_view = not self.settings_view
        self.history_view = False
        self.confirm_clear = False
        self.draw_details()

    def set_alerts(self, change=0):
        if not self.history or not self.settings_view:
            return
        enabled = self.history.alerts_enabled if change else not self.history.alerts_enabled
        threshold = min(95, max(5, self.history.threshold + change))
        try:
            self.history.set_alerts(enabled, threshold)
        except sqlite3.Error:
            self.disable_history()
        self.alert_error = False
        self.draw_details()

    def toggle_startup(self):
        if self.demo or self.startup_busy or not self.settings_view:
            return
        self.startup_busy = True
        self.startup_error = False
        enable = not self.startup.enabled()
        self.draw_details()
        threading.Thread(target=self.change_startup, args=(enable,)).start()
        self.root.after(100, self.poll_startup)

    def change_startup(self, enable):
        try:
            self.startup.set_enabled(enable)
        except (OSError, subprocess.SubprocessError):
            self.startup_results.put(False)
        else:
            self.startup_results.put(True)

    def poll_startup(self):
        try:
            self.startup_error = not self.startup_results.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll_startup)
            return
        self.startup_busy = False
        if self.expanded and self.settings_view:
            self.draw_details()

    def draw_settings(self, margin, end):
        c = self.details
        y = self.px(52)
        if self.demo:
            c.create_text(margin, y, text='Settings are disabled in demo mode.',
                          fill=MUTED, anchor='nw', font=self.font(12))
            return y + self.px(40)
        if self.history:
            c.create_text(margin, y + self.px(15), text='Low-quota alerts', fill=TEXT,
                          anchor='w', font=self.font(14, True))
            self.action('alerts', 'On' if self.history.alerts_enabled else 'Off',
                        end - self.px(30), y + self.px(15), 60)
            y += self.px(43)
            c.create_text(margin, y, text='Remaining quota', anchor='w', fill=MUTED, font=self.font(12))
            self.action('less', '−', end - self.px(94), y, 28, size=16)
            c.create_text(end - self.px(54), y, text=f'{self.history.threshold}%',
                          fill=TEXT, font=self.font(13, True))
            self.action('more', '+', end - self.px(14), y, 28, size=16)
            y += self.px(24)
            info = ('Windows could not deliver the alert.' if self.alert_error
                    else 'One alert per window when usage crosses the limit.')
            note = c.create_text(margin, y, text=info, anchor='nw', fill=MUTED,
                                 font=self.font(12), width=end - margin)
            y = c.bbox(note)[3] + self.px(15)
        else:
            c.create_text(margin, y, text='Local storage unavailable. Alerts disabled.',
                          anchor='nw', fill=MUTED, font=self.font(12))
            y += self.px(32)
        c.create_line(margin, y, end, y, fill=LINE)
        y += self.px(28)
        c.create_text(margin, y, text='Start with Windows', anchor='w', fill=TEXT,
                      font=self.font(14, True))
        if self.startup.path is not None:
            label = 'Saving…' if self.startup_busy else ('On' if self.startup.enabled() else 'Off')
            self.action('startup', label, end - self.px(36), y, 72)
        else:
            c.create_text(end, y, text='Unavailable', anchor='e', fill=MUTED, font=self.font(12))
        if self.startup_error:
            y += self.px(25)
            c.create_text(margin, y, text='Could not update the Startup shortcut.', anchor='w',
                          fill=MUTED, font=self.font(12))
        return y + self.px(30)

    def show_history(self):
        self.reset_view = False
        self.settings_view = False
        self.history_view = not self.history_view
        self.confirm_clear = False
        self.draw_details()

    def clear_history(self):
        if not self.history or not self.history_view:
            return
        if self.confirm_clear:
            try:
                self.history.clear()
            except sqlite3.Error:
                self.disable_history()
            self.confirm_clear = False
        else:
            self.confirm_clear = True
        self.draw_details()

    def disable_history(self):
        self.history.close()
        self.history = None

    def draw_history(self, now, margin, end):
        c = self.details
        y = self.px(50)
        if not self.history:
            message = 'History is disabled in demo mode.' if self.demo else 'Local history unavailable.'
            c.create_text(margin, y, text=message, anchor='nw', fill=MUTED, font=self.font(13))
            return y + self.px(40)

        c.create_text(margin, y, text='Usage · last 30 days', anchor='nw',
                      fill=MUTED, font=self.font(12))
        y += self.px(26)
        for name, _, accent in PROVIDERS:
            reading = self.readings[name]
            c.create_line(margin, y, end, y, fill=LINE)
            y += self.px(12)
            c.create_text(margin, y, text=name, fill=accent, anchor='nw', font=self.font(14, True))
            y += self.px(24)
            if not reading.meters:
                c.create_text(margin, y, text='No current windows', anchor='nw',
                              fill=MUTED, font=self.font(12))
                y += self.px(28)
            for meter in reading.meters:
                trend = self.history.trend(reading, meter, now)
                count = len(trend.samples)
                label = f'{meter.label} · {count} sample' + ('s' if count != 1 else '')
                c.create_text(margin, y, text=label, fill=TEXT, anchor='nw', font=self.font(12, True))
                if count:
                    self.sparkline(trend.samples, end - self.px(78), y, accent)
                detail = trend.text(now)
                if count and not reading.scope:
                    detail = 'Insufficient history · account unknown'
                c.create_text(margin, y + self.px(18), text=detail, anchor='nw',
                              fill=MUTED, font=self.font(12))
                y += self.px(44)
            y += self.px(4)
        c.create_line(margin, y, end, y, fill=LINE)
        if self.confirm_clear:
            self.action('clear', 'Confirm clear', margin + self.px(56), y + self.px(27), 112)
            self.action('cancel', 'Cancel', end - self.px(40), y + self.px(27), 80)
        else:
            self.action('clear', 'Clear history', margin + self.px(56), y + self.px(27), 112)
        return y + self.px(54)

    def sparkline(self, samples, x, y, color):
        start, end = samples[0][0], samples[-1][0]
        points = []
        for timestamp, used in samples:
            fraction = (timestamp - start) / (end - start) if end > start else 1
            points.extend((x + self.px(76 * fraction), y + self.px(24 * (1 - used / 100))))
        if len(points) > 2:
            self.details.create_line(*points, fill=color, width=self.px(1.5))
        px, py = points[-2:]
        radius = self.px(2)
        self.details.create_oval(px - radius, py - radius, px + radius, py + radius,
                                 fill=color, outline='')

    def cancel_clear(self):
        self.confirm_clear = False
        self.draw_details()

    def update_details(self, now):
        c = self.details
        slow = self.refresh_state.slow_sources(now)
        for name, _, accent in PROVIDERS:
            reading = self.readings[name]
            status = 'Slow read' if name in slow else reading.plan
            if name == grok.NAME and c.itemcget(name, 'text') != status:
                c.itemconfigure(name, text=status)
            choice = self.ring_choices.get(name)
            selected = summary(reading, now, choice)
            for index, meter in enumerate(reading.meters):
                title, marker, quota, detail = self.rows[name, index]
                remaining, text = describe(meter, now)
                if name == grok.NAME and 'refresh source' in text:
                    text = text.replace('refresh source', 'Grok Bot → Settings → Usage')
                shown = meter.label == choice if choice else selected is not None and meter.label == selected[1]
                previous = self.row_values.get((name, index))
                if previous != (remaining, shown):
                    self.row_values[name, index] = (remaining, shown)
                    c.itemconfigure(title, font=self.font(13, shown))
                    visible = shown and (choice is not None or len(reading.meters) > 1)
                    c.itemconfigure(marker, state='normal' if visible else 'hidden')
                    value = 'Unavailable' if remaining is None else f'{remaining:.1f}% left'
                    c.itemconfigure(quota, text=value, fill=color_for(remaining, accent))
                if c.itemcget(detail, 'text') != text:
                    c.itemconfigure(detail, text=text)
        busy = self.refresh_state.pending.keys() - slow
        button = 'Reading…' if busy else 'Refresh'
        if c.itemcget('refresh-label', 'text') != button:
            c.itemconfigure('refresh-label', text=button)

    def action(self, tag, text, x, y, width, size=12):
        c = self.details
        half = self.px(width / 2)
        h = self.px(14)
        fill = BG if tag == 'close' else LINE
        c.create_rectangle(x - half, y - h, x + half, y + h, fill=fill, outline='', tags=tag)
        c.create_text(x, y, text=text, fill=TEXT, font=self.font(size, True), tags=(tag, tag + '-label'))

    def cancel_hover(self):
        if self.hover_job is not None:
            self.root.after_cancel(self.hover_job)
            self.hover_job = None

    def enter(self, event):
        self.cancel_hover()
        if not self.expanded and self.drag is None:
            self.hover_job = self.root.after(140, self.expand)

    def leave(self, event):
        if self.expanded:
            self.cancel_hover()
            delay = 1200 if self.reset_view else 320
            self.hover_job = self.root.after(delay, self.collapse_if_outside)

    def contains_pointer(self, window):
        x, y = self.root.winfo_pointerxy()
        left, top = window.winfo_rootx(), window.winfo_rooty()
        return left <= x < left + window.winfo_width() and top <= y < top + window.winfo_height()

    def expand(self):
        self.hover_job = None
        if self.drag is not None or not self.contains_pointer(self.root):
            return
        self.expanded = True
        self.draw_details()
        self.panel.deiconify()
        self.panel.lift()

    def collapse_if_outside(self):
        self.hover_job = None
        if not self.contains_pointer(self.root) and not self.contains_pointer(self.panel):
            self.collapse()

    def collapse(self, event=None):
        self.cancel_hover()
        if self.expanded:
            self.expanded = False
            self.history_view = False
            self.reset_view = False
            self.settings_view = False
            self.confirm_clear = False
            self.panel.withdraw()

    def start_drag(self, event):
        self.cancel_hover()
        self.dragged = False
        self.drag = (event.x_root - self.x, event.y_root - self.y)

    def drag_strip(self, event):
        if self.drag is None:
            return
        x, y = event.x_root - self.drag[0], event.y_root - self.drag[1]
        if not self.dragged and max(abs(x - self.x), abs(y - self.y)) < self.px(3):
            return
        self.dragged = True
        self.collapse()
        area = placement.work_area(self.root, (event.x_root, event.y_root))
        horizontal = y <= area.top + round(18 * area.dpi / 96)
        if self.set_layout(area, horizontal):
            # Keep the grabbed point inside the strip after its dimensions change.
            dx = min(self.width - 1, self.drag[0]) if horizontal else self.width // 2
            dy = min(self.height - 1, max(0, event.y_root - area.top)) if horizontal else self.drag[1]
            self.drag = dx, dy
            x, y = event.x_root - dx, event.y_root - dy
        self.x, self.y = x, area.top if horizontal else y
        self.place_strip()

    def end_drag(self, event):
        if self.drag is None:
            return
        if self.dragged:
            self.drag_strip(event)
            self.reposition(self.area, snap=self.px(18))
            if not self.demo:
                placement.save_position(self.position_file, self.x, self.y)
        self.drag = None
        self.enter(event)

    def set_layout(self, area, horizontal):
        changed = self.horizontal != horizontal or self.area.dpi != area.dpi
        self.area = area
        self.horizontal = horizontal
        if changed:
            self.resize()
            self.draw_strip()
        return changed

    def reposition(self, area, snap=0):
        self.set_layout(area, self.horizontal)
        if self.horizontal:
            self.y = area.top
        self.x, self.y = self.area.fit(self.x, self.y, self.width, self.height, snap=snap)
        self.place_strip()
        if self.expanded:
            self.draw_details()

    def check_display(self):
        if self.drag is None:
            area = placement.work_area(self.root, (self.x + self.width // 2, self.y + self.height // 2))
            if area != self.area:
                self.reposition(area)
        self.root.after(2000, self.check_display)

    def toggle_pin(self):
        self.pinned = not self.pinned
        for window in (self.root, self.panel):
            window.attributes('-topmost', self.pinned)
        if self.expanded:
            self.details.itemconfigure('pin-label', text='On top ✓' if self.pinned else 'On top')

    def open_chat(self):
        if self.demo:
            return
        self.collapse()
        if self.chat is None:
            self.chat = chat.ChatWindow(self.root, self.area, self.px)
        self.chat.show()

    def context_menu(self, event):
        self.collapse()
        menu = tk.Menu(self.root, tearoff=False)
        menu.add_command(label='Refresh', command=self.refresh)
        if not self.demo:
            menu.add_command(label='Codex & Claude chat', command=self.open_chat)
        menu.add_command(label='Unpin' if self.pinned else 'Always on top', command=self.toggle_pin)
        menu.add_separator()
        menu.add_command(label='Quit Orbit', command=self.close)
        menu.tk_popup(event.x_root, event.y_root)

    def refresh(self):
        now = time.time()
        self.refresh_state.request(now)
        if self.reset_state and self.monitoring_resets():
            self.reset_state.request(now)
        self.root.after_cancel(self.timer)
        self.timer = self.root.after(0, self.tick)

    def monitoring_resets(self):
        return self.reset_view or (self.history is not None and self.history.reset_alerts)

    def update_quota(self, now, completed):
        """Reuse the quota from the existing reset check without another CLI call."""
        self.readings.update(self.refresh_state.readings)
        if not self.reset_state:
            return completed
        if not self.monitoring_resets():
            self.live_quota = None
            return []
        updates = self.reset_state.advance(now)
        for reading in updates:
            if reading.meters:
                self.live_quota = reading
                # Check at the reset boundary if it comes before the next poll.
                for meter in reading.meters:
                    if meter.reset and now < meter.reset < self.reset_state.next_due:
                        self.reset_state.next_due = meter.reset
            elif reading.saved_resets is not None:
                self.live_quota = None
        current = codex.preferred_quota(self.readings[codex.NAME], self.live_quota, now)
        self.readings[codex.NAME] = current
        if updates or any(r.provider == codex.NAME for r in completed):
            completed[:] = [r for r in completed if r.provider != codex.NAME]
            if current.meters:
                completed.append(current)
        return updates

    def tick(self):
        now = time.time()
        completed = self.refresh_state.advance(now)
        reset_updates = self.update_quota(now, completed)
        if self.history and completed:
            alerts = []
            try:
                for reading in completed:
                    alerts.extend(self.history.record(reading, now))
            except sqlite3.Error:
                self.disable_history()
            if alerts:
                self.alert_error = not self.notifications.send('\n'.join(alerts))
                if self.expanded and self.settings_view:
                    self.draw_details()
        self.update_strip(now)
        if self.history and self.history.reset_alerts:
            try:
                for reading in reset_updates:
                    if reading.saved_resets is not None:
                        self.alert_error = not self.history.notify_resets(reading, now, self.notifications.send)
            except sqlite3.Error:
                self.disable_history()
        if self.expanded and self.reset_view:
            if reset_updates:
                self.draw_details()
        elif self.expanded and self.history_view:
            if completed:
                self.draw_details()
        elif self.expanded and not self.settings_view:
            if self.layout != self.detail_layout():
                self.draw_details()
            else:
                self.update_details(now)

        # Poll promptly while reads are active, then fall back to a one-second clock.
        pending = self.refresh_state.pending.keys() - self.refresh_state.slow_sources(now)
        if (self.monitoring_resets() and self.reset_state and self.reset_state.pending
                and not self.reset_state.slow_sources(now)):
            pending.add(codex.NAME)
        delay = min(0.08 if pending else 1.0, self.refresh_state.next_due - now)
        for reading in self.readings.values():
            for meter in reading.meters:
                for boundary in (meter.reset, meter.expires, meter.observed + STALE_AFTER,
                                 meter.observed + MAX_AGE):
                    if boundary is not None and now < boundary:
                        delay = min(delay, boundary - now)
        elapsed = time.time() - now
        self.timer = self.root.after(max(1, math.ceil((delay - elapsed) * 1000)), self.tick)

    def close(self, event=None):
        if self.chat:
            self.chat.stop()
        self.notifications.close()
        if self.history:
            self.disable_history()
        self.root.destroy()


def prompt_for_shortcut(root):
    def ask():
        return messagebox.askyesno(
            'Orbit', 'Create an Orbit shortcut on your desktop?',
            parent=root, default=messagebox.NO,
        )

    try:
        windows.offer_desktop_shortcut(
            placement.position_path().parent, Path(__file__).with_name('ai_meter.py'), ask,
        )
    except (OSError, subprocess.TimeoutExpired):
        messagebox.showwarning(
            'Orbit', 'Could not set up the desktop shortcut. You can still open Orbit with Start_AI_Meter.bat.',
            parent=root,
        )


def run(sources, demo=False, *, reset_reader=None):
    instance = None if demo else windows.SingleInstance()
    try:
        if instance and instance.duplicate:
            return
        placement.enable_dpi_awareness()
        root = tk.Tk()
        Hud(root, sources, demo, reset_reader=reset_reader)
        if not demo:
            root.after_idle(prompt_for_shortcut, root)
        root.mainloop()
    finally:
        if instance:
            instance.close()
