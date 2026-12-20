"""Plugin registration on a Hermes without Discord support (fresh installs do not ship discord.py)."""
import hermetic  # noqa: F401,I001  (isolated HOME: must come first)
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load_plugin():
    """Import the plugin as a package, the way Hermes loads it."""
    spec = importlib.util.spec_from_file_location("lvs_plugin_under_test", ROOT / "__init__.py",
                                                  submodule_search_locations=[str(ROOT)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Ctx:
    def __init__(self):
        self.commands, self.cli, self.platforms = [], [], []

    def register_command(self, name, handler, **kwargs):
        self.commands.append(name)

    def register_cli_command(self, name, *args, **kwargs):
        self.cli.append(name)

    def register_platform(self, **kwargs):
        self.platforms.append(kwargs.get("name"))


class RegisterWithoutDiscord(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: [sys.modules.pop(k) for k in list(sys.modules) if k.startswith("lvs_plugin_under_test")])

    def test_missing_discord_sdk_still_registers_controls(self):
        plugin = load_plugin()
        # None in sys.modules makes `import discord` raise ImportError, as on a Hermes without Discord support.
        with mock.patch.dict(sys.modules, {"discord": None, "plugins.platforms.discord": None,
                                           "plugins.platforms.discord.adapter": None}):
            ctx = Ctx()
            with self.assertLogs("lvs_plugin_under_test.discord_live", level="INFO") as logs:
                plugin.register(ctx)
        self.assertEqual(ctx.commands, ["livevoice"])
        self.assertEqual(ctx.cli, ["livevoice"])
        self.assertEqual(ctx.platforms, [])
        self.assertIn("Discord voice unavailable", "\n".join(logs.output))

    def test_register_discord_reports_unavailable(self):
        load_plugin()
        discord_live = importlib.import_module("lvs_plugin_under_test.discord_live")
        with mock.patch.dict(sys.modules, {"discord": None, "plugins.platforms.discord": None,
                                           "plugins.platforms.discord.adapter": None}):
            self.assertIs(discord_live.register_discord(Ctx()), False)

    def test_other_errors_are_not_hidden(self):
        """Only a missing SDK is tolerated; a broken Discord adapter still fails loudly."""
        load_plugin()
        discord_live = importlib.import_module("lvs_plugin_under_test.discord_live")
        native = types.ModuleType("plugins.platforms.discord.adapter")  # no DiscordAdapter attribute
        pkg = types.ModuleType("plugins.platforms.discord"); setattr(pkg, "adapter", native)
        with mock.patch.dict(sys.modules, {"discord": types.ModuleType("discord"),
                                           "plugins": types.ModuleType("plugins"),
                                           "plugins.platforms": types.ModuleType("plugins.platforms"),
                                           "plugins.platforms.discord": pkg,
                                           "plugins.platforms.discord.adapter": native}):
            with self.assertRaises(AttributeError):
                discord_live.register_discord(Ctx())


if __name__ == "__main__":
    unittest.main()
