"""Paket 5 (SPEC 5.1-5.4, X13/W7): Ähnlichkeit bei Umbenennungen, Karte „Request RoE / No RoE needed“ mit
Erinnerungen, Ausschluss je Season (/draft exclude, Revoke), Allianz am Zug ohne Ansprechpartner. Offline, erfundene
Kürzel und Namen."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, reminders, sheets, stfc  # noqa: E402
from bot401.cogs import draft, draft_alliance, rename  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_paket4 import SPEC, by_tag, cog_for, snapshot  # noqa: E402
from test_territory import I  # noqa: E402


class SimilarityTests(unittest.TestCase):
    def test_same_tag_is_always_similar(self):
        self.assertTrue(rename.similar_rename("ALP", "alp", "Alpha", "Something else"))

    def test_old_name_in_new_or_new_in_old_after_normalizing(self):
        self.assertTrue(rename.similar_rename("ALP", "ALP2", "Alpha Prime", "The ALPHA-prime Legion"))
        self.assertTrue(rename.similar_rename("ALP", "AP", "Älpha Prime!", "alpha prime"))
        self.assertTrue(rename.similar_rename("CRN", "CRN2", "Crown Two", "Crown"))

    def test_different_or_too_short_names_are_not_similar(self):
        self.assertFalse(rename.similar_rename("ALP", "ALP2", "Alpha Prime", "Alpha Two"))
        self.assertFalse(rename.similar_rename("XY", "XYZ", "Ab", "Abc Fleet"))        # kürzerer Name < 4 Zeichen
        self.assertFalse(rename.similar_rename("XY", "XYZ", "", "Anything"))


def _rename_setup(gid: int, new_name: str):
    db.init()
    with db._conn() as conn:
        for tbl in ("alliance_identities", "alliances", "members", "roe_confirmations", "roe_pending",
                    "admin_cards", "reminders", "role_grants"):
            conn.execute(f"DELETE FROM {tbl}")
    db.upsert_alliance_identities_sync([(5001, "ALP", "Alpha Prime")])
    db.update_alliance_identity_sync(5001, admiral_player_id=1001, admiral_name="AdmOne")
    db.save_alliances_sync([("ALP", "Alpha Prime", "AdmOne", 101, "", None)])
    db.add_confirmation_sync(gid, "ALP", 101, "AdmOne", "ok")
    role_admin = MagicMock(id=977, mention="<@&977>")
    db.set_config_sync(gid, {"role_admin": "977", "channel_log_admin": "8702"})
    admin_ch = MagicMock(id=8702, send=AsyncMock(return_value=MagicMock(id=8800, channel=MagicMock(id=8702))))
    admin_ch.get_partial_message = MagicMock(return_value=MagicMock(edit=AsyncMock()))
    guild = MagicMock(id=gid, forums=[])
    guild.me = MagicMock(id=999)
    guild.get_member = MagicMock(return_value=None)
    guild.get_role = MagicMock(side_effect=lambda rid: role_admin if rid == 977 else None)
    guild.get_channel = MagicMock(side_effect=lambda cid: admin_ch if cid == 8702 else None)
    guild.get_channel_or_thread = guild.get_channel
    bot = MagicMock()
    cog = rename.RenameCog(bot)
    sheet = MagicMock()
    sheet.alliances = {"ALP": sheets.Alliance("Alpha Prime", "ALP", "AdmOne", 101)}
    bot.get_cog = MagicMock(side_effect={"SheetCog": sheet, "RenameCog": cog}.get)
    bot.get_guild = MagicMock(side_effect=lambda g: guild if g == gid else None)
    cog.pro.alliances = AsyncMock(return_value={"ALP2": stfc.AllianceInfo(5001, "ALP2", new_name, 401)})
    cog.pro.players = AsyncMock(return_value={})
    return cog, guild, bot, admin_ch


class C1RenameCardTests(unittest.TestCase):
    def test_similar_rename_only_logs(self):
        cog, guild, _bot, _ch = _rename_setup(5101, "Alpha Prime Reborn")
        with patch.object(rename, "PAUSE_SECONDS", 0):
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild, now=1_800_000_000.0)), 1)
        self.assertEqual(db.open_cards_sync(5101), [])
        self.assertIsNotNone(db.get_confirmation_sync(5101, "ALP2"))
        self.assertIsNotNone(db.get_alliance_identity_sync(5001)["last_rename_at"])

    def test_unlike_rename_opens_card_with_reminders_and_request_sets_pending(self):
        t0 = 1_800_000_000.0
        cog, guild, bot, admin_ch = _rename_setup(5102, "Totally New")
        with patch.object(rename, "PAUSE_SECONDS", 0):
            asyncio.run(cog.check_alliance_changes(guild, now=t0))
        cards = db.open_cards_sync(5102, kind="roe_rename")
        self.assertEqual(len(cards), 1)
        self.assertIn("<@&977>", admin_ch.send.await_args.kwargs.get("content") or "")
        self.assertIsNotNone(db.get_confirmation_sync(5102, "ALP2"))            # RoE gültig bis zum Klick
        sent = []
        for minute in (2000, 2885, 4325, 5765, 7205):
            before = admin_ch.send.await_count
            asyncio.run(reminders.run_due(bot, now=t0 + minute * 60, kinds=["roe_rename_card"]))
            sent.append(admin_ch.send.await_count - before)
            if sent[-1]:
                self.assertIn("<@&977>", admin_ch.send.await_args.kwargs.get("content") or "")
        self.assertEqual(sent, [0, 1, 1, 1, 1])                                 # 2880, 4320, dann täglich
        inter = make_interaction(5102, 900, admin=True)
        inter.guild = guild
        with patch.object(rename, "is_admin", return_value=True):
            asyncio.run(cog.roe_card_click(inter, cards[0]["id"], "request"))
        self.assertEqual(db.pending_roe_tags_sync(5102), ["ALP2"])
        self.assertIsNone(db.get_confirmation_sync(5102, "ALP2"))               # ab dem Klick: neu bestätigen
        self.assertTrue(db.add_confirmation_sync(5102, "ALP2", 900, "x", ""))  # die Allianz kann wieder bestätigen
        self.assertEqual(db.open_cards_sync(5102, kind="roe_rename"), [])
        before = admin_ch.send.await_count
        asyncio.run(reminders.run_due(bot, now=t0 + 9000 * 60, kinds=["roe_rename_card"]))
        self.assertEqual(admin_ch.send.await_count, before)                     # Karte zu: keine Erinnerung mehr

    def test_no_roe_needed_closes_the_card_without_pending(self):
        cog, guild, _bot, _ch = _rename_setup(5103, "Totally New")
        with patch.object(rename, "PAUSE_SECONDS", 0):
            asyncio.run(cog.check_alliance_changes(guild, now=1_800_000_000.0))
        card = db.open_cards_sync(5103, kind="roe_rename")[0]
        inter = make_interaction(5103, 900, admin=True)
        inter.guild = guild
        with patch.object(rename, "is_admin", return_value=True):
            asyncio.run(cog.roe_card_click(inter, card["id"], "none"))
            asyncio.run(cog.roe_card_click(inter, card["id"], "request"))       # zweiter Klick: Karte schon zu
        self.assertEqual(db.pending_roe_tags_sync(5103), [])
        self.assertIsNotNone(db.get_confirmation_sync(5103, "ALP2"))
        self.assertEqual(db.get_card_sync(card["id"])["closed_reason"], "none")

    def test_rename_within_21_days_of_a_leader_change_is_c3(self):
        t0 = 1_800_000_000.0
        cog, guild, _bot, _ch = _rename_setup(5104, "Alpha Prime II")
        db.update_alliance_identity_sync(5001, last_leader_change_at=t0 - 20 * 86400)
        with patch.object(rename, "PAUSE_SECONDS", 0):
            asyncio.run(cog.check_alliance_changes(guild, now=t0))
        self.assertEqual(db.pending_roe_tags_sync(5104), ["ALP2"])
        self.assertIsNone(db.get_confirmation_sync(5104, "ALP2"))
        kinds = sorted(r["kind"] for r in db.due_reminders_sync(t0 + 30 * 86400))
        self.assertEqual(kinds, ["roe_pending", "roe_revoke_card"])


class ExcludeTests(unittest.TestCase):
    def _ranking(self, gid: int) -> int:
        season = time.time() + 20 * 86400
        return db.create_ranking_sync(gid, "15", season, season - 14 * 86400, season - 10 * 86400, 5)

    def test_before_the_start_only_the_entry_and_undo_removes_it(self):
        gid = 5201
        db.init()
        rid = self._ranking(gid)
        cog = make_cog()
        inter = make_interaction(gid, 900, admin=True)
        asyncio.run(draft.DraftCog.exclude.callback(cog, inter, "[brv]", "cheating", False))
        rows = draft_alliance.excluded_of(db.get_ranking_sync(rid))
        self.assertEqual([(r["tag"], r["source"], r["reason"]) for r in rows], [("BRV", "manual", "cheating")])
        self.assertIn("excluded for season 15", inter.followup.send.call_args.args[0])
        asyncio.run(draft.DraftCog.exclude.callback(cog, inter, "BRV", "", True))
        self.assertEqual(draft_alliance.excluded_of(db.get_ranking_sync(rid)), [])

    def test_reason_required_and_admins_only(self):
        cog = make_cog()
        inter = make_interaction(5202, 900, admin=True)
        asyncio.run(draft.DraftCog.exclude.callback(cog, inter, "BRV", "  ", False))
        self.assertIn("reason", inter.response.send_message.call_args.args[0])
        inter = make_interaction(5202, 901, admin=False)
        asyncio.run(draft.DraftCog.exclude.callback(cog, inter, "BRV", "x", False))
        self.assertIn("admin", inter.response.send_message.call_args.args[0].lower())

    def test_start_skips_excluded_by_id_even_after_a_rename(self):
        entries = [{"tag": "ALP", "stfc_id": 1}, {"tag": "BRV2", "stfc_id": 2}, {"tag": "CRN", "stfc_id": None}]
        excluded = [{"tag": "BRV", "stfc_id": 2}, {"tag": "CRN", "stfc_id": None}]
        kept, out = draft_alliance.without_excluded(entries, excluded)
        self.assertEqual(([e["tag"] for e in kept], out), (["ALP"], ["BRV2", "CRN"]))

    def test_running_draft_asks_first_then_drops_like_a_dissolution(self):
        gid = 5203
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        inter = make_interaction(gid, 900, admin=True)
        asyncio.run(draft.DraftCog.exclude.callback(cog, inter, "BRV", "rule break", False))
        view = inter.response.send_message.call_args.kwargs["view"]
        self.assertIsInstance(view, draft_alliance.ExcludeConfirmView)
        self.assertEqual(by_tag(did)["BRV"]["status"], "waiting")              # erst nach der Rückfrage
        with patch.object(draft, "_channel", return_value=None):
            res = asyncio.run(cog.exclude_alliance(MagicMock(id=gid), "BRV", "rule break", "manual", inter.user))
        self.assertTrue(res["dropped"])
        s = by_tag(did)
        self.assertEqual(s["BRV"]["status"], "excluded")
        self.assertEqual([(t, s[t]["position"], s[t]["count"]) for t in ("CRN", "DLT")], [("CRN", 2, 5), ("DLT", 3, 5)])
        # Rücknahme solange kein Aufgerückter gewählt hat (wie /draft restore)
        text = asyncio.run(cog.undo_exclusion(MagicMock(id=gid), "BRV", inter.user))
        self.assertIn("Restored", text)
        s = by_tag(did)
        self.assertEqual([(t, s[t]["position"], s[t]["status"]) for t in ("BRV", "CRN")],
                         [("BRV", 2, "waiting"), ("CRN", 3, "waiting")])

    def test_revoke_in_a_running_draft_excludes_the_alliance(self):
        gid = 5204
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        db.add_roe_pending_sync(gid, "CRN", 7003, "loophole")
        dcog = cog_for()
        bot = MagicMock()
        rcog = rename.RenameCog(bot)
        bot.get_cog = MagicMock(side_effect={"DraftCog": dcog}.get)
        rcog._admin_note = AsyncMock()
        rcog.ping_roles_check = AsyncMock()
        with patch.object(draft, "_channel", return_value=None):
            res = asyncio.run(rcog.revoke_eligibility(MagicMock(id=gid), "CRN", MagicMock(id=5, mention="<@5>")))
        self.assertTrue(res["dropped"])
        self.assertEqual(by_tag(did)["CRN"]["status"], "excluded")
        self.assertIsNone(db.get_roe_pending_sync(gid, "CRN"))
        rcog.ping_roles_check.assert_awaited_once()


class NoContactTests(unittest.TestCase):
    def test_card_once_and_extend_eight_hours(self):
        gid = 5301
        did = setup_running_draft(gid, SPEC)
        deadline = time.time() + 3600
        db.update_slot_sync(did, 1, status="active", deadline=deadline)
        cog = cog_for()
        cog.contacts = AsyncMock(return_value=[])
        self.assertTrue(asyncio.run(cog.check_contacts_lost(MagicMock(id=gid), "ALP")))
        self.assertFalse(asyncio.run(cog.check_contacts_lost(MagicMock(id=gid), "ALP")))   # nur eine Karte
        self.assertFalse(asyncio.run(cog.check_contacts_lost(MagicMock(id=gid), "BRV")))   # nicht am Zug
        card = db.open_cards_sync(gid, did, "turn_nocontact")[0]
        inter = make_interaction(gid, 900, admin=True)
        with patch.object(draft_alliance, "is_admin", return_value=True):
            asyncio.run(cog.nocontact_click(inter, card["id"]))
        self.assertAlmostEqual(by_tag(did)["ALP"]["deadline"], deadline + 8 * 3600, delta=1)
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")
        cog.say.assert_awaited()

    def test_no_card_while_someone_can_still_act(self):
        gid = 5302
        did = setup_running_draft(gid, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        cog.contacts = AsyncMock(return_value=[101])
        self.assertFalse(asyncio.run(cog.check_contacts_lost(MagicMock(id=gid), "ALP")))
        self.assertEqual(db.open_cards_sync(gid, did, "turn_nocontact"), [])


if __name__ == "__main__":
    unittest.main()
