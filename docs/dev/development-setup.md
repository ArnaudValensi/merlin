# Development Setup

How to run, change, and validate Merlin from a git checkout. This is the
contributor entry point: set up here, then read
[architecture.md](architecture.md) for how the systems fit, and the
per-system docs in this folder when you touch one.

## Requirements

Python and [uv](https://docs.astral.sh/uv/); `fd` and tmux 3.8 or newer are
hard requirements: Merlin refuses to start without them, and the boot error
tells you how to install each (`main._check_fd`, `main._check_tmux`; the tmux
check also reads a running server's version, and never creates one). See
[`getting-started.md`](../getting-started.md#tmux-38-or-newer) for getting a
recent tmux on a distribution that ships an old one.

## Run from a checkout

```bash
git clone https://github.com/ArnaudValensi/merlin.git
cd merlin
uv run main.py
```

Dev mode is detected from the `.git/` directory: the app runs from the
repo, user data still lives under `~/.merlin/`. The dev-vs-installed
split is documented in [standalone-cli.md](standalone-cli.md).

Variants:

```bash
uv run main.py                   # dashboard
uv run cli.py restart            # restart the running server (stop + fresh start)
```

The dashboard listens on http://localhost:3123.

## Validate

```bash
uv run scripts.py validate    # full: lint + format + typecheck + tests
uv run scripts.py lint        # ruff + pyright only
uv run scripts.py test        # unit + integration tests (~4s)
uv run scripts.py test-e2e    # E2E with Playwright (~2min)
```

`uv run scripts.py vendor-mermaid <version>` rewrites `static/vendor/mermaid.min.js`
from npm with Merlin's one patch (see [`markdown-export.md`](markdown-export.md)).

E2E tests need Playwright; first-time setup:

```bash
uv run --with playwright playwright install firefox
```

Every E2E file starts its Merlin through `tests/e2e/conftest.py`: the `server`
fixture (the URL) and `tmux_env` (for `tmux` commands against that server's
private socket), or `start_merlin` and `stop_merlin` for a module that needs
several servers or a password. Each server gets its own home, its own tmux
server and a random port, so a test run can never touch `~/.merlin` (the live
server's state file, jobs, logs) or the real tmux server. Do not start a
server any other way in a test.

Validation includes the doc link-checker test, so run `validate` after
documentation changes too. The doc-writing contract is
[documentation-principles.md](documentation-principles.md).

## UI changes

Read [dashboard-architecture.md](dashboard-architecture.md) before
touching templates or CSS (theme variables, JS patterns, how to add
pages), and verify visually with the screenshot skill:

```bash
uv run .claude/skills/screenshot/screenshot.py --all http://localhost:3123 --user admin --pass <pass>
```

## Throwaway instance for UI work

Screenshotting a UI state you do not currently have (agent-state pills in
every state, a populated Sessions panel) means fabricating that state.
Never fabricate it in your own environment: build a disposable instance
with its own home, port, and tmux server.

```bash
TMPHOME=/tmp/merlin-sandbox TT=/tmp/merlin-sandbox-tmux
rm -rf "$TMPHOME" "$TT"; mkdir -p "$TMPHOME" "$TT"
printf 'DASHBOARD_USER=admin\nDASHBOARD_PASS=sandbox\n' > "$TMPHOME/config.env"

mkdir -p "$TMPHOME/claude" "$TMPHOME/codex"
env -u MERLIN_SAAS_TOKEN -u MERLIN_ENVIRONMENT_SLUG -u TMUX \
  MERLIN_HOME="$TMPHOME" TMUX_TMPDIR="$TT" MERLIN_DEV=1 \
  CLAUDE_CONFIG_DIR="$TMPHOME/claude" CODEX_HOME="$TMPHOME/codex" \
  AGENT_STATE_HOOKS=ask MERLIN_ACTIVITY_HOOKS=ask \
  nohup uv run main.py --port 3199 > "$TMPHOME/server.log" 2>&1 &
echo "PID=$!"    # capture it, you need it to stop the instance
```

Why each part:

- **`CLAUDE_CONFIG_DIR` and `CODEX_HOME` on temp dirs**: every hook
  reconciler (the agent-state pills, the Timeline capture hooks, and the
  startup retirement of Timeline hooks when `MERLIN_FEATURES` lacks
  `timeline`) resolves the provider files through these two variables.
  Without them a throwaway edits **your** `~/.claude/settings.json` and
  `~/.codex/hooks.json`: the retirement path ignores consent by design (a
  flag-off Merlin must not keep capturing), so no consent setting protects
  the real files; only the paths do. The price: an agent you launch from
  that instance's windows sees an empty config (no login, no trust), so a
  throwaway that must run a real agent needs the real paths, and then the
  flag must match your live instance and both consents must be `ask`.
- **`AGENT_STATE_HOOKS=ask MERLIN_ACTIVITY_HOOKS=ask`**: the two consent
  modes fall back to the process environment when the instance's
  `config.env` does not set them, and a shell that sourced your own
  `config.env` exports them as `auto`. In `auto` the instance reconciles
  the hooks into whatever provider files it resolves at startup (it has
  no idea it is a throwaway); `ask` reads them and writes nothing.

- **`-u MERLIN_SAAS_TOKEN`**: the SaaS tunnel starts whenever the token is
  set, so a naive run connects your test instance to the real portal and
  flips auth into SaaS mode. Without the token, local mode requires
  `config.env` to exist, hence writing one.
- **A separate port**: 3123 is the live instance. Do not disturb it.
- **`TMUX_TMPDIR` plus `-u TMUX`**: the web terminal spawns a bare
  `tmux new-session -A` (see [web-terminal.md](web-terminal.md)), so there
  is no flag to redirect it. `TMUX_TMPDIR` is the only lever that gives
  the instance its own tmux server, and it only works with `TMUX` unset,
  since an inherited `$TMUX` outranks it. Keep the path short: unix
  sockets cap around 108 characters.

### Tearing it down

Two cleanup traps have each cost a working session. Both look like the
sandbox misbehaving; both are self-inflicted.

- **Do not `pkill -f "port 3199"`**, or any pattern that appears in your
  own command line. `pkill -f` matches the shell running your command and
  kills it mid-way. Use the PID you captured at launch.
- **Do not aim `kill-server` with an environment variable.** Target the
  socket, which nothing can redirect:

  ```bash
  tmux -S "$TT/tmux-$(id -u)/default" kill-server
  ```

  The tempting `TMUX_TMPDIR=$TT tmux kill-server` does the opposite of
  what it reads like. With no `-S` or `-L`, tmux resolves its target from
  `$TMUX`, which is set whenever you are working inside tmux, so it
  ignores `TMUX_TMPDIR` and kills your real server: every window, every
  agent session in it. Skipping the kill is not the fix either, since
  `rm -rf` of the tmpdir strands the server with no socket, reachable
  only by PID.

  **Unsetting `TMUX` does not make it safe.** When `TMUX_TMPDIR` names a
  directory that no longer exists, tmux silently ignores it and falls back
  to `/tmp/tmux-<uid>/default`: the real server again. This is how a test
  run once killed a working server of 24 windows: an e2e run and a unit
  run overlapped, the unit run's startup cleanup deleted the e2e run's
  socket directory, and the e2e teardown's `env TMUX_TMPDIR=... tmux
  kill-server` landed on the real server. The tests now kill only by
  socket (`tests/tmux_isolation.py`, `kill_server`), never delete a
  directory another run may still use, and run every `tmux` through a
  guarding shim first on `PATH` that refuses a call whose `TMUX_TMPDIR` is
  unset or gone (`tests/unit/test_tmux_isolation.py` pins all three). Do
  the same by hand: `tmux -S "$TT/tmux-$(id -u)/default" kill-server`, and
  check the socket exists before you type it.
