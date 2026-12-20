# Upgrading to 1.3.x (and rolling back)

1.3.x needs Hermes v1.0.8 or newer. Nothing in Hermes needs patching.

## Upgrade

```bash
hermes plugins install https://github.com/dr3007/live-voice-subscription --force
python3 ~/.hermes/plugins/live-voice-subscription/install.py --provider chatgpt   # or grok
```

Then restart the Hermes gateway (`/restart`). Private settings (port, local token, Discord voice choice) and
the bridge logs live in `~/.local/state/live-voice-subscription/`, outside the plugin folder, so a `--force`
reinstall keeps them (1.3.1 and newer). Upgrading from 1.3.0 or older: the reinstall removes the old in-folder
`settings.json`, and the installer recovers the port and local token from Hermes's own live-voice settings, so
the bridge keeps its address. Only the Discord voice choice resets; set it again with `/livevoice discord ...`.
After later updates the plugin restarts the bridge onto the new code by itself (only when no call is active).
The installer also refreshes the helper runtime and LaunchAgent (macOS) or systemd user service (Linux). It
writes these Hermes values:

```bash
hermes config set voice.voice_chat_mode gpt-live
hermes config set voice.gpt_live.auth api_key
hermes config set voice.gpt_live.base_url http://127.0.0.1:<port>/v1
hermes config set voice.gpt_live.api_key <local-token>
hermes config set voice.gpt_live.model gpt-live-1.1-codex
```

`api_key` here is the bridge's random local password, not an OpenAI or xAI key; billing stays on your
subscription (see README, "Billing"). `auth: api_key` is simply the only Hermes setting that lets Hermes call a
local address.

## Phone media

Default `client_ice_mode` is `direct`: the bridge offers LAN and global IPv6 addresses plus a STUN-discovered
public IPv4 address, so a phone on mobile data can connect without Tailscale. The bridge HTTP server stays bound
to `127.0.0.1`; media is DTLS-SRTP encrypted. There is no TURN relay: if a network blocks direct UDP, the call
connects but stays silent. Set `client_ice_mode` to `tailnet` in `~/.local/state/live-voice-subscription/settings.json` and restart the
bridge to restrict media to loopback and Tailscale.

## Verify

```bash
python3 ~/.hermes/plugins/live-voice-subscription/install.py --check
```

`/livevoice test` places a short real call. Each call writes a timing receipt (no audio or text) under
`~/.local/state/live-voice-subscription/calls/`.

## Roll back to native Hermes GPT-Live

```bash
hermes config set voice.gpt_live.auth subscription && hermes config unset voice.gpt_live.base_url && \
hermes config unset voice.gpt_live.api_key && hermes plugins disable live-voice-subscription
```

Then restart the gateway. On macOS, `launchctl bootout gui/$(id -u)/ai.hermes.live-voice-subscription` stops the
helper.
