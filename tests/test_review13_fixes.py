"""Review-Runde 13: angehaltener Draft ohne Karte nach Absturz, bei unvermeidbarem 4.2-Verstoß nur das Minimum (Z43)."""
import asyncio
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from test_territory import M  # noqa: E402
from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from bot401 import db, suggest  # noqa: E402

TAKEN = {"10"}            # Testkarte: jede 2er-Wahl verstößt bei Stufe 1 gegen 4.2, mindestens 1 Gebiet


class LeastIsolatedTests(unittest.TestCase):
    def test_minimum_over_selections_of_the_same_size(self):
        self.assertLess(M.max_possible(2, TAKEN, min_tier=1), 2)
        self.assertEqual(M.least_isolated(2, TAKEN, min_tier=1), 1)

    def test_more_than_needed_is_refused(self):
        errors = M.validate(["30", "40"], 2, TAKEN, strict=False, min_tier=1, least=1)[0]
        self.assertEqual([e.key for e in errors], ["terr_isolated_more"])
        self.assertEqual(M.validate(["50", "60"], 2, TAKEN, strict=False, min_tier=1, least=1)[0], [])

    def test_candidates_only_keep_the_minimum(self):
        found = {frozenset(x) for x in suggest.candidates(M, 2, TAKEN, strict=False, min_tier=1)}
        self.assertEqual(found, {frozenset({"50", "60"}), frozenset({"60", "80"})})

    def test_the_cog_checks_strict_when_the_size_allows_it(self):
        c = cog(live())
        c.map = M
        slot = {"count": 2, "qoda": None}
        self.assertEqual(asyncio.run(c.strictness(["50", "60"], slot, TAKEN, [], None, 1)), (False, 1))
        self.assertEqual(asyncio.run(c.strictness(["50", "60"], slot, TAKEN, [], None, 2))[0], True)


class OrphanedHoldTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_hold_without_card_becomes_due_again(self):
        c = cog(live())
        did = db.create_draft_sync(13101, "15", "202701212000", [], begin_at=time.time() + 60)
        cid = db.hold_for_card_sync(did, 13101, "start_unchecked", {"season": "15"})
        guild = MagicMock(id=13101)
        self.assertFalse(asyncio.run(c.resume_orphaned_hold(guild, now=time.time() + 900)))   # Karte noch offen
        db.close_card_sync(cid, "start")                       # Klick, dann Absturz vor dem Start
        self.assertFalse(asyncio.run(c.resume_orphaned_hold(guild)))                          # erst nach 5 Min
        self.assertTrue(asyncio.run(c.resume_orphaned_hold(guild, now=time.time() + 400)))
        self.assertIsNotNone(db.get_draft_sync(did)["begin_at"])
        self.assertIn("held without a start time", c._admin.await_args.args[1])


class SmallRound13Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_hours_with_days_are_unreadable(self):
        from bot401 import rule_values as rv
        self.assertIsNone(rv.read_one("hours", "Each alliance has up to 1 day 4 hours.")[0])
        self.assertEqual(rv.read_one("hours", "Each alliance has up to 16 hours to post.")[0], 16)

    def test_extend_moves_the_reminder_too(self):
        from bot401.cogs import draft
        c = cog(live())
        did = db.create_draft_sync(13201, "15", "202701212000", [(1, "A0", 5)])
        db.update_draft_sync(did, status="running")
        now = time.time()
        db.update_slot_sync(did, 1, status="active", deadline=now + 16 * 3600, remind_at=now + 8 * 3600)
        c._current = AsyncMock(return_value=db.get_draft_sync(did))
        c._announce = AsyncMock()
        i = MagicMock(guild_id=13201)
        i.response.send_message = AsyncMock()
        asyncio.run(draft.DraftCog.extend.callback(c, i, 4))
        slot = db.draft_slots_sync(did)[0]
        self.assertAlmostEqual(slot["remind_at"], now + 12 * 3600, delta=2)


class OpusRound13Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_no_automatic_start_after_the_season_start(self):
        c = cog(live())
        rid = frozen_ranking(13301, c)
        db.update_ranking_sync(rid, season_start=time.time() - 3600)          # Season läuft schon
        did = db.create_draft_sync(13301, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.post_registered_card = AsyncMock(return_value=True)
        c.kickoff = AsyncMock()
        asyncio.run(c.launch(MagicMock(id=13301), db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["begin_at"]), ("scheduled", None))
        cards = db.open_cards_sync(13301, did, "start_late")
        self.assertEqual(len(cards), 1)
        c.kickoff.assert_not_awaited()
        # Admin bestätigt: danach hält der Schutz nicht mehr an
        db.close_card_sync(cards[0]["id"], "start")
        self.assertFalse(asyncio.run(c.late_start_held(MagicMock(id=13301), db.get_draft_sync(did),
                                                       db.get_ranking_sync(rid))))

    def test_holders_merging_into_each_other_keep_a(self):
        c = cog(live())
        rid = frozen_ranking(13302, c)
        old = {str(600 + i): [(600 + i) * 10] for i in range(8)}
        old["603"] = [6030, 6031]
        db.update_ranking_sync(rid, rosters=json.dumps(old), qoda_a_id=602, qoda_b_id=603, qoda_hand=1)
        now_live = live()
        now_live["A3"] = SimpleNamespace(alliance_id=603, tag="A3", name="x", power=1, players=2)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
        members = {602: {6030, 6031, 6020}, 603: {1}}
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: members.get(i, {i * 10}) for i in ids})
        row = db.get_ranking_sync(rid)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=13302), row))
        self.assertIn(("A3", "A2"), plan["merged"])
        self.assertEqual(plan["a"], "A2")                      # V3: die bleibende Allianz bleibt A
        self.assertNotIn(plan["b"], (None, "A2", "A3"))
        self.assertEqual(asyncio.run(c.check_frozen(row))["next_pair"], (plan["a"], plan["b"]))

    def test_a_card_closed_while_posting_loses_its_buttons(self):
        c = cog(live())
        did = db.create_draft_sync(13303, "15", "202701212000", [], begin_at=time.time() + 60)
        cid = db.hold_for_card_sync(did, 13303, "start_unchecked", {"season": "15"})
        msg = MagicMock(id=77, channel=MagicMock(id=5))
        msg.edit = AsyncMock()

        async def post_and_cancel(_guild, _card):
            db.close_card_sync(cid, "cancel")                 # /draft cancel läuft dazwischen
            return msg

        c._post_unchecked_card = post_and_cancel
        self.assertFalse(asyncio.run(c.post_registered_card(MagicMock(id=13303), db.get_card_sync(cid))))
        msg.edit.assert_awaited_once_with(view=None)


if __name__ == "__main__":
    unittest.main()
