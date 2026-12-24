"""Review-Runde 13: angehaltener Draft ohne Karte nach Absturz, bei unvermeidbarem 4.2-Verstoß nur das Minimum (Z43)."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from test_territory import M  # noqa: E402
from test_draft_ranking_schedule import cog, live  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
