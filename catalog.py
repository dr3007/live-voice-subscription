"""Single source of truth for providers, models, voices and runtime locations.

Pure data and pure functions: no network, no credentials, no Hermes imports.
Every other module (broker, workers, settings page, /livevoice command) reads
from here, so adding a voice or provider is a one-file change.
"""
import hashlib
import os
from pathlib import Path
import tempfile

PLUGIN_ID = "live-voice-subscription"
DISPLAY_NAME = "Live Voice Subscription"
VERSION = "1.3.1"

PROVIDERS = {
    "chatgpt": {
        "label": "ChatGPT",
        "engine": "GPT-Live",
        "subscription": "ChatGPT Plus / Pro sign-in (openai-codex)",
        "credential": "openai-codex",
        "model": "gpt-live-1.1-codex",
        "voices": ("sol", "arbor", "breeze", "cove", "ember", "juniper", "maple", "spruce", "vale"),
        "default_voice": "sol",
    },
    "grok": {
        "label": "Grok",
        "engine": "Grok Voice",
        "subscription": "SuperGrok / X Premium sign-in (xai-oauth)",
        "credential": "xai-oauth",
        "model": "grok-voice-latest",
        "voices": ("eve", "ara", "rex", "sal", "leo"),
        "default_voice": "eve",
    },
}

# Names used by 0.x releases and by people typing commands.
ALIASES = {
    "gpt-live": "chatgpt", "gptlive": "chatgpt", "gpt": "chatgpt", "openai": "chatgpt",
    "codex": "chatgpt", "chatgpt": "chatgpt", "xai": "grok", "grok": "grok",
}
SURFACES = ("desktop", "discord")
MODELS = frozenset(p["model"] for p in PROVIDERS.values())


def provider_key(name):
    """Canonical provider key for a user/legacy name, or None."""
    return ALIASES.get(str(name or "").strip().lower())


def provider_for_model(model):
    return next((key for key, p in PROVIDERS.items() if p["model"] == model), None)


def voices_for_model(model):
    key = provider_for_model(model)
    return PROVIDERS[key]["voices"] if key else ()


def resolve_voice(provider, voice=None):
    """Return a valid voice for *provider*; unknown/empty falls back to its default."""
    spec = PROVIDERS[provider]
    voice = str(voice or "").strip().lower()
    return voice if voice in spec["voices"] else spec["default_voice"]


def describe(provider, voice=None):
    spec = PROVIDERS[provider]
    return f"{spec['label']} · {resolve_voice(provider, voice).title()}"


def catalog():
    """JSON-safe catalog for UIs."""
    return {key: {"label": p["label"], "engine": p["engine"], "subscription": p["subscription"],
                  "voices": list(p["voices"]), "default_voice": p["default_voice"]}
            for key, p in PROVIDERS.items()}


def _home():
    return Path(os.environ.get("HOME") or Path.home())


def hermes_home():
    return Path(os.environ.get("HERMES_HOME") or _home() / ".hermes")


def state_dir():
    return _home() / ".local/state" / PLUGIN_ID


PLUGIN_ROOT = Path(__file__).resolve().parent


def settings_file(root=None):
    """Private settings (port, local token, Discord choice): kept in the state directory, outside the plugin
    folder, because `hermes plugins install --force` replaces that folder. A copy left in the plugin folder by
    1.3.0 or older is copied over on first use (the old file is left untouched). An explicit `root` other than
    this plugin folder (tests, --migrate-from) keeps the old `<root>/settings.json` layout."""
    if root is not None and Path(root).resolve() != PLUGIN_ROOT:
        return Path(root) / "settings.json"
    target = state_dir() / "settings.json"
    legacy = PLUGIN_ROOT / "settings.json"
    if not target.exists() and legacy.exists():
        copy_private(legacy.read_bytes(), target)
    return target


def code_fingerprint(root=None):
    """Short hash of the plugin's Python files. The bridge reports the one it started with; the plugin compares it
    with the files now installed to tell that an update has not reached the running bridge yet."""
    digest = hashlib.sha256()
    for path in sorted(Path(root or PLUGIN_ROOT).glob("*.py")):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def logs_dir():
    return state_dir() / "logs"


def copy_private(data, target, replace=False):
    """Write bytes to a 0600 file in a 0700 directory, atomically. Without `replace`, an existing file wins."""
    target = Path(target)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".settings-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(name, 0o600)
        if replace:
            os.replace(name, target)
        else:
            try:
                os.link(name, target)
            except FileExistsError:
                pass
    finally:
        Path(name).unlink(missing_ok=True)


def runtime_python(settings=None):
    """Helper interpreter: explicit setting, then the default location, then the 0.x location."""
    explicit = (settings or {}).get("runtime_python")
    if explicit:
        return Path(explicit)
    share = _home() / ".local/share"
    for name in (PLUGIN_ID, "hermes-native-voice"):
        candidate = share / name / "venv/bin/python"
        if candidate.exists():
            return candidate
    return share / PLUGIN_ID / "venv/bin/python"
