"""Live Voice Subscription: real-time voice in Hermes using ChatGPT or Grok subscriptions.

Registers the Discord live-voice extension and the /livevoice control command.
The audio bridge itself runs as a separate per-user service (LaunchAgent on macOS,
systemd user unit on Linux; see README).
"""
import logging


def register(ctx):
    from .discord_live import register_discord
    register_discord(ctx)
    try:
        import asyncio
        from .control import USAGE, handle

        async def livevoice(raw_args=""):
            # Status/test do blocking local I/O; keep the gateway event loop free.
            return await asyncio.to_thread(handle, raw_args)

        ctx.register_command("livevoice", livevoice,
                             description="Live voice: switch ChatGPT/Grok, pick a voice, check status",
                             args_hint="[grok|chatgpt|app|discord|voices|test]")

        def setup(parser):
            parser.add_argument("words", nargs="*", help="Same arguments as /livevoice")

        def run(args):
            print(handle(" ".join(getattr(args, "words", []) or [])))

        ctx.register_cli_command("livevoice", "Live voice: switch ChatGPT/Grok, voices, status",
                                 setup, run, description=USAGE)
    except Exception:  # Controls are optional; never block the Discord extension.
        logging.getLogger(__name__).warning("Live Voice Subscription controls unavailable", exc_info=True)
    try:
        from .control import bridge
        from .service import refresh_in_background
        refresh_in_background(bridge)  # after an update, move the bridge onto the new code
    except Exception:
        logging.getLogger(__name__).debug("Live Voice Subscription update check unavailable", exc_info=True)
