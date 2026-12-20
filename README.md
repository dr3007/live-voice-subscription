# Live Voice Subscription 1.3.0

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

- macOS or Linux, with Hermes Agent installed and its gateway running.
  - Linux needs a systemd user session (`systemctl --user` works). Most desktop and server distros have one.
- At least one subscription sign-in in Hermes:
  - ChatGPT: `hermes auth add openai-codex --type oauth` (ChatGPT Plus/Pro).
  - Grok: `hermes auth add xai-oauth --type oauth` (SuperGrok / X Premium).
  - Check with `hermes auth status`.
- [`uv`](https://docs.astral.sh/uv/), used once to build the helper's private Python runtime.
- A phone or other remote device reaches the bridge's media directly over WebRTC. The
  default `client_ice_mode` is `direct`: host candidates include LAN IPv4 and globally
  routable IPv6, with Google STUN for server-reflexive IPv4. Set `client_ice_mode` to
  `tailnet` in the plugin's private `settings.json` to restrict phone media to loopback/Tailscale.
  The bridge's HTTP signaling listener remains bound to `127.0.0.1`; no firewall rule,
  port-forward or TURN server is used.

## Step 0: Hermes sign-in routes (pull before setting up the plugin)

Live voice needs two Hermes sign-in routes that are not in a Hermes release yet. They are
in an open pull request:
**[NousResearch/hermes-agent#166296](https://github.com/NousResearch/hermes-agent/pull/166296)**.

- `credentialed_provider_websocket`: Hermes opens the live call's websocket with your
  ChatGPT or Grok sign-in. The plugin never holds the token, as Hermes plugin catalog rule 11
  requires.
- `xai-oauth` for plugins: the Grok sign-in route. It never falls back to a paid `XAI_API_KEY`.

Until that PR is merged and released, pull it into your Hermes install first. The patch goes on
its own branch, and Hermes's updater is told to keep that branch and merge new releases into it:

```bash
cd "$(hermes --version | sed -n 's/^Install directory: //p')" &&   # usually ~/.hermes/hermes-agent
git switch -c live-voice-signin-routes &&
git fetch https://github.com/NousResearch/hermes-agent.git pull/166296/head &&
git -c user.name=hermes -c user.email=hermes@localhost cherry-pick 5a079a4bb8 &&
hermes config set updates.parked_branch_strategy update_in_place
# then restart the Hermes gateway (e.g. /restart from chat)
```

`5a079a4bb8` is the PR's own change. The PR's newest commit is not used, because the branch
is kept current with Hermes by merge commits, which `git cherry-pick` refuses. The `-c user.*`
options only let the cherry-pick commit on machines without a git identity; the change keeps its
original author. If any line fails, the rest are skipped, so nothing is half-applied.

Check that the routes are present:

```bash
cd "$(hermes --version | sed -n 's/^Install directory: //p')"
git log --oneline -1 --grep "credentialed provider websockets"   # shows the PR commit
grep -c 'def credentialed_provider_websocket\|"xai-oauth": (frozenset' hermes_cli/plugin_provider_requests.py   # expected: 2
```

**Once the PR is merged and released,** go back to the normal update path:

```bash
cd "$(hermes --version | sed -n 's/^Install directory: //p')"
git switch main
hermes config set updates.parked_branch_strategy switch
hermes update
```

> Version 1.1.1 still reads the sign-in itself and runs without this step. The next release
> moves onto these routes and will need them. That move is also what the Hermes Marketplace
> listing is waiting for.

## Install

```bash
hermes plugins install https://github.com/dr3007/live-voice-subscription
python3 ~/.hermes/plugins/live-voice-subscription/install.py --provider chatgpt   # or grok
# then restart the Hermes gateway (e.g. /restart from chat)
```

The installer is idempotent. It:
1. Creates private `settings.json` (a random loopback port and local token; mode 0600).
2. Builds the helper runtime from the pinned `requirements.lock`, in `~/.local/share/live-voice-subscription`.
3. Starts the bridge as a per-user service that starts at login and restarts if it crashes:
   - macOS: the LaunchAgent `ai.hermes.live-voice-subscription`.
   - Linux: the systemd user service `ai.hermes.live-voice-subscription.service`. User services stop at
     logout unless lingering is on; the installer tells you if it is off (`sudo loginctl enable-linger $USER`).
4. Sets `voice.voice_chat_mode: gpt-live` and points `voice.gpt_live` at the bridge, then enables the plugin.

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
