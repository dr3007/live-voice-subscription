# v1.3.0 cutover and rollback (staged only)

This is an activation recipe; **v1.3.0 has not been installed or enabled**. Do not run these commands as part of staging.

## Activation (macOS, Hermes v1.0.8)

1. Install the staged plugin source into Hermes's plugin directory (replace the staged path only after review):

   ```bash
   hermes plugins install /Users/hq/.hermes/cache/scratch/lvs-1.3
   ```

   Expected install path: `~/.hermes/plugins/live-voice-subscription/`.

2. Build/install the isolated helper and create its per-user LaunchAgent. Select `chatgpt` or `grok`:

   ```bash
   python3 ~/.hermes/plugins/live-voice-subscription/install.py --provider chatgpt
   ```

   The installer creates/updates `~/Library/LaunchAgents/ai.hermes.live-voice-subscription.plist`, loads it in the current GUI launchd domain, and enables the Hermes plugin. It configures the service to run the loopback bridge. It also writes these Hermes values, with the port, local token and model filled from the install:

   ```bash
   hermes config set voice.voice_chat_mode gpt-live
   hermes config set voice.gpt_live.auth api_key
   hermes config set voice.gpt_live.base_url http://127.0.0.1:<port>/v1
   hermes config set voice.gpt_live.api_key <local-token>
   hermes config set voice.gpt_live.model gpt-live-1.1-codex
   ```

   Replace `<port>`/`<local-token>` only with the install-generated values; do not put a provider credential here. `api_key` is the local bridge bearer credential, and `auth: api_key` forces Hermes to call the bridge instead of selecting a native ChatGPT subscription route. The installer separately enables the plugin and loads the LaunchAgent; restart the Hermes gateway as instructed by the installer for the plugin command/UI integration.

3. The bridge server must remain bound to `127.0.0.1`. Default `client_ice_mode` is `direct`: the WebRTC answer can include LAN and global IPv6 host candidates, plus STUN server-reflexive IPv4. The HTTPS-style signaling request remains local and bearer-authenticated. WebRTC media is protected by DTLS-SRTP keys negotiated during signaling. No TURN credentials, firewall rules or port forwards are used. `tailnet` remains available by setting `client_ice_mode` to `tailnet` in the plugin's private `settings.json` and restarting the bridge LaunchAgent.

## Desktop and phone effect

No Desktop or mobile client binary changes are needed. Hermes v1.0.8 continues to send its ordinary Live API offer to `POST /v1/live/sessions`; the bridge replies in the same Live API shape. ChatGPT subscription and Grok upstream wire details stay inside the bridge. Desktop keeps its existing local behavior. For a phone, ICE media can now negotiate a direct public-capable route instead of requiring Tailscale; actual carrier/NAT behavior still needs a real-phone check.

## Verify

After activation and the Hermes gateway restart:

```bash
python3 ~/.hermes/plugins/live-voice-subscription/install.py --check
python3 ~/.hermes/plugins/live-voice-subscription/probe.py chatgpt
/livevoice test
```

`probe.py` is a real provider-backed test and should only be run deliberately after activation. `/livevoice test` also initiates a real provider call. Check `/status` for `native_voice_contract_compatible`/passed and check the phone on 5G (without Tailscale) for media connectivity. Tests run during staging are offline and do not validate public NAT traversal.

## One-command rollback to native GPT-Live

In a shell, restore native GPT-Live subscription routing in one command; then restart the Hermes gateway. This leaves the plugin installed but bypasses its bridge for Hermes app voice:

```bash
hermes config set voice.voice_chat_mode gpt-live && hermes config set voice.gpt_live.auth subscription && hermes config set voice.gpt_live.base_url https://api.openai.com/v1 && hermes config set voice.gpt_live.model gpt-live-1.1-codex && hermes config set voice.gpt_live.api_key ''
```

## Uncertain / untested

- Real phone testing over 5G/IPv6 and carrier NAT is not performed; STUN and host candidate gathering are exercised only offline/in fixtures.
- Direct mode cannot guarantee connectivity where the Mac is behind symmetric NAT, outbound UDP is filtered, or the carrier has incompatible IPv6 routing. No TURN fallback is intentionally provided.
- macOS interface enumeration and live public candidate selection need confirmation on the target host. LAN/global-v6 candidate filtering is covered by unit tests.
- Staging does not activate a LaunchAgent, alter Hermes config/plugin state, contact a provider, or push changes to GitHub.
