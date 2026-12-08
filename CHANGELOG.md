# Changelog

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
