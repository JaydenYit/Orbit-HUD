"""A user-controlled, in-memory timeline for two independent CLI sessions."""
import queue
import threading
import tkinter as tk
from datetime import datetime

from providers import relay


COLORS = {'You': '#CFD9EB', 'Codex': '#5DDEBD', 'Claude': '#FFB384'}
BACKGROUND = '#10151D'
SURFACE = '#1B2431'
MUTED = '#A7B4C6'
TEXT = '#F1F5FA'
IDLE = 'Each send uses the receiving agent’s quota.'


class ChatWindow:
    def __init__(self, root, area, px):
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.title('Orbit · Codex & Claude')
        self.window.configure(bg=BACKGROUND)
        self.window.protocol('WM_DELETE_WINDOW', self.hide)
        self.window.bind('<Escape>', self.hide)
        width = min(px(500), area.right - area.left)
        height = min(px(600), area.bottom - area.top)
        x = area.left + (area.right - area.left - width) // 2
        y = area.top + (area.bottom - area.top - height) // 2
        self.window.geometry(f'{width}x{height}{x:+d}{y:+d}')
        self.window.minsize(min(px(420), width), min(px(360), height))
        self.pending = None
        self.last = None
        self.px = px
        self.target = None
        self.forwarding = False
        self.phase = 0
        self.status = tk.StringVar(self.window, value=IDLE)
        self.font = ('Segoe UI', -px(14))
        self.small = ('Segoe UI', -px(12))
        self.bold = ('Segoe UI Semibold', -px(13))
        pad = px(18)
        header = tk.Frame(self.window, bg=BACKGROUND)
        header.pack(fill='x', padx=pad, pady=(pad, 0))
        self.clear = self.button(header, 'Clear', self.reset)
        self.clear.pack(side='right')
        self.route = tk.Canvas(header, bg=BACKGROUND, highlightthickness=0,
                               height=px(38), width=1)
        self.route.pack(side='left', fill='x', expand=True)
        self.route.bind('<Configure>', self.draw_route)
        self.route.bind('<Map>', self.draw_route)
        self.route.bind('<Unmap>', self.pause_animation)
        self.animation = None
        self.notice = tk.Label(self.window, textvariable=self.status, bg=BACKGROUND,
                               fg=MUTED, justify='left', font=self.small)
        self.notice.pack(anchor='w', padx=pad, pady=(px(6), px(12)))
        self.window.bind('<Configure>', self.resize)

        body = tk.Frame(self.window, bg=BACKGROUND, highlightbackground='#273342',
                        highlightthickness=1)
        body.pack(fill='both', expand=True, padx=pad)
        self.timeline = tk.Text(body, bg=BACKGROUND, fg=TEXT, wrap='word', height=1, width=1,
                                font=self.font, padx=px(16), pady=px(4), relief='flat',
                                highlightthickness=1, highlightbackground=BACKGROUND,
                                highlightcolor=MUTED, state='disabled', cursor='arrow')
        self.timeline.pack(fill='both', expand=True)
        self.timeline.tag_configure('time', foreground=MUTED, font=self.small,
                                     spacing1=px(14), spacing3=px(5))
        self.timeline.tag_configure('message', spacing2=px(3), spacing3=px(12),
                                     lmargin1=px(18), lmargin2=px(18))
        for name, color in COLORS.items():
            self.timeline.tag_configure(name, foreground=color, font=self.bold)

        composer = tk.Frame(self.window, bg=SURFACE, highlightthickness=1,
                            highlightbackground='#314052')
        composer.pack(fill='x', padx=pad, pady=(px(12), pad))
        self.draft = tk.Text(composer, height=3, width=1, wrap='word', font=self.font,
                             bg=SURFACE, fg=TEXT, insertbackground=TEXT, relief='flat',
                             highlightthickness=1, highlightbackground=SURFACE,
                             highlightcolor=MUTED, padx=px(10), pady=px(9), undo=False)
        self.draft.pack(fill='x')
        self.draft.bind('<<Modified>>', self.update_hint)
        self.hint = tk.Label(self.draft, text='Type a question…', bg=SURFACE,
                             fg=MUTED, font=self.font, cursor='xterm')
        self.hint.bind('<Button-1>', lambda event: self.draft.focus_set())
        self.update_hint()
        row = tk.Frame(composer, bg=SURFACE)
        row.pack(fill='x', padx=px(10), pady=(0, px(10)))
        self.buttons = {}
        for name in ('Codex', 'Claude'):
            button = self.button(row, 'Ask ' + name, lambda p=name: self.ask(p), COLORS[name])
            button.pack(side='left', padx=(0, px(6)))
            self.buttons[name] = button
        self.forward = self.button(row, 'Forward reply', self.handoff)
        self.cancel = self.button(row, 'Stop', self.stop, '#FF9F9F')
        self.update_buttons()

    def button(self, parent, title, command, color=TEXT):
        return tk.Button(parent, text=title, command=command, font=self.bold, bg='#283547',
                         fg=color, activebackground='#3A4B61', activeforeground=color,
                         disabledforeground='#768396', cursor='hand2', relief='flat',
                         overrelief='flat', bd=0, highlightthickness=1, highlightcolor=color,
                         highlightbackground=parent.cget('bg'), padx=self.px(10),
                         pady=self.px(5))

    def resize(self, event):
        if event.widget == self.window:
            self.notice.config(wraplength=max(1, event.width - self.px(36)))

    def update_hint(self, event=None):
        if self.draft.edit_modified():
            self.draft.edit_modified(False)
        if self.draft.get('1.0', 'end-1c'):
            self.hint.place_forget()
        else:
            self.hint.place(x=self.px(9), y=self.px(7))

    def pause_animation(self, event=None):
        if self.animation:
            self.route.after_cancel(self.animation)
            self.animation = None

    def draw_route(self, event=None):
        self.pause_animation()
        route, px = self.route, self.px
        route.delete('all')
        y = px(19)
        left, right = px(14), min(route.winfo_width() - px(78), px(224))
        start, end = left + px(74), right - px(21)
        route.create_line(start, y, end, y, fill='#344458', width=px(2))
        for name, x in (('Codex', left), ('Claude', right)):
            color = COLORS[name]
            route.create_oval(x-px(11), y-px(11), x+px(11), y+px(11),
                              outline=color, width=px(2), fill='#293848' if name == self.target else '')
            route.create_oval(x-px(4), y-px(4), x+px(4), y+px(4), fill=color, outline='')
            route.create_text(x+px(18), y, text=name, font=self.bold, anchor='w', fill=TEXT)
        if self.forwarding and route.winfo_ismapped():
            if self.target == 'Codex':
                start, end = end, start
            x = start + (end - start) * self.phase / 25
            route.create_oval(x-px(4), y-px(4), x+px(4), y+px(4),
                              fill=COLORS[self.target], outline='', tags='pulse')
            self.phase = (self.phase + 1) % 26
            self.animation = route.after(45, self.draw_route)

    def show(self):
        self.window.deiconify()
        self.window.lift()
        self.draft.focus_set()

    def hide(self, event=None):
        self.window.withdraw()

    def update_buttons(self):
        busy = self.pending is not None
        for button in (*self.buttons.values(), self.clear):
            button.config(state='disabled' if busy else 'normal')
        self.forward.pack_forget()
        self.cancel.pack_forget()
        if busy:
            self.cancel.pack(side='right')
        elif self.last:
            self.forward.pack(side='right')
        self.draw_route()
        self.update_hint()
        self.forward.config(state='normal' if self.last and not busy else 'disabled',
                            text='Send to ' + self.last[0] if self.last else 'Forward reply',
                            fg=COLORS[self.last[0]] if self.last else TEXT,
                            highlightcolor=COLORS[self.last[0]] if self.last else TEXT)

    def add(self, sender, destination, text):
        heading = f'{sender} → {destination}\n'
        self.timeline.config(state='normal')
        self.timeline.insert('end', f'{datetime.now():%H:%M}    ', 'time')
        self.timeline.insert('end', '●   ' + heading, sender)
        self.timeline.insert('end', text + '\n', 'message')
        self.timeline.config(state='disabled')
        self.timeline.see('end')

    def ask(self, provider):
        message = self.draft.get('1.0', 'end-1c')
        if not message.strip():
            self.status.set('Type a question first.')
            return
        if self.send('You', provider, message):
            self.draft.delete('1.0', 'end')
            self.update_hint()

    def handoff(self):
        if self.last:
            target, sender, message = self.last
            self.send(sender, target, message)

    def send(self, sender, target, message):
        if self.pending is not None:
            return False
        self.last = None
        self.add(sender, target, message)
        self.pending = threading.Event()
        self.target = target
        self.forwarding = sender != 'You'
        self.phase = 0
        self.status.set(f'Waiting for {target}…')
        self.update_buttons()
        results = queue.Queue()
        worker = threading.Thread(target=self.request, args=(target, message, self.pending, results))
        worker.start()
        self.window.after(80, self.poll, target, results)
        return True

    @staticmethod
    def request(target, message, cancel, results):
        try:
            results.put(relay.reply(target, message, cancel))
        except Exception:
            results.put(None)

    def poll(self, target, results):
        try:
            answer = results.get_nowait()
        except queue.Empty:
            self.window.after(80, self.poll, target, results)
            return
        if self.pending.is_set():
            self.status.set('Stopped. The provider may already have counted the request.')
        elif answer:
            self.add(target, 'You', answer)
            other = 'Claude' if target == 'Codex' else 'Codex'
            self.last = (other, target, answer)
            self.status.set(f'Send to {other} forwards only the reply above and uses {other} quota.')
        else:
            self.status.set(f'{target} could not reply. Check its CLI sign-in and try again.')
        self.pending = None
        self.target = None
        self.forwarding = False
        self.update_buttons()

    def stop(self):
        if self.pending:
            self.pending.set()
            self.status.set('Stopping…')

    def reset(self):
        if self.pending:
            return
        self.last = None
        self.timeline.config(state='normal')
        self.timeline.delete('1.0', 'end')
        self.timeline.config(state='disabled')
        self.draft.delete('1.0', 'end')
        self.status.set(IDLE)
        self.update_buttons()
