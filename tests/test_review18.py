"""Runde 18: Mindestrestzeit nach dem Fortsetzen, „Repick“ auf der Hilfe-Karte, fortgesetzte 3-Min-Prüfung nach einem
Neustart, Einzelprüfung fehlender Allianzen beim Start (eigene Seite, Admin-Karte „Drop/Keep“), Basis aus dem
Ranking-Datensatz beim Nachholen des Start-Snapshots und Karte bei Schwund > 30 % ohne erkannte Fusion. Offline,
erfundene Kürzel."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, stfc  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from bot401.texts import T, TR, t  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_draft_r47_b2 import _alliance  # noqa: E402
from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_paket26 import SPEC, cog_for as help_cog  # noqa: E402
from test_paket4 import cog_for  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from test_territory import I  # noqa: E402


def setUpModule():
    draft.AUTO_HEALTH_ACTIONS = True


class ResumeLeftTests(unittest.TestCase):
    def test_resume_left_is_at_least_one_hour(self):
        self.assertEqual(db.resume_left(0), 0)
        self.assertEqual(db.resume_left(60), db.MIN_RESUME_LEFT)
        self.assertEqual(db.resume_left(7200), 7200)

    def test_unpause_gives_the_turn_at_least_one_hour(self):
        did = setup_running_draft(18101, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 60)
        db.pause_draft_sync(did, "manual")
        now = time.time()
        db.unpause_draft_sync(did, now=now)
        slot = db.draft_slots_sync(did)[0]
        self.assertGreaterEqual(slot["deadline"], now + db.MIN_RESUME_LEFT - 1)

    def test_a_long_rest_stays_as_it_was(self):
        did = setup_running_draft(18102, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 5 * 3600)
        db.pause_draft_sync(did, "manual")
        now = time.time()
        db.unpause_draft_sync(did, now=now)
        left = db.draft_slots_sync(did)[0]["deadline"] - now
        self.assertGreater(left, 4.9 * 3600)
        self.assertLess(left, 5.1 * 3600)


class RepickTests(unittest.TestCase):
    def test_repick_gives_the_turn_back_without_a_stored_pick(self):
        gid = 18201
        did = setup_running_draft(gid, SPEC)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="active", deadline=time.time() + 3600)
        rev = db.get_draft_sync(did)["revision"]
        db.update_slot_sync(did, 2, rejected_json=json.dumps({"picks": [I["E"], I["F"]], "by": 7, "rev": rev}))
        c = help_cog()
        asyncio.run(c.help_click(make_interaction(gid, 7), did, 2, rev, "s"))
        [card] = db.open_cards_sync(gid, did, "help")
        asyncio.run(c.help_card_click(make_interaction(gid, 1, admin=True), card["id"], "repick"))
        slot = db.draft_slots_sync(did)[1]
        self.assertEqual(slot["status"], "active")
        self.assertIsNone(slot["help_json"])
        self.assertIsNone(slot["rejected_json"])
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        self.assertEqual(c.post_turn.await_args.kwargs["note"], ("draft_turn_repick", {}))

    def test_help_card_offers_repick(self):
        c = help_cog()
        c.post_registered_card = draft.DraftCog.post_registered_card.__get__(c)
        sent = {}
        channel = MagicMock()
        channel.send = AsyncMock(side_effect=lambda **kw: sent.update(kw) or MagicMock(id=1, channel=channel))
        did = setup_running_draft(18202, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cid = db.open_card_sync(18202, did, "help", ref="1", data={"tag": "ALP", "rank": 1, "kind": "s",
                                                                   "picks": [I["A"]], "by": 7, "rev": 0})
        with patch("bot401.cogs.draft_help.admin_channel", return_value=channel):
            asyncio.run(c._post_help_card(MagicMock(id=18202), db.get_card_sync(cid)))
        ids = [item.custom_id for item in sent["view"].children]
        self.assertTrue(any(":repick:" in x for x in ids), ids)


class SubmittedResumeTests(unittest.TestCase):
    def test_the_submitted_pick_is_stored_while_it_is_checked(self):
        did = setup_running_draft(18301, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        c = cog_for()
        c.stage1 = AsyncMock(return_value=False)
        seen = {}

        async def look(*_a, **_k):
            seen.update(json.loads(db.draft_slots_sync(did)[0]["submitted_json"]))
            raise RuntimeError("stop")
        c.shortfall = AsyncMock(side_effect=look)
        with self.assertRaises(RuntimeError):
            asyncio.run(c.confirm_pick(MagicMock(id=18301), did, 1, [I["A"]], 7, reply=AsyncMock()))
        self.assertEqual((seen["picks"], seen["by"]), ([I["A"]], 7))
        self.assertIsNone(db.draft_slots_sync(did)[0]["submitted_json"])       # danach wieder leer

    def test_missed_after_a_restart_resumes_the_check_instead_of_moving_down(self):
        did = setup_running_draft(18302, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() - 5, submitted_at=time.time() - 600,
                            submitted_json=json.dumps({"picks": [I["A"]], "by": 7, "clicked": time.time() - 600}))
        c = cog_for()
        c._spawn = MagicMock(side_effect=lambda coro: coro.close())
        c.resume_submitted = MagicMock(return_value=MagicMock(close=MagicMock()))
        asyncio.run(c.missed(MagicMock(id=18302), db.get_draft_sync(did), db.draft_slots_sync(did)[0]))
        c.resume_submitted.assert_called_once_with(unittest.mock.ANY, did, 1)
        self.assertEqual(db.draft_slots_sync(did)[0]["status"], "active")       # nicht nach unten gerückt

    def test_a_failed_resumed_check_tells_the_person_and_keeps_an_hour(self):
        did = setup_running_draft(18303, SPEC)
        clicked = time.time() - 600
        db.update_slot_sync(did, 1, status="active", deadline=time.time() - 5,
                            submitted_json=json.dumps({"picks": [I["A"]], "by": 7, "clicked": clicked}))
        c = cog_for()
        c.say = AsyncMock()

        async def rejected(*_a, **_k):
            await db.update_slot(did, 1, submitted_at=None, submitted_json=None)
            return "rejected"
        c.confirm_pick = AsyncMock(side_effect=rejected)
        asyncio.run(c.resume_submitted(MagicMock(id=18303), did, 1))
        self.assertGreaterEqual(db.draft_slots_sync(did)[0]["deadline"], time.time() + db.MIN_RESUME_LEFT - 5)
        self.assertEqual(c.say.await_args.args[1], "draft_resume_check_failed")
        self.assertEqual(c.say.await_args.kwargs["notify"], [7])
        self.assertAlmostEqual(c.confirm_pick.await_args.kwargs["clicked"], clicked)   # ursprünglicher Klick


class SubmittedResumeRaceTests(unittest.TestCase):
    def test_missed_does_not_start_a_second_check_while_one_runs_here(self):
        did = setup_running_draft(18304, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() - 5, submitted_at=time.time() - 600,
                            submitted_json=json.dumps({"picks": [I["A"]], "by": 7, "clicked": time.time() - 600}))
        c = cog_for()
        c._checking = {(did, 1)}                                                # Prüfung läuft noch (langsam)
        c._spawn = MagicMock()
        asyncio.run(c.missed(MagicMock(id=18304), db.get_draft_sync(did), db.draft_slots_sync(did)[0]))
        c._spawn.assert_not_called()
        self.assertEqual(db.draft_slots_sync(did)[0]["status"], "active")

    def test_a_cancelled_check_keeps_the_submission_for_the_restart(self):
        did = setup_running_draft(18305, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        c = cog_for()
        c.stage1 = AsyncMock(return_value=False)
        c.shortfall = AsyncMock(side_effect=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(c.confirm_pick(MagicMock(id=18305), did, 1, [I["A"]], 7, reply=AsyncMock()))
        self.assertIsNotNone(db.draft_slots_sync(did)[0]["submitted_json"])
        self.assertNotIn((did, 1), c._checking)

    def test_no_public_notice_when_the_draft_has_ended(self):
        did = setup_running_draft(18306, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() - 5,
                            submitted_json=json.dumps({"picks": [I["A"]], "by": 7, "clicked": time.time() - 600}))
        db.update_draft_sync(did, status="cancelled")
        c = cog_for()
        c.say = AsyncMock()
        c.confirm_pick = AsyncMock(return_value="inactive")
        asyncio.run(c.resume_submitted(MagicMock(id=18306), did, 1))
        c.say.assert_not_awaited()


class BoardChangedResumeTests(unittest.TestCase):
    def setup(self, gid, rev_shift):
        did = setup_running_draft(gid, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() - 5)
        rev = db.get_draft_sync(did)["revision"]
        db.update_slot_sync(did, 1, submitted_json=json.dumps(
            {"picks": [I["A"]], "by": 7, "clicked": time.time() - 600, "rev": rev - rev_shift}))
        c = cog_for()
        c.say = AsyncMock()
        c.confirm_pick = AsyncMock(return_value="saved")
        return did, c

    def test_the_click_stores_the_board_revision(self):
        did = setup_running_draft(18311, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        c = cog_for()
        c.stage1 = AsyncMock(return_value=False)
        seen = {}

        async def look(*_a, **_k):
            seen.update(json.loads(db.draft_slots_sync(did)[0]["submitted_json"]))
            raise RuntimeError("stop")
        c.shortfall = AsyncMock(side_effect=look)
        with self.assertRaises(RuntimeError):
            asyncio.run(c.confirm_pick(MagicMock(id=18311), did, 1, [I["A"]], 7, reply=AsyncMock()))
        self.assertEqual(seen["rev"], db.get_draft_sync(did)["revision"])

    def test_a_changed_board_discards_the_pick_and_asks_again(self):
        did, c = self.setup(18312, rev_shift=1)
        asyncio.run(c.resume_submitted(MagicMock(id=18312), did, 1))
        c.confirm_pick.assert_not_awaited()
        self.assertEqual(c.say.await_args.args[1], "draft_resume_board_changed")
        self.assertEqual(c.say.await_args.kwargs["notify"], [7])
        slot = db.draft_slots_sync(did)[0]
        self.assertIsNone(slot["submitted_json"])
        self.assertGreaterEqual(slot["deadline"], time.time() + db.MIN_RESUME_LEFT - 5)

    def test_the_same_board_continues_the_check(self):
        did, c = self.setup(18313, rev_shift=0)
        asyncio.run(c.resume_submitted(MagicMock(id=18313), did, 1))
        c.confirm_pick.assert_awaited_once()
        c.say.assert_not_awaited()


class HeldAllianceMonitorTests(unittest.TestCase):
    def setup(self, gid, page):
        did = setup_running_draft(gid, SPEC)
        db.save_draft_snapshot_sync(did, [(r, tag, 1000 + r, r * 10, [r * 10 + i for i in range(5)])
                                          for r, tag, _c in SPEC])
        db.update_slot_identity_sync(did, 4, held=1)                         # DLT beim Start gehalten
        rename = MagicMock()
        rename.pro.alliances = AsyncMock(return_value={tag: _alliance(1000 + r, tag, tag) for r, tag, _c in SPEC
                                                       if tag != "DLT"})
        rename.pro.alliance_page = AsyncMock(return_value=page)
        rename.pro.players = AsyncMock(return_value={})
        c = make_cog()
        c.bot.get_cog = MagicMock(side_effect=lambda name: rename if name == "RenameCog" else None)
        c.post_registered_card = AsyncMock()
        c._on_dissolved_detected = AsyncMock()
        return did, c

    def run_checks(self, gid, c):
        with patch.object(draft, "HEALTH_PAUSE", 0):
            for at in (50000.0, 50000.0 + 12 * 3600, 50000.0 + 24 * 3600 + 60):
                asyncio.run(c.check_draft_health(MagicMock(id=gid), now=at))

    def test_the_own_page_with_members_counts_as_present(self):
        did, c = self.setup(18701, ("ok", {1: MagicMock()}))
        self.run_checks(18701, c)
        snap = db.draft_snapshot_sync(did)[4]
        self.assertEqual((snap["missing_obs"], snap["dissolve_alerted_at"]), (0, None))
        c._on_dissolved_detected.assert_not_awaited()

    def test_gone_on_the_own_page_asks_the_admins_instead_of_dissolving(self):
        did, c = self.setup(18702, ("gone", None))
        self.run_checks(18702, c)
        snap = db.draft_snapshot_sync(did)[4]
        self.assertIsNone(snap["dissolve_alerted_at"])
        c._on_dissolved_detected.assert_not_awaited()
        [card] = db.open_cards_sync(18702, did, "held_gone")
        self.assertEqual(json.loads(card["data"])["tag"], "DLT")
        with patch.object(draft, "HEALTH_PAUSE", 0):                          # keine zweite Karte
            asyncio.run(c.check_draft_health(MagicMock(id=18702), now=50000.0 + 48 * 3600))
        self.assertEqual(len(db.open_cards_sync(18702, did, "held_gone")), 1)

    def test_dissolve_on_the_card_handles_it_like_a_detected_dissolution(self):
        did, c = self.setup(18703, ("gone", None))
        self.run_checks(18703, c)
        [card] = db.open_cards_sync(18703, did, "held_gone")
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.held_gone_click(make_interaction(18703, 1, admin=True), card["id"], "dissolve"))
        self.assertIsNotNone(db.draft_snapshot_sync(did)[4]["dissolve_alerted_at"])
        c._on_dissolved_detected.assert_awaited_once()

    def test_keep_on_the_card_leaves_it_in_the_draft(self):
        did, c = self.setup(18704, ("gone", None))
        self.run_checks(18704, c)
        [card] = db.open_cards_sync(18704, did, "held_gone")
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.held_gone_click(make_interaction(18704, 1, admin=True), card["id"], "keep"))
        with patch.object(draft, "HEALTH_PAUSE", 0):
            asyncio.run(c.check_draft_health(MagicMock(id=18704), now=50000.0 + 72 * 3600))
        self.assertIsNone(db.draft_snapshot_sync(did)[4]["dissolve_alerted_at"])
        self.assertEqual(db.open_cards_sync(18704, did, "held_gone"), [])
        c._on_dissolved_detected.assert_not_awaited()

    def test_back_in_the_server_list_closes_the_card(self):
        did, c = self.setup(18706, ("gone", None))
        self.run_checks(18706, c)
        [card] = db.open_cards_sync(18706, did, "held_gone")
        rename = c.bot.get_cog("RenameCog")
        rename.pro.alliances = AsyncMock(return_value={tag: _alliance(1000 + r, tag, tag) for r, tag, _c in SPEC})
        with patch.object(draft, "HEALTH_PAUSE", 0):
            asyncio.run(c.check_draft_health(MagicMock(id=18706), now=50000.0 + 30 * 3600))
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")
        self.assertIsNone(db.draft_snapshot_sync(did)[4]["held_alerted_at"])

    def test_after_the_card_no_more_page_calls(self):
        did, c = self.setup(18707, ("gone", None))
        self.run_checks(18707, c)
        rename = c.bot.get_cog("RenameCog")
        rename.pro.alliance_page.reset_mock()
        c._fetch_rosters = AsyncMock(return_value={})
        with patch.object(draft, "HEALTH_PAUSE", 0):
            for k in range(2):
                asyncio.run(c.check_draft_health(MagicMock(id=18707), now=50000.0 + (30 + 6 * k) * 3600))
        rename.pro.alliance_page.assert_not_awaited()
        c._fetch_rosters.assert_not_awaited()                                   # kein Fusions-Scan mehr

    def test_dissolve_when_the_alliance_is_back_does_nothing(self):
        did, c = self.setup(18708, ("gone", None))
        self.run_checks(18708, c)
        [card] = db.open_cards_sync(18708, did, "held_gone")
        c.bot.get_cog("RenameCog").pro.alliance_page = AsyncMock(return_value=("ok", {1: MagicMock()}))
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.held_gone_click(make_interaction(18708, 1, admin=True), card["id"], "dissolve"))
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")
        self.assertIsNone(db.draft_snapshot_sync(did)[4]["dissolve_alerted_at"])
        c._on_dissolved_detected.assert_not_awaited()

    def test_a_page_that_never_answers_still_ends_in_the_card(self):
        did, c = self.setup(18709, ("unreachable", None))
        self.run_checks(18709, c)
        self.assertEqual(len(db.open_cards_sync(18709, did, "held_gone")), 1)
        c._on_dissolved_detected.assert_not_awaited()

    def test_a_restart_with_taken_over_places_keeps_the_mark(self):
        db.init()
        c = cog(live(skip={1}))
        rid = frozen_ranking(18710, c)
        old = db.create_draft_sync(18710, "15", "202701212000", [(1, "A0", 5), (2, "A1", 5)], ranking_id=rid)
        db.save_draft_snapshot_sync(old, [(1, "A0", 600, None, [1]), (2, "A1", 601, None, [2])])
        db.update_slot_identity_sync(old, 2, held=1)
        did = db.create_draft_sync(18710, "15", "202701212000", [(1, "A0", 5), (2, "A1", 5)], ranking_id=rid)
        db.update_draft_sync(did, status="running", initial_ranking=json.dumps(
            [{"rank": 1, "tag": "A0", "stfc_id": 600}, {"rank": 2, "tag": "A1", "stfc_id": 601}]))
        c.bot.get_cog("RenameCog").pro.players = AsyncMock(return_value={5: MagicMock(rank="Member", player_id=5)})
        with patch.object(draft, "SNAPSHOT_PAUSE", 0), \
                patch.object(db, "restart_origin", AsyncMock(return_value={"id": old})):
            asyncio.run(c.capture_snapshot(MagicMock(id=18710), did))
        self.assertEqual(db.draft_snapshot_sync(did)[2]["held"], 1)

    def test_the_start_snapshot_marks_kept_alliances(self):
        db.init()
        c = cog(live(skip={1}))
        rid = frozen_ranking(18705, c)
        did = db.create_draft_sync(18705, "15", "202701212000", [(1, "A0", 5), (2, "A1", 5)], ranking_id=rid)
        db.add_start_keep_sync(rid, ["A1"])                                    # beim Start dieses Drafts gehalten
        db.update_draft_sync(did, status="running", initial_ranking=json.dumps(
            [{"rank": 1, "tag": "A0", "stfc_id": 600}, {"rank": 2, "tag": "A1", "stfc_id": 601}]))
        c.bot.get_cog("RenameCog").pro.players = AsyncMock(return_value={5: MagicMock(rank="Member", player_id=5)})
        with patch.object(draft, "SNAPSHOT_PAUSE", 0):
            asyncio.run(c.capture_snapshot(MagicMock(id=18705), did))
        snaps = db.draft_snapshot_sync(did)
        self.assertEqual((snaps[1]["held"], snaps[2]["held"]), (0, 1))


class PausedResumeTests(unittest.TestCase):
    def test_a_paused_draft_keeps_the_submission_until_it_runs_again(self):
        did = setup_running_draft(18321, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        rev = db.get_draft_sync(did)["revision"]
        db.update_slot_sync(did, 1, submitted_at=time.time() - 600, submitted_json=json.dumps(
            {"picks": [I["A"]], "by": 7, "clicked": time.time() - 600, "rev": rev}))
        db.pause_draft_sync(did, "manual")
        c = cog_for()
        c.say = AsyncMock()
        c.confirm_pick = AsyncMock(return_value="saved")
        asyncio.run(c.resume_submitted(MagicMock(id=18321), did, 1))
        c.confirm_pick.assert_not_awaited()
        c.say.assert_not_awaited()
        self.assertIsNotNone(db.draft_slots_sync(did)[0]["submitted_json"])

    def test_the_minute_tick_resumes_it_when_running(self):
        did = setup_running_draft(18322, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600, submitted_at=time.time() - 600,
                            submitted_json=json.dumps({"picks": [I["A"]], "by": 7, "clicked": time.time() - 600}))
        c = cog_for()
        c._spawn = MagicMock()
        c.resume_submitted = MagicMock()
        self.assertTrue(c.resume_if_due(MagicMock(id=18322), db.get_draft_sync(did), db.draft_slots_sync(did)[0]))
        c.resume_submitted.assert_called_with(unittest.mock.ANY, did, 1)
        c._checking = {(did, 1)}                                                # läuft hier noch: nicht doppelt
        self.assertFalse(c.resume_if_due(MagicMock(id=18322), db.get_draft_sync(did), db.draft_slots_sync(did)[0]))


class AlliancePageTests(unittest.TestCase):
    def page(self, status=200, text="", exc=None):
        pro = stfc.StfcPro()
        resp = MagicMock(status=status)
        resp.text = AsyncMock(return_value=text)
        ctx = MagicMock()
        ctx.__aenter__ = AsyncMock(side_effect=exc) if exc else AsyncMock(return_value=resp)
        ctx.__aexit__ = AsyncMock(return_value=False)
        pro.session = MagicMock(closed=False)
        pro.session.get = MagicMock(return_value=ctx)
        return pro

    def test_404_is_gone_and_server_errors_are_unreachable(self):
        self.assertEqual(asyncio.run(self.page(404).alliance_page(1))[0], "gone")
        self.assertEqual(asyncio.run(self.page(503).alliance_page(1))[0], "unreachable")
        self.assertEqual(asyncio.run(self.page(exc=TimeoutError()).alliance_page(1))[0], "unreachable")

    def test_a_page_with_members_is_ok_and_one_without_is_gone(self):
        with patch.object(stfc, "parse_players", return_value={5: MagicMock()}):
            self.assertEqual(asyncio.run(self.page(200, "x").alliance_page(1))[0], "ok")
        with patch.object(stfc, "parse_players", return_value={}):
            self.assertEqual(asyncio.run(self.page(200, "x").alliance_page(1))[0], "gone")


class StartMissingTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def scheduled(self, gid, page=("gone", None)):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        did = db.create_draft_sync(gid, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.load_map = AsyncMock(return_value=MagicMock())
        c.reset_channels = AsyncMock(return_value=[])
        c.kickoff = AsyncMock()
        c.post_qoda_card = AsyncMock()
        c.post_registered_card = AsyncMock()
        c.start_lock = asyncio.Lock()
        c.launching = set()
        pro = c.bot.get_cog("RenameCog").pro
        pro.alliances = AsyncMock(return_value=live(skip={3}))                # A3 fehlt in der Serverliste
        pro.alliance_page = AsyncMock(return_value=page)
        c._admin.reset_mock()
        return c, rid, did

    def test_own_page_with_members_keeps_the_alliance_at_once(self):
        c, rid, did = self.scheduled(18401, page=("ok", {1: MagicMock()}))
        asyncio.run(c.launch(MagicMock(id=18401), db.get_draft_sync(did)))
        self.assertIn("A3", [s["tag"] for s in db.draft_slots_sync(did)])
        self.assertIn("A3", json.loads(db.get_ranking_sync(rid)["start_keep"]))
        c.kickoff.assert_awaited_once()

    def test_unreachable_page_waits_like_an_outage(self):
        c, rid, did = self.scheduled(18402, page=("unreachable", None))
        asyncio.run(c.launch(MagicMock(id=18402), db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        self.assertEqual(d["status"], "scheduled")
        self.assertGreater(d["begin_at"], time.time() + draft.STFC_RETRY - 60)
        self.assertIsNotNone(db.get_ranking_sync(rid)["start_unreach_at"])
        c.kickoff.assert_not_awaited()

    def test_after_the_wait_window_an_unreachable_page_goes_to_the_card(self):
        c, rid, did = self.scheduled(18403, page=("unreachable", None))
        db.update_ranking_sync(rid, start_unreach_at=time.time() - draft.WAIT_MIN_WINDOW - 60,
                               monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18403), db.get_draft_sync(did)))
        self.assertEqual(len(db.open_cards_sync(18403, did, "start_missing")), 1)
        c.kickoff.assert_not_awaited()

    def test_keep_on_the_card_starts_with_the_alliance(self):
        c, rid, did = self.scheduled(18404)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))       # zweite Prüfung schon da
        asyncio.run(c.launch(MagicMock(id=18404), db.get_draft_sync(did)))
        [card] = db.open_cards_sync(18404, did, "start_missing")
        self.assertEqual(json.loads(card["data"])["tags"], ["A3"])
        c.kickoff.assert_not_awaited()
        inter = make_interaction(18404, 1, admin=True)
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.start_missing_click(inter, card["id"], "keep", 0))
        self.assertIn("A3", [s["tag"] for s in db.draft_slots_sync(did)])
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")
        c.kickoff.assert_awaited_once()

    def test_drop_on_the_card_starts_without_the_alliance(self):
        c, rid, did = self.scheduled(18405)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18405), db.get_draft_sync(did)))
        [card] = db.open_cards_sync(18405, did, "start_missing")
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.start_missing_click(make_interaction(18405, 1, admin=True), card["id"], "drop", 0))
        self.assertNotIn("A3", [s["tag"] for s in db.draft_slots_sync(did)])
        c.kickoff.assert_awaited_once()

    def test_no_answer_by_the_deadline_drops_it(self):
        c, rid, did = self.scheduled(18406)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18406), db.get_draft_sync(did)))
        [card] = db.open_cards_sync(18406, did, "start_missing")
        data = json.loads(card["data"])
        data["until"] = time.time() - 1
        db.update_card_sync(card["id"], data=json.dumps(data))
        db.update_draft_sync(did, begin_at=time.time() - 1)
        asyncio.run(c.launch(MagicMock(id=18406), db.get_draft_sync(did)))
        self.assertNotIn("A3", [s["tag"] for s in db.draft_slots_sync(did)])
        self.assertEqual(json.loads(db.get_ranking_sync(rid)["start_missing"]), {"A3": "drop"})
        c.kickoff.assert_awaited_once()

    def test_the_card_closes_when_the_alliance_is_back(self):
        c, rid, did = self.scheduled(18408)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18408), db.get_draft_sync(did)))
        [card] = db.open_cards_sync(18408, did, "start_missing")
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=live())     # A3 wieder in der Liste
        db.update_draft_sync(did, begin_at=time.time() - 1)
        asyncio.run(c.launch(MagicMock(id=18408), db.get_draft_sync(did)))
        c.kickoff.assert_awaited_once()
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")

    def test_a_keep_that_arrives_during_the_start_is_not_lost(self):
        c, rid, did = self.scheduled(18409)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18409), db.get_draft_sync(did)))
        db.update_draft_sync(did, status="launching")
        db.set_start_missing_choice_sync(rid, "A3", "keep")                     # Klick nach der Planung
        plan = {"dropped": ["A3"]}
        held = asyncio.run(c.hold_for_missing(MagicMock(id=18409), db.get_draft_sync(did),
                                              db.get_ranking_sync(rid), plan))
        self.assertTrue(held)                                                   # neu planen statt weglassen
        d = db.get_draft_sync(did)
        self.assertEqual(d["status"], "scheduled")
        self.assertLessEqual(d["begin_at"], time.time())

    def test_drop_all_open_decides_the_rest(self):
        c, rid, did = self.scheduled(18410)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18410), db.get_draft_sync(did)))
        [card] = db.open_cards_sync(18410, did, "start_missing")
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.start_missing_click(make_interaction(18410, 1, admin=True), card["id"], "dropall", 0))
        self.assertEqual(json.loads(db.get_ranking_sync(rid)["start_missing"]), {"A3": "drop"})
        c.kickoff.assert_awaited_once()

    def test_more_than_twelve_open_still_have_a_way_to_decide(self):
        c, rid, did = self.scheduled(18411)
        tags = [f"Q{i}" for i in range(14)]
        cid = db.open_card_sync(18411, did, "start_missing", ref=str(rid), data={"season": "15", "ranking_id": rid,
                                                                              "tags": tags, "until": time.time()})
        view = c._start_missing_view(db.get_card_sync(cid), {})
        self.assertLessEqual(len(view.children), 25)
        self.assertTrue(any(":dropall:" in x.custom_id for x in view.children))
        view = c._start_missing_view(db.get_card_sync(cid), {x: "drop" for x in tags[:12]})
        self.assertIn(f"b401:card:startmiss:keep:{cid}:13", [x.custom_id for x in view.children])

    def test_a_cancel_clears_the_decisions_before_any_new_plan(self):
        c, rid, did = self.scheduled(18414)
        db.set_start_missing_choice_sync(rid, "A3", "keep")
        db.update_draft_sync(did, status="cancelled")                          # vor Vorschau/Neustart schon leer
        self.assertEqual(json.loads(db.get_ranking_sync(rid)["start_keep"]), [])

    def test_a_new_draft_on_the_same_ranking_decides_again(self):
        c, rid, did = self.scheduled(18412)
        db.set_start_missing_choice_sync(rid, "A3", "keep")
        db.update_ranking_sync(rid, start_unreach_at=time.time() - 99999)
        db.update_draft_sync(did, status="cancelled")
        db.create_draft_sync(18412, "15", "202701212000", [], begin_at=time.time() + 60, ranking_id=rid)
        r = db.get_ranking_sync(rid)
        self.assertEqual((json.loads(r["start_keep"]), json.loads(r["start_missing"]), r["start_unreach_at"]),
                         ([], {}, None))

    def test_a_click_while_the_start_runs_asks_to_try_again(self):
        c, rid, did = self.scheduled(18413)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18413), db.get_draft_sync(did)))
        [card] = db.open_cards_sync(18413, did, "start_missing")
        db.update_draft_sync(did, status="launching")
        inter = make_interaction(18413, 1, admin=True)
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.start_missing_click(inter, card["id"], "keep", 0))
        self.assertIn("try again", inter.response.send_message.await_args.args[0])
        self.assertEqual(json.loads(db.get_ranking_sync(rid)["start_missing"]), {})

    def test_non_admin_cannot_decide(self):
        c, rid, did = self.scheduled(18407)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        asyncio.run(c.launch(MagicMock(id=18407), db.get_draft_sync(did)))
        [card] = db.open_cards_sync(18407, did, "start_missing")
        with patch.object(draft, "is_admin", return_value=False):
            asyncio.run(c.start_missing_click(make_interaction(18407, 9), card["id"], "keep", 0))
        self.assertEqual(json.loads(db.get_ranking_sync(rid)["start_missing"]), {})
        c.kickoff.assert_not_awaited()


class SnapshotBaseTests(unittest.TestCase):
    def test_recapture_takes_the_members_from_the_ranking_dataset(self):
        db.init()
        c = cog(live())
        rid = frozen_ranking(18501, c)
        db.update_ranking_sync(rid, rosters=json.dumps({"601": [11, 12, 13, 14]}))
        did = db.create_draft_sync(18501, "15", "202701212000", [(1, "A0", 5), (2, "A1", 5)], ranking_id=rid)
        db.update_draft_sync(did, status="running", initial_ranking=json.dumps(
            [{"rank": 1, "tag": "A0", "stfc_id": 600}, {"rank": 2, "tag": "A1", "stfc_id": 601}]))
        db.save_draft_snapshot_sync(did, [(1, "A0", 600, None, [1, 2]), (2, "A1", 601, None, [])])
        c.bot.get_cog("RenameCog").pro.players = AsyncMock(return_value={99: MagicMock(rank="Admiral",
                                                                                     player_id=99)})
        with patch.object(draft, "SNAPSHOT_PAUSE", 0):
            asyncio.run(c.capture_snapshot(MagicMock(id=18501), did, only_missing=True))
        self.assertEqual(sorted(db.draft_snapshot_sync(did)[2]["members"]), [11, 12, 13, 14])

    def test_a_vanished_alliance_gets_its_base_from_the_ranking_dataset(self):
        db.init()
        c = cog(live(skip={1}))
        rid = frozen_ranking(18502, c)
        db.update_ranking_sync(rid, rosters=json.dumps({"601": [11, 12]}))
        did = db.create_draft_sync(18502, "15", "202701212000", [(1, "A0", 5), (2, "A1", 5)], ranking_id=rid)
        db.update_draft_sync(did, status="running", initial_ranking=json.dumps(
            [{"rank": 1, "tag": "A0", "stfc_id": 600}, {"rank": 2, "tag": "A1", "stfc_id": 601}]))
        c.bot.get_cog("RenameCog").pro.players = AsyncMock(return_value={5: MagicMock(rank="Member", player_id=5)})
        with patch.object(draft, "SNAPSHOT_PAUSE", 0):
            asyncio.run(c.capture_snapshot(MagicMock(id=18502), did))
        self.assertEqual(sorted(db.draft_snapshot_sync(did)[2]["members"]), [11, 12])


class ShrinkTests(unittest.TestCase):
    def setup(self, gid, players_now=12):
        did = setup_running_draft(gid, SPEC)
        db.save_draft_snapshot_sync(did, [(1, "ALP", 1001, None, list(range(100, 120))),
                                          (2, "BRV", 1002, None, list(range(200, 220))),
                                          (3, "CRN", 1003, None, list(range(300, 320))),
                                          (4, "DLT", 1004, None, list(range(400, 420)))])
        live_by_id = {1000 + r: SimpleNamespace(alliance_id=1000 + r, tag=tag, players=20) for r, tag, _ in SPEC}
        live_by_id[1002] = SimpleNamespace(alliance_id=1002, tag="BRV", players=players_now)
        rosters = {1001: set(range(100, 120)) | {200, 201, 202}, 1003: set(range(300, 320)) | {203},
                   1004: set(range(400, 420))}
        c = cog_for()
        return did, c, live_by_id, rosters

    def run_check(self, gid, did, c, live_by_id, rosters, now=None):
        return asyncio.run(c._check_shrink(MagicMock(id=gid), db.get_draft_sync(did), db.draft_snapshot_sync(did),
                                           live_by_id, rosters, set(), None, time.time() if now is None else now))

    def confirmed(self, gid, did, c, live_by_id, rosters):
        """Prüfrunde 18: erste Beobachtung merkt nur, die zweite (>= 30 Min später) bringt die Karte."""
        first = self.run_check(gid, did, c, live_by_id, rosters, now=time.time() - draft.SHRINK_CONFIRM - 60)
        return first, self.run_check(gid, did, c, live_by_id, rosters)

    def test_shrink_over_30_percent_opens_one_card_with_the_best_targets(self):
        did, c, live_by_id, rosters = self.setup(18601)
        self.assertEqual(self.confirmed(18601, did, c, live_by_id, rosters), (0, 1))
        [card] = db.open_cards_sync(18601, did, "shrink")
        data = json.loads(card["data"])
        self.assertEqual((data["tag"], data["base"], data["now"]), ("BRV", 20, 12))
        self.assertEqual([x[1] for x in data["cands"]], ["ALP"])                 # CRN nur 5 % -> kein Knopf
        self.assertEqual(self.run_check(18601, did, c, live_by_id, rosters), 0)   # nur einmal je Allianz

    def test_a_small_loss_stays_silent(self):
        did, c, live_by_id, rosters = self.setup(18602, players_now=15)          # 25 % weniger
        self.assertEqual(self.confirmed(18602, did, c, live_by_id, rosters), (0, 0))

    def test_the_first_observation_alone_posts_no_card(self):
        did, c, live_by_id, rosters = self.setup(18605)
        self.assertEqual(self.run_check(18605, did, c, live_by_id, rosters), 0)
        self.assertEqual(self.run_check(18605, did, c, live_by_id, rosters), 0)    # noch keine 30 Min
        self.assertEqual(db.open_cards_sync(18605, did, "shrink"), [])

    def test_many_shrinking_at_once_is_treated_as_a_data_error(self):
        did, c, live_by_id, rosters = self.setup(18606)
        for aid in live_by_id:
            live_by_id[aid].players = 0                                          # Spielerzahl fehlt in der Liste
        self.assertEqual(self.confirmed(18606, did, c, live_by_id, rosters), (0, 0))
        self.assertEqual(db.open_cards_sync(18606, did, "shrink"), [])
        self.assertIn("wrong player counts", c._admin.await_args.args[1])

    def test_a_recovered_alliance_closes_its_card(self):
        did, c, live_by_id, rosters = self.setup(18608)
        self.confirmed(18608, did, c, live_by_id, rosters)
        [card] = db.open_cards_sync(18608, did, "shrink")
        live_by_id[1002].players = 19
        self.run_check(18608, did, c, live_by_id, rosters)
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")

    def test_a_click_after_the_alliance_was_handled_changes_nothing(self):
        did, c, live_by_id, rosters = self.setup(18607)
        self.confirmed(18607, did, c, live_by_id, rosters)
        [card] = db.open_cards_sync(18607, did, "shrink")
        db.update_slot_identity_sync(did, 2, dissolve_alerted_at=time.time())
        c._on_merge_detected = AsyncMock()
        c._admin.reset_mock()
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.shrink_click(make_interaction(18607, 1, admin=True), card["id"], "keep", 0))
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")
        c._admin.assert_not_awaited()                                            # kein „keeps its place“

    def test_merged_into_handles_it_like_a_detected_merge(self):
        did, c, live_by_id, rosters = self.setup(18603)
        self.confirmed(18603, did, c, live_by_id, rosters)
        [card] = db.open_cards_sync(18603, did, "shrink")
        c._on_merge_detected = AsyncMock()
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.shrink_click(make_interaction(18603, 1, admin=True), card["id"], "merge", 0))
        snap = db.draft_snapshot_sync(did)[2]
        self.assertEqual(snap["merge_alerted_tag"], "ALP")
        ev = json.loads(snap["merge_event_json"])
        self.assertTrue(ev["by_admin"])
        self.assertEqual((ev["src_rank"], ev["dst_rank"]), (2, 1))
        c._on_merge_detected.assert_awaited_once()

    def test_no_merge_changes_nothing(self):
        did, c, live_by_id, rosters = self.setup(18604)
        self.confirmed(18604, did, c, live_by_id, rosters)
        [card] = db.open_cards_sync(18604, did, "shrink")
        c._on_merge_detected = AsyncMock()
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.shrink_click(make_interaction(18604, 1, admin=True), card["id"], "keep", 0))
        self.assertIsNone(db.draft_snapshot_sync(did)[2]["merge_alerted_tag"])
        self.assertEqual(db.get_card_sync(card["id"])["status"], "closed")
        c._on_merge_detected.assert_not_awaited()

    def test_an_admin_merge_stays_lost_for_the_paused_replay(self):
        c = cog_for()
        rename = MagicMock()
        rename.pro.alliances = AsyncMock(return_value={"BRV": SimpleNamespace(alliance_id=1002, tag="BRV",
                                                                             players=12)})
        c.bot.get_cog = MagicMock(return_value=rename)
        entry = {"stfc_id": 1002, "merge_alerted_tag": "ALP", "members": list(range(200, 220)),
                 "merge_event_json": json.dumps({"kind": "into_draft", "dst_rank": 1, "by_admin": True})}
        self.assertIs(asyncio.run(c._still_lost(entry, {})), True)


class TextTests(unittest.TestCase):
    def test_call_for_help_texts_say_help_not_decide(self):
        for key in ("draft_help_sent", "draft_help_called", "draft_help_resolved", "draft_short_rejected",
                    "draft_needs_help_42", "draft_turn_deadend"):
            self.assertNotIn("decide", T[key], key)

    def test_new_public_texts_have_the_german_mirror_with_the_same_placeholders(self):
        import string
        for key in ("draft_turn_repick", "draft_resume_check_failed"):    # öffentlich: Englisch + deutscher Spiegel
            want = {f for _l, f, _s, _c in string.Formatter().parse(T[key]) if f}
            for lang in ("de",):
                text = TR[lang][key]
                self.assertEqual({f for _l, f, _s, _c in string.Formatter().parse(text) if f}, want, (lang, key))

    def test_hand_translations_keep_the_placeholders(self):
        import string
        from bot401.texts_i18n import TR_DRAFT_PRIVATE

        def fields(text):
            return {f for _l, f, _s, _c in string.Formatter().parse(text) if f}
        self.assertEqual(set(TR_DRAFT_PRIVATE), {"de", "fr", "es", "it", "ru"})
        for lang, texts in TR_DRAFT_PRIVATE.items():
            for key, text in texts.items():
                self.assertEqual(fields(text), fields(T[key]), (lang, key))
                self.assertEqual(TR[lang][key], text, (lang, key))

    def test_new_admin_texts_render(self):
        for key, kw in (("rank_start_missing_card", {"season": "15", "until": "x"}),
                        ("rank_btn_start_drop", {"tag": "A3"}), ("rank_btn_start_keep", {"tag": "A3"}),
                        ("draft_shrink_card", {"tag": "B", "rank": 2, "now": 1, "base": 2, "pct": 50}),
                        ("draft_shrink_btn_merge", {"tag": "A"}), ("draft_shrink_btn_keep", {"tag": "B"})):
            self.assertNotIn("{", t(key, **kw), key)


if __name__ == "__main__":
    unittest.main()
