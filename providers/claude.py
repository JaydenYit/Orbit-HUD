"""Claude Code account-matched cache and optional status-line input."""
import os
from pathlib import Path

from .model import Reading, meter, read_json, stamp

NAME = 'Claude Code'
WINDOWS = (('five_hour', '5 hour'), ('seven_day', '7 day'))


def default_path():
    return Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home())) / '.claude.json'


def _windows(values, observed, used_key):
    if not isinstance(values, dict) or observed is None:
        return ()
    meters = []
    for key, label in WINDOWS:
        window = values.get(key)
        if not isinstance(window, dict):
            continue
        reading = meter(label, window.get(used_key), window.get('resets_at'), observed)
        if reading:
            meters.append(reading)
    return tuple(meters)


def read_claude(path):
    unavailable = Reading(note='Claude Code usage cache unavailable.', provider=NAME)
    try:
        data = read_json(path)
    except (OSError, ValueError, RecursionError):
        return unavailable
    if not isinstance(data, dict):
        return unavailable
    cache = data.get('cachedUsageUtilization')
    account = data.get('oauthAccount')
    if not isinstance(cache, dict) or not isinstance(account, dict):
        return unavailable
    current = account.get('accountUuid')
    if not isinstance(current, str) or not current.strip() or current != cache.get('accountUuid'):
        return Reading(note='Claude account not verified. Open Claude Code /usage.', provider=NAME)
    meters = _windows(cache.get('utilization'), stamp(cache.get('fetchedAtMs')), 'utilization')
    note = 'Claude Code cached usage.' if meters else 'No valid Claude Code quota windows.'
    return Reading(meters, note, NAME, (current,))


def from_status_line(payload, observed):
    """Project only subscription limits, excluding context usage and spend data."""
    limits = payload.get('rate_limits') if isinstance(payload, dict) else None
    meters = _windows(limits, stamp(observed), 'used_percentage')
    note = 'Claude Code status line.' if meters else 'Claude Code status-line limits unavailable.'
    return Reading(meters, note, NAME)
