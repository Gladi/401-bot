"""Erinnerungshelfer 5.4 (Stufe 2): Bezug nach Start / vor Frist, einmalige Schritte, Abstand, DB-Zustand,
kein Schwall nach Ausfall, Draft-Pausen frieren nur Draft-Erinnerungen ein, Frist verschieben, mehrere Nachrichten."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import _testenv  # noqa: F401

from bot401 import db, reminders as rm  # noqa: E402
from test_draft_amend_hardening import setup_running_draft  # noqa: E402

M = 60
T0 = 10_000_000.0


class TimesTests(unittest.TestCase):
    def test_start_steps(self):
        self.assertEqual(rm.times("start", T0, T0 + 960 * M, [480, 840], None), [T0 + 480 * M, T0 + 840 * M])

    def test_deadline_steps_and_past_or_late_points_drop(self):
        self.assertEqual(rm.times("deadline", T0, T0 + 100 * M, [60, 10], None), [T0 + 40 * M, T0 + 90 * M])
        self.assertEqual(rm.times("deadline", T0, T0 + 30 * M, [60, 10], None), [T0 + 20 * M])   # 60 vor Start
        self.assertEqual(rm.times("start", T0, T0 + 30 * M, [0, 30, 45], None), [T0])            # ab Frist nichts

    def test_every_after_last_step_until_deadline(self):
        self.assertEqual(rm.times("start", T0, T0 + 100 * M, [10], 30), [T0 + 10 * M, T0 + 40 * M, T0 + 70 * M])
        self.assertEqual(rm.times("start", T0, None, [], 60, limit=3), [T0 + 60 * M, T0 + 120 * M, T0 + 180 * M])

    def test_deadline_every_counts_from_start_and_merges(self):
        self.assertEqual(rm.times("deadline", T0, T0 + 90 * M, [30], 30), [T0 + 30 * M, T0 + 60 * M])

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            rm.times("sometime", T0, None, [1], None)
        with self.assertRaises(ValueError):
            rm.times("deadline", T0, None, [1], None)


class DbReminderTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_claim_sends_each_step_once(self):
        rid = db.create_reminder_sync(1, "t", "start", T0, [10, 20], deadline=T0 + 60 * M, now=T0)
        self.assertIsNone(db.claim_reminder_sync(rid, T0 + 5 * M))            # noch nicht fällig
        self.assertEqual(db.claim_reminder_sync(rid, T0 + 10 * M), 0)
        self.assertIsNone(db.claim_reminder_sync(rid, T0 + 11 * M))           # zweiter Takt: nichts
        self.assertEqual(db.claim_reminder_sync(rid, T0 + 25 * M), 1)
        self.assertEqual(db.get_reminder_sync(rid)["status"], "done")

    def test_no_burst_after_outage_only_latest_step(self):
        rid = db.create_reminder_sync(1, "t", "start", T0, [10, 20, 30], now=T0)
        self.assertEqual(db.claim_reminder_sync(rid, T0 + 35 * M), 2)
        self.assertEqual(db.get_reminder_sync(rid)["status"], "done")

    def test_created_late_skips_past_points(self):
        rid = db.create_reminder_sync(1, "t", "start", T0, [10, 20], now=T0 + 15 * M)
        rem = db.get_reminder_sync(rid)
        self.assertEqual((rem["sent"], rem["next_at"]), (1, T0 + 20 * M))
        gone = db.create_reminder_sync(1, "t", "start", T0, [10], now=T0 + 15 * M)
        self.assertEqual(db.get_reminder_sync(gone)["status"], "done")

    def test_every_keeps_going(self):
        rid = db.create_reminder_sync(1, "t", "start", T0, [], every=60, now=T0)
        self.assertEqual(db.claim_reminder_sync(rid, T0 + 60 * M), 0)
        self.assertEqual(db.claim_reminder_sync(rid, T0 + 125 * M), 1)
        self.assertEqual(db.get_reminder_sync(rid)["next_at"], T0 + 180 * M)
        self.assertEqual(db.claim_reminder_sync(rid, T0 + 1000 * M), 15)        # lange weg: nur der letzte

    def test_due_filter_by_kind(self):
        a = db.create_reminder_sync(2, "kind_a", "start", T0, [1], now=T0)
        b = db.create_reminder_sync(2, "kind_b", "start", T0, [1], now=T0)
        due = [r["id"] for r in db.due_reminders_sync(T0 + 2 * M, ["kind_a"])]
        self.assertIn(a, due)
        self.assertNotIn(b, due)

    def test_move_deadline_resets_future_points(self):
        rid = db.create_reminder_sync(1, "t", "deadline", T0, [60, 30], deadline=T0 + 120 * M, now=T0)
        self.assertEqual(db.claim_reminder_sync(rid, T0 + 61 * M), 0)          # 60 vor der Frist gesendet
        self.assertTrue(db.move_reminder_deadline_sync(rid, T0 + 240 * M, now=T0 + 70 * M))   # extend
        rem = db.get_reminder_sync(rid)
        self.assertEqual((rem["sent"], rem["next_at"], rem["status"]), (0, T0 + 180 * M, "open"))

    def test_cancel_and_messages(self):
        rid = db.create_reminder_sync(3, "vote", "start", T0, [1, 2], ref="VOTE-1", now=T0)
        db.add_reminder_message_sync(rid, 11, 111)
        db.add_reminder_message_sync(rid, 12, 222)
        gone = db.cancel_reminders_sync(kind="vote", ref="VOTE-1")
        self.assertEqual(gone[0]["messages"], [[11, 111], [12, 222]])
        self.assertEqual(db.get_reminder_sync(rid)["status"], "cancelled")
        self.assertIsNone(db.claim_reminder_sync(rid, T0 + 10 * M))
        with self.assertRaises(ValueError):
            db.cancel_reminders_sync()

    def test_draft_pause_freezes_only_draft_reminders(self):
        did = setup_running_draft(9201)
        mine = db.create_reminder_sync(9201, "t", "start", T0, [60], deadline=T0 + 120 * M, draft_id=did, now=T0)
        other = db.create_reminder_sync(9201, "vote", "start", T0, [60], now=T0)
        db.pause_draft_sync(did, "manual", now=T0 + 30 * M)
        due = [r["id"] for r in db.due_reminders_sync(T0 + 90 * M) if r["id"] in (mine, other)]
        self.assertEqual(due, [other])
        db.unpause_draft_sync(did, now=T0 + 90 * M)                             # 60 min Pause
        rem = db.get_reminder_sync(mine)
        self.assertEqual((rem["next_at"], rem["deadline"], rem["paused_at"]), (T0 + 120 * M, T0 + 180 * M, None))

    def test_created_during_pause_starts_frozen(self):
        did = setup_running_draft(9202)
        db.pause_draft_sync(did, "manual")
        rid = db.create_reminder_sync(9202, "t", "start", T0, [1], draft_id=did, now=T0)
        self.assertIsNotNone(db.get_reminder_sync(rid)["paused_at"])
        self.assertIsNone(db.claim_reminder_sync(rid, T0 + 5 * M))


class RunDueTests(unittest.TestCase):
    def test_handler_called_once_and_errors_do_not_stop_others(self):
        db.init()
        calls = []

        async def ok(bot, rem, step):
            calls.append((rem["kind"], step))

        async def boom(bot, rem, step):
            raise RuntimeError("x")

        start = 20_000_000.0
        db.create_reminder_sync(4, "rt_boom", "start", start, [1], now=start)
        db.create_reminder_sync(4, "rt_ok", "start", start, [1], now=start)
        with patch.dict(rm.HANDLERS, {"rt_ok": ok, "rt_boom": boom}):
            n = asyncio.run(rm.run_due(None, now=start + 2 * M, kinds=["rt_ok", "rt_boom"]))
            again = asyncio.run(rm.run_due(None, now=start + 3 * M, kinds=["rt_ok", "rt_boom"]))
        self.assertEqual((n, again), (1, 0))
        self.assertEqual(calls, [("rt_ok", 0)])

    def test_cog_close_all_cards_cancels_draft_reminders(self):
        from test_draft_amend_hardening import make_cog
        did = setup_running_draft(9203)
        rid = db.create_reminder_sync(9203, "t", "start", T0, [1], draft_id=did, now=T0)
        cog = make_cog()
        asyncio.run(cog.close_all_cards(AsyncMock(), did, "cancel"))
        self.assertEqual(db.get_reminder_sync(rid)["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
