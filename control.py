"""Shared control surface for the /livevoice command, the CLI and the settings page.

Runs inside Hermes (gateway or dashboard). It never touches credentials: it
reads/writes voice preferences and asks the local bridge for its status.
"""
import json
from pathlib import Path
import subprocess
import urllib.request

if __package__:
    from . import voice_settings
    from .catalog import DISPLAY_NAME, PROVIDERS, VERSION, describe, provider_key, runtime_python, settings_file
else:
    import voice_settings
    from catalog import DISPLAY_NAME, PROVIDERS, VERSION, describe, provider_key, runtime_python, settings_file

ROOT = Path(__file__).resolve().parent
SURFACE_WORDS = {"app": "desktop", "apps": "desktop", "desktop": "desktop", "mobile": "desktop", "phone": "desktop",
                 "discord": "discord", "all": "all", "both": "all", "everywhere": "all"}
USAGE = """Live Voice Subscription: /livevoice [command]
  /livevoice                     Show current voices and bridge status
  /livevoice grok [voice]        Use Grok everywhere (apps + Discord)
  /livevoice chatgpt [voice]     Use ChatGPT GPT-Live everywhere
  /livevoice app grok eve        Only the Hermes apps (desktop + mobile)
  /livevoice discord chatgpt     Only Discord voice channels
  /livevoice voices              List the voices for each provider
  /livevoice test [grok|chatgpt] Make a short real connection test
  /livevoice timings             Where the last calls spent their time"""


def _config():
    from hermes_cli.config import load_config_readonly
    return load_config_readonly() or {}


def bridge(path="/status", timeout=8):
    """Authenticated GET to the local bridge. Returns (ok, payload_or_error)."""
    try:
        private = voice_settings.private_settings(ROOT)
        request = urllib.request.Request(f"http://127.0.0.1:{int(private['port'])}{path}",
                                         headers={"Authorization": "Bearer " + private["local_token"]})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as response:
            return True, json.loads(response.read(65536))
    except Exception as exc:  # status must never raise into a chat command
        return False, type(exc).__name__


def status():
    try:
        current = voice_settings.selections(ROOT, _config())
    except Exception as exc:
        current = {"error": str(exc) if isinstance(exc, ValueError) else type(exc).__name__}
    ok, live = bridge()
    signins = bridge("/signins", timeout=40)[1] if ok else {}
    return {"plugin": DISPLAY_NAME, "version": VERSION, "installed": settings_file(ROOT).exists(),
            "selection": current,
            "bridge": {"running": ok, "status": live if ok else None, "error": None if ok else live},
            "signins": signins if isinstance(signins, dict) else {}}


def choose(surface, provider, voice=None):
    from hermes_cli.config import load_config_readonly, save_config
    return voice_settings.select(ROOT, load_config_readonly, save_config, surface, provider, voice)


def test(provider=None, timeout=45):
    """One real, short provider session through the bridge (silence only, no microphone)."""
    key = provider_key(provider) if provider else None
    if provider and key is None:
        return {"ok": False, "error": "unknown_provider"}
    if key is None:
        current = voice_settings.selections(ROOT, _config())
        key = current["desktop"]
    python = runtime_python(voice_settings.private_settings(ROOT))
    try:
        done = subprocess.run([str(python), "-I", "-B", str(ROOT / "probe.py"), key],
                              capture_output=True, timeout=timeout, cwd=str(ROOT),
                              env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"})
        result = json.loads(done.stdout.decode().strip().splitlines()[-1])
    except subprocess.TimeoutExpired:
        result = {"ok": False, "error": "probe_timeout"}
    except Exception as exc:
        result = {"ok": False, "error": type(exc).__name__}
    result["provider"] = key
    return result


SETUP_HINT = ("Not set up yet: run python3 {root}/install.py --provider chatgpt (or grok), "
              "then restart the Hermes gateway.")


def _format_status(data):
    lines = [f"{data['plugin']} {data['version']}"]
    if data.get("installed") is False:
        lines.append(SETUP_HINT.format(root=ROOT))
        return "\n".join(lines)
    sel = data["selection"]
    if "error" in sel:
        lines.append(f"Setup problem: {sel['error']}")
    else:
        lines.append(f"Hermes apps (desktop + mobile): {sel['summary']['desktop']}")
        lines.append(f"Discord voice channels: {sel['summary']['discord']}")
        if not sel.get("live_mode_active"):
            lines.append("Note: Hermes voice mode is not set to live; choosing a provider here turns it on.")
    br = data["bridge"]
    if br["running"]:
        calls = (br["status"] or {}).get("active_calls", 0)
        lines.append(f"Bridge: running{', call in progress' if calls else ', idle'}")
        lines.append("Billing: your subscription sign-ins only. Hermes shows GPT-Live as \"API key\": that is this bridge's local password, not an OpenAI key.")
    else:
        lines.append(f"Bridge: NOT reachable ({br['error']}). Check it with: python3 {ROOT}/install.py --check")
    for key, spec in PROVIDERS.items():
        state = data["signins"].get(key)
        if state:
            lines.append(f"{spec['label']} sign-in: {'ready' if state.get('ok') else 'needs sign-in (' + str(state.get('error')) + ')'}")
    return "\n".join(lines)


def _format_selection(result, surface):
    parts = []
    if surface in ("desktop", "all"):
        parts.append(f"Hermes apps → {result['summary']['desktop']}")
    if surface in ("discord", "all"):
        parts.append(f"Discord → {result['summary']['discord']}")
    return "Saved. " + "; ".join(parts) + ". Applies from the next call."


def handle(raw_args=""):
    """Text-in, text-out command handler shared by /livevoice and `hermes livevoice`."""
    words = str(raw_args or "").lower().split()
    if not words or words[0] in ("status", "show"):
        return _format_status(status())
    if words[0] in ("help", "-h", "--help", "?"):
        return USAGE
    if words[0] == "voices":
        return "\n".join(f"{p['label']}: {', '.join(v.title() for v in p['voices'])} (default {p['default_voice'].title()})"
                         for p in PROVIDERS.values())
    if words[0] in ("timings", "timing", "speed"):
        return timings()
    if words[0] == "test":
        result = test(words[1] if len(words) > 1 else None)
        label = PROVIDERS.get(str(result.get("provider")), {}).get("label", "Voice")
        if result.get("ok"):
            return f"{label} live connection OK: session started in {result.get('session_started_s')} s and stayed connected."
        return f"{label} live connection FAILED: {result.get('error') or result.get('final_state')}"
    surface = "all"
    if words[0] in SURFACE_WORDS:
        surface = SURFACE_WORDS[words.pop(0)]
    if not words or provider_key(words[0]) is None:
        return USAGE
    provider, voice = words[0], (words[1] if len(words) > 1 else None)
    try:
        return _format_selection(choose(surface, provider, voice), surface)
    except ValueError as exc:
        return f"Not saved: {exc}"
    except Exception as exc:
        return f"Not saved: {type(exc).__name__}"


def timings(limit=5):
    try:
        if __package__:
            from . import telemetry
        else:
            import telemetry
        calls = telemetry.recent(limit)
    except Exception as exc:
        return f"No timing data ({type(exc).__name__})."
    if not calls:
        return "No calls recorded yet. Make a live voice call, then try again."
    return "Recent live voice calls:\n" + "\n".join(telemetry.summarize(c) for c in calls)


def describe_current():
    sel = voice_settings.selections(ROOT, _config())
    return describe(sel["desktop"], sel["desktop_voice"])
