"""Rechte der Befehlsgruppen: Dekoratoren sitzen direkt über der Klasse (Review R7: /votes hatte sie verloren)."""
import importlib
import pathlib
import re
import unittest

import _testenv  # noqa: F401

from discord.ext import commands  # noqa: E402

COGS = pathlib.Path(__file__).resolve().parent.parent / "bot401" / "cogs"


class PermissionTests(unittest.TestCase):
    def test_permission_decorators_belong_to_a_class(self):
        for path in COGS.glob("*.py"):
            lines = path.read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if re.match(r"@app_commands\.(default_permissions|guild_only)\(", line):
                    j = i
                    while lines[j].startswith("@"):
                        j += 1
                    self.assertTrue(lines[j].startswith("class "), f"{path.name}:{i + 1} -> {lines[j][:40]}")

    def test_admin_groups_keep_admin_visibility(self):
        for name in ("votes", "draft", "rules", "setup"):
            module = importlib.import_module(f"bot401.cogs.{name}")
            groups = [c for c in vars(module).values()
                      if isinstance(c, type) and issubclass(c, commands.GroupCog) and c.__module__ == module.__name__]
            self.assertTrue(groups, name)
            for cls in groups:
                perms = getattr(cls, "__discord_app_commands_default_permissions__", None)
                self.assertIsNotNone(perms, cls.__name__)
                self.assertTrue(getattr(cls, "__discord_app_commands_guild_only__", False), cls.__name__)


if __name__ == "__main__":
    unittest.main()
