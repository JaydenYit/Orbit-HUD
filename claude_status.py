"""Optional, session-only Claude Code status line. Keep only quota projections."""
import hashlib
import json
import secrets
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import claude_live
from claude_live import LIVE_NOTE
import placement
from providers import claude
from providers.model import Reading, describe, meter, read_json


def status_path():
    return placement.position_path().with_name('claude-usage.json')


def live_path():
    return status_path().with_name('claude-live.json')


def account_key(scope, salt):
    data = json.dumps(scope).encode()
    return hashlib.blake2b(data, key=bytes.fromhex(salt), digest_size=16).hexdigest()


def read_status(path, scope=None):
    unavailable = Reading(note='No Claude Code status-line quota.', provider=claude.NAME)
    try:
        data = read_json(path, cap=4096)
        if not isinstance(data, dict):
            return unavailable
        if scope is not None:
            salt = data.get('salt')
            if not isinstance(salt, str) or len(salt) != 32 or data.get('group') != account_key(scope, salt):
                return unavailable
        windows = []
        for key, label in claude.WINDOWS:
            item = data.get(key)
            if not isinstance(item, dict):
                continue
            window = meter(label, item.get('used'), item.get('reset'), item.get('observed'))
            if window:
                windows.append(window)
        note = LIVE_NOTE if scope else 'Claude Code status line.'
        return Reading(tuple(windows), note, claude.NAME, scope)
    except (OSError, ValueError, RecursionError):
        return unavailable


def store_status(path, reading):
    """Atomic replacement. Repeated status events must not renew unchanged samples."""
    previous = {} if reading.scope else {m.label: m for m in read_status(path).meters}
    data = {}
    for key, label in claude.WINDOWS:
        current = next((m for m in reading.meters if m.label == label), None)
        if current is None:
            continue
        old = previous.get(label)
        if old and (old.used, old.reset) == (current.used, current.reset):
            current = old
        data[key] = {'used': current.used, 'reset': current.reset, 'observed': current.observed}
    if not data:
        return
    if reading.scope:
        data['salt'] = secrets.token_hex(16)
        data['group'] = account_key(reading.scope, data['salt'])
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / 'quota.json'
        temp.write_text(json.dumps(data), encoding='utf-8')
        temp.replace(path)


def refresh_live():
    reading = claude_live.check(claude.default_path())
    if reading.meters:
        try:
            store_status(live_path(), reading)
        except OSError:
            return Reading(note='Claude quota could not be saved.', provider=claude.NAME)
    return reading


def read_widget(config):
    """Choose the newest usable snapshot, keeping account contexts separate."""
    cached = claude.read_claude(config)
    choices = [cached, read_status(status_path())]
    if live_path().is_file():
        try:
            scope = claude_live.account_scope(config)
            if scope:
                choices.append(read_status(live_path(), scope))
        except (OSError, ValueError, AttributeError, RecursionError):
            pass
    now = time.time()

    def newest(reading):
        return max((m.observed for m in reading.meters if describe(m, now)[0] is not None),
                   default=0)
    return max(choices, key=newest)


def activity_stamp(projects):
    """Compare metadata only. Never open a transcript or store its filename."""
    count = size = modified = 0
    for path in projects.glob('*/*.jsonl'):
        try:
            info = path.stat()
        except OSError:
            continue
        count += 1
        size += info.st_size
        modified = max(modified, info.st_mtime_ns)
    return count, size, modified


class AutoQuota:
    """Coalesce bursts of activity and also cover sessions without saved transcripts."""
    def __init__(self, config):
        self.config = config
        self.projects = config.parent / '.claude' / 'projects'
        self.last_activity = None
        self.last_attempt = None

    def due(self, now):
        if self.last_attempt is None or now - self.last_attempt >= 300:
            return True
        return now - self.last_attempt >= 30 and activity_stamp(self.projects) != self.last_activity

    def __call__(self):
        now = time.monotonic()
        if self.due(now):
            self.last_activity = activity_stamp(self.projects)
            self.last_attempt = now
            reading = refresh_live()
            if reading.meters:
                return reading
        return read_widget(self.config)


def hook():
    try:
        raw = sys.stdin.buffer.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError
        now = time.time()
        reading = claude.from_status_line(json.loads(raw), now)
        valid = [m for m in reading.meters if describe(m, now)[0] is not None]
        if not valid:
            print('Orbit | quota unavailable')
            return
        store_status(status_path(), reading)
        print('Orbit | ' + ' | '.join(f'{m.label} {m.remaining:.1f}% left' for m in valid))
    except (OSError, ValueError, RecursionError):
        print('Orbit | quota unavailable')


def session():
    """Only the explicitly launched Claude session uses this status line."""
    cli = shutil.which('claude')
    if not cli:
        raise SystemExit('Claude Code CLI is unavailable.')
    # Claude runs status commands through a shell, where forward slashes avoid escapes.
    command = subprocess.list2cmdline([Path(sys.executable).as_posix(), Path(__file__).resolve().as_posix()])
    settings = {'statusLine': {'type': 'command', 'command': command}}
    return subprocess.call([cli, '--settings', json.dumps(settings)])


if __name__ == '__main__':
    if sys.argv[1:] == ['--session']:
        raise SystemExit(session())
    hook()
