"""Next-call voice preferences. No provider connections or credential resolution.

Desktop/mobile apps use Hermes's native ``voice.gpt_live`` settings (model and
voice), so this module writes those through Hermes's own ``save_config``.
Discord live voice is owned by this plugin, so its choice lives in the private
``settings.json``. Both are verified after writing.
"""
import json
import os
from pathlib import Path
import tempfile
import threading

if __package__:
    from .catalog import settings_file, PROVIDERS, SURFACES, catalog, describe, provider_for_model, provider_key, resolve_voice
else:
    from catalog import settings_file, PROVIDERS, SURFACES, catalog, describe, provider_for_model, provider_key, resolve_voice

_LOCK = threading.Lock()


def private_settings(root):
    return json.loads(settings_file(root).read_text())


def _bridge_check(private, live):
    if (str(live.get("base_url", "")).rstrip("/") != f"http://127.0.0.1:{private['port']}/v1"
            or live.get("api_key") != private["local_token"]):
        raise ValueError("Live voice is not connected to this profile's voice bridge.")


def selections(root, config):
    private = private_settings(root)
    voice = config.get("voice", {}) or {}
    live = voice.get("gpt_live", {}) or {}
    _bridge_check(private, live)
    desktop = provider_for_model(live.get("model"))
    discord = provider_key(private.get("discord_voice_provider", "chatgpt"))
    if desktop is None or discord is None:
        raise ValueError("Unrecognized voice provider configuration.")
    desktop_voice = resolve_voice(desktop, live.get("voice"))
    discord_voice = resolve_voice(discord, private.get("discord_voice"))
    return {
        "desktop": desktop, "desktop_voice": desktop_voice,
        "discord": discord, "discord_voice": discord_voice,
        "summary": {"desktop": describe(desktop, desktop_voice), "discord": describe(discord, discord_voice)},
        "voice_mode": voice.get("voice_chat_mode"),
        "live_mode_active": voice.get("voice_chat_mode") == "gpt-live",
        "providers": catalog(),
    }


def _write_private(root, updates):
    path = settings_file(root)
    data = json.loads(path.read_text())
    data.update(updates)
    fd, name = tempfile.mkstemp(prefix=".voice-settings-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(data, out, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def select(root, load_config, save_config, surface, provider, voice=None):
    """Choose *provider* (and optionally *voice*) for one surface, or ``"all"``."""
    surfaces = SURFACES if surface in ("all", "both") else (surface,)
    key = provider_key(provider)
    if key is None or any(s not in SURFACES for s in surfaces):
        raise ValueError("Choose desktop, discord or all, and chatgpt or grok.")
    if voice and str(voice).strip().lower() not in PROVIDERS[key]["voices"]:
        raise ValueError(f"{PROVIDERS[key]['label']} voices: {', '.join(PROVIDERS[key]['voices'])}.")
    chosen = resolve_voice(key, voice)
    with _LOCK:
        selections(root, load_config())  # Refuse to repoint a different voice installation.
        if "desktop" in surfaces:
            save_config({"voice": {"voice_chat_mode": "gpt-live", "gpt_live": {
                "model": PROVIDERS[key]["model"], "voice": chosen}}}, merge_existing=True)
        if "discord" in surfaces:
            _write_private(root, {"discord_voice_provider": key, "discord_voice": chosen})
        result = selections(root, load_config())
        if any(result[s] != key or result[s + "_voice"] != chosen for s in surfaces):
            raise ValueError("Voice preference was not saved.")
        return result
