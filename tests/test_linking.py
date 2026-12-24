"""Vorübergehende Verknüpfungskarte: Vorschläge, Reihenfolge, Blättern, Verknüpfen (offline)."""
import datetime as dt
import unittest
from unittest import mock

import _testenv  # noqa: F401

from bot401 import db, linking, settings as st, stfc, texts  # noqa: E402
from bot401.cogs import linking as cog_mod  # noqa: E402

G = 4242


def P(pid, name, tag="ABC", rank="Operative", level=40):
    return stfc.Player(pid, name, tag, rank, level, "")


class LogicTests(unittest.TestCase):
    def test_split_display(self):
        self.assertEqual(linking.split_display("[ZA] zockTORA"), ("ZA", "zockTORA"))
        self.assertEqual(linking.split_display("[PYX]Babywerkatz"), ("PYX", "Babywerkatz"))
        self.assertEqual(linking.split_display("(ZA)Jo Example"), ("ZA", "Jo Example"))
        self.assertEqual(linking.split_display("[Lark] Shgundam75"), ("LARK", "Shgundam75"))
        self.assertEqual(linking.split_display("CaptVellard"), (None, "CaptVellard"))

    def test_name_keys_dedupe_and_short(self):
        self.assertEqual(linking.name_keys("[ZEST] Zorbo", "Zorbo", "bonny7160", None, "x"), ["zorbo", "bonny7160"])

    def test_real_cases_from_401(self):
        """Fälle aus der Handauswertung vom 2026-12-08: der richtige Spieler steht vorn."""
        pool = [P(1, "Zorbo239", "ZEST"), P(2, "SleepySpock65", "LARK"), P(3, "Sleepytwo66", "TQ"),
                P(4, "KnappeFalkenturm", "KOKO"), P(5, "Vellard", "VXN"), P(6, "zTORA", "ZA"),
                P(7, "SlowSkiffSamGlidin", "EXC"), P(8, "Glühwerkatz", "PYX"), P(9, "Petitmamaroleen", "VXN")]
        cases = {"[ZEST] Zorbo": "Zorbo239", "[LARK] Sleepy65": "SleepySpock65", "[HUTS] Falkenturm": "KnappeFalkenturm",
                 "CaptVellard": "Vellard", "[ZA] zockTORA": "zTORA", "[OHNO] SlowSkiffSam": "SlowSkiffSamGlidin",
                 "[VXN] Roleen": "Petitmamaroleen", "[PYX]Babywerkatz": "Glühwerkatz"}
        for display, want in cases.items():
            tag, _ = linking.split_display(display)
            got = linking.candidates(linking.name_keys(display), tag, pool)
            self.assertTrue(got, display)
            self.assertEqual(got[0][0].name, want, display)

    def test_same_tag_wins_a_tie_and_taken_is_skipped(self):
        pool = [P(1, "Nova", "XYZ"), P(2, "Nova", "ABC")]
        self.assertEqual([p.player_id for p, _ in linking.candidates(["nova"], "ABC", pool)], [2, 1])
        self.assertEqual([p.player_id for p, _ in linking.candidates(["nova"], "ABC", pool, taken={2})], [1])

    def test_no_noise_below_cutoff(self):
        self.assertEqual(linking.candidates(["quasarreturns"], None, [P(1, "Zorbo239"), P(2, "Vellard")]), [])

    def test_score_stays_at_most_one(self):
        (_p, score), = linking.candidates(["nova"], "ABC", [P(1, "Nova")])
        self.assertLessEqual(score, 1.0)

    def test_neighbour(self):
        order = [("A", "a", 1), ("A", "c", 3), ("B", "b", 2)]
        self.assertEqual(linking.neighbour(order, None, 0), 1)
        self.assertEqual(linking.neighbour(order, None, -1), 2)
        self.assertEqual(linking.neighbour(order, ("A", "c", 3), 1), 2)
        self.assertEqual(linking.neighbour(order, ("B", "b", 2), 1), 1)          # im Kreis
        self.assertEqual(linking.neighbour(order, ("A", "a", 1), -1), 2)
        self.assertEqual(linking.neighbour(order, ("A", "c", 3), 0), 3)
        # gerade verknüpft (nicht mehr in der Liste): 0 und ▶ zeigen den Nächsten, ◀ den Vorherigen
        gone = ("A", "b", 9)
        self.assertEqual(linking.neighbour(order, gone, 0), 3)
        self.assertEqual(linking.neighbour(order, gone, 1), 3)
        self.assertEqual(linking.neighbour(order, gone, -1), 1)
        self.assertEqual(linking.neighbour(order, ("Z", "z", 9), 0), 1)          # hinter dem Ende -> wieder vorn
        self.assertIsNone(linking.neighbour([], gone, 1))

    def test_sort_puts_untagged_last(self):
        keys = sorted([linking.sort_key("Zed", 1), linking.sort_key("[ABC] Bob", 2), linking.sort_key("[ABC] amy", 3)])
        self.assertEqual([k[2] for k in keys], [3, 2, 1])

    def test_texts_and_setup(self):
        for key in ("link_title", "link_desc", "link_confirm", "link_log_title", "link_btn_manual", "link_pool"):
            self.assertIn(key, texts.T)
        self.assertIn("link_card", st.CHANNEL_KEYS)
        self.assertIn("link_card", st.OPTIONAL_CHANNELS)
        self.assertNotIn(st.CHANNEL_KEYS["link_card"], st.missing({}))


ROLE_VERIFIED = mock.Mock(id=5, is_default=lambda: False, mention="<@&5>")
ROLE_UNVERIFIED = mock.Mock(id=6, is_default=lambda: False, mention="<@&6>")
ROLE_GUEST = mock.Mock(id=7, is_default=lambda: False, mention="<@&7>")
ROLES = {5: ROLE_VERIFIED, 6: ROLE_UNVERIFIED, 7: ROLE_GUEST}


class FakeMember:
    def __init__(self, uid, display, bot=False, verified=True, extra=()):
        self.id, self.display_name, self.bot = uid, display, bot
        self.name, self.global_name = f"user{uid}", None
        self.mention = f"<@{uid}>"
        self.joined_at = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
        self.roles = ([ROLE_VERIFIED] if verified else []) + list(extra)
        self.display_avatar = mock.Mock(url="https://example.invalid/a.png")
        self.edit = mock.AsyncMock()
        self.add_roles = mock.AsyncMock(side_effect=lambda *rs, reason=None: self.roles.extend(rs))
        self.remove_roles = mock.AsyncMock(side_effect=lambda *rs, reason=None: [self.roles.remove(r) for r in rs])


class CogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db.init()
        for row in db.list_members_sync(G):
            db.delete_member_sync(G, row["user_id"])
        self.members = {m.id: m for m in [FakeMember(11, "[ABC] Nova"), FakeMember(12, "[ABC] Bravo"),
                                          FakeMember(13, "Zed"), FakeMember(14, "[ABC] Done"),
                                          FakeMember(15, "BotX", bot=True), FakeMember(16, "[ABC] New", verified=False),
                                          FakeMember(17, "Waiting", verified=False, extra=[ROLE_UNVERIFIED]),
                                          FakeMember(18, "BotY", bot=True, verified=False)]}
        ROLE_VERIFIED.members = [m for m in self.members.values() if ROLE_VERIFIED in m.roles]
        db.save_member_sync(G, 14, None, "ABC", "Done", 400)
        self.guild = mock.Mock(id=G)
        self.guild.get_member = self.members.get
        self.guild.get_role = ROLES.get
        self.guild.members = list(self.members.values())
        for m in self.members.values():
            m.guild = self.guild
        self.guild.get_channel = lambda cid: None
        patcher = mock.patch.object(db, "get_config", mock.AsyncMock(return_value={
            st.role_key("verified"): "5", st.role_key("unverified"): "6", st.role_key("guest"): "7"}))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.bot = mock.Mock()
        self.bot.get_cog = lambda name: None
        self.cog = cog_mod.LinkingCog(self.bot)
        self.cog.ensure_pool = mock.Mock()
        self.cog.pool = {"ABC": {1: P(1, "Nova77"), 2: P(2, "Bravissimo"), 400: P(400, "Done")}}
        self.cog.pool_at = 1.0

    def tearDown(self):
        for row in db.list_members_sync(G):
            db.delete_member_sync(G, row["user_id"])

    def ids(self, view):
        return [getattr(c, "custom_id", None) for c in view.children]

    async def test_queue_skips_linked_bots_and_unverified(self):
        order = await self.cog.queue(self.guild, await db.get_config(G))
        self.assertEqual([k[2] for k in order], [12, 11, 13])      # [ABC] Bravo, [ABC] Nova, Zed

    async def test_render_first_and_browse(self):
        embed, view = await self.cog.render(self.guild, None)
        self.assertIn("b401:link:next:12", self.ids(view))
        self.assertIn("**1 of 3**", embed.description)
        _embed, view = await self.cog.render(self.guild, 12, 1)
        self.assertIn("b401:link:next:11", self.ids(view))
        embed, view = await self.cog.render(self.guild, 11, 1)
        self.assertIn("b401:link:manual:13", self.ids(view))
        self.assertNotIn("b401:link:pick:13", self.ids(view))
        self.assertIn("Enter manually", embed.fields[-1].value)
        _embed, view = await self.cog.render(self.guild, 13, 1)
        self.assertIn("b401:link:next:12", self.ids(view))          # im Kreis
        _embed, view = await self.cog.render(self.guild, 12, -1)
        self.assertIn("b401:link:next:13", self.ids(view))

    async def test_render_suggests_and_hides_linked_players(self):
        embed, view = await self.cog.render(self.guild, 11)
        select = next(c for c in view.children if getattr(c, "custom_id", "") == "b401:link:pick:11")
        self.assertEqual(select.item.options[0].value, "1")
        self.assertNotIn("400", [o.value for o in select.item.options])
        self.assertIn("Nova77", embed.fields[-1].value)

    async def test_custom_ids_round_trip(self):
        _embed, view = await self.cog.render(self.guild, 11)
        for cid in self.ids(view):
            hits = [c for c in (cog_mod.CardButton, cog_mod.PickSelect) if c.__discord_ui_compiled_template__.fullmatch(cid)]
            self.assertEqual(len(hits), 1, cid)
        message = mock.Mock(components=[mock.Mock(children=[mock.Mock(custom_id=c) for c in self.ids(view)])])
        self.assertEqual(self.cog._shown(message), 11)
        self.assertIsNone(self.cog._shown(None))

    async def test_all_done(self):
        for uid in (11, 12, 13):
            db.save_member_sync(G, uid, None, "ABC", f"n{uid}", 1000 + uid)
        embed, view = await self.cog.render(self.guild, 11)
        self.assertIn("All verified members are linked", embed.description)
        self.assertEqual(self.ids(view), ["b401:link:refresh:0"])

    async def interaction(self):
        i = mock.Mock(guild=self.guild, user=mock.Mock(id=99, mention="<@99>"))
        i.user.__str__ = lambda s: "admin"
        return i

    async def test_link_saves_renames_and_moves_on(self):
        card = mock.Mock(edit=mock.AsyncMock(), components=[])
        text = await self.cog.link(await self.interaction(), 11, P(1, "Nova77"), card)
        self.assertIn("now linked", text)
        row = db.get_member_sync(G, 11)
        self.assertEqual((row["tag"], row["name"], row["player_id"], row["verified_by"]), ("ABC", "Nova77", 1, 99))
        self.members[11].edit.assert_awaited_once()
        self.assertEqual(self.members[11].edit.await_args.kwargs["nick"], "[ABC] Nova77")
        view = card.edit.await_args.kwargs["view"]
        self.assertIn("b401:link:next:13", self.ids(view))          # Nova war vor Zed - jetzt kommt Zed

    async def test_link_refuses_taken_player_and_double_link(self):
        text = await self.cog.link(await self.interaction(), 11, P(400, "Done"), None)
        self.assertIn("already linked with <@14>", text)
        self.assertIsNone(db.get_member_sync(G, 11))
        text = await self.cog.link(await self.interaction(), 14, P(1, "Nova77"), None)
        self.assertIn("in the meantime", text)
        self.assertEqual(db.get_member_sync(G, 14)["player_id"], 400)
        text = await self.cog.link(await self.interaction(), 77, P(1, "Nova77"), None)
        self.assertIn("no longer on the server", text)

    async def test_link_uses_roles_and_rename_cogs(self):
        roles, rename = mock.Mock(), mock.Mock()
        roles.revoke_except = mock.AsyncMock(return_value=[{"role": "commodore", "tag": "XYZ"}])
        roles.set_guest = mock.AsyncMock(return_value=None)
        rename.leader_roles = mock.AsyncMock(return_value="")
        rename.resolve_pending_admiral_links = mock.AsyncMock(return_value=0)
        self.bot.get_cog = lambda name: {"RolesCog": roles, "RenameCog": rename}.get(name)
        self.cog._log = mock.AsyncMock()
        await self.cog.link(await self.interaction(), 12, P(2, "Bravissimo"), None)
        roles.revoke_except.assert_awaited_once()
        self.assertEqual(roles.revoke_except.await_args.args[1:3], (12, "ABC"))
        rename.leader_roles.assert_awaited_once()
        entry = self.cog._log.await_args.args[2]
        self.assertIn("Commodore [XYZ]", [f.value for f in entry.fields])
        self.assertEqual(roles.set_guest.await_args.args[1:4], (12, False, "ABC"))

    async def test_link_profile_without_alliance_and_guest(self):
        roles, rename = mock.Mock(), mock.Mock()
        roles.revoke_except = mock.AsyncMock(return_value=[])
        roles.set_guest = mock.AsyncMock(return_value=None)
        rename.leader_roles = mock.AsyncMock(return_value="")
        rename.resolve_pending_admiral_links = mock.AsyncMock(return_value=0)
        self.bot.get_cog = lambda name: {"RolesCog": roles, "RenameCog": rename}.get(name)
        lonely = stfc.Player(501, "Lonely", "", "", 30, "", 401, "")
        text = await self.cog.link(await self.interaction(), 11, lonely, None)
        self.assertIn("**Lonely**", text)
        row = db.get_member_sync(G, 11)
        self.assertEqual((row["server"], row["tag"], row["name"], row["player_id"]), (None, None, "Lonely", 501))
        self.assertEqual(self.members[11].edit.await_args.kwargs["nick"], "Lonely")
        self.assertEqual(roles.revoke_except.await_args.args[2], None)
        self.assertEqual(roles.set_guest.await_args.args[2], False)          # 401 ohne Allianz = Mitglied
        visitor = stfc.Player(502, "Beam118", "SITH", "Commodore", 80, "", 118, "The Dark Empire")
        text = await self.cog.link(await self.interaction(), 12, visitor, None)
        self.assertIn("[118] [SITH] **Beam118**", text)
        row = db.get_member_sync(G, 12)
        self.assertEqual((row["server"], row["tag"]), (118, "SITH"))
        self.assertEqual(self.members[12].edit.await_args.kwargs["nick"], "[118] [SITH] Beam118")
        self.assertEqual(roles.revoke_except.await_args.args[2], None)       # Gäste behalten keine Allianz-Rollen
        self.assertEqual(roles.set_guest.await_args.args[2], True)
        embed = await self.cog.confirm_embed(self.members[12], visitor)
        self.assertIn("Guest instead of Member", embed.fields[-1].value)

    async def test_manual_with_profile_link(self):
        pro = mock.Mock()
        pro.profile = mock.AsyncMock(return_value=stfc.Player(501, "Lonely", "", "", 30, "", 401, ""))
        self.cog.pro = pro
        i = await self.interaction()
        i.response = mock.Mock(defer=mock.AsyncMock())
        i.followup = mock.Mock(send=mock.AsyncMock())
        await self.cog.manual(i, 11, "", "", None, "https://stfc.pro/players/501")
        pro.profile.assert_awaited_once_with(501, max_age=0, stale_ok=False)
        self.assertIsInstance(i.followup.send.await_args.kwargs["view"], cog_mod.ConfirmView)
        await self.cog.manual(i, 11, "", "", None, "nonsense")
        self.assertIn("not a stfc.pro player link", i.followup.send.await_args.args[0])
        await self.cog.manual(i, 11, "", "", None, "")
        self.assertIn("Please paste a stfc.pro player link", i.followup.send.await_args.args[0])


    async def test_second_card_queue_and_buttons(self):
        order = await self.cog.queue(self.guild, await db.get_config(G), "n")
        self.assertEqual([k[2] for k in order], [16])            # ohne Verified/Unverified, ohne Bots
        embed, view = await self.cog.render(self.guild, None, 0, "n")
        ids = self.ids(view)
        self.assertIn("b401:linkn:unverify:16", ids)
        self.assertIn("neither **Verified** nor **Unverified**", embed.description)
        self.assertFalse([c for c in ids if ":pick:" in c])              # Karte 2 ohne Vorschläge
        self.assertNotIn("Possible stfc.pro players", [f.name for f in embed.fields][-1])
        for cid in ids:
            hits = [c for c in (cog_mod.CardButton, cog_mod.PickSelect) if c.__discord_ui_compiled_template__.fullmatch(cid)]
            self.assertEqual(len(hits), 1, cid)
        message = mock.Mock(components=[mock.Mock(children=[mock.Mock(custom_id=c) for c in ids])])
        self.assertEqual((self.cog._kind(message), self.cog._shown(message)), ("n", 16))
        _embed, view = await self.cog.render(self.guild, None)
        self.assertNotIn("b401:link:unverify:12", self.ids(view))

    async def test_second_card_link_gives_verified(self):
        roles = mock.Mock(revoke_except=mock.AsyncMock(return_value=[]), set_guest=mock.AsyncMock(),
                          sync_member_role=mock.AsyncMock(), _record=mock.AsyncMock())
        self.bot.get_cog = lambda name: roles if name == "RolesCog" else None
        self.cog._log = mock.AsyncMock()
        embed = await self.cog.confirm_embed(self.members[16], P(1, "Nova77"))
        self.assertIn("**Verified** + **Member**", embed.fields[-1].value)
        card = mock.Mock(edit=mock.AsyncMock(), components=[mock.Mock(children=[mock.Mock(custom_id="b401:linkn:next:16")])])
        await self.cog.link(await self.interaction(), 16, P(1, "Nova77"), card)
        self.assertIn(ROLE_VERIFIED, self.members[16].roles)
        roles.sync_member_role.assert_awaited()
        self.assertEqual(roles._record.await_args.args[4:6], ("verified", "added"))
        self.assertIn("Everybody has Verified", card.edit.await_args.kwargs["embed"].description)

    async def test_second_card_guest_gets_guest_role(self):
        self.bot.get_cog = lambda name: None
        self.cog._log = mock.AsyncMock()
        await self.cog.link(await self.interaction(), 16, stfc.Player(9, "Far", "", "", 3, "", 78, ""), None)
        self.assertEqual(set(self.members[16].roles), {ROLE_VERIFIED, ROLE_GUEST})

    async def test_send_to_verification(self):
        self.cog._log = mock.AsyncMock()
        i = await self.interaction()
        i.response = mock.Mock(edit_message=mock.AsyncMock(), send_message=mock.AsyncMock())
        i.followup = mock.Mock(send=mock.AsyncMock())
        await self.cog.on_button(i, "unverify", 16, "n")
        self.assertIn(ROLE_UNVERIFIED, self.members[16].roles)
        self.assertIn("Everybody has Verified", i.response.edit_message.await_args.kwargs["embed"].description)
        self.assertIn("Unverified now", i.followup.send.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
