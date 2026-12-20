# Live Voice Subscription 1.3.1

[![tests](https://github.com/dr3007/live-voice-subscription/actions/workflows/tests.yml/badge.svg)](https://github.com/dr3007/live-voice-subscription/actions/workflows/tests.yml)

Real-time voice for [Hermes Agent](https://hermes-agent.nousresearch.com) using the
subscription you already pay for: **ChatGPT (GPT-Live)** or **Grok (Grok Voice)**.
You don't need a paid API key, and there is no per-minute API billing.

- **Hermes apps:** live mode on Hermes Desktop and the mobile apps.
- **Discord:** continuous live conversation in a voice channel (`/voice channel`).
- **Controls:** a Settings page, a `/livevoice` chat command and a `hermes livevoice` CLI.
- **Your agent stays in charge:** the voice model only talks. Tasks, tools and approvals still go through Hermes.

## Screenshots

<table>
  <tr>
    <td align="center" valign="top">
      <img src="docs/screenshots/desktop-settings.jpg" alt="Hermes Desktop: Settings, Plugins, Live Voice. It shows the bridge and sign-in status, a provider and voice choice for Hermes apps and for Discord, and connection test buttons." width="560"><br>
      <sub>Hermes Desktop: Settings → Plugins → Live Voice</sub>
    </td>
    <td align="center" valign="top">
      <img src="docs/screenshots/ios-live-mode.jpg" alt="Hermes iOS app in live mode, showing a short spoken conversation with the agent." width="240"><br>
      <sub>Live mode in the Hermes iOS app</sub>
    </td>
  </tr>
</table>

## How it works

```
Hermes app ──WebRTC──▶ loopback bridge (this plugin, user service) ──▶ ChatGPT GPT-Live / xAI Grok Voice
     ▲                         │  uses Hermes's own sign-in (openai-codex / xai-oauth), read-only
     └──── tasks & approvals ◀─┘  delegations return to Hermes; nothing runs inside the voice model
```

Hermes already has a native live-voice engine, configured under `voice.gpt_live`. This
plugin points that engine at a small authenticated bridge on `127.0.0.1`. The bridge
then connects each call to the provider you picked, using the subscription login
Hermes already holds. Grok is translated into the same event protocol, so every
Hermes surface works with both providers unchanged.

## Choosing a provider and voice

| Where | How |
|---|---|
| Hermes Desktop | **Settings → Live Voice**: pick ChatGPT or Grok and a voice per surface, test the connection, see sign-in and bridge status |
| Any chat (Telegram, Discord, …) | `/livevoice grok`, `/livevoice chatgpt sol`, `/livevoice discord grok rex`, `/livevoice voices`, `/livevoice test` |
| Terminal | `hermes livevoice grok eve` (same arguments) |

Voices:
- **ChatGPT:** Sol (default), Arbor, Breeze, Cove, Ember, Juniper, Maple, Spruce, Vale.
- **Grok:** Eve (default), Ara, Rex, Sal, Leo.

Changes apply from the next call. "Hermes apps" covers desktop and mobile, because they
share Hermes's native voice setting. Discord has its own choice. In the Hermes apps the
live-mode toggle may still be labelled "GPT-Live". That label comes from Hermes itself
and is used for both providers.

## Requirements

- macOS or Linux, with Hermes Agent **v1.0.8 or newer** installed and its gateway running. No Hermes patch is needed.
  - Linux needs a systemd user session (`systemctl --user` works). Most desktop and server distros have one.
- At least one subscription sign-in in Hermes:
  - ChatGPT: `hermes auth add openai-codex --type oauth` (ChatGPT Plus/Pro).
  - Grok: `hermes auth add xai-oauth --type oauth` (SuperGrok / X Premium).
  - Check with `hermes auth status`.
- [`uv`](https://docs.astral.sh/uv/), used once to build the helper's private Python runtime.
- A phone or other remote device reaches the bridge's media directly over WebRTC. The
  default `client_ice_mode` is `direct`: host candidates include LAN IPv4 and globally
  routable IPv6, with Google STUN for server-reflexive IPv4. Set `client_ice_mode` to
  `tailnet` in the private `~/.local/state/live-voice-subscription/settings.json` to restrict phone media to loopback/Tailscale.
  The bridge's HTTP signaling listener remains bound to `127.0.0.1`; no firewall rule,
  port-forward or TURN server is used.

## Billing: why Hermes shows "API key"

**Every call is billed to your subscription:** ChatGPT Plus/Pro for ChatGPT, SuperGrok / X Premium for Grok.
The plugin never uses, stores or falls back to a paid OpenAI or xAI API key.

Hermes's live-voice setting only has two kinds of login: **Subscription** (Hermes calls OpenAI itself)
and **API key** (Hermes calls whatever address is in `voice.gpt_live.base_url`). Hermes can only
reach a local bridge through the second one, so the installer sets:

| Setting | Value | What it really is |
|---|---|---|
| `voice.gpt_live.auth` | `api_key` | "Send the call to `base_url`", here the bridge |
| `voice.gpt_live.base_url` | `http://127.0.0.1:<port>/v1` | The bridge on your own machine |
| `voice.gpt_live.api_key` | random local token | The bridge's local password. It is **not** an OpenAI key and works nowhere else |

Because of this, Hermes Desktop's voice settings show GPT-Live as **"OpenAI API key only"** and may say
calls are **"billed per minute"**. That text is Hermes's generic wording for a real OpenAI key. It does not
apply here. The bridge then:
- calls ChatGPT only at `chatgpt.com` with your ChatGPT sign-in, and rejects anything shaped like an API key (`sk-…`);
- calls Grok only with your xAI sign-in (`xai-oauth`), and rejects anything shaped like an xAI API key (`xai-…`).

Leave GPT-Live on "API key" while the plugin is active. **Do not switch it to "Subscription":** Hermes
would then call OpenAI directly and skip the bridge, and Grok and the plugin's fixes stop applying.
Hermes's separate **Grok Voice** setting (its own Grok engine) is not used by the plugin; Grok calls
from the plugin go through the GPT-Live setting. A proper "local bridge" option in Hermes is requested
upstream.

## Install

```bash
hermes plugins install https://github.com/dr3007/live-voice-subscription
python3 ~/.hermes/plugins/live-voice-subscription/install.py --provider chatgpt   # or grok
# then restart the Hermes gateway (e.g. /restart from chat)
```

The installer is idempotent. It:
1. Creates private settings in `~/.local/state/live-voice-subscription/settings.json` (a random loopback port
   and local token; mode 0600). They live outside the plugin folder, so `hermes plugins install --force` keeps them.
2. Builds the helper runtime from the pinned `requirements.lock`, in `~/.local/share/live-voice-subscription`.
3. Starts the bridge as a per-user service that starts at login and restarts if it crashes:
   - macOS: the LaunchAgent `ai.hermes.live-voice-subscription`.
   - Linux: the systemd user service `ai.hermes.live-voice-subscription.service`. User services stop at
     logout unless lingering is on; the installer tells you if it is off (`sudo loginctl enable-linger $USER`).
4. Sets `voice.voice_chat_mode: gpt-live` and points `voice.gpt_live` at the bridge (`auth: api_key` with a local token; see [Billing](#billing-why-hermes-shows-api-key)), then enables the plugin.

`install.py --check` is a read-only health check. `install.py --uninstall` removes the service,
disables the plugin and sets voice mode back to `chained`.

Upgrading from `native-subscription-voice` 0.x:
```bash
python3 ~/.hermes/plugins/live-voice-subscription/install.py \
  --migrate-from ~/.hermes/plugins/native-subscription-voice \
  --runtime-python ~/.local/share/hermes-native-voice/venv/bin/python
hermes plugins disable native-subscription-voice
```
Your port and token carry over, so the apps keep working.

## Security and privacy

- The bridge HTTP server listens only on `127.0.0.1` and requires a random bearer token for every request. WebRTC media may use public-capable ICE candidates in `direct` mode, but media is DTLS-SRTP encrypted and its session keys are negotiated through the authenticated signaling exchange; no TURN credentials are configured.
- Credentials are read read-only through Hermes's own resolver, in a short-lived child process. They pass over private pipes, never through argv or logs. The plugin never refreshes or stores ChatGPT tokens. Grok tokens are refreshed by Hermes's own xAI resolver at call time.
- No API-key fallback: if a sign-in is missing, the call fails closed with a clear error.
- Audio and transcripts are not saved. Discord status receipts contain only byte counts and counters.
- Spoken content can never approve or run gateway commands. Approvals stay in the native prompts.

## Limits and behaviour

- **Calls:** one call at a time, each in its own worker process.
- **Startup:** calls must start within 28 seconds. There is no call duration cap.
- **Retries:** none. A call ends on hang-up, disconnect or provider closure.
- **Discord speakers:** one authorized speaker per voice channel. Another human or bot joining stops the conversation.
- **Discord streaming:** disable Discord text streaming in Hermes's display settings, so each final result can be matched to its spoken request. This does not affect live audio.
- **Discord hang-up:** hanging up does not cancel or approve a task Hermes already accepted.

## Compatibility

The plugin depends on a few Hermes internals that are not yet public plugin APIs:
- the native live-voice wire contract (`tools.voice_live`);
- the subscription credential resolvers;
- the bundled Discord voice adapter.

Each one is checked:
- The bridge runs a sandboxed native-contract probe at startup, with network blocked. The result appears in `/status`.
- The Discord extension logs `Live Voice Subscription Discord compatibility: passed`, or refuses live voice before joining if the check fails.

If a Hermes update changes these internals, the plugin fails closed instead of misrouting
anything. `hermes plugins validate` passes, but lists these imports as private-core warnings.
After a Hermes update, run `install.py --check` and `/livevoice test`.

## Development

```bash
uv venv && uv pip install -r requirements.lock
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests   # offline; real local WebRTC peers, fake providers
hermes plugins validate .
```

`probe.py <chatgpt|grok>` makes one real call through the running bridge. It sends synthetic
silence, waits for the session to start, holds it for 4 s and hangs up. It is the same test
behind the Settings "Test" button and `/livevoice test`.

## Maintainer

Hamood Alqahtani ([@dr3007](https://github.com/dr3007) on GitHub, [@hq_6611](https://x.com/hq_6611) on X). Bugs and feature requests: [GitHub issues](https://github.com/dr3007/live-voice-subscription/issues).

## License

MIT. See [LICENSE](LICENSE).

## Upstream compatibility

[Daily checks](https://github.com/dr3007/live-voice-subscription/actions/workflows/hermes-compatibility.yml)
compare this branch with both the latest stable Hermes release and upstream `main` at 03:23 UTC.
The job uses standard GitHub-hosted Ubuntu runners only on this public repository. It checks the
subscription resolver signatures, Discord registration and adapter contracts, and both voice routes
with an offline session exchange. No provider sign-ins, model calls or real calls. A scheduled
contract failure opens one tracking issue until closed; runner and setup errors stay in Actions.
GitHub may disable schedules after 60 days without repository activity; re-enable in Actions.

To reproduce with a Hermes source tree and its Discord-enabled Python environment:
`/path/to/hermes/.venv/bin/python -I -B tests/check_upstream.py /path/to/hermes`.
