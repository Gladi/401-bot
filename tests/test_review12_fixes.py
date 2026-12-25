"""Review-Runde 12: offene Qoda-Antworten erst nach einer Zugzeit als pass werten, Überwachung und Start rechnen das
Qoda-Paar gleich, keine Erinnerung nach der Frist, veraltete Start-Vorschau, eingefrorene Stunden in der Vorschau,
`gone:`-Schlüssel nach einer Rückkehr, /draft resume mit neuem Pausengrund."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402

HOUR = 3600


def qoda_draft(gid, force_in):
    did = db.create_draft_sync(gid, "15", "202701212000", [(1, "A0", 5), (2, "A1", 5)], qoda_a="A0", qoda_b="A1")
    db.update_draft_sync(did, qoda_force_at=time.time() + force_in)
    return did


def resume_inter(gid):
    i = MagicMock(guild_id=gid, guild=MagicMock(id=gid), user=MagicMock(id=9, mention="<@9>"))
    i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
    return i


class ForcePassTimeTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_resume_in_the_qoda_phase_waits_for_one_turn(self):
        c = cog(live())
        did = qoda_draft(12101, 5 * HOUR)
        c._current = AsyncMock(return_value=db.get_draft_sync(did))
        i = resume_inter(12101)
        asyncio.run(draft.DraftCog.resume.callback(c, i))
        self.assertIn("from <t:", i.response.send_message.await_args.args[0])
        self.assertNotIn("view", i.response.send_message.await_args.kwargs)

    def test_the_button_is_refused_before_the_time(self):
        c = cog(live())
        did = qoda_draft(12102, 5 * HOUR)
        c.after_resume = AsyncMock()
        i = resume_inter(12102)
        asyncio.run(c.qoda_force_pass(i, did))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"], d["b_choice"]), ("qoda", "pending", "pending"))
        c.after_resume.assert_not_awaited()

    def test_after_one_turn_open_answers_become_pass(self):
        c = cog(live())
        did = qoda_draft(12103, -60)
        c.after_resume, c._strip_qoda_question, c.refresh_qoda_history = AsyncMock(), AsyncMock(), AsyncMock()
        c._current = AsyncMock(return_value=db.get_draft_sync(did))
        i = resume_inter(12103)
        asyncio.run(draft.DraftCog.resume.callback(c, i))
        self.assertIsInstance(i.response.send_message.await_args.kwargs.get("view"), draft.QodaKeepView)
        c.say = AsyncMock()
        asyncio.run(c.qoda_force_pass(resume_inter(12103), did))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"], d["b_choice"]), ("running", "pass", "pass"))
        self.assertEqual(c.say.await_args.args[1], "draft_qoda_timeout_pass")       # öffentlich (Sonnet M3)
        self.assertEqual(c.say.await_args.kwargs["tags"], "[A0], [A1]")

    def test_a_pause_does_not_count(self):
        did = qoda_draft(12104, 2 * HOUR)
        force_at = db.get_draft_sync(did)["qoda_force_at"]
        now = time.time()
        self.assertEqual(db.pause_draft_sync(did, "manual", now=now), "paused")
        db.unpause_draft_sync(did, now=now + 3 * HOUR)
        self.assertAlmostEqual(db.get_draft_sync(did)["qoda_force_at"], force_at + 3 * HOUR, delta=2)


class MonitorPairLikeStartTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_the_monitor_pair_matches_the_start_after_a_merge(self):
        # A3 geht in A8 auf (A8 bekommt Platz 4), Halter A0 fällt weg, Halter A7 rutscht damit aus den Top 6
        c = cog(live(9))
        rid = frozen_ranking(12201, c)
        old = {str(600 + i): [(600 + i) * 10] for i in range(9)}
        old["603"] = [6030, 6031]
        db.update_ranking_sync(rid, rosters=json.dumps(old), qoda_a_id=600, qoda_b_id=607, qoda_hand=1)
        now_live = live(9, skip={0})
        now_live["A3"] = SimpleNamespace(alliance_id=603, tag="A3", name="x", power=1, players=2)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
        members = {608: {6030, 6031, 6080}, 603: {1}}
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: members.get(i, {i * 10}) for i in ids})
        row = db.get_ranking_sync(rid)
        result = asyncio.run(c.check_frozen(row))
        plan = asyncio.run(c.start_plan_from(MagicMock(id=12201), row))
        self.assertIn(("A3", "A8"), plan["merged"])
        self.assertEqual(result["next_pair"], (plan["a"], plan["b"]))
        self.assertNotIn("A7", (plan["a"], plan["b"]))


class ReminderDeadlineTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_no_retry_close_to_the_deadline(self):
        now = time.time()
        rid = db.create_reminder_sync(12301, "r12_late", "deadline", now, [3], deadline=now + 1000, now=now)
        self.assertEqual(db.claim_reminder_sync(rid, now + 825), 0)
        self.assertFalse(db.retry_reminder_sync(rid, 0, now + 825))    # nächster Versuch läge nach der Frist

    def test_no_claim_after_the_deadline(self):
        now = time.time()
        rid = db.create_reminder_sync(12302, "r12_late2", "deadline", now, [10], deadline=now + 1000, now=now)
        self.assertEqual(db.claim_reminder_sync(rid, now + 405), 0)
        self.assertTrue(db.retry_reminder_sync(rid, 0, now + 405))     # Versuch in 5 Min liegt noch vor der Frist
        self.assertIsNone(db.claim_reminder_sync(rid, now + 1100))     # Bot war weg: nach der Frist nichts mehr
        self.assertEqual(db.get_reminder_sync(rid)["status"], "done")


class PreviewTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_refreeze_while_the_preview_is_open_stops_the_start(self):
        c = cog(live())
        rid = frozen_ranking(12401, c)
        row = db.get_ranking_sync(rid)
        plan = {"ranking_id": rid, "begin_at": None, "ranking_state": c.ranking_state(row), "card_state": None}
        db.update_ranking_sync(rid, taken_at=row["taken_at"] + 100)            # inzwischen neu eingefroren
        c.close_qoda_card = AsyncMock(side_effect=lambda _g, r, _why: r)
        c.post_qoda_card = AsyncMock()
        c.start_lock = asyncio.Lock()
        i = MagicMock(guild=MagicMock(id=12401), user=MagicMock(mention="<@9>"))
        i.followup.send = AsyncMock()
        asyncio.run(c.begin(i, plan))
        self.assertIn("frozen ranking changed", i.followup.send.await_args.args[0])
        self.assertIsNone(db.current_draft_sync(12401))

    def test_the_preview_shows_the_frozen_hours(self):
        c = cog(live())
        c.map = MagicMock(season="S")
        plan = {"slots": [(1, "A0", 5)], "begin_at": None, "early": False, "season": "15", "season_at": time.time(),
                "a": None, "b": None, "hours": 9}
        self.assertIn("9", c.preview_text(plan))


class RecheckGoneKeysTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_returned_alliance_needs_a_second_confirmation_again(self):
        c = cog(live())
        rid = frozen_ranking(12501, c)
        db.update_ranking_sync(rid, monitor_seen=json.dumps(["gone:A3"]))
        did = db.create_draft_sync(12501, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        db.update_draft_sync(did, status="launching")
        c.post_qoda_card = AsyncMock()
        plan = {"dropped": ["A4"], "slots": [(1, "A3", 5)], "initial_ranking": [{"tag": "A3"}], "renamed": []}
        self.assertTrue(asyncio.run(c.recheck_missing(MagicMock(id=12501), db.get_draft_sync(did),
                                                      db.get_ranking_sync(rid), plan)))
        seen = set(json.loads(db.get_ranking_sync(rid)["monitor_seen"]))
        self.assertEqual(seen, {"gone:A4"})


class ResumeNewReasonTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_resume_names_a_reason_that_came_in_meanwhile(self):
        c = cog(live())
        did = db.create_draft_sync(12601, "15", "202701212000", [(1, "A0", 5)])
        db.update_draft_sync(did, status="running")
        db.pause_draft_sync(did, "manual")
        c._current = AsyncMock(return_value=db.get_draft_sync(did))
        real = db.unpause_draft

        async def racing(draft_id, reasons=None):           # zwischen Lesen und Fortsetzen kommt "help" dazu
            db.pause_draft_sync(draft_id, "help")
            return await real(draft_id, reasons)

        i = resume_inter(12601)
        try:
            db.unpause_draft = racing
            asyncio.run(draft.DraftCog.resume.callback(c, i))
        finally:
            db.unpause_draft = real
        self.assertIn("help", i.response.send_message.await_args.args[0])
        self.assertEqual(db.get_draft_sync(did)["status"], "paused")


class NoSilentReduceTests(unittest.TestCase):
    """Review R12 H1 (Sonnet) [Z40]: bis 2.7 nie still kürzen."""

    def setUp(self):
        db.init()

    def run_turn(self, gid, strict_max, loose_max):
        from _draftcog import make_cog
        did = db.create_draft_sync(gid, "15", "202701212000", [(13, "VQN", 2), (14, "DZG", 2), (15, "XYZ", 2)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 13, status="done", picks=json.dumps(["10", "11"]), picked_at=1.0)
        c = make_cog(map=MagicMock(), check_remind=AsyncMock(return_value=None), post_turn=AsyncMock(),
                     write_sheet=AsyncMock(), _admin=AsyncMock(), finish=AsyncMock())
        c.map.max_possible = MagicMock(side_effect=lambda count, taken, strict=True, **_k:
                                       min(count, strict_max if strict else loose_max))
        asyncio.run(c.next_turn(MagicMock(id=gid), did))
        return c, next(x for x in db.draft_slots_sync(did) if x["rank"] == 14)

    def test_full_count_only_against_42_keeps_the_full_count(self):
        c, slot = self.run_turn(12701, 1, 2)
        self.assertEqual((slot["status"], slot["count"]), ("active", 2))
        self.assertEqual(c.post_turn.await_args.kwargs["note"][0], "draft_turn_deadend")     # 2.7: Hinweis + Hilfe
        self.assertEqual(slot["deadend"], 1)
        self.assertFalse(c.post_turn.await_args.kwargs["reduced"])
        self.assertIn("rule 4.2", c._admin.await_args.args[1])

    def test_a_real_shortage_still_reduces(self):
        c, slot = self.run_turn(12702, 1, 1)
        self.assertEqual(slot["count"], 1)
        c._admin.assert_not_awaited()


class SonnetRound12SmallTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_qoda_click_during_a_new_pause_says_paused(self):
        c = cog(live())
        did = qoda_draft(12801, 5 * HOUR)
        c.may_act = AsyncMock(return_value=True)
        real = db.update_draft

        async def pause_first(draft_id, only_if=None, **fields):     # /draft pause kommt dazwischen
            db.pause_draft_sync(draft_id, "manual")
            return await real(draft_id, only_if=only_if, **fields)

        i = MagicMock()
        i.response.defer, i.followup.send = AsyncMock(), AsyncMock()
        i.locale = "en-US"
        try:
            db.update_draft = pause_first
            asyncio.run(c.qoda_answer(i, did, "a", "keep"))
        finally:
            db.update_draft = real
        self.assertIn("paused", i.followup.send.await_args.args[0].lower())

    def test_auto_start_after_stfc_returns_moves_the_next_card(self):
        c = cog(live())
        did = db.create_draft_sync(12802, "15", "202701212000", [], begin_at=time.time() + 60)
        db.hold_for_card_sync(did, 12802, "start_unchecked", {"season": "15"})
        db.update_draft_sync(did, wait_until=time.time() - 60)
        c._strip_card = AsyncMock()
        self.assertTrue(asyncio.run(c.stfc_back_while_card_open(MagicMock(id=12802))))
        self.assertGreater(db.get_draft_sync(did)["wait_until"], time.time())

    def test_missing_values_come_from_the_drafts_season(self):
        c = cog(live())
        rid = frozen_ranking(12803, c)
        start = db.get_ranking_sync(rid)["season_start"]
        did = db.create_draft_sync(12803, "15", "202701212000", [(1, "A0", 5)], ranking_id=rid)
        db.update_draft_sync(did, frozen_values=json.dumps({"bands": [[1, 18, 2]], "min_tier": 2}))
        rc = MagicMock()
        rc.season_values = AsyncMock(return_value=({"hours": 7}, {}, []))
        rc.value = AsyncMock(return_value=99)
        c.bot.get_cog.side_effect = lambda name: rc if name == "RulesCog" else None
        values = asyncio.run(c.draft_values(db.get_draft_sync(did)))
        self.assertEqual(values["hours"], 7)
        self.assertEqual(rc.season_values.await_args.args, (12803, start))


if __name__ == "__main__":
    unittest.main()
