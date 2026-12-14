# Changelog

All notable user-facing changes to Merlin are documented in this file.

## v0.47.0 (2026-12-14)

### Added
- **Read the last answer aloud**: A speaker button next to the Voice button reads the agent's last answer in the terminal, without voice mode and without the microphone. Tap again to stop. It uses the same voice as voice mode.

### Fixed
- **Microphone blocked on iPhone**: When iOS refuses the microphone, the message now says what works: close the app and reopen it. It stays until you tap it.

## v0.46.1 (2026-12-13)

### Fixed
- **Voice mode in a session whose name has a space**: Voice mode refused to start with "Not a terminal window". It now works there like anywhere else.
- **Dictation in a session whose name has a space**: The text could land in another window if you switched while it was being transcribed. It now goes to the window where you stopped recording.

## v0.46.0 (2026-12-04)

### Added
- **Clickable links to local files**: When the agent hands you a file or folder, it gives a link you click in Merlin's terminal to open it in the Files page, instead of a bare path.

## v0.45.1 (2026-12-04)

### Fixed
- **Long Mermaid labels cut off on scaled screens**: On a screen or browser zoom of 133 % or 175 %, a diagram label too long for one line stayed on one line and was clipped. It now wraps inside its box.

## v0.45.0 (2026-12-04)

### Added
- **Paste into an app from your phone**: The key row of the app player's keyboard has a Paste button that types your clipboard into the app. When the clipboard cannot be read, a field opens where you long press, paste and send.

### Fixed
- **Mermaid labels no longer cut off**: The text of a diagram in a markdown document was often clipped at the edge of its box. Labels now fit their boxes, in the Files page and in exported sites.

## v0.44.0 (2026-12-01)

### Added
- **Read a PDF full screen**: A button in the PDF zoom controls (or the f key) fills the screen with the page, keeps your zoom and reading position, and the same button, f or Escape brings the file browser back. On iPhone the viewer covers the screen.
- **Full-screen image viewer in rendered markdown**: Tap an image or a diagram in a markdown document to open it full screen, with arrows to move between them.
- **`merlin export md`**: Turns a markdown document, its images and, with `--follow`, the documents it links into a static site rendered like the Files page.

### Changed
- **One terminal**: The native terminal is now the only one. The classic xterm.js terminal and the New/Legacy choice in the settings are gone; old `/terminal/native` links still work.
- **tmux 3.8 or newer is required**: Merlin refuses to start when tmux is missing, older than 3.8, or when an older tmux server is still running, and says what it found and how to fix it. The installer now treats tmux as required.
- **`merlin restart` tells you when a start fails**: It used to report success; it now says the start failed and shows the end of the log.

## v0.43.0 (2026-11-15)

### Added
- **Voice mode**: Talk with the Claude Code agent in a terminal window, hands free. Merlin transcribes what you say, sends it when you say the end word ("over", "terminé") or tap, and reads the agent's answer aloud, in English or French.
- **ElevenLabs voices and a Merlin Cloud voice**: Voice mode can speak through ElevenLabs with your own key (`merlin config tts-provider elevenlabs`, `merlin config tts-api-key -`), with natural English and French voices by default. On Merlin Cloud it works with nothing to set up. An OpenAI-compatible server such as Kokoro still works as before.
- **Mute the microphone in voice mode**: A mic button stops listening while the console stays open, for when someone else talks nearby, until you tap it again.
- **A native terminal**: The terminal page now shows real text from tmux instead of a drawn canvas, with native selection and scrolling, its own input field and key toolbar, and file and web links that open. It is the default; the classic terminal stays in the settings as Legacy for now.
- **Get your workspace back after a reboot or a power cut**: Merlin now keeps a snapshot of your tmux sessions, saved every 15 seconds when something changed. After the machine restarts, the first page you open offers to restore them: every session and window comes back with its layout and directories, and every Claude Code and Codex conversation resumes where it was, with its launch options. Other programs come back as a shell in their directory; Merlin never reruns them.

### Changed
- **Voice mode next to your terminal**: On a computer, voice mode opens as a bar over the status bar: the terminal stays in view and usable, and the agent writes as usual while its prose is read aloud. **Show terminal** and **Full screen** switch at any time, on a phone too, and Merlin remembers your choice.
- **Voice mode speaks plainly and calmly**: The console names your window and says what it is doing (Listening, Working, Speaking) instead of the radio codes, call sign and made-up frequency. Colour now only says whose turn it is, without the filled blocks. The bar keeps its height while you talk, so your terminal stays still; only an error makes room, to show in full.
- **Every job runs in a tmux window**: Agent and command jobs alike run in their own window of the `merlin-jobs` session, so you can watch a run, step in, answer it or talk to it by voice. An agent job runs the agent's real interface with every permission check bypassed, and the job form and `merlin job add` warn you about it.
- **Job notifications go through Merlin's own notifications**: A job's finish arrives like any window's done or ask, through browser and push notifications, following the job's report mode.
- **Notes are off by default**: Notes are a built-in extension you enable yourself on the Extensions page.
- **The Timeline goes behind a feature flag**: It exists only with `MERLIN_FEATURES=timeline`, like app streaming. With the flag off, Merlin removes the hooks a previous version installed in your agents at startup. Your activity history is kept.
- **The event log is now `logs/events.jsonl`**: Startup moves the old `logs/engine-log.jsonl` there and removes the logs nothing reads any more (`logs/raw-sessions/`, `logs/claude/`, `logs/cron_runner.log`, `sessions/`).
- **A job's window waits for you**: A run that succeeded keeps its window until the job runs again or for a day, so a night's run is still there in the morning. A window you step into is yours: Merlin never closes it, and it comes back after a reboot in the `merlin-jobs-kept` session. A job can keep all its windows with **Keep each run's window until I close it** (`--keep-window`).
- **A Codex job in a directory Codex does not trust fails at once**: Codex runs no hook there, so the run used to wait for its deadline. The run log now says how to fix it.
- **Voice Send answers at once**: A tap on Send is acknowledged straight away even on a weak network, and what you said is kept and sent once the connection comes back, never twice.

### Removed
- **The Discord bot and `merlin chat`**: Its page, the discord skill and the job Discord fields are gone. Old settings are dropped from `config.env` when Merlin next rewrites it.
- **The agent engine and persistent job sessions**: Merlin no longer wraps an agent. You run your own Claude Code or Codex, and so does a job.
- **The session viewer, and cost and performance tracking**: The agent keeps its own conversations.

### Fixed
- **Passwords and tokens no longer reach your terminals**: A tmux server started by Merlin inherited its dashboard password and Merlin Cloud token, and handed them to every shell, agent and job. New windows no longer get them, and Merlin cleans a running server at startup. A shell already open keeps its copy until you close it.
- **`merlin restart` applies `config.env`**: Restarted from a tmux window, Merlin used to read that window's old copy of a setting instead of the file. A changed `MERLIN_FEATURES` could be ignored, and the Timeline lose its hooks.
- **A finished command window stays silent until you ask for a shell**: It waits for Enter before starting one, because that shell's slow first prompt used to read as someone stepping in.
- **Test suite no longer picks up your feature flags**: An exported `MERLIN_FEATURES` no longer makes the app-flag tests fail.

## v0.42.0 (2026-10-05)

### Added
- **HTML files run as pages in Files**: Opening an `.html` file now shows the page running, with its scripts, styles and neighbouring files, instead of its source. A Source toggle shows the code and a button opens it full screen in a new tab. Pages run sandboxed, so they cannot act on your dashboard or read hidden files, and their saved state lasts until reload.

## v0.41.0 (2026-10-04)

### Added
- **Preview GLB and glTF models in Files**: `.glb` and `.gltf` files now open in the 3D viewer with their own colors and textures, stood upright, with dimensions in mm like STL and OBJ.

## v0.40.0 (2026-10-04)

### Added
- **Upload several files at once in the terminal**: The upload button now lets you pick several files, and dropping or pasting several files uploads them all instead of only the first. Their paths land on the command line together, separated by spaces, in the order given.
- **Stream graphical apps to your browser (experimental)**: With `MERLIN_FEATURES=app`, Merlin runs GUI apps on private displays and streams their picture and sound to the browser, with touch controls, a full-screen player and an Apps page. Streams reach you from other networks too, through UPnP, STUN and TURN.

## v0.39.2 (2026-09-30)

### Fixed
- **Voice dictation says why it failed**: When your Merlin Cloud subscription is inactive, or a recording cannot be processed, the terminal now prints the reason instead of turning the mic orange and retrying for nothing, or appearing to send while no text ever arrives.

## v0.39.1 (2026-09-22)

### Fixed
- **Tapping a notification clears its pill, even with several Merlin tabs open** — A tapped notification could take you to the window yet leave its green done pill lit, when the same browser held more than one Merlin open. The tap now reliably switches to the window through the tab already open, which clears the pill, instead of relying on a navigation that quietly did nothing on a tab the notification worker did not control.

## v0.39.0 (2026-09-22)

### Changed
- **Merlin's core skills carry a merlin- prefix**: The jobs, notes, dashboard and review skills your agents load are now `merlin-jobs`, `merlin-notes`, `merlin-dashboard` and `merlin-review`, next to `merlin` for introspection. A skill of your own named `notes` or `review` no longer hides Merlin's, and the name says where the skill comes from. The switch happens on the next Merlin restart.

## v0.38.0 (2026-09-22)

### Changed
- **The self-awareness skill is now called merlin**: The skill that lets your agent inspect how Merlin works (its source, configuration, jobs and logs) is named after what it covers, like the jobs, notes and dashboard skills. Your agents see it as `merlin` in their skill list after the next Merlin restart, which swaps the old link for the new one on its own.

### Fixed
- **The terminal pill resets when you interrupt an agent with Esc**: Interrupting a Claude Code turn left the window pill on the amber working state until your next prompt. Esc now puts a busy or asking window back to idle, and a still-working agent restamps its real state on its next step.

## v0.37.1 (2026-09-22)

### Fixed
- **Voice dictation lands in the window you stopped recording in**: The text now goes to the tmux window that was current when you tapped stop, even if you switch window or switch device while the audio uploads, instead of sometimes landing on the other device or in a window you had moved to. A window closed before the text arrives loses it rather than sending it somewhere else.

## v0.37.0 (2026-09-21)

### Added
- **Tell your environments apart with a color**: Settings gains an environment color chosen from a palette of eight. The tab favicon, the installed app icon, the push notification icon and the sidebar mark all carry it, so a glance separates one environment from another on a tab strip, a home screen or a lock screen. The favicon, push icon and sidebar mark change on the next load, the app icon after you reinstall the app on the phone.

### Fixed
- **App icons are no longer clipped on the home screen**: The icons dropped their border for a full-bleed plate with the mark inside the safe zone, so the rounded mask iOS and Android apply no longer bites into it.

## v0.36.0 (2026-09-21)

### Added
- **Notifications when an agent needs you**: The tab title and the app icon count the terminal windows that flipped to done or ask, and the bell in the terminal turns on one browser notification per transition. Clicking it lands you in that window.
- **Push to your phone with the tab closed**: Subscribe a device from the bell popover and the instance sends it a Web Push, with a device list and a **Send a test** button. HTTPS is required, and iPhone delivers push only to the installed app.
- **Install Merlin as an app**: Every instance is installable from the browser, named after its machine so several sit side by side on a phone, and it reconnects on its own after a phone suspension.
- **Compare any two points of a repository**: On the Commits page, **Select** picks a range of commits with two taps, the **Compare** sheet takes two branches or commits, and a pinned **Working tree** row opens the uncommitted changes. Each file's header sticks to the top while its diff scrolls.
- **Reviews with viewed files**: Ticking a file as viewed saves the comparison as a review under `~/.merlin/reviews/` and collapses the file. The tick clears on its own when that file's diff changes later.
- **Comment threads your agent answers**: Comment on a line or on the whole review, reply, resolve and reopen. The new `merlin review` command lets the agent read the review and answer from the terminal, and **Copy for agent** hands it the command.
- **Since your last visit**: Coming back to a review, a panel lists the commits and the agent's comments, replies and resolutions that happened while you were away, each row jumping to its thread.

### Changed
- **Notifications say what happened**: The title reads `<window> · <session> · <environment>` and the body leads with the state and the agent's last words, such as `Finished after 14 min: …`.
- **Notifications reach every device except the window you are reading**: The bell popover's two toggles are one. Every done or ask event goes to every subscribed device and every open tab but the window in a focused tab, and handling a window on one device clears its notification on the others.
- **Tab titles read the specific part first**: Tabs now read `handoff · merl · term · worker-1` instead of starting with the machine name, so a narrow tab keeps the part you had in mind.
- **Sandbox instances are named after their portal slug**: An instance on Merlin Cloud without an environment slug takes its machine name from the portal, in tab titles, the app name and notifications alike.
- **Review pages follow the dashboard's text sizes**: The review header, the comment threads and the composer now use the dashboard's 13 px Geist text instead of larger sizes and the diff's monospace font.

### Fixed
- **Push notifications reach iPhones**: Apple rejected every push over a placeholder VAPID subject. The subject is now the instance's public https URL, and existing subscriptions keep working.
- **Agent pills and notifications survive Claude Code 2.1.273**: Its hooks lost the tmux pane variable and stamped nothing. They now find their window by walking up to the pane's shell.
- **The terminal follows the software keyboard on a phone**: The input line no longer hides behind the keyboard, and the bottom bar clears the home indicator in the installed app.
- **A notification for the window already on screen clears its pill**: The deep link used to skip the switch when the window was displayed, leaving the done pill lit.
- **Removing a device from another device turns it off for real**: The removed device drops its own toggle and subscription on its next open and says **Turned off from another device** once.
- **The Working tree shortcut stays greyed out on a clean tree**: It used to open an empty comparison. It now reads `no uncommitted changes`.

## v0.35.0 (2026-09-08)

### Added
- **PDFs preview inline in the file browser** — Open a `.pdf` and it renders in place, the way Markdown does, instead of forcing a download. Scroll through the pages, pinch or use the zoom buttons to read fine print, and it works the same on a phone as on the desktop. A corrupt or password-protected file falls back to a clear message with a download link.

## v0.34.0 (2026-09-07)

### Fixed
- **Voice dictation while scrolled no longer misfires** — Recording a voice message with the terminal scrolled up used to feed the transcribed text into tmux's scrollback mode, where it triggered stray commands and could even close the pane. Dictation now snaps back to the prompt and inserts the text cleanly.

## v0.33.0 (2026-09-03)

### Added
- **Audio files play inline in the file browser** — Tap the play icon on an audio row to audition it without leaving the listing or opening a viewer.
- **Machine-first browser tab titles** — Tabs now read `<machine> · <page>`, so several Merlin instances stay distinguishable when browsers truncate a narrow tab.
- **Codex sees Merlin's skills** — Merlin's canonical skill set is now mirrored into Codex CLI's skills directory alongside Claude and the agents path.

### Changed
- **SSH gives you a shell, not a tmux session** — `ssh <env>` now opens your normal login shell. SSH is the raw machine; the web terminal owns sessions and agents. To reach the shared tmux session on purpose, use `ssh <env> -t tmux attach`. Note that work no longer survives a dropped SSH connection unless you asked for tmux.
- **File browser rows are real links** — Middle-click, Ctrl/Cmd-click, Shift-click and the browser's link menu now open files and folders in new tabs, while a normal click keeps the fast in-page navigation.
- **Requires Python 3.13** — Up from 3.12. Installs managed by uv pick this up automatically; a system Python older than 3.13 will no longer run Merlin.

### Fixed
- **Session switching works on macOS** — The Sessions panel could not change session or window on macOS: clicks were silently ignored while the native tmux tabs kept working. Per-tab session restore was inert there for the same reason, and now works too.
- **Agent-state pills always appear** — A tmux server started by anything other than the web terminal ran without the activity pills and without clearing the green done pill, for as long as that server lived.

## v0.32.2 (2026-08-20)

### Fixed
- **Settings shows updates right away** — Opening Settings now checks for a new version on the spot, so a just-released update appears there immediately instead of waiting on the sidebar's hourly cache.

## v0.32.1 (2026-08-20)

### Fixed
- **Restart recovers when it has no saved state** — On a machine with no live state file — a fresh service (systemd/launchd) setup, a crash, or the first update from an old version — `merlin restart` no longer risks stopping Merlin without bringing it back up.

## v0.32.0 (2026-08-20)

### Changed
- **Timeline focuses on your development chain** — The Agent Activity Timeline now records session lifecycle, your prompt boundaries, agent turns, and chain handoffs, and no longer captures individual tool calls. Tool events drowned out the work that matters and would have meant inspecting private tool input, so they are gone; a producer that owns a real workflow can still emit one explicit automation event.
- **Wider, smarter Timeline range** — Pick any window from 5 minutes to 7 days, with quick presets and a custom-hours control. "Fit" now scales the view to your current viewport instead of a fixed zoom, and long overnight windows show dated endpoints so a span is never ambiguous. Participant and activity lanes show only the tracks actually present.

### Fixed
- **Timeline spans close when they should** — An agent's turn now ends when it goes idle or done, or when its next turn starts after a missed stop event, instead of appearing to run forever. Late finishes still update an already-rendered span, and duplicate or out-of-order events stay visible as anomalies.
- **Consistent 24-hour job schedules** — Human-readable job schedules always read as 24-hour times (`at 09:00`), instead of switching to `09:00 AM` on servers with a 12-hour locale.

## v0.31.0 (2026-08-20)

### Added
- **Set a permanent port** — `MERLIN_DASHBOARD_PORT` in `config.env` fixes the port Merlin serves on, so it survives restarts and updates. `--port` still overrides for a single run.

### Fixed
- **Restart keeps your port** — restarting or updating Merlin now comes back on the port it was actually running on, instead of resetting to the default 3123.

## v0.30.0 (2026-08-20)

### Added
- **`merlin restart` and `merlin stop`** — Restart or stop the running server straight from the CLI.
- **Run Merlin as a service (systemd / launchd)** — Set `MERLIN_SUPERVISED=1` and let your service manager own restarts and updates instead of Merlin relaunching itself; copy-paste unit templates ship in `deploy/`, and Settings shows which mode is live. See "Run Merlin as a service" in the getting-started guide.

### Fixed
- **Safer restart** — Restarting Merlin now stops its exact process by recorded PID instead of matching command lines, so it can no longer kill an unrelated program that happens to be running a `main.py` or `cli.py`.

## v0.29.0 (2026-08-18)

### Added
- **Agent Activity Timeline** — A new `/timeline` page shows the history of your interactive agent sessions across windows: turns, tool use, waits, review, and handoffs, for both Claude Code and Codex. It is a built-in extension, on by default, and records only lifecycle metadata: never your prompts, answers, commands, tool results, or model output.
- **Separate consent for activity history** — Recording is off until you say yes, with `merlin timeline capture auto|ask|off` to change your mind from the CLI. Records stay private on your machine and expire after 90 days. Turning Timeline off on the Extensions page stops capture and removes its agent hooks straight away.
- **Browser terminals restore their own tmux session** — Each browser tab remembers the session it was attached to and comes back to it after a refresh, so two tabs can sit on two different sessions instead of fighting over one. Switching sessions inside tmux itself is picked up too, without touching the Sessions panel.

### Fixed
- **No more session flicker on reload** — Reloading the terminal no longer attaches to one session and then visibly jumps to another. A renamed session is still found, and a session that has gone away falls back cleanly instead of leaving the tab stuck on a stale choice.

## v0.28.0 (2026-08-14)

### Added
- **Agent-state pills for Codex:** Codex windows now use the same `○` idle, `◐` working, `?` asking, and `●` done states as Claude Code in both the tmux status bar and the Sessions panel. Merlin installs marked lifecycle hooks in `~/.codex/hooks.json` alongside the existing Claude Code hooks, while preserving every user-owned entry.
- **A pill for "the agent is asking you something":** A window whose agent has stopped mid-turn to ask a question now shows a sky `?` in the tmux tab bar and the Sessions panel, instead of sitting on the amber `◐` as if it were still working. It covers the multiple-choice dialog, the plan-approval screen, and permission prompts. Unlike the green `●`, looking at the window does not clear it: only answering does.
- **Asking outranks waiting in the Sessions panel:** The Sessions button and the per-session badges turn blue when any window is blocked on a question, so a live turn waiting on you is distinguishable from a finished one you have not read yet.

### Changed
- **Context-aware new terminal windows:** New windows opened from the toolbar start in the active pane's directory, while windows opened from the Sessions panel start in the selected window's directory.

### Fixed
- **Renamed tmux session reconnects:** Browser and SSH terminals reconnect to renamed sessions instead of silently creating a duplicate default session.
- **Terminal environment after restart:** Restarting Merlin from tmux or a non-interactive shell no longer causes browser terminals to fail with "terminal does not support clear."
- **Agent-state consent banner on the Terminal page:** The banner stretched to fill the whole height of the terminal area instead of sitting as a strip at the top, squashing the terminal beside it. It now floats over the top of the page as intended. Other pages and mobile were never affected.

## v0.27.0 (2026-08-13)

### Added
- **Change directory from the terminal toolbar** — A folder button opens the picker, so you can `cd` by tapping through directories instead of typing the path.

### Fixed
- **Paste on iOS** — Pasting no longer reports "Clipboard blocked" when the clipboard plainly has text in it, and a paste that really does fail now says whether it was blocked, empty, or unavailable.

## v0.26.0 (2026-08-12)

### Added
- **Reorder windows by dragging** — Drag a window within its session in the Sessions panel to reorder it; the order is applied to tmux itself.

### Changed
- **Picking a window focuses the terminal** — Selecting a window in the Sessions panel moves the cursor straight into the terminal, so you can type without clicking in first.

### Fixed
- **Cleaner window reordering** — Dragging to reorder no longer selects the labels as text, and the window you picked stays selected afterward.

## v0.25.0 (2026-08-12)

### Added
- **Session switcher** — The web terminal's Sessions panel is now a full tmux session and window switcher. It shows every session and every window (not only ones running an agent), grouped as a tree, with the same ○ idle / ◐ busy / ● done activity dot on windows that carry an agent.
- **New sessions and windows from the panel** — A "new session" row at the top and a "new window" row inside each session, so you can spin up either without leaving the panel.
- **Rail mode** — Drag the panel narrow and it collapses to a column of dots. Hover a dot for a fly-out with the name and its rename/close actions; tap to switch.

### Changed
- **Per-client switching** — Tapping a session or window switches only the browser tab you are on; your phone and laptop stay where you left them. Selection is optimistic, so it feels instant.
- **Fold, rename, and close inline** — Click a session to fold it; rename or close any session or window from the panel. Sessions and windows keep tmux's own order and names.
- **Waiting reaches you across sessions** — The Sessions button badge counts windows finished and waiting on you across every session.

### Fixed
- **Panel activity stays in sync** — A window's dot now clears in the panel when you visit it, matching the tmux status bar even with a custom pill setup.

## v0.24.1 (2026-08-11)

### Fixed
- **No scrollbar on the web terminal** — The terminal no longer shows a scrollbar or reserves an empty gutter beside the Sessions panel; its cells fill the full width. Scrollback still works through tmux (mouse wheel and touch).

## v0.24.0 (2026-08-10)

### Added
- **Sessions board in the terminal** — A Sessions panel lives beside the web terminal (a docked, resizable panel on desktop, a thumb-first fullscreen sheet on mobile) listing your agent sessions with a filter, drag to reorder, and the current session called out unmistakably.
- **Knowledge base in agent context** — The KB index is injected into the agent's context, so the agent can draw on your notes.

### Changed
- **Keyboard toolbar shown by default** — The web terminal's secondary keyboard toolbar (Esc, Tab, Ctrl, Alt, arrows, paste, upload) is now visible by default on every device, not just touch screens. Toggle it off anytime.
- **Notes redesigned around the OKF format** — The knowledge base uses typed, OKF-style notes without auto-links. Notes docs and the notes skill were rewritten to match.

### Fixed
- **Voice auto-enter submits reliably** — Voice input now sends Enter as its own keystroke, so an auto-entered message actually submits.
- **Mobile Sessions sheet polish** — Fixed the first-open offset, kept the desktop button present when the panel is open, fixed the header buttons, and dropped the backdrop that greyed out the toolbar.

## v0.23.0 (2026-07-14)

### Added
- **Webhook triggers for jobs** — Trigger a job from outside Merlin with a secret-gated HTTP webhook, alongside or instead of a schedule. Create, rotate, and remove the secret from the job's Webhooks tab or the `merlin job` CLI.
- **Public URL in Settings** — Settings surfaces your instance's public URL (auto-discovered on Merlin Cloud) so webhook URLs and dashboard links are correct; you can override it.

### Changed
- **Cron is now "jobs"** — The cron system is renamed to jobs everywhere (dashboard, `merlin job` CLI, docs). A job's trigger — a schedule, a webhook, or both — is now an explicit, optional choice; a job with neither is manual-only.
- **Bundled Cloudflare tunnel removed** — Merlin no longer ships or manages cloudflared. Remote access is now bring-your-own tunnel/reverse proxy or Merlin Cloud.

### Fixed
- **"View session" always works** — The session transcript viewer is always available now, so "View session" links on the Jobs page no longer 404 when the Discord bot extension is disabled.
- **Empty schedule is rejected** — `merlin job add --schedule ""` errors instead of silently creating a trigger-less job.
- **Overlapping runs keep the schedule** — A manual or webhook run overlapping a scheduled time no longer causes that scheduled run to be skipped.
- **No dashboard freezes from job/settings paths** — Blocking work in the job-notification and settings-save paths is kept off the event loop, so it can't freeze the process.

## v0.22.1 (2026-07-03)

### Fixed
- **Changelog link in settings** — The update card's Changelog link opened an empty GitHub tag page; it now opens the changelog itself at the target version.

## v0.22.0 (2026-07-03)

### Added
- **User manual** — Per-page manual under `docs/`, with the README rewritten as the front door: what Merlin is and how the pieces fit together.
- **Extension authoring guide** — `docs/creating-extensions.md` walks through building your own dashboard extension.
- **`merlin agent --personality` / `--user`** — Compose the agent's persona and user-context layers from the CLI.
- **Helpful CLI errors** — Missing required arguments now print the full command help instead of a terse error.
- **Seamless startup updates** — Accepting an update at interactive startup now re-executes the new version immediately, no manual restart.

### Fixed
- **macOS terminal freeze** — Disconnecting from the web terminal could deadlock the whole Merlin process inside the macOS kernel: unkillable process, dead dashboard, and a Merlin Cloud tunnel that stayed zombie until a hard restart. PTY I/O is now fully non-blocking, which makes the deadlock impossible; terminal cleanup also reliably reaps its tmux client.
- **macOS clipboard paste** — Cmd+V pastes text and images into the web terminal without a permission prompt, and Ctrl+V is no longer intercepted from terminal apps.

## v0.21.0 (2026-06-09)

### Added
- **`merlin skills`** — List every skill and where it comes from (core, an extension, or your personal skills), in precedence order. Shadowed skills and skills from disabled extensions are shown dimmed.
- **`merlin config skills-user-dir`** — Print the personal-skills home (`~/.merlin/skills-user/`).

### Changed
- **Operational skills always available** — The cron, notes, dashboard, and self-awareness skills now load whether or not the Discord bot is enabled. Previously they only activated with the bot on, so managed and bot-off environments had no operational skills.
- **Personal skills home** — Personal skills now live in `~/.merlin/skills-user/` (a dedicated home, separate from your notes). Per-environment.
- **Core skills can't be overridden** — A personal or extension skill that reuses a built-in skill's name is ignored, so a trusted core skill can never be silently shadowed (logged as a blocked override).

### Fixed
- **`merlin cron` shows help** — Running `merlin cron` with no subcommand now prints usage instead of an error.

## v0.20.1 (2026-06-08)

### Fixed
- **Colored `merlin --help`** — Help text renders with color again in Merlin Cloud / managed environments. Merlin now pins its Python interpreter to 3.14, so environments no longer resolve an older Python whose argparse help is uncolored.

## v0.20.0 (2026-06-08)

### Added
- **`merlin` subcommands** — Operate Merlin from the command line, from any directory: `merlin cron` (manage scheduled jobs), `merlin notes search` / `merlin kb add` / `merlin remember`, `merlin chat` (send/reply/react), `merlin dashboard-url`, and `merlin agent`. `merlin --help` is the catalog.
- **Extension commands** — Extensions can ship a `commands/` folder whose scripts appear automatically as `merlin <extension> <command>`.
- **Agent skills across engines** — Merlin's operational skills are exposed natively to Claude Code and OpenCode, and to your own terminal agents via `~/.claude/skills` and `~/.agents/skills`, so they work from any directory.
- **Skills & commands audit** — The Extensions page lists the skills and commands each extension ships, as a security-review surface.
- **`merlin-clip` for standalone installs** — The OSC 52 clipboard bridge (`pbcopy`/`pbpaste`) now ships with every install, not just managed containers.
- **Cron schedule builder** — Build schedules visually, with shell-command jobs (no agent, no token cost) and per-job timezones.
- **Cron performance tab** — A performance view with run/cost aggregation.
- **3D model preview** — Preview STL and OBJ files in the file browser.
- **Directory downloads** — Download a folder as a streamed zip, with progress feedback and a leave-page warning.

### Changed
- **Managed agents run where the job operates** — The Discord bot and cron agent jobs run in the configured working/launch directory, so an agent job pointed at a project repo picks up that repo's own context. Dev-only skills are no longer shipped to end users.
- **Web terminal uploads** — The upload button accepts any file type, not just images.
- **Cron page** — Notify control merges report-mode and the Discord toggle; expandable Logs rows; reordered tabs; accessibility and touch-target improvements.
- **Install & launcher** — `merlin` launches from a versioned `bin/merlin` that ships with each release (via `~/.merlin/current/bin`), so it never goes stale; `install.sh` gains `--non-interactive`.

### Fixed
- **Cron weekday selection** — Individual weekday chips in the schedule builder toggle correctly.
- **Mobile cron logs** — Expanded log rows no longer get inflated by mobile font-boosting.

## v0.19.0 (2026-05-05)

### Added
- **File viewer sibling navigation** — Prev/next buttons in the file viewer header to walk through siblings without bouncing back to the directory listing.

### Changed
- **Mobile file viewer header** — Header splits into two rows on narrow screens so the title stays readable.
- **Mobile sibling nav placement** — Prev/next controls dock to the right-thumb zone on mobile for one-handed reach.
- **File viewer accessibility** — Tighter touch targets and improved keyboard/reader semantics across the file viewer.

### Fixed
- **Mobile clipboard lock on Brave** — Copy from tmux/NeoVim no longer accumulates non-gesture clipboard API calls; touch devices route copy through the Copy pill instead, which preserves the gesture context Brave requires.

## v0.18.0 (2026-04-21)

### Added
- **Update indicator** — Current version shown in the sidebar footer; update to the latest release directly from the Settings page.

### Fixed
- **`merlin --saas-token TOKEN`** — The `--saas-token` flag now works without explicitly typing `start` (e.g. `merlin --saas-token mrl_...` is equivalent to `merlin start --saas-token mrl_...`).

## Initial release (2026-04-17)

Feature summary at the first Merlin CLI commit:

- **Standalone CLI** — Install via `curl | bash`; manage with `merlin start/version/setup/update/config`. Self-upgrade with daily update checks and a sidebar update indicator.
- **Web terminal** — xterm.js + tmux with mobile key toolbar, voice input, and Nerd Font support. Container SSH server and ProxyJump access. Full clipboard interop via `merlin-clip` (OSC 52), including image paste.
- **File browser** — Syntax highlighting, breadcrumb nav, create/rename/delete with batch selection, any-file upload, file and directory download (zip), markdown & Mermaid rendering, and audio preview.
- **Commit browser** — Multi-repo git history with full diffs, folder picker, and submodule detection.
- **Notes editor** — Markdown editor with command palette, content search, CodeMirror vim keybindings, image upload, auto git commits, and git-backed sync.
- **Cron scheduler** — Built-in asyncio scheduler with job CRUD, REST API, logs tab, and Discord notifications.
- **Extension system** — Three tiers (core, built-in, installed) with Extensions and Settings pages.
- **Agent Engine** — Provider-agnostic execution: Claude Code (default) and OpenCode.
- **Voice transcription** — Local faster-whisper, OpenAI Whisper API, and SaaS proxy backends.
- **Discord bot** — Optional built-in extension with a monitoring page.
- **Tunnels** — Cloudflare Tunnel for public HTTPS (cookie auth), plus an SSH reverse tunnel for merlincloud.dev.
- **Open source** — MIT licensed.
