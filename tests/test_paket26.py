"""Paket 2.6/2.7: Fehlbestand mit Regel 4.2 und Reihenfolge, Ablehnung bei Stufe 1, „Call for help“ mit Admin-Karte,
Annahme unter Vorbehalt, Verursacher (Undo-Kette), Sackgassen-Sperre (F11) und überholte Karten (Z55).
Offline, erfundene Kürzel; Testkarte aus test_territory."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft, draft_help  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_territory import I, M  # noqa: E402

SPEC = [(1, "ALP", 3), (2, "BRV", 2), (3, "CRN", 2), (4, "DLT", 2)]


def cog_for(stage1=True):
    cog = make_cog()
    cog.post_registered_card = AsyncMock(return_value=True)
    cog.post_turn = AsyncMock()
    cog.may_act = AsyncMock(return_value=True)
    real = cog.draft_values

    async def values(d):
        out = dict(await real(d))
        out["min_tier"] = 1 if stage1 else 2
        return out
    cog.draft_values = values
    return cog


class OrderedFillTests(unittest.TestCase):
    def test_rule_42_level_1_can_block_what_the_plain_check_allows(self):
        self.assertTrue(M.can_fill([2, 3], {I["A"]}))
        self.assertFalse(M.can_fill_ordered([(2, None), (3, None)], {I["A"]}, min_tier=1))
        self.assertTrue(M.can_fill_ordered([(2, None), (3, None)], {I["A"]}, min_tier=2))

    def test_first_sizes_tries_smaller_own_picks(self):
        self.assertTrue(M.can_fill_ordered([(5, None), (3, None)], set(), min_tier=2, first_sizes=[1, 2]))

    def test_deadline_gives_unknown(self):
        self.assertIsNone(M.can_fill_ordered([(2, None)] * 3, set(), min_tier=2, deadline=time.time() - 1,
                                             first_sizes=[1, 2]))


class RejectTests(unittest.TestCase):
    def test_stage1_rejects_a_shortfall_with_a_help_button(self):
        did = setup_running_draft(2601, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for(stage1=True)
        cog.shortfall_with_notice = AsyncMock(return_value=True)
        inter = make_interaction(2601, 7)
        asyncio.run(cog.check_submission(inter, did, 1, "Nujord"))
        kw = inter.followup.send.await_args.kwargs
        self.assertIn("view", kw)
        self.assertTrue(any(isinstance(i, draft_help.HelpButton) for i in kw["view"].children))
        self.assertIn("level 1", inter.followup.send.await_args.args[0])
        self.assertEqual(json.loads(db.draft_slots_sync(did)[0]["rejected_json"])["picks"], [I["E"]])

    def test_stage2_warns_and_offers_help_too(self):
        did = setup_running_draft(2602, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for(stage1=False)
        cog.shortfall_with_notice = AsyncMock(return_value=True)
        inter = make_interaction(2602, 7)
        asyncio.run(cog.check_submission(inter, did, 1, "Nujord"))
        view = inter.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(view, draft.ConfirmView)
        self.assertTrue(view.short)
        self.assertTrue(any(isinstance(i, draft_help.HelpButton) for i in view.children))

    def test_full_count_against_42_needs_an_admin(self):
        did = setup_running_draft(2603, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for(stage1=False)
        cog.strictness = AsyncMock(return_value=(False, 1))
        cog.map = MagicMock(wraps=M)
        cog.map.validate = MagicMock(return_value=([], []))
        inter = make_interaction(2603, 7)
        asyncio.run(cog.check_submission(inter, did, 1, "Nujord"))
        self.assertIn("Call for help", inter.followup.send.await_args.args[0])
        db.update_slot_sync(did, 1, full_ok=1)                      # Admin hat die Sperre aufgehoben (W12)
        cog.shortfall_with_notice = AsyncMock(return_value=False)
        inter = make_interaction(2603, 7)
        asyncio.run(cog.check_submission(inter, did, 1, "Nujord"))
        self.assertIsInstance(inter.followup.send.await_args.kwargs["view"], draft.ConfirmView)


class HelpTests(unittest.TestCase):
    def setup_help(self, gid, kind="s"):
        did = setup_running_draft(gid, SPEC)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="active", deadline=time.time() + 3600, deadend=int(kind == "d"))
        rev = db.get_draft_sync(did)["revision"]
        db.update_slot_sync(did, 2, rejected_json=json.dumps({"picks": [I["E"], I["F"]], "by": 7, "rev": rev}))
        cog = cog_for()
        asyncio.run(cog.help_click(make_interaction(gid, 7), did, 2, rev, kind))
        return did, cog

    def test_call_for_help_pauses_and_opens_the_card(self):
        did, cog = self.setup_help(2611)
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], json.loads(d["pause_reasons"])), ("paused", ["help"]))
        [card] = db.open_cards_sync(2611, did, "help")
        data = json.loads(card["data"])
        self.assertEqual((data["tag"], data["kind"], data["picks"]), ("BRV", "s", [I["E"], I["F"]]))
        cog.say.assert_awaited()

    def test_outdated_button_does_nothing(self):
        did = setup_running_draft(2612, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        inter = make_interaction(2612, 7)
        asyncio.run(cog.help_click(inter, did, 1, 999, "s"))
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        self.assertIn("outdated", inter.response.send_message.await_args.args[0])

    def test_full_count_confirms_exactly_the_stored_pick(self):
        did, cog = self.setup_help(2613)
        [card] = db.open_cards_sync(2613, did, "help")
        cog.after_pick = AsyncMock()
        asyncio.run(cog.help_card_click(make_interaction(2613, 1, admin=True), card["id"], "full"))
        slot = db.draft_slots_sync(did)[1]
        self.assertEqual((slot["status"], slot["picked_by"]), ("done", 7))
        self.assertEqual(set(json.loads(slot["picks"])), {I["E"], I["F"]})
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        cog.after_pick.assert_awaited()

    def test_fewer_sets_the_count_and_resumes(self):
        did, cog = self.setup_help(2614)
        [card] = db.open_cards_sync(2614, did, "help")
        cog.fewer_count = AsyncMock(return_value=1)
        asyncio.run(cog.help_card_click(make_interaction(2614, 1, admin=True), card["id"], "fewer"))
        slot = db.draft_slots_sync(did)[1]
        self.assertEqual((slot["status"], slot["count"]), ("active", 1))
        self.assertEqual(cog.post_turn.await_args.kwargs["note"], ("draft_turn_fewer_set", {"count": 1}))
        self.assertEqual(db.get_draft_sync(did)["status"], "running")

    def test_deadend_full_without_stored_pick_lifts_the_block(self):
        did = setup_running_draft(2615, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600, deadend=1)
        cog = cog_for()
        asyncio.run(cog.help_click(make_interaction(2615, 7), did, 1, 0, "d"))
        [card] = db.open_cards_sync(2615, did, "help")
        asyncio.run(cog.help_card_click(make_interaction(2615, 1, admin=True), card["id"], "full"))
        slot = db.draft_slots_sync(did)[0]
        self.assertEqual((slot["status"], slot["full_ok"]), ("active", 1))
        self.assertEqual(cog.post_turn.await_args.kwargs["note"][0], "draft_turn_full_ok")

    def test_non_admin_cannot_decide(self):
        did, cog = self.setup_help(2616)
        [card] = db.open_cards_sync(2616, did, "help")
        inter = make_interaction(2616, 9, admin=False)
        with patch.object(draft_help, "is_admin", return_value=False):
            asyncio.run(cog.help_card_click(inter, card["id"], "fewer"))
        self.assertEqual(db.get_draft_sync(did)["status"], "paused")


class CauseTests(unittest.TestCase):
    def test_cause_is_the_pick_that_flipped_feasibility(self):
        did = setup_running_draft(2621, SPEC)
        seq = db.last_event_seq_sync(did)
        db.set_event_feasible_sync(did, seq, True)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="active")
        db.set_event_feasible_sync(did, db.last_event_seq_sync(did), True)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active")
        db.set_event_feasible_sync(did, db.last_event_seq_sync(did), False)
        cog = cog_for()
        self.assertEqual(asyncio.run(cog.find_cause(did))["tag"], "BRV")

    def test_chain_ends_at_a_swap(self):
        did = setup_running_draft(2622, SPEC)
        db.update_slot_sync(did, 1, status="active")
        db.set_event_feasible_sync(did, db.last_event_seq_sync(did), True)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.swap_slots_sync(did, 3, 4)
        db.update_slot_sync(did, 2, status="active")
        db.set_event_feasible_sync(did, db.last_event_seq_sync(did), False)
        self.assertIsNone(asyncio.run(cog_for().find_cause(did)))

    def test_undo_to_takes_back_all_picks_from_the_cause(self):
        did = setup_running_draft(2623, SPEC)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["H"]]), picked_at=3.0)
        db.update_slot_sync(did, 4, status="active", deadline=time.time() + 3600)
        db.pause_draft_sync(did, "help")
        cog = cog_for()
        asyncio.run(cog.undo_to(MagicMock(id=2623), did, 2, "<@1>"))
        st = {s["tag"]: s["status"] for s in db.draft_slots_sync(did)}
        self.assertEqual(st, {"ALP": "done", "BRV": "waiting", "CRN": "waiting", "DLT": "waiting"})
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        cog.next_turn.assert_awaited()


class OutdatedTests(unittest.TestCase):
    def test_skip_undo_missed_close_help_cards_and_drop_the_reason(self):
        did = setup_running_draft(2631, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        db.pause_draft_sync(did, "help")
        cid = db.open_card_sync(2631, did, "help", ref="1", data={"rank": 1})
        cog = cog_for()
        asyncio.run(cog.outdate_turn_cards(MagicMock(id=2631), did, "undo"))
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        self.assertIn("outdated", cog._admin.await_args.args[1])


class ReserveTests(unittest.TestCase):
    def test_unclear_at_stage1_accepts_under_reservation_and_pauses(self):
        did = setup_running_draft(2641, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for(stage1=True)
        cog.shortfall_with_notice = AsyncMock(return_value=None)
        cog.start_background_check = MagicMock()
        cog.after_pick = AsyncMock()
        inter = make_interaction(2641, 7)
        asyncio.run(cog.confirm(inter, did, 1, [I["E"]]))
        slot = db.draft_slots_sync(did)[0]
        self.assertEqual((slot["status"], slot["submitted_at"]), ("done", None))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], json.loads(d["pause_reasons"])), ("paused", ["unknown_check"]))
        [card] = db.open_cards_sync(2641, did, "unknown_check")
        self.assertGreater(json.loads(card["data"])["left"], 3000)
        cog.start_background_check.assert_called_once()

    def test_background_fine_resumes(self):
        did = setup_running_draft(2642, SPEC)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.pause_draft_sync(did, "unknown_check")
        cid = db.open_card_sync(2642, did, "unknown_check", ref="1", data={"rank": 1, "tag": "ALP",
                                                                            "state": "checking"})
        cog = cog_for()
        asyncio.run(cog.finish_background_check(MagicMock(id=2642), cid, True))
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        cog.next_turn.assert_awaited()

    def test_undo_pick_gives_the_turn_back_with_the_remaining_time(self):
        did = setup_running_draft(2643, SPEC)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.pause_draft_sync(did, "unknown_check")
        cid = db.open_card_sync(2643, did, "unknown_check", ref="1", data={"rank": 1, "tag": "ALP", "left": 1800,
                                                                            "state": "short"})
        cog = cog_for()
        asyncio.run(cog.check_card_click(make_interaction(2643, 1, admin=True), cid, "undo"))
        slot = db.draft_slots_sync(did)[0]
        self.assertEqual((slot["status"], slot["picks"]), ("active", "[]"))
        # R18-6 [N]: nach dem Fortsetzen mindestens 1 h (30 Min Restzeit werden zu 1 h)
        self.assertAlmostEqual(slot["deadline"], time.time() + 3600, delta=60)
        self.assertEqual(db.get_draft_sync(did)["status"], "running")

    def test_missed_waits_while_a_confirm_check_runs(self):
        did = setup_running_draft(2644, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() - 5, submitted_at=time.time() - 30)
        cog = cog_for()
        slot = db.draft_slots_sync(did)[0]
        asyncio.run(cog.missed(MagicMock(id=2644), db.get_draft_sync(did), slot))
        self.assertEqual(db.draft_slots_sync(did)[0]["status"], "active")
        cog.next_turn.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
