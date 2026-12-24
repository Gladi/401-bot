"""/rules remove: Abschnitte der Admins (keine Regeln) ohne Abstimmung herausnehmen - z. B. Territory Section 5
"Administrative Guidelines", die auf die Webseite umzieht (Nutzer 2026-12-24: „Regeln sollen nur für Regeln da sein“)."""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from bot401 import rules as rl, texts  # noqa: E402
from bot401.cogs import rules as rules_cog  # noqa: E402
from test_rules import ADMIN, ROE, TERRITORY  # noqa: E402


class RemoveAdminTests(unittest.TestCase):
    def setUp(self):
        self.ter = rl.parse("territory", TERRITORY + [ADMIN])

    def test_chapter_takes_its_points_with_it(self):
        blocks, gone = rl.remove_admin("territory", self.ter, "3")
        self.assertEqual([b["key"] for b in gone], ["3", "3.1", "3.2"])
        self.assertIsNone(rl.admin_chapter("territory", blocks))
        self.assertEqual(rl.render("territory", blocks), rl.render("territory", rl.parse("territory", TERRITORY)))
        self.assertEqual(len(self.ter), len(blocks) + 3)            # die Eingabe bleibt unverändert

    def test_single_point(self):
        blocks, gone = rl.remove_admin("territory", self.ter, "3.2")
        self.assertEqual([b["key"] for b in gone], ["3.2"])
        self.assertEqual(rl.admin_chapter("territory", blocks), "3")
        rl.render("territory", blocks)

    def test_rules_need_a_vote(self):
        for key in ("1.3", "2", "2.1"):
            with self.assertRaises(ValueError) as ctx:
                rl.remove_admin("territory", self.ter, key)
            self.assertEqual(str(ctx.exception), "not_admin_section")
        with self.assertRaises(ValueError):
            rl.remove_admin("roe", rl.parse("roe", [ROE]), "1A")
        self.assertIn("Senate vote", texts.T["rules_err_not_admin_section"])

    def test_open_proposal_stays_applicable(self):
        change = rl.make_change("territory", self.ter, "change", "2.1",
                                "**2.1** Verified alliances are ranked by alliance power.", vote=True)
        blocks, _gone = rl.remove_admin("territory", self.ter, "3")
        self.assertTrue(rl.applicable(blocks, change))
        self.assertIn("alliance power", rl.find(rl.apply(blocks, change), "2.1")["text"])


class RemoveCommandTests(unittest.TestCase):
    def setUp(self):
        self.ter = rl.parse("territory", TERRITORY + [ADMIN])
        self.cog = object.__new__(rules_cog.RulesCog)
        self.saved = []

        async def current(_guild_id, _ruleset):
            return (4 + len(self.saved), self.saved[-1]) if self.saved else (4, self.ter)

        async def new_version(_guild, _ruleset, blocks, by, reason):
            self.saved.append(blocks)
            self.reasons.append((by, reason))
            return 5, True, "posted"
        self.reasons = []
        self.cog.current, self.cog.new_version = current, new_version
        self.cog._admin, self.cog.archive_note = AsyncMock(), AsyncMock()

    def interaction(self):
        i = MagicMock()
        i.guild_id, i.user.id, i.user.mention = 7, 42, "<@42>"
        i.response.send_message = AsyncMock()
        return i

    def call(self, section):
        i = self.interaction()
        choice = MagicMock(value="territory")
        choice.name = "Territory"
        asyncio.run(rules_cog.RulesCog.remove.callback(self.cog, i, choice, section, " moved to the website "))
        return i

    def test_confirm_removes_and_logs(self):
        i = self.call("3")
        args, kwargs = i.response.send_message.call_args
        self.assertIn("3.1", args[0])
        self.assertIn("moved to the website", args[0])
        self.assertTrue(kwargs["ephemeral"])
        view = kwargs["view"]
        text = asyncio.run(view.action(self.interaction()))
        self.assertEqual(text, "posted")
        self.assertIsNone(rl.admin_chapter("territory", self.saved[0]))
        self.assertEqual(self.reasons, [(42, "remove 3: moved to the website")])
        log = self.cog._admin.call_args[0][1]
        self.assertEqual(log.title, texts.T["ruleslog_t_remove"])
        self.assertIn("- **3.1** The bot runs the selection.", log.fields[-1].value)
        title = self.cog.archive_note.call_args[0][2]
        self.assertEqual(title, "admin removal of 3")

    def test_changed_meanwhile(self):
        i = self.call("3")
        view = i.response.send_message.call_args[1]["view"]
        self.saved.append(self.ter)                                  # jemand anderes speichert vorher eine Fassung
        self.assertEqual(asyncio.run(view.action(self.interaction())), texts.T["rules_changed_meanwhile"])

    def test_rule_refused_without_buttons(self):
        i = self.call("2.1")
        args, kwargs = i.response.send_message.call_args
        self.assertIn(texts.T["rules_err_not_admin_section"], args[0])
        self.assertNotIn("view", kwargs)
        self.assertEqual(self.saved, [])


if __name__ == "__main__":
    unittest.main()
