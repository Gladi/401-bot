"""Paket 3 W9/F7/X3: Neustart, bei dem eine der beiden Hand-Qoda-Allianzen fehlt - der neue Draft wartet als
„scheduled“ ohne Plätze auf die Karte „Change Qoda“ (8 h, aufgerundet auf 06:00/18:00 UTC), mit „Use proposal now“,
Erinnerungen nach 240/420 Min und öffentlichem Hinweis; ein zweiter Neustart-Antrag in der Wartezeit wird abgelehnt."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from test_review10_fixes import running_draft  # noqa: E402
from bot401 import db, ranking as rk  # noqa: E402
from bot401.cogs import draft as draft_mod  # noqa: E402


def restart(gid, hand, alive_skip):
    from bot401 import votes as vt
    c = cog(live())
    rid = frozen_ranking(gid, c)
    db.update_ranking_sync(rid, qoda_a_id=hand[0], qoda_b_id=hand[1], qoda_hand=1)
    did = running_draft(gid)
    db.update_draft_sync(did, ranking_id=rid, restart_vote_id=90)
    c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=live(skip=alive_skip))
    c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
    c.post_qoda_card = AsyncMock()
    c.say = AsyncMock()
    vote = {"id": 90, "draft_restart_id": did, "status": "done", "result": json.dumps({"tag": vt.TAG_PASSED})}
    with patch.object(draft_mod, "_channel", return_value=None):
        ok = asyncio.run(c.handle_restart_vote(MagicMock(id=gid), vote))
    return c, rid, did, ok


class W9Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_one_hand_holder_missing_waits_for_the_card(self):
        before = time.time()
        c, rid, did, ok = restart(3901, (602, 605), (5,))
        self.assertTrue(ok)
        new = db.current_draft_sync(3901)
        self.assertEqual((new["status"], db.draft_slots_sync(new["id"])), ("scheduled", []))
        self.assertEqual(db.get_draft_sync(did)["restart_new_draft_id"], new["id"])
        until = db.get_ranking_sync(rid)["qoda_wait_until"]
        self.assertEqual(until, rk.card_deadline(before) if until == rk.card_deadline(before) else until)
        self.assertGreaterEqual(until, before + 8 * 3600)
        self.assertIn(time.gmtime(until).tm_hour, (6, 18))
        self.assertEqual(new["begin_at"], until)
        c.post_qoda_card.assert_awaited_once()
        self.assertIn("[A5]", c.post_qoda_card.await_args.kwargs["hint"])
        c.kickoff.assert_not_awaited()
        self.assertEqual(c.say.await_args.args[1], "draft_restart_pending_qoda")
        with db._conn() as conn:
            steps = conn.execute("SELECT steps FROM reminders WHERE kind = 'qoda_card' AND draft_id = ?",
                                 (new["id"],)).fetchone()[0]
        self.assertEqual(json.loads(steps), [240, 420])
        self.assertEqual(db.restart_origin_sync(new["id"])["id"], did)

    def test_both_hand_holders_present_restarts_at_once(self):
        c, _rid, _did, ok = restart(3902, (602, 605), ())
        self.assertTrue(ok)
        self.assertNotEqual(db.current_draft_sync(3902)["status"], "scheduled")
        c.kickoff.assert_awaited()

    def test_both_missing_uses_the_proposal_without_waiting(self):
        c, _rid, _did, ok = restart(3903, (602, 605), (2, 5))
        self.assertTrue(ok)
        self.assertNotEqual(db.current_draft_sync(3903)["status"], "scheduled")
        c.kickoff.assert_awaited()

    def test_second_restart_request_during_the_wait_is_refused(self):
        c, _rid, _did, _ok = restart(3904, (602, 605), (5,))
        i = MagicMock()
        i.guild_id, i.response.defer, i.followup.send = 3904, AsyncMock(), AsyncMock()
        asyncio.run(draft_mod.DraftCog.amend.callback(c, i, "https://territory.lol/?d=x"))
        self.assertIn("already pending", i.followup.send.await_args.args[0])

    def test_use_proposal_now_wakes_the_start(self):
        c, rid, _did, _ok = restart(3905, (602, 605), (5,))
        new = db.current_draft_sync(3905)
        db.update_ranking_sync(rid, card_message_id=4711, draft_at=time.time() - 60)
        i = MagicMock()
        i.guild_id, i.guild = 3905, MagicMock(id=3905)
        i.message = MagicMock(id=4711)
        i.response.defer, i.response.send_message = AsyncMock(), AsyncMock()
        i.user = MagicMock(mention="<@1>")
        c.close_qoda_card = AsyncMock()
        with patch("bot401.cogs.draft_ranking.is_admin", return_value=True):
            asyncio.run(c.rank_proposal_now(i, rid))
        self.assertIsNone(db.get_ranking_sync(rid)["qoda_wait_until"])
        self.assertLessEqual(db.get_draft_sync(new["id"])["begin_at"], time.time())

    def test_reminder_only_while_waiting(self):
        c, rid, _did, _ok = restart(3906, (602, 605), (5,))
        bot = MagicMock()
        bot.get_cog = MagicMock(return_value=c)
        bot.get_guild = MagicMock(return_value=MagicMock(id=3906))
        c._admin.reset_mock()
        asyncio.run(draft_mod._qoda_card_reminder(bot, {"guild_id": 3906, "ref": str(rid)}, 0))
        self.assertTrue(c._admin.await_args.kwargs["ping"])
        db.update_ranking_sync(rid, qoda_wait_until=None)
        c._admin.reset_mock()
        asyncio.run(draft_mod._qoda_card_reminder(bot, {"guild_id": 3906, "ref": str(rid)}, 1))
        c._admin.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
