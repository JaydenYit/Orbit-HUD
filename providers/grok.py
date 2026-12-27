"""Weekly quota from the Grok Bot desktop cache."""
import base64
import os
from pathlib import Path

from .model import Reading, meter, read_json, stamp

NAME = 'Grok Bot'
SUFFIX = '.weekly-usage.cache'


def default_path():
    appdata = Path(os.environ.get('APPDATA', Path.home() / '.config'))
    return appdata / 'Grok Bot' / 'sand-client-persistence'


def grok_key(path):
    stem = path.stem.upper()
    try:
        return base64.b32decode(stem + '=' * (-len(stem) % 8)).decode('utf-8')
    except (ValueError, UnicodeError):
        return ''


def _weekly_blob(path):
    key = grok_key(path).casefold()
    return key.endswith(SUFFIX) and 'build' not in key


def _weekly_meter(data, modified):
    if not isinstance(data, dict) or not isinstance(data.get('value'), dict):
        return None
    value = data['value']
    version = data.get('schemaVersion')
    if type(version) is not int:
        return None
    if version == 3:
        reading = value.get('reading')
        if value.get('kind') != 'present' or not isinstance(reading, dict):
            return None
        usage = reading.get('usage')
        if not isinstance(usage, dict) or usage.get('readForTeamId') != value.get('selectedTeamId'):
            return None
        observed = stamp(reading.get('readAtMs'))
        expiry = stamp(value.get('expiresAtMs'))
        if not expiry:
            return None
    elif version == 1:
        # The original flat weekly cache has no provider observation timestamp.
        usage = value
        observed = modified
        expiry = None
    else:
        return None
    for field in ('grokPlanLabel', 'unifiedPlanName', 'product'):
        label = usage.get(field)
        if label is not None and (not isinstance(label, str) or 'build' in label.casefold()):
            return None
    if usage.get('hasNonZeroIncludedLimit') is False or usage.get('isSandTrial') is True:
        return None
    reset = usage.get('nextResetMs')
    if not isinstance(reset, (int, float)) or isinstance(reset, bool) or reset <= 100_000_000_000:
        return None
    return meter('Weekly', usage.get('percentUsed'), reset, observed, expires=expiry)


def read_grok(root, selected=None):
    if not root.is_dir():
        return Reading(note='Open Grok Bot desktop and view usage first.', provider=NAME)
    try:
        files = [p for p in root.glob('*.blob') if _weekly_blob(p) and
                 (selected is None or p.name == selected)]
        if len(files) > 1:
            return Reading(note='Multiple Bot caches. See README to select one.', provider=NAME)
        if not files:
            return Reading(note='No Grok Bot weekly cache. Open its usage screen.', provider=NAME)
        path = files[0]
        data = read_json(path, 1024 * 1024)
        weekly = _weekly_meter(data, path.stat().st_mtime)
        if not weekly:
            return Reading(note='Grok Bot weekly quota unavailable.', provider=NAME)
        key = grok_key(path).removesuffix(SUFFIX)
        team = data['value'].get('selectedTeamId')
        scope = (key, str(team or '')) if key and data['schemaVersion'] == 3 else None
        plan = ''
        if data['schemaVersion'] == 3:
            usage = data['value']['reading']['usage']
            unified = usage.get('unifiedPlanName')
            legacy = usage.get('grokPlanLabel')
            if unified in ('Premium', 'Super', 'Ultra'):
                plan = unified
            elif not unified and legacy in ('SuperGrok', 'SuperGrok Plus', 'SuperGrok Heavy'):
                plan = legacy
        return Reading((weekly,), 'Grok Bot cache; refresh inside Bot to update.', NAME, scope, plan)
    except (OSError, ValueError, RecursionError):
        return Reading(note='Grok Bot cache could not be read.', provider=NAME)
