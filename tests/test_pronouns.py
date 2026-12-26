"""To-do 4 (2026-12-20): Pronomen hinter dem Namen - feste Liste, nur wenn der Nickname in 32 Zeichen passt;
split_nick (Abgleich mit stfc.pro, Website) ignoriert sie; Umbenennungen behalten sie."""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from bot401 import db, names, panels  # noqa: E402
from bot401.cogs import rename  # noqa: E402

GID = 88


class NameTests(unittest.TestCase):
    def test_nickname_with_pronouns(self):
        self.assertEqual(names.nickname(None, "XWN", "Brindlemoor", "she/her"), "[XWN] Brindlemoor (she/her)")
        self.assertEqual(names.nickname(78, "ABC", "Zed", "any"), "[78] [ABC] Zed (any)")
        self.assertEqual(names.nickname(None, "XWN", "Brindlemoor", None), "[XWN] Brindlemoor")
        self.assertEqual(names.nickname(None, "XWN", "Brindlemoor", "bogus"), "[XWN] Brindlemoor")

    def test_too_long_drops_the_pronouns(self):
        name = "A" * 20                                                   # [ABCDEF] + 20 + (they/them) > 32
        self.assertEqual(names.nickname(None, "ABCDEF", name, "they/them"), f"[ABCDEF] {name}")
        self.assertFalse(names.pronouns_fit(None, "ABCDEF", name, "they/them"))
        self.assertTrue(names.pronouns_fit(None, "ABC", "Zed", "they/them"))
        self.assertLessEqual(len(names.nickname(None, "AB", "B" * 19, "he/him")), names.MAX_NICK)

    def test_split_nick_ignores_pronouns(self):
        self.assertEqual(names.split_nick("[XWN] Brindlemoor (she/her)"), (None, "XWN", "Brindlemoor"))
        self.assertEqual(names.split_nick("[78] [ABC] Zed (They/Them)"), (78, "ABC", "Zed"))
        self.assertEqual(names.split_nick("[ABC] Zed (Captain)"), (None, "ABC", "Zed (Captain)"))   # Teil des Namens

    def test_panel_has_the_button(self):
        async def build():
            return panels.panel_message("name")[1]
        view = asyncio.run(build())
        self.assertIn("b401:panel:name:pronouns", [i.custom_id for i in view.children])


class FlowTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def cog(self):
        cog = rename.RenameCog.__new__(rename.RenameCog)
        cog.bot = MagicMock()
        cog._log = AsyncMock()
        return cog

    @staticmethod
    def inter(uid, nick):
        i = MagicMock(guild_id=GID, locale="en-US")
        i.guild.id = GID
        i.user = MagicMock(id=uid, display_name=nick, edit=AsyncMock())
        i.response.defer, i.response.send_message = AsyncMock(), AsyncMock()
        i.edit_original_response = AsyncMock()
        return i

    def test_set_and_remove(self):
        db.save_member_sync(GID, 5, None, "XWN", "Brindlemoor", 123)
        cog, i = self.cog(), self.inter(5, "[XWN] Brindlemoor")
        asyncio.run(cog.set_pronouns(i, "she/her"))
        i.user.edit.assert_awaited_once_with(nick="[XWN] Brindlemoor (she/her)", reason="401-Bot: pronouns")
        self.assertEqual(db.get_member_sync(GID, 5)["pronouns"], "she/her")
        db.save_member_sync(GID, 5, None, "NEW", "Brindlemoor", 123)        # Allianzwechsel: Pronomen bleiben
        self.assertEqual(db.get_member_sync(GID, 5)["pronouns"], "she/her")
        i = self.inter(5, "[NEW] Brindlemoor (she/her)")
        asyncio.run(cog.set_pronouns(i, "none"))
        i.user.edit.assert_awaited_once_with(nick="[NEW] Brindlemoor", reason="401-Bot: pronouns")
        self.assertIsNone(db.get_member_sync(GID, 5)["pronouns"])

    def test_too_long_hint_and_not_linked(self):
        db.save_member_sync(GID, 6, None, "ABCDEF", "A" * 20, 124)
        cog, i = self.cog(), self.inter(6, "[ABCDEF] " + "A" * 20)
        asyncio.run(cog.set_pronouns(i, "they/them"))
        i.user.edit.assert_not_awaited()                                 # Nickname bleibt wie er ist
        self.assertIn("32 characters", i.edit_original_response.await_args.kwargs["content"])
        self.assertEqual(db.get_member_sync(GID, 6)["pronouns"], "they/them")
        i = self.inter(7, "Someone")
        asyncio.run(cog.set_pronouns(i, "he/him"))
        self.assertIn("Update name", i.edit_original_response.await_args.kwargs["content"])

    def test_daily_update_keeps_pronouns(self):
        db.save_member_sync(GID, 8, None, "XWN", "Brindle", 125)
        db.set_pronouns_sync(GID, 8, "any")
        cog = self.cog()
        cog.bot.get_cog.return_value = None                              # ohne RolesCog
        cog.leader_left = AsyncMock()
        member = MagicMock(id=8, display_name="[XWN] Brindle (any)", edit=AsyncMock())
        row = db.get_member_sync(GID, 8)
        asyncio.run(cog._update(MagicMock(id=GID), {}, member, row, "XWN", "Brindlemoor", None))
        member.edit.assert_awaited_once_with(nick="[XWN] Brindlemoor (any)", reason="401-Bot: daily stfc.pro check")


if __name__ == "__main__":
    unittest.main()
