#!/usr/bin/env python3
"""Install, upgrade, check or remove the Live Voice Subscription bridge (macOS or Linux).

Stdlib only. Run it from the installed plugin directory:

    python3 ~/.hermes/plugins/live-voice-subscription/install.py            # install / upgrade
    python3 ~/.hermes/plugins/live-voice-subscription/install.py --check    # read-only health check
    python3 ~/.hermes/plugins/live-voice-subscription/install.py --uninstall

What it does (each step is skipped when already correct):
  1. Creates private settings (random loopback port + random local token) in
     ~/.local/state/live-voice-subscription/settings.json, outside the plugin folder so reinstalls keep it, or
     migrates them from a previous install (--migrate-from) so apps keep working.
  2. Creates the helper Python runtime with uv from requirements.lock, unless
     --runtime-python points at an existing compatible one.
  3. Writes and (re)loads a per-user service for the loopback bridge: a LaunchAgent on
     macOS, a systemd user unit on Linux.
  4. Points Hermes's native live-voice settings at the bridge (hermes config set)
     and enables the plugin. Restart the Hermes gateway afterwards.
It never reads or copies your ChatGPT/Grok credentials.
"""
import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from catalog import DISPLAY_NAME, PLUGIN_ID, PROVIDERS, VERSION, copy_private, logs_dir, settings_file  # noqa: E402

LABEL = "ai.hermes." + PLUGIN_ID
HOME = Path.home()
AGENT = HOME / "Library/LaunchAgents" / (LABEL + ".plist")
UNIT_NAME = LABEL + ".service"
UNIT = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "systemd/user" / UNIT_NAME
RUNTIME = HOME / ".local/share" / PLUGIN_ID
PYTHON_VERSION = "3.14"


def say(message):
    print(f"[{PLUGIN_ID}] {message}")


def run(command, check=True, **kwargs):
    return subprocess.run(command, check=check, text=True, capture_output=True, **kwargs)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def hermes_home():
    return Path(os.environ.get("HERMES_HOME") or HOME / ".hermes")


def hermes_bin():
    found = shutil.which("hermes")
    if found:
        return found
    for candidate in (hermes_home() / "hermes-agent/.hermes/bin/hermes", HOME / ".local/bin/hermes"):
        if candidate.exists():
            return str(candidate)
    sys.exit("hermes CLI not found on PATH")


def write_private(path, data):
    copy_private((json.dumps(data, indent=2) + "\n").encode(), path, replace=True)


def recover_from_hermes():
    """Port and local token from Hermes's own live-voice settings, when they point at a loopback bridge.

    1.3.0 and older kept settings.json inside the plugin folder, and `hermes plugins install --force` deletes
    that folder before this installer runs. Hermes still holds the port and token, so reuse them: the bridge
    keeps its address and Hermes needs no new token. Only the Discord voice choice is lost."""
    live = {}
    try:
        hermes = hermes_bin()
        # `config get` masks token-shaped values; --raw (Hermes v1.0.8+) prints the real one. A masked or
        # missing value fails the checks below, so an older Hermes simply gets fresh settings.
        for extra in (["--raw"], []):
            result = run([hermes, "config", "get", "voice.gpt_live", "--json", *extra], check=False)
            if result.returncode == 0 and result.stdout.strip():
                live = json.loads(result.stdout)
                break
    except (ValueError, OSError, SystemExit):
        return None
    match = re.fullmatch(r"http://127\.0\.0\.1:(\d{2,5})/v1/?", str(live.get("base_url") or ""))
    token = live.get("api_key")
    if (live.get("auth") != "api_key" or not match or not isinstance(token, str) or len(token) < 32
            or not re.fullmatch(r"[A-Za-z0-9_-]+", token)):
        return None
    port = int(match.group(1))
    return {"port": port, "local_token": token} if 1024 <= port <= 65535 else None


def settings_step(args):
    path = settings_file()
    if path.exists():
        data = json.loads(path.read_text())
        say(f"settings present (kept): {path}")
    elif args.migrate_from:
        old = Path(args.migrate_from).expanduser() / "settings.json"
        data = json.loads(old.read_text())
        say(f"migrated port and token from {old.parent.name}")
    elif (data := recover_from_hermes()) is not None:
        say(f"recovered port {data['port']} and local token from Hermes's live-voice settings")
    else:
        data = {"port": args.port or free_port(), "local_token": secrets.token_urlsafe(32)}
        say(f"created settings (port {data['port']}): {path}")
    if data.get("discord_voice_provider") == "gpt-live":
        data["discord_voice_provider"] = "chatgpt"
    mode = data.get("client_ice_mode", "direct")
    if mode not in {"direct", "tailnet"}:
        raise SystemExit("client_ice_mode must be 'direct' or 'tailnet'")
    data["client_ice_mode"] = mode
    if args.runtime_python:
        data["runtime_python"] = str(Path(args.runtime_python).expanduser())
    write_private(path, data)
    return data


def runtime_step(args, data):
    python = Path(data.get("runtime_python") or RUNTIME / "venv/bin/python")
    if python.exists():
        say(f"runtime present: {python}")
        return python
    uv = shutil.which("uv") or str(HOME / ".local/bin/uv")
    if not Path(uv).exists():  # Hermes's own pinned uv (fresh installs keep it under ~/.hermes/tools)
        bundled = sorted(hermes_home().glob("tools/uv-*/uv"))
        uv = str(bundled[-1]) if bundled else uv
    if not Path(uv).exists():
        sys.exit("uv is required to create the helper runtime: https://docs.astral.sh/uv/")
    say(f"creating runtime in {RUNTIME} (Python {PYTHON_VERSION}, pinned requirements.lock)")
    env = dict(os.environ, UV_PYTHON_INSTALL_DIR=str(RUNTIME / "python"))
    run([uv, "venv", "--python", PYTHON_VERSION, "--managed-python", str(RUNTIME / "venv")], env=env)
    run([uv, "pip", "install", "--python", str(python), "--require-hashes" if args.require_hashes else "--no-deps",
         "-r", str(ROOT / "requirements.lock")], env=env)
    return python


def agent_step(python):
    logs = logs_dir()
    logs.mkdir(mode=0o700, parents=True, exist_ok=True)
    plist = {
        "Label": LABEL,
        "ProgramArguments": [str(python), "-B", str(ROOT / "server.py")],
        "WorkingDirectory": str(ROOT),
        "EnvironmentVariables": {"HOME": str(HOME), "HERMES_HOME": str(hermes_home()), "PATH": "/usr/bin:/bin",
                                 "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"},
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
        "StandardOutPath": str(logs / "stdout.log"), "StandardErrorPath": str(logs / "stderr.log"),
    }
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    new = plistlib.dumps(plist)
    domain = f"gui/{os.getuid()}"
    if AGENT.exists() and AGENT.read_bytes() == new and run(["launchctl", "print", f"{domain}/{LABEL}"], check=False).returncode == 0:
        say("LaunchAgent unchanged and running")
        return
    run(["launchctl", "bootout", f"{domain}/{LABEL}"], check=False)
    AGENT.write_bytes(new)
    # bootout returns before the old job is gone; bootstrapping too early fails with "5: Input/output error".
    for _ in range(40):
        if run(["launchctl", "print", f"{domain}/{LABEL}"], check=False).returncode != 0:
            break
        time.sleep(.25)
    for attempt in range(5):
        result = run(["launchctl", "bootstrap", domain, str(AGENT)], check=False)
        if result.returncode == 0:
            break
        time.sleep(1 + attempt)
    else:
        sys.exit(f"launchctl bootstrap failed ({result.returncode}): {result.stderr.strip()}. Settings are saved; "
                 f"load it later with: launchctl bootstrap {domain} {AGENT}")
    say(f"LaunchAgent {LABEL} loaded")


def _unit_quote(value):
    """One systemd unit word: double-quoted, with backslash, quote and specifier (%) escaped."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def unit_text(python):
    """The systemd user unit: the same program, environment, restart and logs as the macOS LaunchAgent."""
    logs = logs_dir()
    env = {"HOME": str(HOME), "HERMES_HOME": str(hermes_home()), "PATH": "/usr/bin:/bin",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}
    return "\n".join([
        "[Unit]",
        f"Description={DISPLAY_NAME} bridge for Hermes Agent (loopback only)",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={str(ROOT).replace('%', '%%')}",  # a bare path: this key takes no quotes
        *(f"Environment={_unit_quote(f'{k}={v}')}" for k, v in env.items()),
        f"ExecStart={_unit_quote(python)} -B {_unit_quote(ROOT / 'server.py')}",
        "Restart=always",
        "RestartSec=10",
        "UMask=0077",
        f"StandardOutput=append:{str(logs / 'stdout.log').replace('%', '%%')}",
        f"StandardError=append:{str(logs / 'stderr.log').replace('%', '%%')}",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def systemd_step(python):
    if run(["systemctl", "--user", "show-environment"], check=False).returncode != 0:
        sys.exit("Linux install needs a systemd user session (systemctl --user). Log in normally, or ask an "
                 "admin to run: loginctl enable-linger " + os.environ.get("USER", "<user>"))
    logs = logs_dir()
    logs.mkdir(mode=0o700, parents=True, exist_ok=True)
    new = unit_text(python)
    active = run(["systemctl", "--user", "is-active", UNIT_NAME], check=False).stdout.strip() == "active"
    if UNIT.exists() and UNIT.read_text() == new and active:
        say("systemd user service unchanged and running")
    else:
        UNIT.parent.mkdir(parents=True, exist_ok=True)
        UNIT.write_text(new)
        run(["systemctl", "--user", "daemon-reload"])
        run(["systemctl", "--user", "enable", UNIT_NAME])
        run(["systemctl", "--user", "restart", UNIT_NAME])
        say(f"systemd user service {UNIT_NAME} started")
    linger = run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger", "--value"], check=False)
    if linger.returncode == 0 and linger.stdout.strip() == "no":
        # Advice only: the installer never elevates. (No privileged command words here: Hermes's plugin
        # scanner rates them high and would block installs from community sources.)
        say("note: user services stop when you log out. To keep the bridge running, an administrator "
            f"can turn on lingering for {os.environ.get('USER', 'this user')} (loginctl enable-linger).")


def service_step(python):
    return agent_step(python) if sys.platform == "darwin" else systemd_step(python)


def restart_service():
    if sys.platform == "darwin":
        run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{LABEL}"], check=False)
    else:
        run(["systemctl", "--user", "restart", UNIT_NAME], check=False)


def startup_check():
    """The bridge's one-time startup self-check, or None when the bridge cannot be asked."""
    try:
        data = json.loads(settings_file().read_text())
        request = urllib.request.Request(f"http://127.0.0.1:{data['port']}/status",
                                         headers={"Authorization": "Bearer " + data["local_token"]})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return json.loads(opener.open(request, timeout=5).read()).get("startup_check")
    except Exception:
        return None


def recheck_after_config():
    """A first install starts the bridge before Hermes points live voice at it, so the bridge's one-time
    startup check reports the native configuration as not matching yet. Restart it once so its status is
    true; calls were never affected (each call re-checks). An already-configured install is left alone."""
    first = startup_check() or {}
    if first.get("error") != "native_voice_contract_incompatible":
        return
    restart_service()
    for _ in range(30):
        time.sleep(.5)
        if check(quiet=True) == 0:
            break
    say("bridge restarted to re-run its startup check with the new Hermes settings")


def hermes_step(args, data):
    hermes = hermes_bin()
    current = {}
    try:
        current = json.loads(run([hermes, "config", "get", "voice.gpt_live", "--json"], check=False).stdout or "{}")
    except ValueError:
        pass
    model = current.get("model") if current.get("model") in {p["model"] for p in PROVIDERS.values()} else None
    provider = args.provider or next((k for k, p in PROVIDERS.items() if p["model"] == model), "chatgpt")
    spec = PROVIDERS[provider]
    values = {
        "voice.voice_chat_mode": "gpt-live",
        "voice.gpt_live.auth": "api_key",
        "voice.gpt_live.base_url": f"http://127.0.0.1:{data['port']}/v1",
        "voice.gpt_live.api_key": data["local_token"],
        "voice.gpt_live.model": spec["model"],
        "voice.gpt_live.voice": current.get("voice") if current.get("voice") in spec["voices"] else spec["default_voice"],
    }
    for key, value in values.items():
        if current.get(key.rsplit(".", 1)[-1]) == value and key.startswith("voice.gpt_live"):
            continue
        run([hermes, "config", "set", key, str(value)])
    say(f"Hermes live voice → {spec['label']} · {values['voice.gpt_live.voice'].title()}")
    run([hermes, "plugins", "enable", PLUGIN_ID], check=False)
    say("plugin enabled (restart the Hermes gateway to load it)")


def check(quiet=False):
    path = settings_file()
    if not path.exists():
        say(f"not installed: {path} missing")
        return 1
    data = json.loads(path.read_text())
    request = urllib.request.Request(f"http://127.0.0.1:{data['port']}/status",
                                     headers={"Authorization": "Bearer " + data["local_token"]})
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        status = json.loads(opener.open(request, timeout=5).read())
        say(f"bridge OK on port {data['port']}: {status.get('plugin')} {status.get('version')}, "
            f"active calls {status.get('active_calls')}, startup check "
            f"{'ok' if status.get('startup_check', {}).get('ok') else status.get('startup_check')}")
        return 0
    except Exception as exc:
        if not quiet:
            say(f"bridge NOT reachable on port {data['port']}: {type(exc).__name__}")
        return 1


def uninstall(args):
    if sys.platform == "darwin":
        domain = f"gui/{os.getuid()}"
        run(["launchctl", "bootout", f"{domain}/{LABEL}"], check=False)
        if AGENT.exists():
            AGENT.unlink()
        say("LaunchAgent removed")
    else:
        run(["systemctl", "--user", "disable", "--now", UNIT_NAME], check=False)
        if UNIT.exists():
            UNIT.unlink()
        run(["systemctl", "--user", "daemon-reload"], check=False)
        say("systemd user service removed")
    hermes = hermes_bin()
    run([hermes, "plugins", "disable", PLUGIN_ID], check=False)
    run([hermes, "config", "set", "voice.voice_chat_mode", "chained"], check=False)
    say("plugin disabled; Hermes voice mode set back to 'chained'. The runtime in "
        f"{RUNTIME} and {settings_file()} were kept; delete them manually if you want.")


def main():
    parser = argparse.ArgumentParser(description=f"{DISPLAY_NAME} {VERSION} installer (macOS, Linux)")
    parser.add_argument("--check", action="store_true", help="read-only bridge health check")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--provider", choices=sorted(PROVIDERS), help="initial provider for the Hermes apps")
    parser.add_argument("--port", type=int, help="loopback port for a new install (default: random free port)")
    parser.add_argument("--runtime-python", help="reuse an existing helper interpreter with requirements.lock installed")
    parser.add_argument("--migrate-from", help="previous plugin directory whose settings.json to reuse")
    parser.add_argument("--require-hashes", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--skip-hermes-config", action="store_true", help="do not run hermes config/plugins commands")
    args = parser.parse_args()
    if sys.platform != "darwin" and not sys.platform.startswith("linux"):
        sys.exit("macOS or Linux only (the bridge runs as a per-user LaunchAgent or systemd user service).")
    if args.check:
        sys.exit(check())
    if args.uninstall:
        return uninstall(args)
    data = settings_step(args)
    python = runtime_step(args, data)
    service_step(python)
    for _ in range(30):
        time.sleep(.5)
        if check(quiet=True) == 0:
            break
    else:
        check()
        sys.exit("bridge did not start; see logs/stderr.log")
    if not args.skip_hermes_config:
        hermes_step(args, data)
        recheck_after_config()
    say("done. Restart the Hermes gateway, then try live mode or /livevoice.")


if __name__ == "__main__":
    main()
