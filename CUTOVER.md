# Upgrading to 1.3.0 (and rolling back)

1.3.0 needs Hermes v1.0.8 or newer. Nothing in Hermes needs patching.

## Upgrade

```bash
hermes plugins install https://github.com/dr3007/live-voice-subscription --force
python3 ~/.hermes/plugins/live-voice-subscription/install.py --provider chatgpt   # or grok
```

Then restart the Hermes gateway (`/restart`). A `--force` reinstall from GitHub replaces the plugin folder,
including its private `settings.json`. The installer then creates a new one with a fresh port and local token and
writes the matching Hermes values, so voice keeps working, but your Discord voice choice resets to the default.
To keep it, copy `~/.hermes/plugins/live-voice-subscription/settings.json` aside before reinstalling and put it
back (mode 600) before running `install.py`. The installer also refreshes the helper runtime and LaunchAgent
(macOS) or systemd user service (Linux). It writes these Hermes values:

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
connects but stays silent. Set `client_ice_mode` to `tailnet` in the plugin's `settings.json` and restart the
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
