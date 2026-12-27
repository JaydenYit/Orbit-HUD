# Orbit roadmap

## V0.2 milestones

### 1. Isolate provider integrations · implemented

Each adapter in `providers/` returns quota windows with observation times, reset times and availability reasons. Use synthetic fixtures for tests. Keep raw logs, prompts, credentials and account identifiers out of Git.

- **Codex** reads session events locally and supports an optional live query through the Codex App Server. Local events may lack account markers.
- **Grok Bot** reads weekly usage from the desktop cache. Test the supported formats, cache expiry, ambiguous accounts and exclusion of Grok Build data.
- **Claude Code** uses the signed-in CLI for usage-only checks with a local fallback. Test account matching, stale readings and missing windows.

### 2. Build the compact widget · implemented

Start with three circular indicators in a narrow floating strip. Support per-provider ring selection and horizontal layout at the top edge. Use a neutral ring and dash for unavailable data. Keep a visible demo marker. Draw original Tkinter rings and use the reference for interaction only. [Interaction reference](https://github.com/jazzenchen/agent-hud-open)

Hover opens a panel toward the screen interior with every window, countdown, age and refresh action. Collapse after a short delay when the pointer leaves both surfaces. Support dragging the strip, edge snapping, saved position, pinning and closing. Test pointer movement across the panel, dragging during refresh, multiple monitors, DPI scaling and recovery after a monitor disconnects.

### 3. Refine refresh and countdowns · implemented

Keep the 60-second background reread and manual refresh. Update countdown text independently of file reads and reuse existing widgets. Invalidate expired windows at the reset boundary. Test slow reads, overlapping refresh requests, sleep and resume, missing resets and unchanged source timestamps.

### 4. Add local history and burn-rate forecasts · implemented

Use SQLite under `%LOCALAPPDATA%\AI Meter HUD` with a 30-day retention period and a clear-history control. Store only numeric quota observations and window metadata. Deduplicate repeated reads. Separate account changes and reset cycles. Exclude demo, expired and stale observations.

Calculate percentage points consumed per hour from distinct observations in the same window. Show an estimated exhaustion time only when the measured rate is positive and projects depletion before reset. Show insufficient history when samples are sparse or identity is ambiguous. Test duplicate reads, flat usage, decreases, resets and restart recovery.

### 5. Add Windows notifications and startup · implemented

Offer an opt-in notification when a fresh reading crosses a configurable low-quota threshold, initially 15% remaining. Deduplicate per window and reset cycle across restarts. Test stale readings, repeat refreshes, demo mode and notification failures.

Offer opt-in startup through a current-user Startup shortcut with a quoted launcher path. Test enable, disable, sign-in, paths with spaces and duplicate launches. Keep startup disabled by default.

### 6. Automatic checks and ring controls · implemented

Refresh Claude Code quota after session activity with periodic checks as a fallback. Show available Codex resets and send alerts for new grants and approaching expiration. Keep redemption manual. Let users choose a quota window for each provider.

## Planned features

- Monitor agent activity.
- Notify users about approval requests and leave approval decisions to the user.
- Add provider adapters as supported quota sources become available.
- Package a standalone Windows executable.

## Release checks

Run `python -m unittest -v` and verify each adapter on Windows. Check that missing providers leave the widget usable, refreshes keep the interface responsive and local storage contains only intended settings and observations. See [README.md](README.md) for diagnostics.
