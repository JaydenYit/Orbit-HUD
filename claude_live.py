"""Read Claude Code subscription quotas through its usage-only control request."""
import json
import os
import shutil
import subprocess
import tempfile
import time

from providers import claude
from providers.model import Reading, read_json


LIVE_NOTE = 'Claude Code live quota.'


REQUEST_ID = 'hud-usage'
USAGE_REQUEST = {'type': 'control_request', 'request_id': REQUEST_ID,
                 'request': {'subtype': 'get_usage', 'skip_behaviors': True}}


def from_stream(raw, observed, scope):
    """Only the matching control response can supply quota data."""
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict) or event.get('type') != 'control_response':
            continue
        response = event.get('response')
        if not isinstance(response, dict) or response.get('request_id') != REQUEST_ID:
            continue
        result = response.get('response')
        if (response.get('subtype') != 'success' or not isinstance(result, dict)
                or result.get('rate_limits_available') is not True):
            break
        windows = claude._windows(result.get('rate_limits'), observed, 'utilization')
        return Reading(windows, LIVE_NOTE, claude.NAME, scope)
    return Reading(note='Claude quota unavailable.', provider=claude.NAME)


def account_scope(config):
    account = read_json(config).get('oauthAccount', {})
    user = account.get('accountUuid')
    org = account.get('organizationUuid')
    if not isinstance(user, str) or not user.strip() or not isinstance(org, str) or not org.strip():
        return None
    return user, org


def authorized(config, status):
    """Check the signed-in subscription without reading any credential files."""
    if not isinstance(status, dict) or status.get('loggedIn') is not True:
        return False
    if status.get('authMethod') != 'claude.ai' or status.get('apiProvider') != 'firstParty':
        return False
    if status.get('subscriptionType') not in ('team', 'pro', 'max', 'enterprise', 'ultra'):
        return False
    account = read_json(config).get('oauthAccount', {})
    return (bool(status.get('email')) and status['email'] == account.get('emailAddress')
            and bool(status.get('orgId')) and status['orgId'] == account.get('organizationUuid'))


def run_cli(executable, args, folder, timeout, *, request=None):
    result = subprocess.run(
        [executable, *args], cwd=folder, input=request, stdout=subprocess.PIPE,
        stdin=subprocess.DEVNULL if request is None else None,
        stderr=subprocess.DEVNULL, timeout=timeout,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    if result.returncode != 0:
        raise ValueError('Claude Code request failed')
    return result.stdout


def check(config):
    unavailable = Reading(note='Claude live check unavailable.', provider=claude.NAME)
    executable = shutil.which('claude.exe' if os.name == 'nt' else 'claude')
    if not executable:
        return unavailable
    try:
        scope = account_scope(config)
        if not scope:
            return unavailable
        with tempfile.TemporaryDirectory() as folder:
            status = json.loads(run_cli(executable, ['auth', 'status'], folder, 10))
            if not authorized(config, status):
                return unavailable
            args = ['-p', '--safe-mode', '--input-format', 'stream-json',
                    '--output-format', 'stream-json', '--verbose', '--no-session-persistence',
                    '--tools', '', '--strict-mcp-config', '--no-chrome']
            request = (json.dumps(USAGE_REQUEST) + '\n').encode()
            raw = run_cli(executable, args, folder, 20, request=request)
        if account_scope(config) != scope:
            return unavailable
        reading = from_stream(raw, time.time(), scope)
        return reading if reading.meters else unavailable
    except (OSError, ValueError, AttributeError, RecursionError, subprocess.SubprocessError):
        return unavailable
