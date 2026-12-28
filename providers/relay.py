"""One isolated, non-interactive CLI turn per explicit send."""
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time

from . import codex

TIMEOUT = 120
_REMOVE = {
    'OPENAI_API_KEY', 'CODEX_API_KEY', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN',
    'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT',
    'CODEX_THREAD_ID', 'CODEX_SESSION_ID', 'CODEX_CI', 'CODEX_INTERNAL_ORIGINATOR_OVERRIDE',
}


def _exchange(process, data, cancel):
    # Windows can block writing stdin even with a communicate timeout.
    results = queue.Queue()

    def communicate():
        try:
            results.put(process.communicate(input=data)[0])
        except (OSError, ValueError):
            results.put(None)

    worker = threading.Thread(target=communicate, daemon=True)
    worker.start()
    deadline = time.monotonic() + TIMEOUT
    try:
        while not cancel.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError('Request timed out.')
            try:
                output = results.get(timeout=min(0.1, remaining))
            except queue.Empty:
                continue
            if cancel.is_set():
                break
            if output is None or process.returncode:
                raise RuntimeError('Provider request failed.')
            return output
        raise RuntimeError('Request cancelled.')
    finally:
        if process.poll() is None:
            process.kill()
        worker.join(timeout=1)


def reply(provider: str, message: str, cancel: threading.Event) -> str:
    """Return the final text for one independent turn. Errors contain no CLI output."""
    if provider not in ('Codex', 'Claude') or not isinstance(message, str) or not message.strip():
        raise RuntimeError('A supported provider and nonempty message are required.')
    if cancel.is_set():
        raise RuntimeError('Request cancelled.')
    executable = codex.cli_path() if provider == 'Codex' else shutil.which('claude')
    # Windows batch wrappers can invoke a shell even with shell=False.
    if not executable or (os.name == 'nt' and not executable.lower().endswith('.exe')):
        raise RuntimeError('Provider CLI unavailable.')
    if provider == 'Codex':
        args = ['exec', '--ignore-user-config', '--ephemeral',
                '--sandbox', 'read-only', '--skip-git-repo-check', '--no-subagents',
                '--no-read-memories', '--disable', 'shell_tool', '--web-search', 'disabled',
                '-c', 'approval_policy="never"', '--json', '-']
    else:
        args = ['-p', '--safe-mode', '--tools', '', '--strict-mcp-config',
                '--no-chrome', '--no-session-persistence', '--output-format', 'json']
    env = {k: v for k, v in os.environ.items() if k.upper() not in _REMOVE}
    try:
        data = message.encode('utf-8')
        with tempfile.TemporaryDirectory(prefix='orbit-relay-') as directory:
            process = subprocess.Popen(
                [executable, *args], cwd=directory, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            output = _exchange(process, data, cancel)
            if provider == 'Claude':
                result = json.loads(output.decode('utf-8'))
                if not isinstance(result, dict) or result.get('is_error'):
                    raise ValueError()
                final = result.get('result')
            else:
                final = None
                for line in output.decode('utf-8').splitlines():
                    event = json.loads(line)
                    if isinstance(event, dict) and event.get('type') == 'item.completed':
                        item = event.get('item')
                        if isinstance(item, dict) and item.get('type') == 'agent_message':
                            final = item.get('text')
            if not isinstance(final, str) or not final.strip():
                raise ValueError()
            return final
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise RuntimeError('Provider request failed.') from None
