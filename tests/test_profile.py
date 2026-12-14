"""stfc.pro-Spielerseite: Parser, Link/ID, Gast-Regel (401 ohne Allianz = Mitglied), Ticket-Profil, täglicher
Abgleich über die Spielerseite, Guest/Member-Tausch (offline)."""
import unittest
from unittest import mock

import _testenv  # noqa: F401

from test_verify import page  # noqa: E402

from bot401 import db, names, settings as st, stfc  # noqa: E402
from bot401.cogs import rename, roles as roles_cog, verify  # noqa: E402

G = 5151


def profile_page(**p) -> str:
    base = {"playerid": 777, "owner": "Lonely", "level": 33, "rankdesc": "Commodore", "allianceid": None, "tag": None,
            "name": None, "ajoined": "2020-01-01", "server": 401}
    return page("initialPlayer", base | p)


class ParserTests(unittest.TestCase):
    def test_profile_without_alliance(self):
        p = stfc.parse_profile(profile_page())
        self.assertEqual((p.player_id, p.name, p.tag, p.rank, p.joined, p.server, p.alliance),
                         (777, "Lonely", "", "", "", 401, ""))       # alter Rang ohne Allianz zählt nicht

    def test_profile_with_alliance_other_server(self):
        p = stfc.parse_profile(profile_page(allianceid=9, tag="sith", name="The Dark Empire", server=118,
                                            rankdesc="Admiral"))
        self.assertEqual((p.tag, p.rank, p.server, p.alliance), ("SITH", "Admiral", 118, "The Dark Empire"))

    def test_broken_pages(self):
        self.assertIsNone(stfc.parse_profile("<html></html>"))
        self.assertIsNone(stfc.parse_profile(page("initialPlayer", {"playerid": 1})))

    def test_profile_id(self):
        self.assertEqual(stfc.profile_id("https://stfc.pro/players/2967284560"), 2967284560)
        self.assertEqual(stfc.profile_id("stfc.pro/players/12?tab=x"), 12)
        self.assertEqual(stfc.profile_id(" 2967284560 "), 2967284560)
        for bad in ("", "abc", "https://stfc.pro/alliances/5", "12a"):
            self.assertIsNone(stfc.profile_id(bad), bad)

    def test_guest_rule(self):
        self.assertFalse(names.is_guest(None))
        self.assertFalse(names.is_guest(401, None))
        self.assertTrue(names.is_guest(78, None))
        self.assertEqual(names.nickname(78, None, "Visitor"), "[78] Visitor")
        self.assertEqual(names.nickname(None, None, "Lonely"), "Lonely")


IDS = {"member": 1, "guest": 2, "verified": 3, "commodore": 4}
ROLES = {k: mock.Mock(id=v, name=k) for k, v in IDS.items()}


class FakeMember:
    def __init__(self, uid, keys, display="x"):
        self.id, self.display_name, self.mention = uid, display, f"<@{uid}>"
        self.roles = [ROLES[k] for k in keys]
        self.add_roles = mock.AsyncMock(side_effect=lambda *rs, reason=None: self.roles.extend(rs))
        self.remove_roles = mock.AsyncMock(side_effect=lambda *rs, reason=None: [self.roles.remove(r) for r in rs])
        self.edit = mock.AsyncMock()


class SetGuestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = roles_cog.RolesCog(mock.Mock())
        self.cog._record = mock.AsyncMock()
        self.guild = mock.Mock()
        self.guild.get_role = lambda rid: next((r for r in ROLES.values() if r.id == rid), None)
        config = {st.role_key(k): str(v) for k, v in IDS.items()}
        patcher = mock.patch.object(db, "get_config", mock.AsyncMock(return_value=config))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def run_swap(self, keys, guest):
        m = FakeMember(10, keys)
        self.guild.fetch_member = mock.AsyncMock(return_value=m)
        result = await self.cog.set_guest(self.guild, 10, guest, None)
        return result, {k for k, r in ROLES.items() if r in m.roles}

    async def test_guest_becomes_member(self):
        self.assertEqual(await self.run_swap(["verified", "guest"], False), ("member", {"verified", "member"}))

    async def test_member_becomes_guest(self):
        self.assertEqual(await self.run_swap(["verified", "member"], True), ("guest", {"verified", "guest"}))

    async def test_commodore_guest_to_home_gets_no_member(self):
        self.assertEqual(await self.run_swap(["verified", "guest", "commodore"], False),
                         ("member", {"verified", "commodore"}))

    async def test_nothing_to_do(self):
        self.assertEqual(await self.run_swap(["verified", "member"], False), (None, {"verified", "member"}))
        self.assertEqual(await self.run_swap(["guest"], False), (None, {"guest"}))      # nicht verifiziert


class ReconcileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db.init()
        for row in db.list_members_sync(G):
            db.delete_member_sync(G, row["user_id"])
        patcher = mock.patch.object(rename, "PAUSE_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.roles = mock.Mock(revoke_except=mock.AsyncMock(return_value=[]), set_guest=mock.AsyncMock())
        bot = mock.Mock()
        bot.get_cog = lambda name: self.roles if name == "RolesCog" else None
        self.cog = rename.RenameCog(bot)
        self.cog._log = mock.AsyncMock()
        self.cog.leader_left = mock.AsyncMock()
        self.cog.pro = mock.Mock()
        self.cog.pro.alliances = mock.AsyncMock(return_value={"ABC": stfc.AllianceInfo(5, "ABC", "Alpha", 401)})
        self.roster = {}
        self.cog.pro.players = mock.AsyncMock(side_effect=lambda *a, **k: self.roster)
        self.profiles = {}
        self.cog.pro.profile = mock.AsyncMock(side_effect=lambda pid, **k: self.profiles.get(pid))
        self.members = {}
        self.guild = mock.Mock(id=G)
        self.guild.get_member = self.members.get

    def tearDown(self):
        for row in db.list_members_sync(G):
            db.delete_member_sync(G, row["user_id"])

    def add(self, uid, server, tag, name, pid, display):
        db.save_member_sync(G, uid, server, tag, name, pid)
        self.members[uid] = FakeMember(uid, ["verified"], display)
        return self.members[uid]

    async def test_without_alliance_joins_an_alliance(self):
        m = self.add(1, None, None, "Lonely", 777, "Lonely")
        self.profiles[777] = stfc.Player(777, "Lonely", "XYZ", "Agent", 33, "", 401, "Xylo")
        counts = await self.cog.reconcile(self.guild)
        self.assertEqual(counts["moved"], 1)
        row = db.get_member_sync(G, 1)
        self.assertEqual((row["server"], row["tag"]), (None, "XYZ"))
        self.assertEqual(m.edit.await_args.kwargs["nick"], "[XYZ] Lonely")
        self.roles.set_guest.assert_not_awaited()                # 401 bleibt 401: Member bleibt

    async def test_guest_renamed_and_moved_server(self):
        m = self.add(2, 78, None, "Visitor", 888, "[78] Visitor")
        self.profiles[888] = stfc.Player(888, "Visitor2", "", "", 40, "", 78, "")
        counts = await self.cog.reconcile(self.guild)
        self.assertEqual(counts["renamed"], 1)
        self.assertEqual(m.edit.await_args.kwargs["nick"], "[78] Visitor2")
        self.profiles[888] = stfc.Player(888, "Visitor2", "", "", 40, "", 401, "")       # Transfer nach 401
        counts = await self.cog.reconcile(self.guild)
        self.assertEqual(counts["moved"], 1)
        self.assertEqual(db.get_member_sync(G, 2)["server"], None)
        self.assertEqual(self.roles.set_guest.await_args.args[1:3], (2, False))

    async def test_unchanged_profile_and_unreachable_page(self):
        m = self.add(3, None, None, "Lonely", 777, "Lonely")
        self.profiles[777] = stfc.Player(777, "Lonely", "", "", 33, "", 401, "")
        self.add(4, 78, None, "Ghost", 999, "[78] Ghost")       # Seite nicht abrufbar: nichts ändern
        counts = await self.cog.reconcile(self.guild)
        self.assertEqual((counts["renamed"], counts["moved"], counts["checked"]), (0, 0, 1))
        m.edit.assert_not_awaited()

    async def test_missing_member_found_in_other_alliance(self):
        m = self.add(5, None, "ABC", "Nova", 111, "[ABC] Nova")
        db.set_missing_sync(G, 5, 1.0)
        self.profiles[111] = stfc.Player(111, "Nova", "OUTS", "Agent", 50, "", 401, "Outsiders")
        counts = await self.cog.reconcile(self.guild, now=10 ** 9)
        self.assertEqual(counts["moved"], 1)
        self.assertEqual(db.get_member_sync(G, 5)["tag"], "OUTS")
        self.assertEqual(m.edit.await_args.kwargs["nick"], "[OUTS] Nova")
        self.assertEqual(self.roles.revoke_except.await_args.args[2], "OUTS")

    async def test_missing_member_without_alliance_left(self):
        self.add(6, None, "ABC", "Nova", 112, "[ABC] Nova")
        db.set_missing_sync(G, 6, 1.0)
        self.profiles[112] = stfc.Player(112, "Nova", "", "", 50, "", 401, "")
        self.cog._left = mock.AsyncMock()
        counts = await self.cog.reconcile(self.guild, now=10 ** 9)
        self.assertEqual(counts["left"], 1)
        self.cog._left.assert_awaited_once()

    async def test_missing_member_still_in_alliance_on_profile(self):
        self.add(7, None, "ABC", "Nova", 113, "[ABC] Nova")
        db.set_missing_sync(G, 7, 1.0)
        self.profiles[113] = stfc.Player(113, "Nova", "ABC", "Agent", 50, "", 401, "Alpha")
        counts = await self.cog.reconcile(self.guild, now=10 ** 9)
        self.assertEqual((counts["left"], counts["moved"]), (0, 0))
        self.assertIsNone(db.get_member_sync(G, 7)["missing_since"])


class TicketProfileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.init()
        bot = mock.Mock()
        bot.get_cog = lambda name: None
        self.cog = verify.VerifyCog(bot)
        self.cog.pro = mock.Mock()
        self.vid = db.create_verification_sync(G, 42, guest=0, name="Lonly", tag=None, stfc="no_check")
        db.update_verification_sync(self.vid, thread_id=9, card_id=10)
        self.card = mock.Mock(edit=mock.AsyncMock())
        self.thread = mock.Mock(send=mock.AsyncMock(), fetch_message=mock.AsyncMock(return_value=self.card))
        self.guild = mock.Mock(id=G)
        self.guild.get_thread = lambda tid: self.thread
        self.guild.get_member = lambda uid: mock.Mock(mention=f"<@{uid}>")
        self.i = mock.Mock(guild=self.guild, user=mock.Mock(mention="<@1>"))
        self.i.followup = mock.Mock(send=mock.AsyncMock())

    async def asyncTearDown(self):
        db.close_verification_sync(self.vid, "approved")

    async def test_attach_guest_profile(self):
        self.cog.pro.profile = mock.AsyncMock(
            return_value=stfc.Player(888, "Visitor", "SITH", "Commodore", 80, "2026-07-03", 118, "The Dark Empire"))
        await self.cog.attach_profile(self.i, self.vid, "https://stfc.pro/players/888")
        v = db.get_verification_sync(self.vid)
        self.assertEqual((v["server"], v["tag"], v["name"], v["player_id"], v["stfc"], v["guest"]),
                         (118, "SITH", "Visitor", 888, "profile", 1))
        embed = self.card.edit.await_args.kwargs["embed"]
        self.assertIn("[118] [SITH] Visitor", [f.value for f in embed.fields][-2])
        note = self.thread.send.await_args.args[0]
        self.assertIn("server 118", note)
        self.assertIn("Name entered in the form: Lonly", note)

    async def test_attach_profile_without_alliance_is_member(self):
        self.cog.pro.profile = mock.AsyncMock(return_value=stfc.Player(777, "Lonely", "", "", 33, "", 401, ""))
        await self.cog.attach_profile(self.i, self.vid, "777")
        v = db.get_verification_sync(self.vid)
        self.assertEqual((v["server"], v["tag"], v["guest"], v["player_id"]), (None, None, 0, 777))

    async def test_attach_refuses_bad_input_and_taken_player(self):
        await self.cog.attach_profile(self.i, self.vid, "hello")
        self.assertIn("not a stfc.pro player link", self.i.followup.send.await_args.args[0])
        db.save_member_sync(G, 99, None, None, "Other", 555)
        self.cog.pro.profile = mock.AsyncMock(return_value=stfc.Player(555, "Other", "", "", 1, "", 401, ""))
        await self.cog.attach_profile(self.i, self.vid, "555")
        self.assertIn("already linked with <@99>", self.i.followup.send.await_args.args[0])
        self.assertIsNone(db.get_verification_sync(self.vid)["player_id"])
        db.delete_member_sync(G, 99)


if __name__ == "__main__":
    unittest.main()
