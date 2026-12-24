"""Review-Runde 14: Start unchecked nach dem Season-Start ohne zweite Karte, Qoda-Rolle in max_possible, Karte und
Startzeit in einer Transaktion, Restzeit in /draft status während der Pause, Qoda-Formular ohne Groß/Klein."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from test_territory import I, M  # noqa: E402
from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402


class Round14Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_start_unchecked_after_the_season_start_needs_no_second_card(self):
        c = cog(live())
        rid = frozen_ranking(14101, c)
        db.update_ranking_sync(rid, season_start=time.time() - 3600)
        did = db.create_draft_sync(14101, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.post_registered_card = AsyncMock(return_value=True)
        c.kickoff = AsyncMock()
        c.reset_channels = AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        asyncio.run(c.launch(MagicMock(id=14101), db.get_draft_sync(did), unchecked=True))
        self.assertEqual(db.open_cards_sync(14101, did, "start_late"), [])
        self.assertNotEqual(db.get_draft_sync(did)["status"], "scheduled")

    def test_max_possible_knows_the_qoda_role(self):
        taken = {I["Q"]}                                     # Qoda vergeben: Alliance A hat keine gültige Wahl
        self.assertGreater(M.max_possible(2, taken), 0)
        self.assertEqual(M.max_possible(2, taken, qoda="A"), 0)
        self.assertEqual(M.max_possible(2, taken, qoda="solo"), 0)       # 8.2: alleiniger Halter braucht Qoda

    def test_solo_holder_must_take_qoda(self):
        q = I["Q"]
        errors, _h = M.validate([q], 1, set(), qoda="solo")
        self.assertNotIn("terr_qoda_solo", [getattr(e, "key", None) for e in errors])
        t1 = next(tid for tid in M.selectable if M.territories[tid].tier == 1 and tid != q)
        errors, _h = M.validate([t1], 1, set(), qoda="solo")
        self.assertIn("terr_qoda_solo", [getattr(e, "key", None) for e in errors])
        self.assertTrue(M.role_ok({q}, "solo"))
        self.assertFalse(M.role_ok({t1}, "solo"))

    def test_release_hold_does_nothing_when_the_draft_runs_again(self):
        did = db.create_draft_sync(14102, "15", "202701212000", [], begin_at=time.time() + 60)
        cid = db.hold_for_card_sync(did, 14102, "start_unchecked", {"season": "15"})
        self.assertEqual(db.release_hold_sync(did, "start_unchecked", "auto", time.time(), None), [cid])
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        self.assertIsNotNone(db.get_draft_sync(did)["begin_at"])
        cid2 = db.hold_for_card_sync(did, 14102, "start_unchecked", {"season": "15"})   # wieder angehalten
        db.update_draft_sync(did, begin_at=time.time())                                   # Start läuft
        self.assertIsNone(db.release_hold_sync(did, "start_unchecked", "auto", time.time(), None))
        self.assertEqual(db.get_card_sync(cid2)["status"], "open")

    def test_status_shows_the_time_left_in_a_pause(self):
        c = cog(live())
        did = db.create_draft_sync(14103, "15", "202701212000", [(1, "A0", 5)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 5 * 3600 + 120)
        db.pause_draft_sync(did, "manual")
        c._current = AsyncMock(return_value=db.get_draft_sync(did))
        c.map = MagicMock()
        i = MagicMock(guild_id=14103)
        i.response.send_message = AsyncMock()
        asyncio.run(draft.DraftCog.status.callback(c, i))
        text = i.response.send_message.await_args.args[0]
        self.assertIn("paused, 5 h", text)
        self.assertNotIn("until <t:", text)


class OpusRound14Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_step_zero_survives_creation(self):
        rid = db.create_reminder_sync(14201, "r14_zero", "start", time.time(), [0])
        rem = db.get_reminder_sync(rid)
        self.assertEqual((rem["status"], rem["sent"]), ("open", 0))
        self.assertEqual(db.claim_reminder_sync(rid, time.time() + 1), 0)

    def test_a_clicked_unchecked_start_survives_a_crash(self):
        c = cog(live())
        rid = frozen_ranking(14202, c)
        did = db.create_draft_sync(14202, "15", "202701212000", [], begin_at=time.time() + 60, ranking_id=rid)
        cid = db.hold_for_card_sync(did, 14202, "start_unchecked", {"season": "15"})
        db.close_card_sync(cid, "start")                              # Klick, dann Absturz
        db.update_draft_sync(did, begin_at=time.time() - 1)           # Z44 hat ihn wieder fällig gemacht
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=None)   # stfc.pro weiter weg
        c.wait_for_stfc = AsyncMock(return_value=True)
        c.kickoff = AsyncMock()
        c.reset_channels = AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        asyncio.run(c.launch(MagicMock(id=14202), db.get_draft_sync(did)))
        c.wait_for_stfc.assert_not_awaited()                           # kein neues Warten, keine neue Karte


if __name__ == "__main__":
    unittest.main()
