"""tmux sweep: read every window's agent-state signal in one call.

The Sessions board is a 2D view over the same per-window `@agent_state` the
status-bar pills already stamp (see ``terminal/hooks/agent-state.sh``). This
module runs a single ``tmux list-windows -a -F`` to pull every window plus the
board's window options, and parses the output into ``Window`` records.

No tmux state is written here. Durable identity (`@agent_sid`) and the pinned
launch cwd (`@agent_cwd`) are stamped by the SessionStart hook
(``terminal/hooks/agent-session-init.sh``); family links (`@agent_parent`,
`@agent_relation`) by whatever spawned the window (fork/handoff). We only read.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass

# Tab-separated so free-text fields (paths, window names) survive intact — tabs
# do not occur in tmux session/window names or in normal filesystem paths. Field
# order is fixed; keep it in sync with ``_FIELDS`` and ``parse_sweep``.
_FIELDS = (
    "@agent_sid",
    "@agent_state",
    "@agent_cwd",
    "@agent_parent",
    "@agent_relation",
    "session_name",
    "window_id",
    "window_index",
    "window_active",
    "window_activity",
    "window_name",
    # A job run's window (job/runs.py): the attention watcher applies the
    # job's report mode and names the failure from these.
    "@job_id",
    "@job_report",
    "@job_exit",
    "@job_finished",
)
_FMT = "\t".join("#{" + f + "}" for f in _FIELDS)

# Session-tier sweep: one row per tmux session, for the session switcher.
_SESSION_FIELDS = (
    "session_name",
    "session_id",
    "session_created",
    "session_attached",
    "session_windows",
    "session_activity",
)
_SESSION_FMT = "\t".join("#{" + f + "}" for f in _SESSION_FIELDS)
_CLIENT_SESSION_FMT = (
    "#{client_session}\t#{session_id}\t#{session_created}\t"
    "#{window_id}\t#{window_index}\t#{window_name}"
)


@dataclass(frozen=True)
class Window:
    """One tmux window as the board sees it.

    ``sid``/``cwd``/``parent``/``relation`` are empty strings when the window
    option is unset (a plain shell window, or an agent window that started before
    the board hook was installed). ``is_agent`` gates the rich vs plain tier:
    a window is an agent card iff it carries an ``@agent_state``.
    """

    sid: str
    state: str
    cwd: str
    parent: str
    relation: str
    session: str
    window_id: str
    index: int
    active: bool
    activity: int
    name: str
    # Job run fields, empty on any other window. ``job_report`` is the job's
    # report mode (``always``, ``silent``, ``off``), ``job_exit`` the run's
    # exit code once known, ``job_finished`` the finish time once stamped.
    job_id: str = ""
    job_report: str = ""
    job_exit: str = ""
    job_finished: str = ""

    @property
    def is_agent(self) -> bool:
        return bool(self.state)

    @property
    def is_job(self) -> bool:
        return bool(self.job_report)


@dataclass(frozen=True)
class TmuxSession:
    """One tmux session as the switcher sees it. ``attached`` is True when at
    least one client is on it; ``windows`` is its window count."""

    name: str
    session_id: str
    created: int
    attached: bool
    windows: int
    activity: int


@dataclass(frozen=True)
class ClientSession:
    """Session and window currently displayed by one tmux client."""

    name: str
    session_id: str
    created: int
    window_id: str = ""
    window_index: int = 0
    window_name: str = ""


def parse_sweep(raw: str) -> list[Window]:
    """Parse ``tmux list-windows -a -F`` output (pure, no I/O).

    Lines with the wrong field count are skipped rather than raising, so a tmux
    quirk can never take the board down.
    """
    windows: list[Window] = []
    for line in raw.splitlines():
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != len(_FIELDS):
            continue
        (
            sid,
            state,
            cwd,
            parent,
            relation,
            session,
            wid,
            index,
            active,
            activity,
            name,
            job_id,
            job_report,
            job_exit,
            job_finished,
        ) = parts
        windows.append(
            Window(
                sid=sid,
                state=state.strip().lower(),
                cwd=cwd,
                parent=parent,
                relation=relation.strip().lower(),
                session=session,
                window_id=wid,
                index=int(index) if index.lstrip("-").isdigit() else 0,
                active=active == "1",
                activity=int(activity) if activity.isdigit() else 0,
                name=name,
                job_id=job_id,
                job_report=job_report.strip().lower(),
                job_exit=job_exit.strip(),
                job_finished=job_finished.strip(),
            )
        )
    return windows


def parse_sessions(raw: str) -> list[TmuxSession]:
    """Parse ``tmux list-sessions -F`` output (pure, no I/O). Malformed rows are
    skipped so a tmux quirk can never take the switcher down."""
    out: list[TmuxSession] = []
    for line in raw.splitlines():
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != len(_SESSION_FIELDS):
            continue
        name, sid, created, attached, windows, activity = parts
        out.append(
            TmuxSession(
                name=name,
                session_id=sid,
                created=int(created) if created.isdigit() else 0,
                attached=attached.isdigit() and int(attached) > 0,
                windows=int(windows) if windows.isdigit() else 0,
                activity=int(activity) if activity.isdigit() else 0,
            )
        )
    return out


def run_sweep() -> list[Window]:
    """Run the tmux sweep and parse it. Returns [] if tmux is unavailable or
    errors — the board simply shows nothing rather than failing the request."""
    return run_sweep_checked() or []


def run_sweep_checked() -> list[Window] | None:
    """Run the tmux sweep, preserving failure as distinct from an empty result."""
    if not shutil.which("tmux"):
        return None
    try:
        proc = subprocess.run(
            ["tmux", "list-windows", "-a", "-F", _FMT],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return parse_sweep(proc.stdout)


def run_session_sweep() -> list[TmuxSession]:
    """Run the tmux session sweep and parse it. Returns [] if tmux is
    unavailable or errors, so the switcher shows nothing rather than failing."""
    out = _tmux_capture(["list-sessions", "-F", _SESSION_FMT])
    return parse_sessions(out) if out is not None else []


def run_session_sweep_checked() -> list[TmuxSession] | None:
    """Run the session sweep while preserving transient failure as None.

    A missing tmux server is a known empty state and returns an empty list. An
    operational failure stays unknown so callers cannot mistake it for first
    boot and create a replacement session.
    """
    if not shutil.which("tmux"):
        return None
    try:
        proc = subprocess.run(
            ["tmux", "list-sessions", "-F", _SESSION_FMT],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0:
        return parse_sessions(proc.stdout)
    error = proc.stderr.lower()
    if (
        "no server running" in error
        or "no sessions" in error
        or "no such file or directory" in error
    ):
        return []
    return None


def _tmux_capture(args: list[str]) -> str | None:
    """Run a read-only tmux command, returning stdout or None on any failure."""
    status, out = _tmux_observe(args)
    return out if status == "ok" else None


# tmux's own words for a target that does not exist, as opposed to a call
# that could not be made (no binary, a timeout, a server that did not answer).
_GONE_MARKERS = (
    "can't find",
    "no server running",
    "no sessions",
    "no such file or directory",
    "no current client",
    "no clients",
    # The server closed the connection because it was exiting (its last
    # window was just killed): nothing on it exists any more.
    "server exited unexpectedly",
)


def _tmux_observe(args: list[str]) -> tuple[str, str]:
    """Run a read-only tmux command and say what its answer means:
    ``("ok", stdout)`` when it answered, ``("gone", "")`` when tmux says the
    target (or the server) does not exist, ``("unavailable", "")`` when the
    observation could not be made: tmux missing, a timeout, an error of
    another kind. A caller that finalizes, deletes or closes on absence must
    act on ``gone`` only, never on ``unavailable``."""
    if not shutil.which("tmux"):
        return "unavailable", ""
    try:
        proc = subprocess.run(
            ["tmux", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unavailable", ""
    if proc.returncode == 0:
        return "ok", proc.stdout
    error = proc.stderr.lower()
    if any(marker in error for marker in _GONE_MARKERS):
        return "gone", ""
    return "unavailable", ""


def capture_pane(
    session: str, window_id: str, timeout: float = 3.0, *, history: bool = False
) -> str | None:
    """The visible text of a window's active pane (``tmux capture-pane -p``),
    or None when tmux is unavailable, the window is gone, or the call fails
    or overruns ``timeout``. Read-only, and the caller runs it off the event
    loop: this is how the attention watcher reads the agent's last lines.
    ``history`` captures the whole scrollback too (``-S -``): the record of a
    job run."""
    if not shutil.which("tmux") or not session or not window_id:
        return None
    args = ["tmux", "capture-pane", "-p", "-t", f"{session}:{window_id}"]
    if history:
        args[2:2] = ["-S", "-"]
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def client_session(tty: str) -> str | None:
    """The tmux session a client (identified by its tty) is attached to.

    This is how the web terminal learns which session *this* browser is on, so
    switching stays per-client (one browser tab switching never moves another).
    Returns None if tmux is unavailable or the client is unknown.
    """
    current = client_session_info(tty)
    return current.name if current is not None else None


def client_session_info(tty: str) -> ClientSession | None:
    """Return the exact session and window displayed by one client."""
    if not tty:
        return None
    out = _tmux_capture(["display-message", "-p", "-t", tty, _CLIENT_SESSION_FMT])
    if not out:
        return None
    parts = out.strip().split("\t")
    if len(parts) != 6:
        return None
    name, session_id, created, window_id, window_index, window_name = parts
    if (
        not name
        or not session_id
        or not created.isdigit()
        or not window_id
        or not window_index.isdigit()
    ):
        return None
    return ClientSession(
        name,
        session_id,
        int(created),
        window_id,
        int(window_index),
        window_name,
    )


def sanitize_session_name(name: str) -> str:
    """tmux forbids ``.`` and ``:`` in session names (and empty names). Map them
    to underscores and trim, so a project directory basename is always usable."""
    cleaned = name.strip().replace(".", "_").replace(":", "_").strip()
    return cleaned or "session"


# The session name as tmux takes it: spaces are kept, edges included, control
# characters are refused, and a colon is where the window part starts.
_TARGET_RE = re.compile(r"[^:\x00-\x1f\x7f]+:@[0-9]+")


def valid_target(target: str) -> bool:
    """Whether ``target`` has the shape ``session:window_id``.

    The shape only: whether the window exists is tmux's answer. A caller
    passes the value on exactly as received, never trimmed, so it cannot be
    bent into the address of another window: with a space too many, tmux
    finds no such session."""
    return _TARGET_RE.fullmatch(target) is not None


def focus_window(session: str, window_id: str) -> bool:
    """Make ``window_id`` the active window in ``session`` (jump-to-window).

    Returns True on success. Best-effort: a stale id or a dead session just
    returns False.
    """
    return _window_cmd("select-window", session, window_id)


def switch_client(tty: str, target: str) -> bool:
    """Point one client (by tty) at ``target`` (``session`` or ``session:window``).

    Per-client: uses ``switch-client -c <tty>`` so only that tmux
    client moves. ``session:window`` both switches session and selects the
    window in one call, which is how cross-session jump-to-window works.
    """
    if not shutil.which("tmux") or not tty or not target:
        return False
    if not _run_ok(["switch-client", "-c", tty, "-t", target]):
        return False
    # switch-client fires no window hook when the window is already current.
    # select-window does, even then: the arrive-clear of the done pill
    # (agent-state-switch.sh, after-select-window) runs for a jump to the
    # window one is already on, which is what a tapped notification is.
    if ":" in target:
        _run_ok(["select-window", "-t", target])
    return True


def exit_copy_mode(target: str) -> bool:
    """Leave copy-mode in the active pane at ``target``, if it is in a mode.

    Server-side text injection writes text into a pane as if typed. While a
    pane is scrolled it is in copy-mode, a modal keyboard grab: those bytes are
    then read as copy-mode key bindings (``q`` cancels, letters jump the
    cursor, some sequences kill the pane) instead of reaching the program.
    Cancelling the mode first makes injected text land at the prompt.

    ``target`` is any tmux ``-t`` target that resolves to a pane: a client tty
    or a ``session:window_id``. It reads that target's active pane, so it never
    disturbs another window. Returns True when a mode was cancelled, False
    otherwise (not in a mode, unknown target, or tmux unavailable).
    Best-effort: any failure just yields False.
    """
    if not target:
        return False
    out = _tmux_capture(
        ["display-message", "-p", "-t", target, "#{pane_in_mode}\t#{pane_id}"]
    )
    if not out:
        return False
    parts = out.strip().split("\t")
    if len(parts) != 2 or parts[0] != "1" or not parts[1]:
        return False
    return _run_ok(["send-keys", "-t", parts[1], "-X", "cancel"])


def send_literal(target: str, text: str) -> bool:
    """Send ``text`` to the active pane of ``target`` (``session:window_id``)
    as literal keystrokes.

    ``-l`` sends the argument literally rather than as key names, and ``--``
    ends option parsing so a transcription that begins with a dash is still
    sent as text, not read as a flag. Addresses the window's active pane: it
    moves no client and selects no window, so a user who has switched away sees
    nothing move and the text waits in the window they left. Best-effort:
    returns False when tmux is missing, the window is gone, or the call fails
    or overruns the timeout."""
    if not target:
        return False
    return _run_ok(["send-keys", "-t", target, "-l", "--", text])


def send_enter(target: str) -> bool:
    """Send a standalone Enter to the active pane of ``target``
    (``session:window_id``).

    A separate keystroke after the literal text, so a TUI treats the Enter as a
    submit rather than a newline inside a pasted blob. Best-effort bool."""
    if not target:
        return False
    return _run_ok(["send-keys", "-t", target, "Enter"])


def send_escape(target: str) -> bool:
    """Send a standalone Escape to the active pane of ``target``
    (``session:window_id``). ``send-keys`` bypasses the client key table, so
    the Escape binding of terminal/tmux.conf (which writes idle on a busy
    window) does not run: callers that interrupt an agent mirror it with
    ``set_window_option``. Best-effort bool."""
    if not target:
        return False
    return _run_ok(["send-keys", "-t", target, "Escape"])


def window_options(target: str, names: tuple[str, ...]) -> dict[str, str] | None:
    """The values of ``names`` (window options or formats, without ``#{}``)
    for the window at ``target``, in one tmux call. None when the window is
    gone or tmux fails, so it doubles as an existence check. Unset options
    read as empty strings. Blocking: run it off the event loop."""
    status, values = window_options_checked(target, names)
    return values if status == "ok" else None


def window_options_checked(
    target: str, names: tuple[str, ...]
) -> tuple[str, dict[str, str] | None]:
    """``(status, values)`` of ``window_options``: ``ok`` with the values,
    ``gone`` when tmux says the window does not exist (or resolves the
    target to another window), ``unavailable`` when the read could not be
    made. A supervisor finishes a run on ``gone`` only."""
    if not target or not names:
        return "unavailable", None
    fmt = "\t".join("#{" + n + "}" for n in ("window_id", *names))
    status, out = _tmux_observe(["display-message", "-p", "-t", target, fmt])
    if status != "ok":
        return status, None
    values = out.rstrip("\n").split("\t")
    # display-message on a target that does not resolve prints nothing useful:
    # the window id is the proof the window exists.
    if len(values) != len(names) + 1 or not values[0].startswith("@"):
        return "gone", None
    if ":" in target and values[0] != target.rsplit(":", 1)[1]:
        return "gone", None
    return "ok", dict(zip(names, values[1:]))


def _window_id(target: str) -> str:
    """The ``@id`` of a ``session:window_id`` target (or a bare ``@id``)."""
    return target.rsplit(":", 1)[-1]


def set_window_option(target: str, name: str, value: str) -> bool:
    """Set a window option on the window of ``target``. Best-effort bool.

    Addressed by the bare window id: ``set-option -t session:@gone`` falls
    back to the session's current window and succeeds there, while
    ``-t @gone`` fails, so the option can never land on another window."""
    window = _window_id(target or "")
    if not window.startswith("@"):
        return False
    return _run_ok(["set-option", "-w", "-t", window, name, value])


def set_window_options(target: str, options: dict[str, str]) -> bool:
    """Set several window options on the window of ``target`` in one tmux
    call, in the dict's order (so a caller can stamp a sentinel last). Same
    addressing as ``set_window_option``. Best-effort bool."""
    window = _window_id(target or "")
    if not window.startswith("@") or not options:
        return False
    args: list[str] = []
    for name, value in options.items():
        if args:
            args.append(";")
        args += ["set-option", "-w", "-t", window, name, value]
    return _run_ok(args)


def unset_window_option(target: str, name: str) -> bool:
    """Unset a window option on the window of ``target`` (by its bare id, see
    ``set_window_option``). Best-effort bool."""
    window = _window_id(target or "")
    if not window.startswith("@"):
        return False
    return _run_ok(["set-option", "-w", "-u", "-t", window, name])


def windows_with_option(name: str) -> list[str]:
    """``session:window_id`` of every window where option ``name`` is set to
    a non-empty value. Empty when tmux is unavailable or has no server."""
    out = _tmux_capture(
        ["list-windows", "-a", "-F", "#{session_name}:#{window_id}\t#{" + name + "}"]
    )
    if not out:
        return []
    found = []
    for row in out.splitlines():
        target, _, value = row.partition("\t")
        if value:
            found.append(target)
    return found


def rename_session(old: str, new: str) -> bool:
    """Rename a tmux session. Best-effort; returns False on any failure."""
    if not old or not new:
        return False
    return _run_ok(["rename-session", "-t", old, sanitize_session_name(new)])


def rename_window(session: str, window_id: str, new: str) -> bool:
    """Rename a tmux window (the tmux window_name shown as its tab title)."""
    if not session or not window_id or not new:
        return False
    return _run_ok(["rename-window", "-t", f"{session}:{window_id}", new])


def kill_session(name: str) -> bool:
    """Kill an entire tmux session. Best-effort; returns False on any failure."""
    if not name:
        return False
    return _run_ok(["kill-session", "-t", name])


def new_window(session: str) -> str | None:
    """Create a new window in ``session`` and return its window id, so the
    caller can jump to it. Returns None if tmux is unavailable or it fails.

    The new window inherits the live cwd of the session's currently selected
    window (its active pane's ``pane_current_path``), so "+ new window" opens
    right where you are rather than at the session's root. We read that path
    *before* creating the window — ``new-window`` moves the active pointer to
    the new window. If the path can't be read, tmux falls back to its default
    start directory.
    """
    if not shutil.which("tmux") or not session:
        return None
    args = ["new-window", "-t", session, "-P", "-F", "#{window_id}"]
    cwd = _tmux_capture(
        ["display-message", "-p", "-t", session, "#{pane_current_path}"]
    )
    cwd = cwd.strip() if cwd else ""
    if cwd:
        args[1:1] = ["-c", cwd]
    out = _tmux_capture(args)
    return out.strip() if out else None


def reorder_windows(session: str, ordered_ids: list[str]) -> bool:
    """Reorder ``session``'s windows to match ``ordered_ids`` (a full list of the
    session's window ids in the desired order), using real ``swap-window`` moves
    so tmux's own order — and the status-bar tab strip — changes with it. Bails
    without touching anything if the list is stale (count mismatch). The window
    that was selected stays selected (re-selected at the end)."""
    if not shutil.which("tmux") or not session or not ordered_ids:
        return False
    out = _tmux_capture(
        [
            "list-windows",
            "-t",
            session,
            "-F",
            "#{window_active}\t#{window_index}\t#{window_id}",
        ]
    )
    if out is None:
        return False
    at: dict[int, str] = {}  # index -> window id
    idx_of: dict[str, int] = {}  # window id -> index
    active_id = ""  # the selected window, to keep it selected after the reorder
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 3 or not parts[1].lstrip("-").isdigit():
            continue
        act, i_s, wid = parts
        i = int(i_s)
        at[i] = wid
        idx_of[wid] = i
        if act == "1":
            active_id = wid
    order = sorted(at)  # the session's window indices, ascending
    if set(ordered_ids) != set(idx_of):
        return False  # stale request (windows added/removed): do not half-apply
    # Selection-swap: for each slot (in index order), swap the wanted window in.
    for slot, target_idx in enumerate(order):
        want = ordered_ids[slot]
        have = at[target_idx]
        if want == have:
            continue
        want_idx = idx_of[want]
        moved = _run_ok(
            [
                "swap-window",
                "-d",
                "-s",
                f"{session}:{want_idx}",
                "-t",
                f"{session}:{target_idx}",
            ]
        )
        if not moved:
            return False
        at[target_idx], at[want_idx] = want, have
        idx_of[want], idx_of[have] = target_idx, want_idx
    # Reordering must never change which window is selected. swap-window can move
    # the session's active pointer by index (especially with a client attached),
    # so re-select the window that was active before.
    if active_id:
        _run_ok(["select-window", "-t", f"{session}:{active_id}"])
    return True


def create_or_get_session(directory: str, name: str = "") -> str | None:
    """Create-or-switch by directory: return the name of a detached session
    rooted at ``directory``, creating it if one does not already exist.

    The session name is ``name`` if given, else the directory basename,
    sanitised for tmux. If a session with that name already exists, it is
    reused (create-or-switch), so re-opening a project just returns you to it.
    Returns None if tmux is unavailable or creation fails.
    """
    if not shutil.which("tmux") or not directory:
        return None
    base = name.strip() or os.path.basename(directory.rstrip("/"))
    session = sanitize_session_name(base)
    existing = {s.name for s in run_session_sweep()}
    if session in existing:
        return session
    # Detached create (-d): the browser attaches by switch-client afterwards,
    # keeping session creation global but switching per-client.
    #
    # The config flag matters when no tmux server is running yet, because then
    # this call *creates* it, and tmux reads its config only at server creation.
    # Without it the server would run for its whole life with no agent-state
    # pills and no done-pill clearing hooks. Reachable when the Sessions panel
    # is open (it talks over HTTP) while the terminal WebSocket is down and the
    # server has died. Imported here rather than at module scope: terminal's
    # package __init__ pulls in terminal.routes, which imports this module.
    from terminal.tmux import server_spawn_prefix, tmux_conf_args

    if _run_ok(
        [*tmux_conf_args(), "new-session", "-d", "-s", session, "-c", directory],
        prefix=server_spawn_prefix(bool(existing)),
    ):
        return session
    return None


def kill_window(session: str, window_id: str) -> bool:
    """Close a session by killing its tmux window (the user's explicit close).

    Returns True on success. Best-effort: a stale id or a dead session just
    returns False.
    """
    return _window_cmd("kill-window", session, window_id)


def open_window(
    session: str,
    name: str,
    directory: str,
    command: str,
    env: dict[str, str] | None = None,
) -> str | None:
    """Open a detached window named ``name`` in ``session`` running
    ``command`` (a shell line) in ``directory``, and return its window id.

    When the session does not exist it is created with this window as its
    only one, so no stray shell window is left behind, through the
    ``terminal/tmux.py`` policy (the config flag, and the spawn prefix when
    this call creates the server). ``env`` is the environment the server is
    born with when this call creates it (``terminal_process_env``): tmux
    reads its config and the hook variables only then. ``-n`` turns the
    window's automatic rename off, so the name stays the caller's. The window
    is never selected: a client on the session keeps what it was looking at.
    Returns None when tmux is unavailable or the call fails."""
    if not shutil.which("tmux") or not session or not name or not command:
        return None
    from terminal.tmux import server_spawn_prefix, tmux_conf_args

    tail = ["-n", name, "-c", directory, command]
    in_session = ["new-window", "-d", "-P", "-F", "#{window_id}", "-t", f"{session}:"]
    existing = {s.name for s in run_session_sweep()}
    if session in existing:
        out = _run_out([*in_session, *tail], env=env)
    else:
        create = [*tmux_conf_args(), "new-session", "-d", "-P", "-F", "#{window_id}"]
        out = _run_out(
            [*create, "-s", session, *tail],
            prefix=server_spawn_prefix(bool(existing)),
            env=env,
        )
        if out is None and session in {s.name for s in run_session_sweep()}:
            # Two launches saw no session and both created it: the loser
            # opens its window in the session the winner made.
            out = _run_out([*in_session, *tail], env=env)
    if not out:
        return None
    wid = out.strip().splitlines()[-1].strip()
    return wid if wid.startswith("@") else None


def displayed_windows() -> set[str]:
    """``session:window_id`` of every window a tmux client is showing right
    now. Empty when tmux is unavailable, has no server or no client."""
    return displayed_windows_checked()[1]


def displayed_windows_checked() -> tuple[str, set[str]]:
    """``(status, targets)``: the windows clients show, with ``status``
    ``ok`` (a server answered, perhaps with no client), or ``unavailable``
    when the list could not be read (then the set is empty and means
    nothing: a caller must not close a window on it). No server is ``ok``
    with no window."""
    status, out = _tmux_observe(["list-clients", "-F", "#{session_name}:#{window_id}"])
    if status == "unavailable":
        return "unavailable", set()
    return "ok", {line.strip() for line in out.splitlines() if ":@" in line}


def list_window_options(session: str, names: tuple[str, ...]) -> list[dict] | None:
    """One dict per window of ``session``: ``window_id`` plus the values of
    ``names`` (window options or formats, without ``#{}``, unset ones as
    empty strings). None when tmux is unavailable, the session does not
    exist or the call fails, so a caller can tell "no such session" from
    "no window"."""
    status, rows = list_window_options_checked(session, names)
    return rows if status == "ok" else None


def list_window_options_checked(
    session: str, names: tuple[str, ...]
) -> tuple[str, list[dict]]:
    """``(status, rows)`` of ``list_window_options``: ``ok`` with the rows,
    ``gone`` when the session (or the server) does not exist, ``unavailable``
    when the listing could not be made. Only ``gone`` says a window is not
    there."""
    if not session or not names:
        return "unavailable", []
    fields = ("window_id", *names)
    fmt = "\t".join("#{" + n + "}" for n in fields)
    status, out = _tmux_observe(["list-windows", "-t", f"={session}:", "-F", fmt])
    if status != "ok":
        return status, []
    rows: list[dict] = []
    for line in out.splitlines():
        values = line.split("\t")
        if len(values) != len(fields) or not values[0].startswith("@"):
            continue
        rows.append(dict(zip(fields, values)))
    return "ok", rows


def _window_cmd(cmd: str, session: str, window_id: str) -> bool:
    if not shutil.which("tmux") or not session or not window_id:
        return False
    return _run_ok([cmd, "-t", f"{session}:{window_id}"])


def _run_ok(
    args: list[str],
    prefix: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> bool:
    """Run a mutating tmux command, returning True on exit 0. Best-effort: a
    stale target or a dead tmux just yields False rather than raising.
    ``prefix`` wraps the call (``server_spawn_prefix`` for a server creation),
    ``env`` is the environment a server created by the call is born with."""
    return _run_out(args, prefix=prefix, env=env) is not None


def _run_out(
    args: list[str],
    prefix: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> str | None:
    """Run a mutating tmux command and return its stdout on exit 0, None on
    any failure (see ``_run_ok``)."""
    if not shutil.which("tmux"):
        return None
    try:
        proc = subprocess.run(
            [*(prefix or []), "tmux", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None
