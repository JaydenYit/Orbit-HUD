"""Codex quota from recent session events or the opt-in Codex App Server."""
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .model import Reading, SavedResets, describe, is_fresh, meter, stamp

NAME = 'ChatGPT / Codex'
TAIL_BYTES = 4 * 1024 * 1024


def default_path():
    return Path(os.environ.get('CODEX_HOME', Path.home() / '.codex'))


def cli_path():
    """Resolve the CLI even when Explorer did not inherit Codex Desktop's PATH."""
    executable = shutil.which('codex.exe' if os.name == 'nt' else 'codex')
    if executable or os.name != 'nt':
        return executable
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    try:
        result = subprocess.run(
            [str(shell), '-NoProfile', '-NonInteractive', '-Command',
             '(Get-AppxPackage -Name OpenAI.Codex).InstallLocation'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=8, check=True,
        )
        location = Path(result.stdout.decode().strip())
        bundled = location / 'app' / 'resources' / 'codex.exe'
        if location.is_absolute() and bundled.is_file():
            return str(bundled)
    except (OSError, UnicodeError, subprocess.SubprocessError):
        pass
    return None


def window_label(minutes, default):
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
        return default
    if not 0 < minutes <= 525600:
        return default
    if minutes % 1440 == 0:
        return f'{minutes / 1440:g} day'
    if minutes % 60 == 0:
        return f'{minutes / 60:g} hour'
    return f'{minutes:g} min'


def _windows(limits, observed, *, server=False):
    if not isinstance(limits, dict) or observed is None:
        return ()
    bucket = limits.get('limitId' if server else 'limit_id')
    if bucket not in (None, 'codex'):
        return ()
    meters = []
    for key in ('primary', 'secondary'):
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        minutes = window.get('windowDurationMins' if server else 'window_minutes')
        used = window.get('usedPercent' if server else 'used_percent')
        reset = window.get('resetsAt' if server else 'resets_at')
        delay = window.get('resets_in_seconds')
        if reset is None and delay is not None:
            if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not 0 <= delay <= 31536000:
                continue
            reset = observed + delay
        reading = meter(window_label(minutes, key.title()), used, reset, observed)
        if reading:
            meters.append(reading)
    return tuple(meters)


def codex_from_event(event):
    if not isinstance(event, dict) or event.get('type') != 'event_msg':
        return ()
    payload = event.get('payload')
    if not isinstance(payload, dict) or payload.get('type') != 'token_count':
        return ()
    return _windows(payload.get('rate_limits'), stamp(event.get('timestamp')))


def _latest_snapshot(path):
    with path.open('rb') as stream:
        size = stream.seek(0, 2)
        start = max(0, size - TAIL_BYTES)
        stream.seek(max(0, start - 1))
        data = stream.read(TAIL_BYTES + 1)
    if start:
        data = data.partition(b'\n')[2]
    for line in reversed(data.splitlines()):
        if b'"token_count"' not in line or b'"rate_limits"' not in line:
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        meters = codex_from_event(event)
        if meters:
            return meters
    return ()


def read_codex(home):
    root = home / 'sessions'
    if not root.is_dir():
        return Reading(note='Open Codex and run a task first.', provider=NAME)
    candidates = []
    for path in root.glob('*/*/*/rollout-*.jsonl'):
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue
    candidates.sort(reverse=True)
    newest = ()
    for _, path in candidates[:12]:
        try:
            meters = _latest_snapshot(path)
        except OSError:
            continue
        if meters and (not newest or meters[0].observed > newest[0].observed):
            newest = meters
    note = 'Local Codex snapshot; run a task to update.' if newest else 'No quota snapshot yet. Run a Codex task.'
    return Reading(newest, note, NAME)


def preferred_quota(local, live, now):
    """Keep one coherent snapshot and prefer current windows over expired ones."""
    if not live or not live.meters:
        return local

    def priority(reading):
        valid = [m.observed for m in reading.meters if describe(m, now)[0] is not None]
        return (any(is_fresh(m, now) for m in reading.meters), len(valid), max(valid, default=0))

    return max((live, local), key=priority)


def server_windows(result, observed):
    """Prefer the explicit Codex bucket when multiple model limits are present."""
    if not isinstance(result, dict):
        return ()
    buckets = result.get('rateLimitsByLimitId')
    if buckets is not None:
        if not isinstance(buckets, dict):
            return ()
        limits = buckets.get('codex')
    else:
        limits = result.get('rateLimits')
        if not isinstance(limits, dict) or limits.get('limitId') != 'codex':
            return ()
    return _windows(limits, observed, server=True)


def saved_resets(result):
    """Project only availability and expiry. Never retain redeemable IDs."""
    if not isinstance(result, dict):
        return None
    data = result.get('rateLimitResetCredits')
    if not isinstance(data, dict):
        return None
    count = data.get('availableCount')
    if type(count) is not int or count < 0:
        return None
    credits = data.get('credits')
    if not isinstance(credits, list):
        return SavedResets(count)
    entries = []
    for item in credits:
        if not isinstance(item, dict) or item.get('status') != 'available':
            continue
        expiry = stamp(item.get('expiresAt'))
        identifier = item.get('id')
        # Only an opaque fingerprint is needed to recognize replacement grants.
        key = hashlib.blake2b(identifier.encode(), digest_size=16).hexdigest() if isinstance(identifier, str) and identifier else ''
        entries.append((expiry, key))
    entries.sort(key=lambda pair: pair[0] if pair[0] is not None else float('inf'))
    return SavedResets(count, tuple(t for t, _ in entries[:count]),
                       tuple(k for _, k in entries[:count]))


def read_server(home):
    """Read quota and saved resets. The CLI owns authentication and transport."""
    unavailable = Reading(note='Codex App Server quota unavailable.', provider=NAME)
    executable = cli_path()
    if not executable or not home.is_dir():
        return unavailable
    requests = [
        {'method': 'initialize', 'id': 1, 'params': {
            'clientInfo': {'name': 'ai_meter_hud', 'version': '0.2.0'}
        }},
        {'method': 'initialized', 'params': {}},
        {'method': 'account/rateLimits/read', 'id': 2},
    ]
    try:
        return asyncio.run(_request_quota(executable, home, requests))
    except (OSError, ValueError, RecursionError, TimeoutError):
        return unavailable


async def _request_quota(executable, home, requests):
    process = await asyncio.create_subprocess_exec(
        executable, 'app-server', '--listen', 'stdio://',
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={**os.environ, 'CODEX_HOME': str(home)},
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    try:
        process.stdin.write(json.dumps(requests[0]).encode() + b'\n')
        await process.stdin.drain()
        # Keep stdin open until the server replies. EOF ends its session.
        deadline = time.monotonic() + 12
        while True:
            line = await asyncio.wait_for(process.stdout.readline(), deadline - time.monotonic())
            if not line:
                break
            message = json.loads(line)
            if not isinstance(message, dict):
                continue
            if message.get('id') == 1:
                if 'result' not in message:
                    break
                for request in requests[1:]:
                    process.stdin.write(json.dumps(request).encode() + b'\n')
                await process.stdin.drain()
            if message.get('id') == 2:
                result = message.get('result')
                meters = server_windows(result, time.time())
                resets = saved_resets(result)
                if meters or resets is not None:
                    account = result.get('accountId')
                    scope = (account,) if isinstance(account, str) and account.strip() else None
                    return Reading(meters, 'Codex App Server quota.', NAME, scope, saved_resets=resets)
                break
        return Reading(note='Codex App Server quota unavailable.', provider=NAME)
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 2)
        except TimeoutError:
            process.kill()
            await process.wait()
