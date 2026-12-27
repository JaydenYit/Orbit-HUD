"""Orbit: local Windows desktop quota widget."""
import argparse
import json
import sys
import time
from pathlib import Path

import claude_status
from refresh import read_source
from providers import claude, codex, grok
from providers.claude import read_claude
from providers.codex import read_codex
from providers.grok import read_grok
from providers.model import Meter, Reading, describe, meter, stamp


def default_paths():
    return codex.default_path(), grok.default_path(), claude.default_path()


def demo_readings():
    now = time.time()
    return [
        Reading((Meter('5 hour', 42, now + 7200, now),
                 Meter('7 day', 26, now + 259200, now)), 'Demo only', codex.NAME),
        Reading((Meter('Weekly', 68, now + 172800, now),), 'Demo only', grok.NAME),
        Reading((Meter('5 hour', 15, now + 10800, now),
                 Meter('7 day', 81, now + 345600, now)), 'Demo only', claude.NAME),
    ]


def local_sources(paths, selected=None, *, server=False):
    return {
        codex.NAME: lambda: codex.read_server(paths[0]) if server else read_codex(paths[0]),
        grok.NAME: lambda: read_grok(paths[1], selected),
        claude.NAME: lambda: (claude_status.read_widget(paths[2]) if paths[2] == claude.default_path()
                              else read_claude(paths[2])),
    }


def collect(paths, selected=None, *, server=False):
    sources = local_sources(paths, selected, server=server)
    return [read_source(name, reader) for name, reader in sources.items()]


def print_reading(name, reading):
    label = f'{name} ({reading.plan})' if reading.plan else name
    print(label, reading.note)
    now = time.time()
    for m in reading.meters:
        remaining, detail = describe(m, now)
        quota = 'unavailable' if remaining is None else f'{remaining:.1f}% left'
        print(' ', m.label, quota, detail)
    if reading.saved_resets is not None:
        print('  Saved resets:', ' · '.join(reading.saved_resets.lines(now)))


def check_claude_status():
    """One-shot status-line check. Never write the supplied JSON to disk."""
    try:
        raw = sys.stdin.buffer.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError
        reading = claude.from_status_line(json.loads(raw), time.time())
    except (OSError, ValueError, RecursionError):
        reading = Reading(note='Claude Code status-line input unavailable.', provider=claude.NAME)
    print_reading(claude.NAME, reading)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--demo', action='store_true')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--grok-cache-file', help='Exact .blob filename for a selected Bot account')
    ap.add_argument('--grok-cache-dir', type=Path)
    ap.add_argument('--codex-home', type=Path)
    ap.add_argument('--claude-config', type=Path)
    diagnostics = ap.add_mutually_exclusive_group()
    diagnostics.add_argument('--codex-server', action='store_true',
                             help='With --check, query the installed Codex App Server once')
    diagnostics.add_argument('--codex-live', action='store_true',
                             help='Use the signed-in Codex App Server for each widget refresh')
    diagnostics.add_argument('--claude-live', action='store_true',
                             help='Read subscription limits using the Claude Code usage-only request')
    diagnostics.add_argument('--claude-status-stdin', action='store_true',
                             help='Read one Claude Code status-line JSON payload from stdin')
    args = ap.parse_args()
    if args.codex_server and (not args.check or args.demo):
        ap.error('--codex-server requires a real --check')
    if args.codex_live and (args.check or args.demo):
        ap.error('--codex-live is a widget option. Use --check --codex-server for a diagnostic.')
    if args.claude_live:
        if args.demo or args.claude_config:
            ap.error('--claude-live requires the signed-in default Claude configuration.')
        reading = claude_status.refresh_live()
        print_reading(claude.NAME, reading)
        if not reading.meters:
            raise SystemExit(1)
        return
    if args.claude_status_stdin and args.demo:
        ap.error('--claude-status-stdin cannot be used with --demo')
    if args.claude_status_stdin:
        check_claude_status()
        return

    paths = default_paths()
    paths = (args.codex_home or paths[0], args.grok_cache_dir or paths[1], args.claude_config or paths[2])
    if args.check:
        readings = demo_readings() if args.demo else collect(
            paths, args.grok_cache_file, server=args.codex_server)
        for reading in readings:
            print_reading(reading.provider, reading)
        return

    from hud import run
    if args.demo:
        sources = {reading.provider: lambda r=reading: r for reading in demo_readings()}
    else:
        sources = local_sources(paths, args.grok_cache_file, server=args.codex_live)
        if not args.claude_config:
            sources[claude.NAME] = claude_status.AutoQuota(paths[2])
    reset_reader = None if args.demo or args.codex_live else lambda: codex.read_server(paths[0])
    run(sources, demo=args.demo, reset_reader=reset_reader)


if __name__ == '__main__':
    main()
