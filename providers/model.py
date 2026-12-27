"""Quota snapshots shared by the CLI, desktop widget and provider adapters."""
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Meter:
    label: str
    used: float
    reset: float | None
    observed: float
    expires: float | None = None

    @property
    def remaining(self) -> float:
        return 100 - self.used


@dataclass(frozen=True)
class SavedResets:
    count: int
    expirations: tuple[float | None, ...] = ()
    keys: tuple[str, ...] = field(default=(), repr=False, compare=False)

    def lines(self, now):
        """The service can return fewer expiration records than the total count."""
        lines = [f'{self.count} available']
        for timestamp in self.expirations:
            if timestamp is None:
                lines.append('Expiration unavailable')
                continue
            try:
                date = datetime.fromtimestamp(timestamp).strftime('%d %b %Y, %H:%M')
            except (ValueError, OSError, OverflowError):
                lines.append('Expiration unavailable')
                continue
            label = 'Expired' if timestamp <= now else 'Expires'
            lines.append(f'{label} · {date}')
        if self.count > len(self.expirations):
            lines.append('Some expiration dates unavailable' if self.expirations else 'Expiration dates unavailable')
        return lines


@dataclass(frozen=True)
class Reading:
    meters: tuple[Meter, ...] = ()
    note: str = ''
    provider: str = ''
    # Transient scope only. Never print or store an account identifier or cache key.
    scope: tuple[str, ...] | None = field(default=None, repr=False, compare=False)
    plan: str = ''
    saved_resets: SavedResets | None = None


def stamp(value):
    """Normalize epoch seconds, epoch milliseconds or timezone-aware ISO dates."""
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            seconds = float(value)
            if seconds > 100_000_000_000:
                seconds /= 1000
        elif isinstance(value, str):
            date = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if date.tzinfo is None:
                return None
            seconds = date.timestamp()
        else:
            return None
        return seconds if math.isfinite(seconds) and seconds > 0 else None
    except (ValueError, OverflowError, OSError):
        return None


def meter(label, used, reset, observed, *, expires=None):
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 100:
        return None
    observed = stamp(observed)
    deadline = stamp(reset)
    if observed is None or (reset is not None and deadline is None):
        return None
    expiry = stamp(expires)
    if expires is not None and (expiry is None or expiry <= observed):
        return None
    return Meter(label, float(used), deadline, observed, expiry)


def read_json(path: Path, cap=16 * 1024 * 1024):
    with path.open('rb') as stream:
        data = stream.read(cap + 1)
    if len(data) > cap:
        raise ValueError('File exceeds read limit')
    return json.loads(data.decode('utf-8-sig'))


STALE_AFTER = 3600
MAX_AGE = 86400


def countdown(seconds):
    """Round up so a live window never displays a zero countdown."""
    seconds = math.ceil(seconds)
    if seconds < 60:
        return f'{seconds}s'
    if seconds < 3600:
        minutes, seconds = divmod(seconds, 60)
        return f'{minutes}m {seconds:02d}s'
    if seconds < 86400:
        hours, minutes = divmod(math.ceil(seconds / 60), 60)
        return f'{hours}h {minutes:02d}m'
    days, hours = divmod(math.ceil(seconds / 3600), 24)
    return f'{days}d {hours}h'


def is_fresh(m, now):
    return 0 <= now - m.observed < STALE_AFTER and describe(m, now)[0] is not None


def describe(m, now):
    age = now - m.observed
    if age < -60:
        return None, 'Clock mismatch'
    if m.reset is not None and m.reset <= now:
        return None, 'Reset passed · refresh source'
    if m.expires is not None and m.expires <= now:
        return None, 'Cache expired · refresh source'
    if age >= MAX_AGE:
        return None, 'Snapshot too old · refresh source'
    if age < 60:
        age_label = 'just now'
    elif age < 3600:
        age_label = f'{int(age / 60)}m ago'
    else:
        age_label = f'{int(age / 3600)}h ago'
    reset = 'reset unknown' if m.reset is None else f'reset in {countdown(m.reset - now)}'
    stale = ' · stale' if age >= STALE_AFTER else ''
    return m.remaining, f'{reset} · {age_label}{stale}'
