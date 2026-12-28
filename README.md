# Orbit 0.3.2 — Windows
Orbit is a floating quota monitor for ChatGPT/Codex, Grok Bot and Claude Code.

Download the source using **Code → Download ZIP**, then extract the ZIP before running a launcher.

## Quick start
1. Keep the source files and `providers` folder together. Use Windows 10 or 11 with Python 3.10+ (the normal python.org installer includes Tkinter; Anaconda also typically does).
2. Double-click `Preview_Demo.bat` for a clearly marked demonstration with fictional percentages.
3. Double-click `Start_AI_Meter.bat` for real local snapshots. The strip starts near the right edge of the primary display.
4. For a source to populate, open/use its official app as described below. Refresh rereads local snapshots immediately; automatic reread runs every 60 seconds. A reread preserves the provider's observation time. Each provider runs independently. A read taking over five seconds is labeled **Slow read**, and the other providers continue updating. A long gap in the event loop triggers a fresh check.

## Using the widget

On the first regular launch, Orbit asks whether to create **Orbit** on your desktop. Choose **Yes** to open the widget directly next time, or **No** to keep using the launcher. Orbit remembers your choice locally. Demo mode skips the prompt, and Orbit leaves an existing `Orbit.lnk` untouched. Keep the extracted folder in place so the shortcut can find the app.

- Choose **5h**, **7d** or **Auto** beside Codex and Claude in the hover panel. Orbit saves each choice separately. Auto shows the lowest available remaining percentage. Grok Bot supplies one weekly window. A gray ring with a dash indicates unavailable usage, including when your selected window has expired.
- Hover over the strip to see all windows, reset countdowns and snapshot ages. The final hour shows minutes and seconds, and the final minute shows seconds. A passed reset or cache expiry immediately removes that window from the ring. Move into the panel to use its controls. It closes about 320 ms after the pointer leaves both surfaces.
- Drag anywhere on the strip. Near the top edge, the rings switch to a horizontal row and the details open below. Pull away from the top to return to the vertical strip. Release near a screen edge to snap into place. Orbit uses the existing AI Meter HUD data folder. The real widget saves the position in `%LOCALAPPDATA%\AI Meter HUD\position.json`. Demo drags are temporary.
- Select **On top** to toggle pinning. Use **Refresh** to reread the sources. Close with **×** or right-click the strip and select **Quit Orbit**. The right-click menu also offers refresh and pinning.

The widget uses the Python standard library and reads local files. Claude Code refreshes through its signed-in CLI. The Resets panel, optional Codex diagnostic and live mode let the installed CLI contact its own service. Orbit reads no API keys or browser cookies and sends no telemetry. Claude quota checks send no model prompt. It stores local quota observations and never copies credentials. Orbit runs from Python source.

## Codex and Claude chat

Open **Chat** in the usage panel or right-click the strip and choose **Codex & Claude chat**. Type a question and choose **Ask Codex** or **Ask Claude**. Read the reply, then choose **Send to Claude** or **Send to Codex** to forward exactly that reply. Each click starts one independent turn using the receiving CLI's signed-in account and quota. Include enough context in the reply for the other agent to understand it. The receiving provider processes the text you send. Review it for sensitive information before forwarding.

Opening Orbit, opening Chat and refreshing quotas never start a conversation. Chat uses the installed Codex and Claude Code executables on PATH. On Windows, Orbit can also find the CLI bundled with the Codex desktop app. It runs in an empty temporary folder with tools restricted. The timeline stays in memory until you clear it or quit Orbit. Closing the chat window hides it. **Stop** cancels a pending request locally, which may already have used quota. Demo mode has no chat.

## Keeping quota readings current

With Codex reset alerts enabled, Orbit reuses the quota returned by the signed-in Codex App Server. It checks at the next reset if that comes before the regular five-minute check. **Refresh** also requests an update while alerts are enabled. A failed check leaves the previous reading usable only until its normal expiry. With alerts off, the standard mode uses recent local Codex activity outside the Resets panel.

After a Grok Bot reset, open **Grok Bot → Settings → Usage** to update the desktop cache. Orbit rereads it within a minute or when you click **Refresh**.

## Free one-time resets

Open **Resets** in the hover panel. Orbit uses the signed-in Codex App Server's read-only `account/rateLimits/read` query when the panel opens and every five minutes while reset alerts are enabled. The result reports the available count and any expiration dates the service supplies. Dates use the PC's local time. The count can be known when individual dates are missing. Orbit never redeems resets. The normal quota countdowns remain in **Usage**. [Codex App Server](https://learn.chatgpt.com/docs/app-server) · [Banked resets](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex)

The Claude Code and Grok Bot local sources do not supply a saved-reset balance. Their **View usage** buttons open the provider's own usage page. [Claude limit resets](https://support.claude.com/en/articles/17007452-what-is-a-limit-reset) · [Grok Bot settings](https://docs.grok.com/grok-bot/settings-and-notifications)

**Codex reset alerts** are on by default in the Resets panel. Orbit sends a silent Windows notification when it detects a new grant. It also checks for expiration reminders at 24 hours and one hour before the deadline. A reset already close to expiry can produce one combined notification. The widget must be running for background checks. Alert state is kept locally across restarts. Turn off this switch to stop background checks for free resets.

## Notifications and Windows startup

Open **Settings** in the hover panel. Low-quota alerts and startup start off.

- **Low-quota alerts** sends a silent Windows notification when a fresh reading crosses the threshold from above. The default is 15% remaining. Use **−** and **+** to adjust it by 5 points. The first reading establishes a baseline. Each window can trigger once per reset cycle, including across restarts. Windows controls notification visibility.
- **Start with Windows** creates a current-user Startup shortcut for the local widget. Turning it off removes the shortcut for this installation. The shortcut starts Orbit with the standard refresh settings. Keep the source folder in place while enabled. A second launch exits when the real widget is already running.
- Demo mode disables history, notifications and startup changes.

## History and forecasts

Open **History** in the detail panel. The chart shows up to 120 recent samples per window from the past 30 days. The real widget keeps observations in `%LOCALAPPDATA%\AI Meter HUD\usage.sqlite3`. It stores numeric quota data, window metadata and a salted local grouping key. Account identifiers, filenames and prompts stay out of the database. Use **Clear history** and **Confirm clear** to remove stored observations. New readings resume on the next refresh. Alert settings and deduplication markers for active windows are retained.

Repeated reads of the same observation count once. Stale, expired, future-dated and demo readings are excluded. A positive burn rate requires at least two observations, five minutes apart, within the same verified account context and reset cycle. The rate uses up to six hours of data since the last decrease and is shown in percentage points per hour (pp/h). Estimated exhaustion is shown only when the projected time falls before the reset.

Codex forecasts use App Server readings with a verified account marker. With reset alerts enabled, Orbit can use those readings for history. To query the signed-in App Server at every refresh, launch `python ai_meter.py --codex-live`. Local Codex events lack an account marker. [Codex App Server](https://learn.chatgpt.com/docs/app-server)

## What the numbers mean
- **ChatGPT/Codex:** quota windows from recent local Codex session events or the signed-in App Server (not every ChatGPT web-chat model's allowance). Use Codex normally so a new event is written. Sources: `$CODEX_HOME/sessions` or `%USERPROFILE%\.codex\sessions`. Only reads recent log tails and projects quota numbers, not prompts or responses. Does not distinguish accounts sharing one Codex home.
- **Grok Bot:** weekly allowance from the official Grok Bot desktop app's local `sand-client-persistence` cache, not Grok Build. Open Grok Bot and its usage screen to refresh. Default `%APPDATA%\Grok Bot\sand-client-persistence`. Only weekly Bot blobs are opened. The version 3 reader uses `value.reading.usage`, checks team consistency, and honors `readAtMs` and `expiresAtMs`. The older flat version 1 format uses file modification time. Does not open `sand-secrets.json`. Multiple account caches are intentionally not guessed: select the proper exact filename via `python ai_meter.py --grok-cache-file NAME.blob`. When the cache is missing or ambiguous, Orbit shows the weekly quota as unavailable. [Grok Bot plan details](https://docs.grok.com/x-subscription/grok-bot)
- **Claude Code:** the signed-in CLI supplies the five-hour and seven-day subscription windows. The local account-matched cache remains available as a fallback. A custom `--claude-config` path uses only that file.
- Percentages are **remaining**, i.e. 100 - reported percent used. Snapshot age is shown; at 1 hour it is marked stale, at 24 hours or when a known reset passes the number is hidden until another snapshot arrives. A missing value is never treated as zero usage.

## Diagnostics
Open a command prompt in this folder, then run:
```
python -X utf8 ai_meter.py --check
python -X utf8 ai_meter.py --demo --check
python -m unittest -v
```
If Python isn't on PATH, use `py -3` instead of `python`. To override a nonstandard location, use `--codex-home`, `--grok-cache-dir`, or `--claude-config` with a quoted path. No secrets or account ids are printed. If multiple Bot caches exist, inspect only the matching weekly usage filenames locally; do not send credential files.

## Automatic Claude Code refresh

The HUD checks usage at launch and after Claude Code activity. It checks only timestamps and sizes of session files, with a 30-second minimum between requests. It also checks every five minutes to cover sessions without local logs. Regular 60-second refreshes reread local data between those checks. Demo mode and the ordinary `--check` diagnostic use local data only.

The signed-in Claude Code CLI receives a single `get_usage` control request in safe mode, with tools and session persistence disabled. The widget sends no user message or model prompt. It verifies the account and organization and stores only the quota fields, observation times and a salted grouping key in `%LOCALAPPDATA%\AI Meter HUD\claude-live.json`. The CLI also updates its own cache. The control request is version-dependent. If unavailable, the widget uses valid local snapshots and applies the normal freshness and reset rules. [Claude CLI reference](https://code.claude.com/docs/en/cli-reference)

## Optional Claude Code session

Run `python "C:\path to AI Meter HUD\claude_status.py" --session` from your usual Claude Code project directory to start an interactive session with the HUD status line. This applies only to the launched session. It replaces any other status line for that session. Use the actual path to the script.

If Claude supplies `rate_limits`, the status line writes only the two time-window percentages and timestamps to `%LOCALAPPDATA%\AI Meter HUD\claude-usage.json`. The widget can use this local projection when the official cache is older. Repeated identical values keep their original age. The status line does not supply an account marker, so its data is excluded from account-specific forecasting. Claude Code may omit rate limits depending on the subscription and session. [Claude Code status line](https://code.claude.com/docs/en/statusline)

## Optional diagnostics

- `python -X utf8 ai_meter.py --check --codex-server` sends a single `account/rateLimits/read` request through the installed Codex CLI. The CLI manages sign-in and needs normal access to its own state. Only the Codex bucket is used. This option is limited to a one-time diagnostic. [Codex App Server](https://learn.chatgpt.com/docs/app-server)
- `python -X utf8 ai_meter.py --claude-status-stdin` accepts one Claude Code status-line JSON payload from standard input. It displays only the time-based rate limits and saves nothing. The installed Claude Code version supports this format. The parser was tested with fixtures. Live delivery requires a configured status line and a session that supplies the fields. [Claude Code status line](https://code.claude.com/docs/en/statusline)

## Source layout and limits

`providers/model.py` validates timestamps and percentages and applies freshness rules. Each provider module supplies its own default path and a `Reading` with zero or more quota windows. `ai_meter.py` handles the CLI, demo data and provider collection. `hud.py` renders the two Tk windows. `refresh.py` coordinates independent background reads. `placement.py` handles monitor work areas, scaling and saved positions. `history.py` manages observations, alerts and forecasts. `windows.py` handles notifications, startup shortcuts and duplicate launches. `claude_status.py` handles optional Claude Code status-line data and the local quota projection. `claude_live.py` handles usage-only requests. Run the full suite after changing an adapter.

The local formats can change. Codex session events lack an account marker, so a shared Codex home cannot reliably distinguish users. Claude validates its cached account against the current account. For development milestones and planned features, see [ROADMAP.md](ROADMAP.md).
