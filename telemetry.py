"""Per-call timing receipts: event names and seconds only, never audio or text.

Written to ~/.local/state/live-voice-subscription/calls/<time>.json (0600), last 40
kept. Used by `/livevoice timings` to show where a slow call spent its time.
"""
import json
import os
from pathlib import Path
import tempfile
import time

if __package__:
    from .catalog import state_dir
else:
    from catalog import state_dir

KEEP = 40
MAX_EVENTS = 400


class Timeline:
    def __init__(self):
        self.t0 = time.monotonic()
        self.wall = time.time()
        self.provider = None
        self.marks = {}
        self.events = []
        self.notes = {}

    def now(self):
        return round(time.monotonic() - self.t0, 3)

    def mark(self, name):
        """First occurrence of a phase (e.g. credential_ready)."""
        self.marks.setdefault(name, self.now())

    def event(self, name):
        """Every occurrence of a conversation event (e.g. delegation_created)."""
        if len(self.events) < MAX_EVENTS:
            self.events.append((self.now(), name))

    def note(self, key, value):
        if isinstance(value, (str, int, float, bool)) and len(str(value)) <= 80:
            self.notes[key] = value

    def save(self, directory=None):
        try:
            root = Path(directory) if directory else state_dir() / "calls"
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            data = {"started_at": round(self.wall, 3), "provider": self.provider, "duration": self.now(),
                    "marks": self.marks, "events": self.events, "notes": self.notes}
            name = time.strftime("%Y%m%dT%H%M%S", time.localtime(self.wall)) + f"-{os.getpid()}.json"
            fd, tmp = tempfile.mkstemp(dir=root, prefix=".call-")
            with os.fdopen(fd, "w") as out:
                json.dump(data, out)
            os.chmod(tmp, 0o600)
            os.replace(tmp, root / name)
            for old in sorted(root.glob("*.json"))[:-KEEP]:
                old.unlink(missing_ok=True)
        except Exception:
            pass  # Timing receipts must never affect a call.


class NullTimeline(Timeline):
    def save(self, directory=None):
        pass


def recent(limit=5, directory=None):
    root = Path(directory) if directory else state_dir() / "calls"
    out = []
    for path in sorted(root.glob("*.json"))[-limit:]:
        try:
            out.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    return out


def summarize(call):
    """Human summary: connection time plus, per spoken turn, the main gaps."""
    m, ev = call.get("marks", {}), call.get("events", [])
    lines = [f"{time.strftime('%H:%M:%S', time.localtime(call.get('started_at', 0)))} "
             f"{call.get('provider') or '?'}: connected in {m.get('answer_ready', '?')}s "
             f"(sign-in {m.get('credential_ready', '?')}s), call {round(call.get('duration', 0))}s"]
    pending = None
    for t, name in ev:
        if name == "delegation_created":
            pending = t
        elif name == "result_from_hermes" and pending is not None:
            lines.append(f"  task: Hermes answered in {round(t - pending, 1)}s")
            pending = None
    replies = [t for t, n in ev if n == "reply_text"]
    if replies:
        lines.append(f"  spoken replies: {len(replies)}")
    return "\n".join(lines)
