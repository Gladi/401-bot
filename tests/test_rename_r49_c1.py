"""Runde 50 Stufe c1_v5 (Paketserie c): Botweite Umbenennung bei gleicher Führung + R50-Fixes 2a, 2b, 2c, 2d.1:
- Atomarer DB-Rewrite aller Live-Tabellen, Historie unberührt, sheet_outbox-Reihenfolge, Discord Nicks/Forum/Admin-Log
- 2a: Trennung 'gesehen' (tag/name) vs. 'umgesetzt' (applied_tag/applied_name) -> Vor-Upsert aus Ranking/Snapshot verbraucht Rename NICHT
- 2b: Laufende geheime Admiral-Abstimmung bei Umbenennung -> check_seats() behält Sitz via alliance_tag_history, end_vote() zählt Stimme (AAD intakt!), auch bei gleichzeitigem Admiral-Wechsel
- 2c: Ringtausch / belegtes Ziel-Kürzel -> einmaliger Admin-Hinweis statt stillem täglichen Scheitern
- 2d.1: Reine Namensänderung bei gleichem Kürzel -> Sheet + Speicher + Admin-Log, RoE bleibt gültig
Rein offline, nur erfundene Kürzel (ALP, ALP2, BRV, CRN) und Namen."""
import asyncio
import json
import os
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, sheets, stfc, votes as vt  # noqa: E402
from bot401.cogs import rename, votes as votes_mod  # noqa: E402


# Diese v6-Tests prüfen die automatischen Eingriffe - im Code ist der Schalter bis zum jeweiligen Paket aus.
_SWITCH = rename.AUTO_ALLIANCE_ACTIONS


def setUpModule():
    rename.AUTO_ALLIANCE_ACTIONS = True


def tearDownModule():
    rename.AUTO_ALLIANCE_ACTIONS = _SWITCH


class AllianceRenameC1Tests(unittest.TestCase):
    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("alliance_identities", "alliance_tag_history", "alliances", "alliance_sizes",
                        "members", "roe_confirmations", "role_grants", "sheet_outbox", "sheet_state",
                        "drafts", "draft_slots", "draft_amends", "votes", "vote_proposals", "vote_ballots"):
                try:
                    conn.execute(f"DELETE FROM {tbl}")
                except Exception:
                    pass

    def test_db_rename_updates_live_keeps_history_preserves_secret_admiral_aad_and_orders_outbox(self):
        gid = 821
        db.upsert_alliance_identities_sync([(1001, "ALP", "Alpha Prime")])
        db.save_alliances_sync([("ALP", "Alpha Prime", "AdmOne", 101, "DepOne", 102)])
        db.save_alliance_size_sync("ALP", 25)
        db.save_member_sync(gid, 101, 401, "ALP", "AdmOne", 1101)
        db.set_pronouns_sync(gid, 101, "they/them")
        db.add_confirmation_sync(gid, "ALP", 101, "AdmOne", "ok")
        db.update_confirmation_sync(gid, "ALP", forum_id=7001, card_id=7002)

        g_act = db.add_grant_sync(gid, "ALP", 103, "territory", 101)
        g_old = db.add_grant_sync(gid, "ALP", 104, "senate", 101)
        db.revoke_grant_sync(g_old, 101, "stepped down")

        did_old = db.create_draft_sync(gid, "14", "202612012000", [(1, "ALP", 5)], qoda_a="ALP")
        db.update_draft_sync(did_old, status="done", finished_at=time.time() - 1000)
        did_cur = db.create_draft_sync(gid, "15", "202701212000", [(1, "ALP", 5), (2, "BRV", 5)], qoda_a="ALP")
        db.update_draft_sync(did_cur, status="running")
        aid_pend = db.create_amend_sync(did_cur, {"ALP": []}, ["ALP"], ["diff"], 900)

        key = os.urandom(32)
        pid = db.create_proposal_sync(gid, "admiral", 101, "ALP", "Title", "Body", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(gid, "admiral", pid, "Title", json.dumps(["Yes", "No"]), False,
                                  time.time(), time.time() + 3600, json.dumps(["ALP", "BRV"]),
                                  vt.key_check(key), json.dumps({"ALP": "101", "BRV": "201"}))
        sealed = vt.seal(key, vid, "ALP", 0)
        db.put_ballot_sync(vid, "ALP", 101, "ALP", sealed)

        db.queue_row_sync("update:Alliances", ["ALP", json.dumps({"Admiral": "AdmOne"})])
        db.set_state_sync(**{"admiral_notice:ALP": "1101"})

        res = db.rename_alliance_sync(gid, 1001, "ALP", "ALP2", "Alpha Two", reason="rename")
        self.assertTrue(res["ok"])

        self.assertEqual([r[0] for r in db.load_alliances_sync()], ["ALP2"])
        self.assertEqual(db.alliance_sizes_sync().get("ALP2"), 25)
        self.assertEqual(db.get_member_sync(gid, 101)["tag"], "ALP2")
        self.assertIsNotNone(db.get_confirmation_sync(gid, "ALP2"))
        self.assertIsNone(db.get_confirmation_sync(gid, "ALP"))
        self.assertEqual(db.active_grants_sync(gid, user_id=103)[0]["tag"], "ALP2")
        self.assertEqual(db.draft_slots_sync(did_cur)[0]["tag"], "ALP2")
        self.assertEqual(db.get_draft_sync(did_cur)["qoda_a"], "ALP2")
        self.assertEqual(db.get_amend_sync(aid_pend)["status"], "cancelled")

        with db._conn() as conn:
            rev_tag = conn.execute("SELECT tag FROM role_grants WHERE id = ?", (g_old,)).fetchone()[0]
        self.assertEqual(rev_tag, "ALP")
        self.assertEqual(db.draft_slots_sync(did_old)[0]["tag"], "ALP")
        self.assertEqual(db.get_draft_sync(did_old)["qoda_a"], "ALP")

        ballot = db.get_ballot_sync(vid, "ALP")
        self.assertIsNotNone(ballot)
        self.assertEqual(ballot["owner"], "ALP")
        self.assertEqual(vt.unseal(key, vid, ballot["owner"], ballot["sealed"]), 0)

        outbox = [(tab, row) for _id, tab, row in db.pending_rows_sync() if tab == "update:Alliances"]
        self.assertGreaterEqual(len(outbox), 2)
        self.assertEqual(outbox[0][1][0], "ALP")
        self.assertEqual(json.loads(outbox[0][1][1])["Tag"], "ALP2")
        self.assertEqual(outbox[1][1][0], "ALP2")

        hist = db.tag_history_sync(1001)
        self.assertEqual((hist[0]["old_tag"], hist[0]["new_tag"]), ("ALP", "ALP2"))
        self.assertEqual(db.get_state_sync().get("admiral_notice:ALP2"), "1101")

    def test_rename_cog_applies_discord_nicknames_forum_sheet_and_admin_log(self):
        gid = 822
        db.upsert_alliance_identities_sync([(1005, "ALP", "Alpha Prime")])
        db.save_alliances_sync([("ALP", "Alpha Prime", "AdmOne", 101, "", None)])
        db.save_member_sync(gid, 101, 401, "ALP", "AdmOne", 1101)
        db.set_pronouns_sync(gid, 101, "she/her")
        db.add_confirmation_sync(gid, "ALP", 101, "AdmOne", "ok")
        db.update_confirmation_sync(gid, "ALP", forum_id=7005, card_id=7006)

        bot = MagicMock()
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"ALP": sheets.Alliance("Alpha Prime", "ALP", "AdmOne", 101)}
        bot.get_cog = MagicMock(side_effect=lambda name: fake_sheet if name == "SheetCog" else None)

        member = MagicMock(id=101, display_name="[ALP] AdmOne (she/her)", edit=AsyncMock())
        forum = MagicMock(id=7005, name="✅〢alp", edit=AsyncMock(), move=AsyncMock())
        admin_ch = MagicMock(send=AsyncMock())
        guild = MagicMock(id=gid)
        guild.get_member = MagicMock(side_effect=lambda uid: member if uid == 101 else None)
        guild.get_channel = MagicMock(side_effect=lambda cid: forum if cid == 7005 else None)

        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch("bot401.cogs.roe.forum_map", return_value={"ALP2": forum}), \
                patch("bot401.cogs.roe.place_forum", AsyncMock()):
            ok = asyncio.run(cog.rename_alliance(guild, 1005, "ALP", "ALP2", "Alpha Two"))

        self.assertTrue(ok)
        self.assertIn("ALP2", fake_sheet.alliances)
        self.assertNotIn("ALP", fake_sheet.alliances)
        member.edit.assert_awaited_once()
        self.assertEqual(member.edit.await_args.kwargs["nick"], "[ALP2] AdmOne (she/her)")
        forum.edit.assert_awaited_once()
        self.assertEqual(forum.edit.await_args.kwargs["name"], "✅〢alp2")
        admin_ch.send.assert_awaited_once()

    def test_2a_prior_upsert_from_ranking_or_snapshot_does_not_consume_rename(self):
        """R50 2a: Läuft vor daily() ein upsert_alliance_identities (z.B. /draft ranking oder Snapshot),
        bleibt applied_tag auf ALP und check_alliance_changes() führt die Umbenennung trotzdem aus."""
        gid = 823
        db.upsert_alliance_identities_sync([(1010, "ALP", "Alpha Prime")])
        db.save_alliances_sync([("ALP", "Alpha Prime", "AdmOne", 101, "", None)])
        db.save_member_sync(gid, 101, 401, "ALP", "AdmOne", 1101)
        # Vor-Upsert wie aus write_ranking() / capture_snapshot() mit neuem Live-Kürzel ALP2:
        db.upsert_alliance_identities_sync([(1010, "ALP2", "Alpha Two")])

        bot = MagicMock()
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"ALP": sheets.Alliance("Alpha Prime", "ALP", "AdmOne", 101)}
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        member = MagicMock(id=101, display_name="[ALP] AdmOne", edit=AsyncMock())
        # Paket 5.1: "Alpha Prime" -> "Alpha Two" ist nicht ähnlich - die Karte "Request RoE" wird gepostet
        admin_ch = MagicMock(send=AsyncMock(return_value=MagicMock(id=5501, channel=MagicMock(id=5502))))
        guild = MagicMock(id=gid, forums=[])
        guild.get_member = MagicMock(side_effect=lambda uid: member if uid == 101 else None)
        guild.get_channel = MagicMock(return_value=None)
        guild.get_channel_or_thread = guild.get_channel

        cog.pro.alliances = AsyncMock(return_value={"ALP2": stfc.AllianceInfo(1010, "ALP2", "Alpha Two", 401)})
        cog.pro.players = AsyncMock(return_value={
            1101: stfc.Player(player_id=1101, name="AdmOne", tag="ALP2", rank="Admiral", level=50, joined="2026-01-01", server=401)
        })

        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch.object(rename, "PAUSE_SECONDS", 0):
            count = asyncio.run(cog.check_alliance_changes(guild))

        self.assertEqual(count, 1)
        self.assertIn("ALP2", fake_sheet.alliances)
        self.assertNotIn("ALP", fake_sheet.alliances)
        self.assertEqual(db.get_member_sync(gid, 101)["tag"], "ALP2")
        member.edit.assert_awaited_once()
        self.assertEqual(member.edit.await_args.kwargs["nick"], "[ALP2] AdmOne")

    def test_2b_running_secret_admiral_vote_survives_rename_through_check_seats_and_end_vote(self):
        """R50 2b: Während einer laufenden geheimen Admiral-Abstimmung benennt sich ALP -> ALP2 um.
        check_seats() verliert den Sitz NICHT, und end_vote() zählt den versiegelten Stimmzettel von ALP mit!"""
        gid = 824
        now = time.time()
        db.upsert_alliance_identities_sync([(1020, "ALP", "Alpha Prime"), (1021, "BRV", "Bravo Fleet")])
        db.save_alliances_sync([
            ("ALP", "Alpha Prime", "AdmA", 101, "", None),
            ("BRV", "Bravo Fleet", "AdmB", 201, "", None),
        ])
        db.save_member_sync(gid, 101, 401, "ALP", "AdmA", 1101)
        db.save_member_sync(gid, 201, 401, "BRV", "AdmB", 2201)

        key = os.urandom(32)
        pid = db.create_proposal_sync(gid, "admiral", 101, "ALP", "Admiral Vote", "Body",
                                      json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(gid, "admiral", pid, "Admiral Vote", json.dumps(["Yes", "No"]), False,
                                  now - 60, now + 3600, json.dumps(["ALP", "BRV"]),
                                  vt.key_check(key), json.dumps({"ALP": "101", "BRV": "201"}))
        db.put_ballot_sync(vid, "ALP", 101, "ALP", vt.seal(key, vid, "ALP", 0))
        db.put_ballot_sync(vid, "BRV", 201, "BRV", vt.seal(key, vid, "BRV", 0))

        # Allianz ALP benennt sich mitten in der Abstimmung zu ALP2 um
        res = db.rename_alliance_sync(gid, 1020, "ALP", "ALP2", "Alpha Two", reason="rename")
        self.assertTrue(res["ok"])

        bot = MagicMock()
        fake_sheet = MagicMock()
        fake_sheet.alliances = {
            "ALP2": sheets.Alliance("Alpha Two", "ALP2", "AdmA", 101),
            "BRV": sheets.Alliance("Bravo Fleet", "BRV", "AdmB", 201),
        }
        fake_sheet.queue = AsyncMock()
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        m_a = MagicMock(id=101, bot=False)
        m_b = MagicMock(id=201, bot=False)
        guild = MagicMock(id=gid)
        guild.get_member = MagicMock(side_effect=lambda uid: {101: m_a, 201: m_b}.get(uid))

        vcog = votes_mod.VotesCog(bot)
        vcog._admin = AsyncMock()
        vcog.refresh_vote = AsyncMock()
        vcog.refresh_card = AsyncMock()
        vcog.refresh_rounds = AsyncMock()
        vcog.archive = AsyncMock(return_value=None)
        vcog.notes = AsyncMock()

        # 1) check_seats() darf bei reiner Umbenennung KEINEN Sitzverlust für ALP melden!
        v = db.get_vote_sync(vid)
        lines = asyncio.run(vcog.check_seats(guild, v))
        self.assertEqual(lines, [])
        self.assertEqual(json.loads(db.get_vote_sync(vid)["seats"]), {"ALP": "101", "BRV": "201"})

        # 2) end_vote() entschlüsselt und zählt BEIDE Stimmen (ALP + BRV = 2/2 Yes -> passed)!
        with patch.object(vcog, "_key", AsyncMock(return_value=key)):
            asyncio.run(vcog.end_vote(guild, db.get_vote_sync(vid)))

        finished = db.get_vote_sync(vid)
        self.assertEqual(finished["status"], "done")
        result = json.loads(finished["result"])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["eligible"], 2)
        self.assertEqual(result["counts"], [2, 0])
        self.assertEqual(result["tag"], vt.TAG_PASSED)

    def test_2b_running_admiral_vote_rename_plus_new_admiral_hands_seat_to_new_admiral(self):
        """R50 2b (Zusatz): Bei Kürzel- UND Führungswechsel während laufender Admiral-Abstimmung geht der Sitz
        an den neuen Admiral über; die Stimme bleibt bei der Allianz und wird mitgezählt."""
        gid = 825
        now = time.time()
        db.upsert_alliance_identities_sync([(1022, "ALP", "Alpha Prime"), (1023, "BRV", "Bravo Fleet")])
        db.save_alliances_sync([
            ("ALP", "Alpha Prime", "OldAdm", 101, "", None),
            ("BRV", "Bravo Fleet", "AdmB", 201, "", None),
        ])
        db.save_member_sync(gid, 101, 401, "ALP", "OldAdm", 1101)
        db.save_member_sync(gid, 104, 401, "ALP", "NewAdm", 1104)
        db.save_member_sync(gid, 201, 401, "BRV", "AdmB", 2201)

        key = os.urandom(32)
        pid = db.create_proposal_sync(gid, "admiral", 101, "ALP", "Vote 2", "Body", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(gid, "admiral", pid, "Vote 2", json.dumps(["Yes", "No"]), False,
                                  now - 60, now + 3600, json.dumps(["ALP", "BRV"]),
                                  vt.key_check(key), json.dumps({"ALP": "101", "BRV": "201"}))
        db.put_ballot_sync(vid, "ALP", 101, "ALP", vt.seal(key, vid, "ALP", 0))

        # Rename ALP -> ALP2 UND Admiral 101 -> 104
        db.rename_alliance_sync(gid, 1022, "ALP", "ALP2", "Alpha New", reason="rename_and_leader")

        bot = MagicMock()
        fake_sheet = MagicMock()
        fake_sheet.alliances = {
            "ALP2": sheets.Alliance("Alpha New", "ALP2", "NewAdm", 104),
            "BRV": sheets.Alliance("Bravo Fleet", "BRV", "AdmB", 201),
        }
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        guild = MagicMock(id=gid)
        guild.get_member = MagicMock(side_effect=lambda uid: MagicMock(id=uid, bot=False) if uid in (101, 104, 201) else None)

        vcog = votes_mod.VotesCog(bot)
        vcog._admin = AsyncMock()
        vcog.refresh_vote = AsyncMock()

        lines = asyncio.run(vcog.check_seats(guild, db.get_vote_sync(vid)))
        self.assertTrue(any("101" in l for l in lines))
        self.assertTrue(any("104" in l for l in lines))
        self.assertEqual(json.loads(db.get_vote_sync(vid)["seats"])["ALP"], "104")
        # Bestehender Stimmzettel der Allianz bleibt erhalten!
        self.assertIsNotNone(db.get_ballot_sync(vid, "ALP"))

    def test_2c_ring_swap_or_occupied_target_sends_single_admin_alert_without_daily_spam(self):
        """R50 2c: Belegtes Ziel-Kürzel / Ringtausch (ALP <-> BRV) meldet genau EINMAL an Admins (kein täglicher Spam)."""
        gid = 826
        db.upsert_alliance_identities_sync([(1030, "ALP", "Alpha"), (1031, "BRV", "Bravo")])
        db.save_alliances_sync([
            ("ALP", "Alpha", "AdmA", 101, "", None),
            ("BRV", "Bravo", "AdmB", 201, "", None),
        ])

        bot = MagicMock()
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {
            "ALP": sheets.Alliance("Alpha", "ALP", "AdmA", 101),
            "BRV": sheets.Alliance("Bravo", "BRV", "AdmB", 201),
        }
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        admin_ch = MagicMock(send=AsyncMock())
        guild = MagicMock(id=gid, forums=[])
        guild.get_member = MagicMock(return_value=None)
        guild.get_channel = MagicMock(return_value=None)
        guild.get_channel_or_thread = guild.get_channel

        # Ringtausch auf stfc.pro: 1030 hat jetzt BRV, 1031 hat jetzt ALP
        cog.pro.alliances = AsyncMock(return_value={
            "BRV": stfc.AllianceInfo(1030, "BRV", "Alpha", 401),
            "ALP": stfc.AllianceInfo(1031, "ALP", "Bravo", 401),
        })
        cog.pro.players = AsyncMock(return_value={})

        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch.object(rename, "PAUSE_SECONDS", 0):
            # Tag 1: beide Konflikte werden je EINMAL an Admins gemeldet
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 0)
            self.assertEqual(admin_ch.send.await_count, 2)
            # Tag 2: gleicher Konflikt -> KEIN erneuter Admin-Spam!
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 0)
            self.assertEqual(admin_ch.send.await_count, 2)

    def test_2d1_name_only_change_updates_sheet_memory_and_admin_log_keeping_roe(self):
        """R50 2d.1: Reine Namensänderung bei gleichem Kürzel wird automatisch übernommen, RoE bleibt gültig."""
        gid = 827
        db.upsert_alliance_identities_sync([(1040, "CRN", "Crown Old")])
        db.save_alliances_sync([("CRN", "Crown Old", "AdmC", 301, "", None)])
        db.add_confirmation_sync(gid, "CRN", 301, "AdmC", "ok")

        bot = MagicMock()
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"CRN": sheets.Alliance("Crown Old", "CRN", "AdmC", 301)}
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        admin_ch = MagicMock(send=AsyncMock())
        guild = MagicMock(id=gid, forums=[])
        guild.get_member = MagicMock(return_value=None)
        guild.get_channel = MagicMock(return_value=None)
        guild.get_channel_or_thread = guild.get_channel

        cog.pro.alliances = AsyncMock(return_value={"CRN": stfc.AllianceInfo(1040, "CRN", "Crown Reborn", 401)})
        cog.pro.players = AsyncMock(return_value={})

        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch.object(rename, "PAUSE_SECONDS", 0):
            count = asyncio.run(cog.check_alliance_changes(guild))

        self.assertEqual(count, 1)
        self.assertEqual(fake_sheet.alliances["CRN"].name, "Crown Reborn")
        self.assertEqual(db.load_alliances_sync()[0][1], "Crown Reborn")
        self.assertIsNotNone(db.get_confirmation_sync(gid, "CRN"))
        outbox = [(tab, row) for _id, tab, row in db.pending_rows_sync() if tab == "update:Alliances"]
        self.assertEqual(outbox[0][1][0], "CRN")
        self.assertEqual(json.loads(outbox[0][1][1])["Alliance"], "Crown Reborn")
        admin_ch.send.assert_awaited_once()

    def test_r51_2a_foreign_alliance_ignored_draft_only_handled_and_sheet_collision_alerted(self):
        """R51 2a:
        1) Fremde Allianz (XYZ -> XYZ2, weder im Sheet noch Draft/Discord/RoE): kein stfc.pro-Spielerabruf, kein Rename, kein Admin-Log!
        2) Allianz nur im laufenden Draft ohne Sheet-Eintrag (DRF -> DRF2): wird umbenannt (ohne falsche RoE-Meldung & ohne Sheet-Outbox)!
        3) Fremde Allianz übernimmt Kürzel einer Sheet-Allianz (FOR -> ALP): Konflikt wird genau EINMAL an Admins gemeldet!"""
        gid = 828
        db.upsert_alliance_identities_sync([
            (1050, "ALP", "Alpha Sheet"),
            (1051, "XYZ", "Foreign One"),
            (1052, "DRF", "Draft Only"),
            (1053, "FOR", "Foreign Two"),
        ])
        db.save_alliances_sync([("ALP", "Alpha Sheet", "AdmA", 101, "", None)])
        did = db.create_draft_sync(gid, "15", "202701212000", [(1, "ALP", 5), (2, "DRF", 5)])
        db.update_draft_sync(did, status="running")

        bot = MagicMock()
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"ALP": sheets.Alliance("Alpha Sheet", "ALP", "AdmA", 101)}
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        admin_ch = MagicMock(send=AsyncMock())
        guild = MagicMock(id=gid, forums=[])
        guild.get_member = MagicMock(return_value=None)
        guild.get_channel = MagicMock(return_value=None)
        guild.get_channel_or_thread = guild.get_channel

        # Fall 1: Nur fremde Allianz XYZ -> XYZ2
        cog.pro.alliances = AsyncMock(return_value={
            "ALP": stfc.AllianceInfo(1050, "ALP", "Alpha Sheet", 401),
            "XYZ2": stfc.AllianceInfo(1051, "XYZ2", "Foreign One New", 401),
            "DRF": stfc.AllianceInfo(1052, "DRF", "Draft Only", 401),
            "FOR": stfc.AllianceInfo(1053, "FOR", "Foreign Two", 401),
        })
        cog.pro.players = AsyncMock(return_value={})

        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch.object(rename, "PAUSE_SECONDS", 0):
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 0)
            cog.pro.players.assert_not_awaited()
            admin_ch.send.assert_not_awaited()
            self.assertEqual(db.get_alliance_identity_sync(1051)["applied_tag"], "XYZ2")

            # Fall 2: Draft-Allianz ohne Sheet-Eintrag DRF -> DRF2 wird umbenannt
            cog.pro.alliances = AsyncMock(return_value={
                "ALP": stfc.AllianceInfo(1050, "ALP", "Alpha Sheet", 401),
                "XYZ2": stfc.AllianceInfo(1051, "XYZ2", "Foreign One New", 401),
                "DRF2": stfc.AllianceInfo(1052, "DRF2", "Draft Only Renamed", 401),
                "FOR": stfc.AllianceInfo(1053, "FOR", "Foreign Two", 401),
            })
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 1)
            self.assertEqual([s["tag"] for s in db.draft_slots_sync(did)], ["ALP", "DRF2"])
            self.assertEqual(admin_ch.send.await_count, 1)
            desc = admin_ch.send.await_args.kwargs["embed"].description
            self.assertNotIn("RoE confirmation remains valid", desc)
            # Kein Sheet-Outbox-Eintrag für DRF (nicht im Sheet!)
            self.assertEqual([r for _i, tab, r in db.pending_rows_sync() if tab == "update:Alliances"], [])

            # Fall 3: Fremde Allianz FOR kollidiert mit Sheet-Allianz ALP -> einmaliger Konflikt-Hinweis, 0 Spielerabrufe!
            cog.pro.players.reset_mock()
            cog.pro.alliances = AsyncMock(return_value={
                "ALP": stfc.AllianceInfo(1053, "ALP", "Foreign Colliding", 401),
                "XYZ2": stfc.AllianceInfo(1051, "XYZ2", "Foreign One New", 401),
                "DRF2": stfc.AllianceInfo(1052, "DRF2", "Draft Only Renamed", 401),
            })
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 0)
            cog.pro.players.assert_not_awaited()
            self.assertEqual(admin_ch.send.await_count, 2)
            # Zweiter Lauf: kein erneuter Spam
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 0)
            self.assertEqual(admin_ch.send.await_count, 2)


if __name__ == "__main__":
    unittest.main()
