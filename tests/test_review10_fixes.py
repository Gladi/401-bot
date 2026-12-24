"""Review-Runde 10: Neustart nach dem Season-Start, Brett-Revision ohne Pause, Rückfrage bei /draft resume in der
Qoda-Phase, Resume nur der angezeigten Gründe, Erinnerungen mit Wiederholung, X + Y -> Z beim Start, kein
Neu-Einfrieren nach dem Start, Karte und Anhalten in einer Transaktion."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import DAY, cog, forums, inter, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from bot401 import db, reminders  # noqa: E402
from bot401.cogs import draft, draft_ranking  # noqa: E402
from bot401.texts import T  # noqa: E402


def running_draft(gid, status="running"):
    did = db.create_draft_sync(gid, "15", "202701212000", [(1, "A0", 5), (2, "A1", 5)])
    db.update_draft_sync(did, status=status)
    return did


class UsedRankingTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_used_ranking_still_gives_its_entries(self):
        c = cog(live())
        rid = frozen_ranking(10101, c)
        db.update_ranking_sync(rid, status="used")
        entries, _r, _v = c.frozen(db.get_ranking_sync(rid))
        self.assertEqual(len(entries), 8)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=10101), db.get_ranking_sync(rid)))
        self.assertEqual(len(plan["slots"]), 8)

    def test_season_started_reads_the_ranking(self):
        c = cog(live())
        rid = frozen_ranking(10102, c, season_in=-60)
        did = db.create_draft_sync(10102, "15", "202701212000", [], begin_at=time.time() + 60, ranking_id=rid)
        self.assertTrue(asyncio.run(c.season_started(db.get_draft_sync(did))))
        rid2 = frozen_ranking(10102, c, season_in=DAY)
        did2 = db.create_draft_sync(10102, "16", "202701212000", [], begin_at=time.time() + 60, ranking_id=rid2)
        self.assertFalse(asyncio.run(c.season_started(db.get_draft_sync(did2))))

    def test_restart_vote_after_the_season_start_does_not_restart(self):
        c = cog(live())
        c.lock, c.start_lock = asyncio.Lock(), asyncio.Lock()
        rid = frozen_ranking(10103, c, season_in=-60)
        did = running_draft(10103)
        db.update_draft_sync(did, ranking_id=rid, restart_vote_id=77)
        from bot401 import votes as vt
        vote = {"id": 77, "draft_restart_id": did, "status": "done", "result": json.dumps({"tag": vt.TAG_PASSED})}
        self.assertFalse(asyncio.run(c.handle_restart_vote(MagicMock(id=10103), vote)))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["restart_handled"]), ("running", 1))
        self.assertIn("season has already started", c._admin.await_args.args[1])
        self.assertTrue(c._admin.await_args.kwargs["ping"])


class RevisionTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_pause_reasons_and_resume_keep_the_board_revision(self):
        did = running_draft(10201)
        rev = db.draft_revision_sync(did)[0]
        db.pause_draft_sync(did, "help")
        db.pause_draft_sync(did, "manual")
        db.unpause_draft_sync(did, ["manual"])
        db.unpause_draft_sync(did)
        self.assertEqual(db.draft_revision_sync(did)[0], rev)
        kinds = [e["kind"] for e in db.draft_events_sync(did)]
        self.assertEqual(kinds[-4:], ["pause:help", "pause:manual", "unpause", "draft:running"])

    def test_qoda_answers_are_events(self):
        did = running_draft(10202, status="qoda")
        db.update_draft_sync(did, a_choice="pass")
        self.assertEqual(db.draft_events_sync(did)[-1]["kind"], "draft:qoda")


class ResumeTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def make(self, gid, status):
        c = cog(live())
        c.lock = asyncio.Lock()
        did = running_draft(gid, status=status)
        c._current = AsyncMock(side_effect=lambda _i: db.get_draft_sync(did))
        i = inter(gid)
        i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
        return c, did, i

    def test_resume_in_the_qoda_phase_asks_first(self):
        c, did, i = self.make(10301, "qoda")
        db.update_draft_sync(did, qoda_a="A0", qoda_b="A1", a_choice="pending", b_choice="pending")
        asyncio.run(draft.DraftCog.resume.callback(c, i))
        self.assertIsInstance(i.response.send_message.await_args.kwargs["view"], draft.QodaKeepView)
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"], d["b_choice"]), ("qoda", "pending", "pending"))
        c.refresh_qoda_history, c.after_resume = AsyncMock(), AsyncMock()
        asyncio.run(c.qoda_force_pass(i, did))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"], d["b_choice"]), ("running", "pass", "pass"))
        self.assertIn("treated the open Qoda answers as pass", c._admin.await_args.args[1])

    def test_resume_anyway_keeps_a_reason_that_came_in_later(self):
        c, did, i = self.make(10302, "running")
        db.pause_draft_sync(did, "manual")
        db.pause_draft_sync(did, "help")
        asyncio.run(draft.DraftCog.resume.callback(c, i))
        view = i.response.send_message.await_args.kwargs["view"]
        db.pause_draft_sync(did, "unknown_check")              # kommt nach der Rückfrage dazu
        c.after_resume = AsyncMock()
        asyncio.run(c.resume_all(i, did, view.reasons))
        self.assertEqual(db.get_draft_sync(did)["status"], "paused")
        self.assertEqual(db.pause_reasons_sync(did), ["unknown_check"])
        self.assertIn("unknown_check", i.response.edit_message.await_args.kwargs["content"])
        c.after_resume.assert_not_awaited()


class ReminderRetryTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_failed_step_is_tried_again_and_given_up_after_the_limit(self):
        now = time.time()
        rid = db.create_reminder_sync(10401, "r10_fail", "start", now - 10, [0], now=now - 10)
        calls = []

        async def boom(_bot, rem, step):
            calls.append(step)
            raise RuntimeError("discord down")
        with patch.dict(reminders.HANDLERS, {"r10_fail": boom}):
            t = now
            for _ in range(db.REMINDER_RETRIES + 2):
                asyncio.run(reminders.run_due(None, now=t, kinds=["r10_fail"]))
                t += db.REMINDER_RETRY_AFTER + 1
        self.assertEqual(len(calls), db.REMINDER_RETRIES + 1)
        self.assertEqual(db.get_reminder_sync(rid)["status"], "done")

    def test_a_retry_that_works_sends_once(self):
        now = time.time()
        rid = db.create_reminder_sync(10402, "r10_flaky", "start", now - 10, [0], now=now - 10)
        calls = []

        async def flaky(_bot, rem, step):
            calls.append(step)
            if len(calls) == 1:
                raise RuntimeError("once")
        with patch.dict(reminders.HANDLERS, {"r10_flaky": flaky}):
            asyncio.run(reminders.run_due(None, now=now, kinds=["r10_flaky"]))
            self.assertEqual(db.get_reminder_sync(rid)["status"], "open")
            asyncio.run(reminders.run_due(None, now=now + db.REMINDER_RETRY_AFTER + 1, kinds=["r10_flaky"]))
        self.assertEqual(calls, [0, 0])
        self.assertEqual(db.get_reminder_sync(rid)["status"], "done")

    def test_without_a_handler_nothing_is_claimed(self):
        now = time.time()
        rid = db.create_reminder_sync(10403, "r10_none", "start", now - 10, [0], now=now - 10)
        asyncio.run(reminders.run_due(None, now=now, kinds=["r10_none"]))
        r = db.get_reminder_sync(rid)
        self.assertEqual((r["status"], r["sent"]), ("open", 0))


class MergeIntoNewAtStartTests(unittest.TestCase):
    def setUp(self):
        db.init()

    @patch.object(draft, "MERGE_NEW_AT_START", True)
    def test_the_new_alliance_gets_the_higher_place_and_the_qoda_role(self):
        c = cog(live())
        rid = frozen_ranking(10501, c)
        old = {str(600 + i): [(600 + i) * 10] for i in range(8)}
        old.update({"602": [6020, 6021], "605": [6050, 6051]})
        db.update_ranking_sync(rid, rosters=json.dumps(old), qoda_a_id=605, qoda_b_id=601, qoda_hand=1)
        now_live = live()
        now_live["A2"] = SimpleNamespace(alliance_id=602, tag="A2", name="x", power=1, players=2)
        now_live["A5"] = SimpleNamespace(alliance_id=605, tag="A5", name="x", power=1, players=2)
        now_live["ZN"] = SimpleNamespace(alliance_id=699, tag="ZN", name="new", power=1, players=6)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
        members = {699: {6020, 6021, 6050, 6051, 1}, 602: {9}, 605: {8}}
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: members.get(i, {i * 10}) for i in ids})
        plan = asyncio.run(c.start_plan_from(MagicMock(id=10501), db.get_ranking_sync(rid)))
        tags = [tag for _r, tag, _n in plan["slots"]]
        self.assertEqual(tags[:4], ["A0", "A1", "ZN", "A3"])              # ZN auf Platz 3 (vorher A2)
        self.assertNotIn("A5", tags)
        self.assertEqual(sorted(plan["merged"]), [("A2", "ZN"), ("A5", "ZN")])
        self.assertEqual((plan["a"], plan["b"]), ("ZN", "A1"))            # Qoda-Rolle von A5 geht an ZN


class FreezeAfterStartTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_no_refreeze_once_a_draft_of_the_ranking_started(self):
        c = cog(live())
        rid = frozen_ranking(10601, c)
        did = db.create_draft_sync(10601, "15", "202701212000", [], begin_at=time.time() + 60, ranking_id=rid)
        db.update_draft_sync(did, status="launching")
        before = db.get_ranking_sync(rid)["taken_at"]
        with forums():
            self.assertIsNone(asyncio.run(c.freeze_season(MagicMock(id=10601), db.get_ranking_sync(rid), "manual")))
        self.assertEqual(db.get_ranking_sync(rid)["taken_at"], before)


class HoldForCardTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_hold_and_card_come_together_and_unposted_cards_are_found(self):
        did = db.create_draft_sync(10701, "15", "202701212000", [], begin_at=time.time() + 60)
        cid = db.hold_for_card_sync(did, 10701, "start_unchecked", {"season": "15"})
        self.assertIsNone(db.get_draft_sync(did)["begin_at"])
        self.assertEqual(db.hold_for_card_sync(did, 10701, "start_unchecked", {"season": "15"}), cid)   # keine zweite
        self.assertEqual([x["id"] for x in db.unposted_cards_sync(10701, time.time() + 1)], [cid])
        db.update_draft_sync(did, status="cancelled")
        self.assertIsNone(db.hold_for_card_sync(did, 10701, "start_unchecked", {}))


class LoneHolderTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_lone_holder_entered_in_b_is_stored_as_a(self):
        c = cog(live())
        rid = frozen_ranking(10801, c)
        db.update_ranking_sync(rid, card_message_id=5001)
        i = MagicMock(guild_id=10801, guild=MagicMock(id=10801), user=MagicMock(id=9, mention="<@9>"),
                      message=SimpleNamespace(id=5001))
        i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
        with patch.object(draft_ranking, "is_admin", return_value=True):
            asyncio.run(c.rank_qoda_submit(i, rid, None, "A2"))
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["qoda_a_id"], r["qoda_b_id"]), (602, None))


if __name__ == "__main__":
    unittest.main()
