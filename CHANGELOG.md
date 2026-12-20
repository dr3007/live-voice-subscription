# Changelog

## 1.3.1 — settings survive reinstalls

- **Private settings and logs moved out of the plugin folder.** `hermes plugins install <url> --force` replaces
  the whole plugin folder, which deleted `settings.json` (port, local token, Discord voice choice) and stopped
  voice until the installer ran again. They now live in `~/.local/state/live-voice-subscription/` (`settings.json`
  0600, `logs/`), next to the call receipts. An existing in-folder copy is copied there on first use.
- **Upgrade recovery:** if the settings are missing (for example a `--force` upgrade from 1.3.0, which deletes
  the old copy before the installer runs), `install.py` reuses the port and local token from Hermes's own
  `voice.gpt_live` settings when they point at a loopback bridge, instead of minting new ones.
- `install.py --check` and uninstall messages show the real settings path.
- **macOS reload race fixed:** the installer waits for the old LaunchAgent to unload before loading the new one
  and retries, instead of failing with `launchctl bootstrap ... 5: Input/output error` (which left the bridge
  stopped).
- **Updates reach the running bridge by themselves.** The bridge reports a build fingerprint of its code; when
  Hermes loads the plugin and the installed files differ (for example after `hermes plugins install --force`),
  the plugin restarts the bridge service (`launchctl kickstart` / `systemctl --user restart`), never during an
  active call (it waits for the call to end, up to 30 minutes). First-time loading of the service stays with
  `install.py`. Set `LVS_NO_AUTO_RESTART=1` to opt out.
- Tests run with an isolated HOME and cannot restart a real bridge service.

## 1.3.0 — Hermes v1.0.8, direct mobile media, Discord fixes and agent identity

Verified on a real iPhone over 5G with Tailscale off (ChatGPT and Grok, including Hermes hand-offs) and in Discord voice channels.

- **Hermes v1.0.8 contract:** validate the real `voice_section` / `live_auth` API-key path, call through `open_credentialed_url`, and keep the probe fail-closed with network blocked and synthetic fixture credentials.
- **Session release:** authenticated `POST /v1/live/sessions/{id}/close` is idempotent and stops the matching worker.
- **Direct phone ICE:** default client mode advertises LAN and globally routable IPv6 hosts and uses Google STUN for server-reflexive IPv4. `tailnet` remains configurable. No TURN, firewall changes or port forwarding.
- **ChatGPT model:** upstream subscription calls now request `gpt-live-1.1-codex`, matching Hermes v1.0.8's native subscription model (was `gpt-live-1-codex`).
- **Auth selection:** installer explicitly sets `voice.gpt_live.auth: api_key` so the local loopback bridge is selected instead of a native provider credential.
- **Faster call start (−5 s):** loopback and tailnet sockets no longer ask the public STUN server, so candidate gathering finishes in about 0.1 s instead of waiting out aioice's 5 s timeout on every call. The same candidates are advertised, including server-reflexive IPv4.
- **ChatGPT now uses your agent's name and voice rules:** the ChatGPT subscription endpoint ignores `session.instructions` entirely (verified: even "reply only 'banana'" was ignored and it answered "I'm ChatGPT"; native Hermes sends instructions the same way). The bridge now delivers the identity, the backchannel/interruption/one-voice/result policies and user or surface extras as quiet commentary context as soon as the call starts. Hermes's generic Live-API delegation script is left out, because the subscription model has its own and that script made it greet unprompted and delegate "who are you?". Measured with spoken test calls: 4/4 answered with the agent's own name, a calendar request was still handed to Hermes, and the voice stayed quiet on silence. Grok honours instructions directly (2/2).
- **Discord agent name:** Discord calls fetched instructions from `tools.voice_live`, which Hermes v1.0.8 no longer ships with the active-agent identity. They now use `speech.voice.live.live_instructions` (falling back to the old location), so Discord gets the same agent identity as the apps. Each call receipt records `agent_name`.
- **Agent name:** the active profile's identity (for example "Iris") moves to the top of the live instructions with a plain "Your name is …, not ChatGPT/Grok/Hermes" lead, so the voice introduces itself correctly and answers to its name. Rules are reordered, never removed.
- **Discord ChatGPT fix:** ChatGPT sends about 4 s of audio at once when a call starts. The 2 s Discord playback buffer overflowed and the call hung up silently, while Grok (paced in real time) worked. The buffer now holds 30 s, and read failures are recorded in the Discord receipt.
- **Discord microphone fix:** Hermes v1.0.8 often never sends Discord SPEAKING after a rejoin and instead records each buffer's arrival-time speaker (`_capture_speaker`). The plugin now honours that record (mixed or unknown buffers are still discarded, any other speaker still stops the call); before this, Discord live calls connected and spoke but heard nothing.
- **Billing wording:** README, Settings page and `/livevoice` explain that Hermes's "API key" setting is the bridge's local password and billing stays on the subscription. The stale "Step 0" (closed PR #166296) is removed; Hermes v1.0.8+ needs no patch.
- **Security:** bridge HTTP remains loopback-only; the remote media path is WebRTC DTLS-SRTP, with keys negotiated by the authenticated loopback HTTPS-style signaling call.

## 1.2.0 — Linux

- **Linux support:** `install.py` now runs on Linux too. The bridge runs as a systemd user service
  (`~/.config/systemd/user/ai.hermes.live-voice-subscription.service`) with the same program, environment,
  restart policy and log files as the macOS LaunchAgent. `--check` and `--uninstall` work the same way.
  - It needs a systemd user session. Without one, the installer stops with a clear message.
  - User services stop at logout unless lingering is on; the installer prints the one-line fix when it is off.
- **macOS is unchanged:** the LaunchAgent the installer writes is byte-for-byte the same as in 1.1.1 (covered by a test).
- **uv:** when `uv` is not on PATH, the installer uses the copy Hermes itself installs under `~/.hermes/tools`.
- **`/livevoice` before setup** now says how to finish setup instead of showing `FileNotFoundError`.
- **Fresh installs report a true startup check:** the bridge starts before Hermes is pointed at it, so its one-time
  self-check used to report `native_voice_contract_incompatible` after every first install (calls were unaffected:
  each call re-checks). The installer now restarts the bridge once in exactly that case. Re-running the installer on a
  configured machine changes nothing.
- **Install scan stays "safe":** Hermes scans community plugins at install time and blocks on any high finding. A test
  keeps privileged command words out of the plugin's code (found when the first Linux build was blocked).
- 109 tests.

## 1.1.1 — works on a Hermes without Discord support

Found by installing from scratch on a clean machine, as a new user would.

- **Loads without Discord support:** a fresh Hermes install does not include the Discord library. 1.1.0 then failed to load at all (`hermes plugins validate`: "register() raised: No module named 'discord'"), taking app live voice and `/livevoice` down with it. Discord voice is now skipped with an info log line, and everything else loads. A broken Discord adapter (anything other than a missing library) still fails loudly.
- **README Step 0:** the sign-in routes are now applied from the PR's exact commit (`5a079a4bb8`) instead of the PR's newest commit. The PR branch is kept current with Hermes by merge commits, which `git cherry-pick` refuses. The commands are chained with `&&`, so a failure stops before the updater setting changes, and they work on machines with no git identity set.
- 97 tests.

## 1.1.0 — faster call start, per-call timings

- **Faster call start:** the bridge keeps one pre-started worker ready. It has its imports loaded and a Hermes runtime already launched, which takes about 0.7 s off every call start.
  - The waiting worker holds no credential and no provider session. The sign-in is read only when a call arrives, and the native contract check still runs at that moment.
  - The spare is replaced every 10 minutes, so it never holds an old Hermes runtime for long.
  - If the spare fails or holds an old runtime, a fresh worker is used automatically.
- **Grok connects in parallel:** the bridge answers the app's WebRTC offer at once and connects to Grok while the app finishes its own handshake. The app still only hears "started" once Grok is really connected, and a failed Grok start still ends the call with the same safe error code. Request checks (voice, instructions) still run before the answer.
- **Per-call timing receipts:** event names and seconds only, never audio or text. Stored in `~/.local/state/live-voice-subscription/calls/` (last 40) and shown by the new `/livevoice timings`.
- **Hermes 0.23 module path:** the native voice contract is imported from `speech.voice.live`, falling back to the old `tools.voice_live`.
- 94 tests.

## 1.0.0 — Live Voice Subscription

Renamed from `native-subscription-voice` 0.4.4. It now supports ChatGPT and Grok equally.

- New name and identity: plugin `live-voice-subscription`, LaunchAgent `ai.hermes.live-voice-subscription`.
- Providers and voices are defined in one catalog (`catalog.py`). All 9 ChatGPT voices and 5 Grok voices can be selected.
- The Settings page has been redesigned:
  - Choose a provider and voice for each surface, or one provider everywhere.
  - Bridge and sign-in status.
  - A one-click real connection test.
- New `/livevoice` chat command and `hermes livevoice` CLI, sharing one handler. Slow checks run off the gateway event loop.
- The bridge has a new `/signins` endpoint: a read-only sign-in check for each provider, with no refresh and no provider call.
- Discord messages name the actual provider and voice instead of always saying "Sol". Discord can now use any voice.
- No hard-coded user paths:
  - `HERMES_HOME` and `HERMES_AGENT_ROOT` are respected.
  - The runtime location is configurable, with a fallback to the 0.x location.
- New idempotent `install.py`: install, upgrade/migrate, `--check` and `--uninstall`.
- Stale developer scripts were removed. Tests moved to `tests/` (84 tests), and two stale tests were fixed (one hung for 60 s).
- Old values `gpt-live` and `discord_voice_provider: gpt-live` are still understood.

## 0.4.4 and earlier

Private releases as `native-subscription-voice`:
- GPT-Live bridge for desktop.
- Native Discord live conversation.
- Grok provider.
- Parallel connection startup.
- Compatibility probes.
