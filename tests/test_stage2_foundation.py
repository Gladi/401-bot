"""Stufe 2, Grundlagen: Pausengründe als Menge (pause_reasons / paused_from), Brett- und Platz-Revision,
Ereignisprotokoll draft_events und Kartenregister admin_cards. Rein offline, erfundene Kürzel."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402


def run(coro):
    return asyncio.run(coro)


class PauseReasonDbTests(unittest.TestCase):
    def test_running_pause_freezes_deadline_and_restores_it(self):
        did = setup_running_draft(9101)
        now = 1_000_000.0
        db.update_slot_sync(did, 1, status="active", deadline=now + 3600, remind_at=now + 600)
        self.assertEqual(db.pause_draft_sync(did, "manual", now=now), "paused")
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["paused_from"]), ("paused", "running"))
        self.assertEqual(json.loads(d["pause_reasons"]), ["manual"])
        self.assertEqual((d["paused_left"], d["paused_remind"]), (3600, 600))
        res = db.unpause_draft_sync(did, ["manual"], now=now + 5000)
        self.assertEqual(res, {"resumed": True, "to": "running", "left": [], "changed": True})
        slot = db.draft_slots_sync(did)[0]
        self.assertEqual((slot["deadline"], slot["remind_at"]), (now + 5000 + 3600, now + 5000 + 600))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["paused_from"], d["pause_reasons"]), ("running", None, "[]"))

    def test_reasons_are_a_set_and_only_the_last_one_resumes(self):
        did = setup_running_draft(9102)
        self.assertEqual(db.pause_draft_sync(did, "help"), "paused")
        self.assertEqual(db.pause_draft_sync(did, "manual"), "added")
        self.assertEqual(db.pause_draft_sync(did, "manual"), "already")
        self.assertEqual(db.pause_reasons_sync(did), ["help", "manual"])
        res = db.unpause_draft_sync(did, ["help"])
        self.assertFalse(res["resumed"])
        self.assertEqual(res["left"], ["manual"])
        self.assertEqual(db.get_draft_sync(did)["status"], "paused")
        self.assertEqual(db.unpause_draft_sync(did, ["help"])["changed"], False)   # Grund schon weg: nichts
        self.assertTrue(db.unpause_draft_sync(did, ["manual"])["resumed"])
        self.assertIsNone(db.unpause_draft_sync(did, ["manual"]))                   # nicht pausiert

    def test_qoda_pause_freezes_qoda_reminder_and_returns_to_qoda(self):
        did = setup_running_draft(9103)
        now = 2_000_000.0
        db.update_draft_sync(did, status="qoda", qoda_a="ALPHA", a_choice="pending", qoda_remind_at=now + 900)
        self.assertEqual(db.pause_draft_sync(did, "manual", now=now), "paused")
        d = db.get_draft_sync(did)
        self.assertEqual((d["paused_from"], d["paused_remind"], d["qoda_remind_at"]), ("qoda", 900, None))
        self.assertNotIn(did, [d["id"] for d in db.qoda_reminders_due_sync(now + 10_000)])   # eingefroren
        res = db.unpause_draft_sync(did, now=now + 100)
        self.assertEqual(res["to"], "qoda")
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["qoda_remind_at"], d["a_choice"]), ("qoda", now + 100 + 900, "pending"))

    def test_old_paused_draft_without_reasons_counts_as_manual(self):
        did = setup_running_draft(9104)
        db.update_draft_sync(did, status="paused")             # Stand vor Stufe 2: nur der Status
        self.assertEqual(db.pause_reasons_sync(did), ["manual"])
        self.assertEqual(db.unpause_draft_sync(did, ["manual"])["to"], "running")

    def test_not_pausable_states(self):
        did = setup_running_draft(9105)
        db.update_draft_sync(did, status="done")
        self.assertIsNone(db.pause_draft_sync(did, "manual"))


class RevisionAndEventTests(unittest.TestCase):
    def test_board_revision_counts_only_real_changes(self):
        did = setup_running_draft(9111)
        rev0, slots0 = db.draft_revision_sync(did)
        db.update_slot_sync(did, 1, turn_message_id=55, remind_at=1.0, deadline=2.0)   # nicht fachlich
        self.assertEqual(db.draft_revision_sync(did), (rev0, slots0))
        db.update_slot_sync(did, 1, status="active")
        rev1, slots1 = db.draft_revision_sync(did)
        self.assertEqual(rev1, rev0 + 1)
        self.assertEqual(slots1[1], slots0[1] + 1)
        self.assertEqual(slots1[2], slots0[2])                  # anderer Platz unverändert
        db.update_draft_sync(did, qoda_message_id=77)           # nicht fachlich
        self.assertEqual(db.draft_revision_sync(did)[0], rev1)
        db.update_draft_sync(did, a_choice="keep")              # Qoda-Rolle: fachlich
        self.assertEqual(db.draft_revision_sync(did)[0], rev1 + 1)

    def test_failed_only_if_does_not_bump(self):
        did = setup_running_draft(9112)
        rev0, _ = db.draft_revision_sync(did)
        self.assertFalse(db.update_slot_sync(did, 1, only_if={"status": "done"}, status="waiting"))
        self.assertEqual(db.draft_revision_sync(did)[0], rev0)

    def test_events_record_picks_swaps_and_pauses_in_order(self):
        did = setup_running_draft(9113)
        db.update_slot_sync(did, 1, status="done", picks="[1]")
        db.swap_slots_sync(did, 2, 3)
        db.pause_draft_sync(did, "manual")
        db.unpause_draft_sync(did)
        events = db.draft_events_sync(did)
        kinds = [(e["kind"], e["slot"]) for e in events]
        self.assertIn(("slot:done", 1), kinds)
        self.assertIn(("slot:swap", 2), kinds)
        self.assertEqual(kinds[-2:], [("pause:manual", None), ("draft:running", None)])
        self.assertEqual([e["seq"] for e in events], list(range(1, len(events) + 1)))
        self.assertTrue(all(e["feasible"] is None for e in events))   # dreiwertig, hier unbekannt
        revs = [e["revision"] for e in events]
        self.assertEqual(revs, sorted(revs))

    def test_amend_bumps_changed_slots(self):
        did = setup_running_draft(9114)
        db.update_slot_sync(did, 1, status="done", picks="[1]")
        _, before = db.draft_revision_sync(did)
        aid = db.create_amend_sync(did, {"ALPHA": [2]}, ["ALPHA"], ["x"], 1)
        self.assertTrue(db.apply_amend_sync(aid, did, {}, {1: [2]}))
        _, after = db.draft_revision_sync(did)
        self.assertEqual(after[1], before[1] + 1)
        self.assertEqual(db.draft_events_sync(did)[-1]["kind"], "slot:amend")


class CardRegisterTests(unittest.TestCase):
    def test_open_close_and_close_all(self):
        did = setup_running_draft(9121)
        a = db.open_card_sync(9121, did, "help", ref="1", revision=3)
        b = db.open_card_sync(9121, did, "unknown_check")
        other = db.open_card_sync(9121, None, "misc")
        self.assertEqual([c["id"] for c in db.open_cards_sync(9121, did)], [a, b])
        self.assertTrue(db.close_card_sync(a, "clicked"))
        self.assertFalse(db.close_card_sync(a, "clicked"))      # zweiter Klick entscheidet nicht noch einmal
        self.assertFalse(db.update_card_sync(a, message_id=5))  # geschlossene Karte bleibt, wie sie ist
        closed = db.close_draft_cards_sync(did, "cancel")
        self.assertEqual([c["id"] for c in closed], [b])
        self.assertEqual(db.get_card_sync(b)["closed_reason"], "cancel")
        self.assertEqual([c["id"] for c in db.open_cards_sync(9121)], [other])

    def test_card_in_same_transaction_rolls_back_with_state(self):
        did = setup_running_draft(9122)
        with self.assertRaises(RuntimeError):
            with db._conn() as conn:
                db.open_card_in(conn, 9122, did, "help")
                raise RuntimeError("Vorgang scheitert")
        self.assertEqual(db.open_cards_sync(9122, did), [])

    def test_card_still_valid_checks_card_status_and_revision(self):
        did = setup_running_draft(9123)
        cog = make_cog()
        rev, _ = db.draft_revision_sync(did)
        cid = db.open_card_sync(9123, did, "help", revision=rev)
        self.assertIsNone(run(cog.card_still_valid(cid, did, rev)))
        db.update_slot_sync(did, 1, status="active")
        self.assertEqual(run(cog.card_still_valid(cid, did, rev)), "card_state_changed")
        db.update_draft_sync(did, status="cancelled")
        self.assertEqual(run(cog.card_still_valid(cid, did)), "card_closed")
        db.close_card_sync(cid, "x")
        self.assertEqual(run(cog.card_still_valid(cid, None)), "card_closed")

    def test_close_all_cards_strips_views(self):
        did = setup_running_draft(9124)
        cid = db.open_card_sync(9124, did, "help")
        db.update_card_sync(cid, channel_id=42, message_id=4242)
        cog = make_cog()
        msg = MagicMock(edit=AsyncMock())
        channel = MagicMock(get_partial_message=MagicMock(return_value=msg))
        guild = MagicMock(get_channel=MagicMock(return_value=channel))
        run(cog.close_all_cards(guild, did, "finish"))
        msg.edit.assert_awaited_once_with(view=None)
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")

    def test_recover_posts_cards_without_message(self):
        did = setup_running_draft(9125)
        cid = db.open_card_sync(9125, did, "testcard")
        cog = make_cog()
        sent = MagicMock(id=777, channel=MagicMock(id=88))
        cog.post_test_card = AsyncMock(return_value=sent)
        with patch.object(draft.DraftCog, "CARD_POSTERS", {"testcard": "post_test_card"}):
            self.assertTrue(run(cog.post_registered_card(MagicMock(), db.get_card_sync(cid))))
        card = db.get_card_sync(cid)
        self.assertEqual((card["channel_id"], card["message_id"]), (88, 777))
        unknown = db.open_card_sync(9125, did, "nobody_draws_me")
        self.assertFalse(run(cog.post_registered_card(MagicMock(), db.get_card_sync(unknown))))


class PauseCommandTests(unittest.TestCase):
    def test_pause_in_qoda_phase_and_resume_back_to_qoda(self):
        did = setup_running_draft(9131)
        db.update_draft_sync(did, status="qoda", qoda_a="ALPHA", a_choice="pending")
        cog = make_cog()
        cog._announce = AsyncMock()
        run(draft.DraftCog.pause.callback(cog, make_interaction(9131, 1, admin=True)))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["paused_from"]), ("paused", "qoda"))
        cog._announce.assert_awaited_once()
        # Qoda-Klick in der Pause: Hinweis, Antwort bleibt offen
        inter = make_interaction(9131, 101)
        run(cog.qoda_answer(inter, did, "a", "keep"))
        self.assertEqual(inter.response.send_message.await_args.args[0],
                         draft.tu(inter, "draft_click_paused"))
        self.assertEqual(db.get_draft_sync(did)["a_choice"], "pending")
        run(draft.DraftCog.resume.callback(cog, make_interaction(9131, 1, admin=True)))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"]), ("qoda", "pending"))   # offene Antwort bleibt offen
        cog.next_turn.assert_not_awaited()                                    # Qoda-Phase: kein Zug

    def test_resume_with_open_card_reason_asks_first(self):
        did = setup_running_draft(9132)
        db.pause_draft_sync(did, "help")
        db.pause_draft_sync(did, "manual")
        cog = make_cog()
        cog._announce = AsyncMock()
        inter = make_interaction(9132, 1, admin=True)
        run(draft.DraftCog.resume.callback(cog, inter))
        self.assertEqual(db.get_draft_sync(did)["status"], "paused")
        view = inter.response.send_message.await_args.kwargs["view"]
        self.assertIsInstance(view, draft.ResumeConfirmView)
        self.assertIn("help", inter.response.send_message.await_args.args[0])
        click = make_interaction(9132, 1, admin=True)
        run(cog.resume_all(click, did))
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        cog.next_turn.assert_awaited()

    def test_pause_twice_and_resume_without_pause(self):
        did = setup_running_draft(9133)
        cog = make_cog()
        cog._announce = AsyncMock()
        run(draft.DraftCog.pause.callback(cog, make_interaction(9133, 1, admin=True)))
        again = make_interaction(9133, 1, admin=True)
        run(draft.DraftCog.pause.callback(cog, again))
        self.assertEqual(again.response.send_message.await_args.args[0], draft.t("draft_already_paused"))
        run(draft.DraftCog.resume.callback(cog, make_interaction(9133, 1, admin=True)))
        twice = make_interaction(9133, 1, admin=True)
        run(draft.DraftCog.resume.callback(cog, twice))
        self.assertEqual(twice.response.send_message.await_args.args[0], draft.t("draft_not_paused"))

    def test_turn_card_click_during_pause_says_paused(self):
        did = setup_running_draft(9134)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        db.pause_draft_sync(did, "manual")
        cog = make_cog()
        inter = make_interaction(9134, 101)
        run(cog.open_submit(inter, did, 1))
        self.assertEqual(inter.response.send_message.await_args.args[0], draft.tu(inter, "draft_click_paused"))

    def test_cancel_closes_registered_cards(self):
        did = setup_running_draft(9135)
        cid = db.open_card_sync(9135, did, "help")
        cog = make_cog()
        cog._announce = AsyncMock()
        run(draft.DraftCog.cancel.callback(cog, make_interaction(9135, 1, admin=True)))
        self.assertEqual(db.get_card_sync(cid)["closed_reason"], "cancel")


if __name__ == "__main__":
    unittest.main()
