"""Local quota observations and per-window forecasts."""
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from providers.model import is_fresh

RETENTION = 30 * 86400
MIN_SPAN = 300
MAX_SPAN = 6 * 3600


@dataclass(frozen=True)
class Trend:
    samples: tuple[tuple[float, float], ...]
    rate: float | None = None
    exhausted_at: float | None = None

    def text(self, now):
        if self.rate is None:
            return 'Insufficient history'
        rate = f'{self.rate:.2f} pp/h'
        if self.exhausted_at is None:
            return rate
        if self.samples[-1][1] == 100:
            return f'{rate} · Quota used'
        if self.exhausted_at <= now:
            return f'{rate} · Check current usage'
        date = datetime.fromtimestamp(self.exhausted_at)
        return f'{rate} · Empty ~{date:%d %b %H:%M}'


def forecast(samples, reset):
    """Estimate exhaustion from observed change within one uninterrupted cycle."""
    if not samples or reset is None:
        return Trend(samples)
    last_time, last_used = samples[-1]
    start = len(samples) - 1
    while start > 0:
        timestamp, used = samples[start - 1]
        if last_time - timestamp > MAX_SPAN or used > samples[start][1]:
            break
        start -= 1
    first_time, first_used = samples[start]
    elapsed = last_time - first_time
    if elapsed < MIN_SPAN or last_used <= first_used:
        return Trend(samples)
    rate = (last_used - first_used) * 3600 / elapsed
    projected = last_time + (100 - last_used) * 3600 / rate
    return Trend(samples, rate, projected if projected < reset else None)


class History:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=0.1)
        try:
            with self.db:
                self.db.execute('PRAGMA secure_delete = ON')
                self.db.execute('''
                    CREATE TABLE IF NOT EXISTS preferences (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        alerts INTEGER NOT NULL CHECK (alerts IN (0, 1)),
                        threshold INTEGER NOT NULL CHECK (threshold BETWEEN 5 AND 95)
                    )
                ''')
                self.db.execute('INSERT OR IGNORE INTO preferences VALUES (1, 0, 15)')
                self.db.execute('CREATE TABLE IF NOT EXISTS ring_choices ('
                                'provider TEXT PRIMARY KEY, window TEXT NOT NULL)')
                self.ring_choices = dict(self.db.execute('SELECT provider, window FROM ring_choices'))
                enabled, self.threshold = self.db.execute(
                    'SELECT alerts, threshold FROM preferences WHERE id = 1').fetchone()
                self.alerts_enabled = bool(enabled)
                self.db.execute('''
                    CREATE TABLE IF NOT EXISTS alerts (
                        provider TEXT NOT NULL, window TEXT NOT NULL, scope INTEGER NOT NULL,
                        reset REAL NOT NULL, PRIMARY KEY (provider, window, scope, reset)
                    ) WITHOUT ROWID
                ''')
                self.db.execute('''
                    CREATE TABLE IF NOT EXISTS reset_watch (
                        scope INTEGER PRIMARY KEY, balance INTEGER NOT NULL,
                        fingerprints TEXT NOT NULL, reminders TEXT NOT NULL
                    )
                ''')
                self.db.execute('CREATE TABLE IF NOT EXISTS reset_settings (enabled INTEGER NOT NULL)')
                self.db.execute('INSERT INTO reset_settings SELECT 1 WHERE NOT EXISTS '
                                '(SELECT 1 FROM reset_settings)')
                self.reset_alerts = bool(self.db.execute('SELECT enabled FROM reset_settings').fetchone()[0])
                self.db.execute('CREATE TABLE IF NOT EXISTS local_key (salt BLOB NOT NULL)')
                self.db.execute('INSERT INTO local_key SELECT randomblob(16) '
                                'WHERE NOT EXISTS (SELECT 1 FROM local_key)')
                self.salt = self.db.execute('SELECT salt FROM local_key').fetchone()[0]
                self.db.execute('''
                    CREATE TABLE IF NOT EXISTS samples (
                        provider TEXT NOT NULL, window TEXT NOT NULL, scope INTEGER NOT NULL,
                        observed REAL NOT NULL, reset REAL, used REAL NOT NULL,
                        PRIMARY KEY (provider, window, scope, observed)
                    ) WITHOUT ROWID
                ''')
                self.db.execute('CREATE INDEX IF NOT EXISTS sample_age ON samples(observed)')
        except sqlite3.Error:
            self.db.close()
            raise
        self.prune_due = 0

    def group(self, reading):
        if not reading.scope:
            return 0
        # Only a local, salted numeric grouping key reaches SQLite.
        data = json.dumps((reading.provider, reading.scope)).encode()
        digest = hashlib.blake2b(data, key=self.salt, digest_size=8).digest()
        return int.from_bytes(digest, 'big', signed=True)

    def set_alerts(self, enabled, threshold):
        if type(threshold) is not int or not 5 <= threshold <= 95:
            raise ValueError('Threshold must be between 5 and 95')
        with self.db:
            self.db.execute('UPDATE preferences SET alerts = ?, threshold = ? WHERE id = 1',
                            (int(enabled), threshold))
        self.alerts_enabled = bool(enabled)
        self.threshold = threshold

    def set_ring_choice(self, provider, window):
        with self.db:
            if window is None:
                self.db.execute('DELETE FROM ring_choices WHERE provider = ?', (provider,))
            else:
                self.db.execute('INSERT OR REPLACE INTO ring_choices VALUES (?, ?)', (provider, window))
        if window is None:
            self.ring_choices.pop(provider, None)
        else:
            self.ring_choices[provider] = window

    def set_reset_alerts(self, enabled):
        with self.db:
            self.db.execute('UPDATE reset_settings SET enabled = ?', (int(enabled),))
        self.reset_alerts = enabled

    def notify_resets(self, reading, now, send):
        """Track only verified, currently available grants. Retry failed deliveries."""
        resets = reading.saved_resets
        if not self.reset_alerts or resets is None or not reading.scope:
            return True
        scope = self.group(reading)
        previous = self.db.execute(
            'SELECT balance, fingerprints, reminders FROM reset_watch WHERE scope = ?', (scope,)
        ).fetchone()
        old_count, keys, reminders = previous or (0, '[]', '{}')
        seen = set(json.loads(keys))
        warned = json.loads(reminders)
        current = {key for key in resets.keys if key}
        available = resets.count - sum(t is not None and t <= now for t in resets.expirations)
        new = available > 0 and (resets.count > old_count or bool(seen and current - seen))
        messages = []
        if new:
            messages.append(f'Codex free reset available · {available} saved')
        next_warnings = {}
        for i, expiry in enumerate(resets.expirations):
            if expiry is None or expiry <= now:
                continue
            key = resets.keys[i] if i < len(resets.keys) and resets.keys[i] else str(expiry)
            remaining = expiry - now
            stage = 2 if remaining <= 3600 else 1 if remaining <= 86400 else 0
            next_warnings[key] = max(stage, warned.get(key, 0))
            if stage > warned.get(key, 0):
                try:
                    date = datetime.fromtimestamp(expiry)
                except (ValueError, OSError, OverflowError):
                    continue
                messages.append(f'Codex reset expires {date:%d %b, %H:%M}')
        if messages and not send('\n'.join(dict.fromkeys(messages))):
            return False
        row = (resets.count, json.dumps(sorted(current)), json.dumps(next_warnings, sort_keys=True))
        if row != previous:
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO reset_watch VALUES (?,?,?,?)', (scope, *row))
        return True

    def _crossed_threshold(self, row):
        provider, window, scope, observed, reset, used = row
        if reset is None or 100 - used > self.threshold:
            return False
        previous = self.db.execute('''
            SELECT used, reset FROM samples
            WHERE provider = ? AND window = ? AND scope = ? AND observed < ?
            ORDER BY observed DESC LIMIT 1
        ''', (provider, window, scope, observed)).fetchone()
        if not previous or previous[1] != reset or 100 - previous[0] <= self.threshold:
            return False
        inserted = self.db.execute('INSERT OR IGNORE INTO alerts VALUES (?,?,?,?)',
                                   (provider, window, scope, reset))
        return inserted.rowcount == 1

    def record(self, reading, now):
        scope = self.group(reading)
        rows = [(reading.provider, m.label, scope, m.observed, m.reset, m.used)
                for m in reading.meters if is_fresh(m, now)]
        alerts = []
        with self.db:
            if now >= self.prune_due:
                self.db.execute('DELETE FROM samples WHERE observed <= ?', (now - RETENTION,))
                self.db.execute('DELETE FROM alerts WHERE reset <= ?', (now,))
                self.prune_due = now + 3600
            for row in rows:
                inserted = self.db.execute('INSERT OR IGNORE INTO samples VALUES (?,?,?,?,?,?)', row)
                if inserted.rowcount and self.alerts_enabled and self._crossed_threshold(row):
                    alerts.append(f'{row[0]} · {row[1]} · {100 - row[-1]:.1f}% left')
        return alerts

    def trend(self, reading, meter, now):
        scope = self.group(reading)
        rows = self.db.execute('''
            SELECT observed, used, reset FROM samples
            WHERE provider = ? AND window = ? AND scope = ? AND observed BETWEEN ? AND ?
            ORDER BY observed DESC LIMIT 120
        ''', (reading.provider, meter.label, scope, now - RETENTION, meter.observed)).fetchall()
        if not rows or rows[0] != (meter.observed, meter.used, meter.reset):
            return Trend(())
        samples = tuple((t, used) for t, used, _ in reversed(rows))
        if not scope or meter.reset is None or not is_fresh(meter, now):
            return Trend(samples)
        cycle = []
        for timestamp, used, reset in rows:
            if reset != meter.reset:
                break
            cycle.append((timestamp, used))
        result = forecast(tuple(reversed(cycle)), meter.reset)
        return Trend(samples, result.rate, result.exhausted_at)

    def clear(self):
        with self.db:
            self.db.execute('DELETE FROM samples')

    def close(self):
        self.db.close()
