"""Review-Runde 11: beide Qoda-Halter in derselben neuen Allianz, Werte ab dem Start im Draft, Auslassen beim Start erst
nach Bestätigung, Wiederholungen je Erinnerungsschritt, Pausengründe in /draft status, Erinnerungsnachrichten beim
Schließen löschen."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from bot401 import db, reminders  # noqa: E402
from bot401.cogs import draft  # noqa: E402


class BothHoldersIntoOneTests(unittest.TestCase):
    def setUp(self):
        db.init()

    @patch.object(draft, "MERGE_NEW_AT_START", True)
    def test_z_becomes_a_and_the_next_eligible_becomes_b(self):
        c = cog(live())
        rid = frozen_ranking(11101, c)
        old = {str(600 + i): [(600 + i) * 10] for i in range(8)}
        old.update({"602": [6020, 6021], "605": [6050, 6051]})
        db.update_ranking_sync(rid, rosters=json.dumps(old), qoda_a_id=602, qoda_b_id=605, qoda_hand=1)
        now_live = live()
        now_live["A2"] = SimpleNamespace(alliance_id=602, tag="A2", name="x", power=1, players=2)
        now_live["A5"] = SimpleNamespace(alliance_id=605, tag="A5", name="x", power=1, players=2)
        now_live["ZN"] = SimpleNamespace(alliance_id=699, tag="ZN", name="new", power=1, players=6)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
        members = {699: {6020, 6021, 6050, 6051, 1}, 602: {9}, 605: {8}}
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: members.get(i, {i * 10}) for i in ids})
        plan = asyncio.run(c.start_plan_from(MagicMock(id=11101), db.get_ranking_sync(rid)))
        self.assertEqual(plan["a"], "ZN")
        self.assertIsNotNone(plan["b"])
        self.assertNotEqual(plan["b"], "ZN")


class ValuesInDraftTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_values_are_copied_at_the_start_and_stay(self):
        c = cog(live())
        rid = frozen_ranking(11201, c)
        values = json.loads(db.get_ranking_sync(rid)["rule_values"])
        values["hours"] = 9
        db.update_ranking_sync(rid, rule_values=json.dumps(values))
        did = db.create_draft_sync(11201, "15", "202701212000", [], begin_at=time.time() + 60, ranking_id=rid)
        self.assertIsNone(db.get_draft_sync(did)["frozen_values"])          # geplant: folgt noch dem Ranking
        db.update_draft_sync(did, status="launching")
        self.assertTrue(db.fill_draft_slots_sync(did, [(1, "A0", 5)], None, None, []))
        values["hours"] = 3                                                    # später geändert
        db.update_ranking_sync(rid, rule_values=json.dumps(values))
        self.assertEqual(asyncio.run(c.turn_hours(db.get_draft_sync(did))), 9)

    def test_an_immediate_start_is_linked_and_copied_at_once(self):
        c = cog(live())
        rid = frozen_ranking(11202, c)
        did = db.create_draft_sync(11202, "15", "202701212000", [(1, "A0", 5)], launching=True, ranking_id=rid)
        self.assertEqual(db.get_draft_sync(did)["frozen_values"], db.get_ranking_sync(rid)["rule_values"])


class RecheckMissingTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def scheduled(self, gid):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        did = db.create_draft_sync(gid, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.load_map = AsyncMock(return_value=MagicMock())
        c.reset_channels = AsyncMock(return_value=[])
        c.kickoff = AsyncMock()
        c.post_qoda_card = AsyncMock()
        c.start_lock = asyncio.Lock()
        c.launching = set()
        c._admin.reset_mock()
        c.bot.get_cog("RenameCog").pro.alliance_page = AsyncMock(return_value=("gone", None))   # R18-9: Einzelseite
        c.post_registered_card = AsyncMock()
        return c, rid, did

    def test_a_first_time_missing_alliance_is_checked_again_before_it_is_left_out(self):
        c, rid, did = self.scheduled(11301)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=live(skip={3}))   # A3 fehlt erstmals
        asyncio.run(c.launch(MagicMock(id=11301), db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        self.assertEqual(d["status"], "scheduled")
        self.assertGreater(d["begin_at"], time.time() + 60)
        self.assertEqual(db.draft_slots_sync(did), [])
        self.assertIn("[A3] not found", c._admin.await_args.args[1])
        c.kickoff.assert_not_awaited()
        # 30 Min später fehlt A3 wieder: R18-9 - Admin-Karte „Drop/Keep“, der Start wartet; nach „Drop“ fällt A3 weg
        asyncio.run(c.launch(MagicMock(id=11301), db.get_draft_sync(did)))
        self.assertEqual(db.get_draft_sync(did)["status"], "scheduled")
        self.assertEqual(len(db.open_cards_sync(11301, did, "start_missing")), 1)
        c.kickoff.assert_not_awaited()
        db.set_start_missing_choice_sync(rid, "A3", "drop")
        asyncio.run(c.launch(MagicMock(id=11301), db.get_draft_sync(did)))
        tags = [s["tag"] for s in db.draft_slots_sync(did)]
        self.assertNotIn("A3", tags)
        c.kickoff.assert_awaited_once()

    def test_an_alliance_the_monitor_already_reported_is_left_out_at_once(self):
        c, rid, did = self.scheduled(11302)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=live(skip={3}))
        asyncio.run(c.launch(MagicMock(id=11302), db.get_draft_sync(did)))
        # R18-9: keine zweite 30-Min-Prüfung, aber die Admins bestätigen den Wegfall (Karte)
        self.assertEqual(len(db.open_cards_sync(11302, did, "start_missing")), 1)
        db.set_start_missing_choice_sync(rid, "A3", "drop")
        asyncio.run(c.launch(MagicMock(id=11302), db.get_draft_sync(did)))
        self.assertNotIn("A3", [s["tag"] for s in db.draft_slots_sync(did)])
        c.kickoff.assert_awaited_once()


class ReminderStepRetryTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_every_step_gets_its_own_retries(self):
        now = time.time()
        rid = db.create_reminder_sync(11401, "r11_steps", "start", now - 10, [0], every=60, now=now - 10)
        for step in range(5):                                # je Schritt ein Fehlschlag
            self.assertTrue(db.retry_reminder_sync(rid, step, now))
        self.assertEqual(db.get_reminder_sync(rid)["data"]["fails"], 1)


class StatusAndCloseTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_status_shows_the_pause_reasons(self):
        c = cog(live())
        did = db.create_draft_sync(11501, "15", "202701212000", [(1, "A0", 5)])
        db.update_draft_sync(did, status="running")
        db.pause_draft_sync(did, "help")
        db.pause_draft_sync(did, "manual")
        c._current = AsyncMock(return_value=db.get_draft_sync(did))
        c.map = MagicMock()
        i = MagicMock(guild_id=11501)
        i.response.send_message = AsyncMock()
        asyncio.run(draft.DraftCog.status.callback(c, i))
        self.assertIn("help, manual", i.response.send_message.await_args.args[0])

    def test_closing_a_draft_deletes_its_reminder_messages(self):
        c = cog(live())
        did = db.create_draft_sync(11502, "15", "202701212000", [(1, "A0", 5)])
        rid = db.create_reminder_sync(11502, "r11_msg", "start", time.time(), [10], draft_id=did)
        db.add_reminder_message_sync(rid, 55, 66)
        channel = MagicMock()
        channel.get_partial_message.return_value.delete = AsyncMock()
        guild = MagicMock(id=11502)
        guild.get_channel.side_effect = lambda cid: channel if cid == 55 else None
        asyncio.run(c.close_all_cards(guild, did, "cancel"))
        channel.get_partial_message.assert_called_with(66)
        channel.get_partial_message.return_value.delete.assert_awaited_once()


class OpusRound11Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_moved_season_start_without_a_name_keeps_the_season(self):
        c = cog(live())
        rid = frozen_ranking(11601, c)
        start = db.get_ranking_sync(rid)["season_start"]
        self.assertEqual(asyncio.run(c.season_name_for(11601, start + 86400)), "15")       # verschoben
        self.assertNotEqual(asyncio.run(c.season_name_for(11601, start + 84 * 86400)), "15")   # nächste Season

    def test_start_failed_never_overwrites_a_cancelled_draft(self):
        c = cog(live())
        did = db.create_draft_sync(11602, "15", "202701212000", [(1, "A0", 5)], launching=True)
        db.update_draft_sync(did, status="cancelled")
        asyncio.run(c.start_failed(MagicMock(id=11602), db.get_draft_sync(did), RuntimeError("x")))
        self.assertEqual(db.get_draft_sync(did)["status"], "cancelled")
        c._admin.assert_not_awaited()

    def test_the_bot_starts_by_itself_when_stfc_answers_while_the_card_is_open(self):
        c = cog(live())
        did = db.create_draft_sync(11603, "15", "202701212000", [], begin_at=time.time() + 60)
        cid = db.hold_for_card_sync(did, 11603, "start_unchecked", {"season": "15"})
        c._strip_card = AsyncMock()
        guild = MagicMock(id=11603)
        self.assertTrue(asyncio.run(c.stfc_back_while_card_open(guild)))
        self.assertIsNotNone(db.get_draft_sync(did)["begin_at"])
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        self.assertFalse(asyncio.run(c.stfc_back_while_card_open(guild)))           # nur einmal

    def test_still_down_keeps_the_card(self):
        c = cog(None)
        did = db.create_draft_sync(11604, "15", "202701212000", [], begin_at=time.time() + 60)
        cid = db.hold_for_card_sync(did, 11604, "start_unchecked", {"season": "15"})
        self.assertFalse(asyncio.run(c.stfc_back_while_card_open(MagicMock(id=11604))))
        self.assertEqual(db.get_card_sync(cid)["status"], "open")

    def test_merge_into_new_is_only_reported_until_v2(self):
        c = cog(live())
        rid = frozen_ranking(11605, c)
        old = {str(600 + i): [(600 + i) * 10] for i in range(8)}
        old.update({"602": [6020, 6021], "605": [6050, 6051]})
        db.update_ranking_sync(rid, rosters=json.dumps(old))
        now_live = live()
        now_live["A2"] = SimpleNamespace(alliance_id=602, tag="A2", name="x", power=1, players=2)
        now_live["A5"] = SimpleNamespace(alliance_id=605, tag="A5", name="x", power=1, players=2)
        now_live["ZN"] = SimpleNamespace(alliance_id=699, tag="ZN", name="new", power=1, players=6)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
        members = {699: {6020, 6021, 6050, 6051, 1}, 602: {9}, 605: {8}}
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: members.get(i, {i * 10}) for i in ids})
        plan = asyncio.run(c.start_plan_from(MagicMock(id=11605), db.get_ranking_sync(rid)))
        tags = [tag for _r, tag, _n in plan["slots"]]
        self.assertIn("A2", tags)
        self.assertIn("A5", tags)
        self.assertNotIn("ZN", tags)


if __name__ == "__main__":
    unittest.main()
