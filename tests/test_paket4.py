"""Paket 4 (SPEC 4.1-4.3): Wegfall mit Aufrücken, Qoda-Halter fällt weg, Fusion auf den höheren Platz, Rücknahme,
Fusionskarte in der Pause, Ansprechpartner der neuen Allianz (V2). Offline, erfundene Kürzel; Testkarte aus
test_territory (A Framtid T1, E Nujord T1, F Duportas T2, Q Qoda, ...)."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_territory import I  # noqa: E402

_SWITCH = draft.AUTO_HEALTH_ACTIONS


def setUpModule():
    draft.AUTO_HEALTH_ACTIONS = True


def tearDownModule():
    draft.AUTO_HEALTH_ACTIONS = _SWITCH


SPEC = [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4), (5, "ECH", 4)]


def snapshot(did, spec=SPEC):
    db.save_draft_snapshot_sync(did, [(r, tag, 1000 + r, r * 10, [r * 10 + 1]) for r, tag, _c in spec])


def by_tag(did):
    return {s["tag"]: s for s in db.draft_slots_sync(did)}


def cog_for():
    cog = make_cog()
    cog.refresh_qoda_history = AsyncMock()
    cog.post_registered_card = AsyncMock(return_value=True)
    cog.post_turn = AsyncMock()
    cog._strip_qoda_question = AsyncMock()
    return cog


class DropTests(unittest.TestCase):
    def test_waiting_alliance_drops_and_only_unpicked_get_new_numbers(self):
        did = setup_running_draft(4101, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="active", deadline=time.time() + 3600)
        db.update_slot_sync(did, 4, status="done", picks=json.dumps([I["H"]]), picked_at=2.0)   # DLT schon gewählt
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            self.assertTrue(asyncio.run(cog.apply_dissolution(MagicMock(id=4101), did, 3)))
        s = by_tag(did)
        self.assertEqual(s["CRN"]["status"], "dissolved")
        self.assertEqual((s["DLT"]["position"], s["DLT"]["count"]), (3, 4))      # gewählt: Zahl bleibt
        self.assertEqual((s["ECH"]["position"], s["ECH"]["count"]), (4, 4))
        self.assertEqual(s["BRV"]["position"], 2)
        cog.next_turn.assert_not_awaited()                                       # CRN war nicht am Zug
        cog.post_turn.assert_not_awaited()                                       # Zahl am Zug unverändert

    def test_active_alliance_gets_a_new_card_when_its_number_changes(self):
        did = setup_running_draft(4102, SPEC)
        snapshot(did)
        for r in (1, 2):
            db.update_slot_sync(did, r, status="done", picks=json.dumps([I["A" if r == 1 else "H"]]), picked_at=1.0)
        db.update_slot_sync(did, 4, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=4102), did, 3))
        s = by_tag(did)
        self.assertEqual((s["DLT"]["position"], s["DLT"]["count"]), (3, 5))      # rückt auf Rang 3 -> 5 Gebiete
        cog.post_turn.assert_awaited_once()
        self.assertEqual(cog.post_turn.call_args.kwargs["note"][0], "draft_turn_count_changed")

    def test_restore_refused_once_an_alliance_that_moved_up_has_picked(self):
        did = setup_running_draft(4103, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=4103), did, 2))
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["H"]]), picked_at=time.time() + 5)
        inter = make_interaction(4103, 900, admin=True)
        asyncio.run(draft.DraftCog.restore.callback(cog, inter, "BRV"))
        self.assertIn("moved up have picked", inter.followup.send.call_args.args[0])
        self.assertEqual(by_tag(did)["BRV"]["status"], "dissolved")

    def test_restore_puts_everyone_back(self):
        did = setup_running_draft(4104, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=4104), did, 2))
            self.assertEqual(by_tag(did)["DLT"]["count"], 5)
            asyncio.run(draft.DraftCog.restore.callback(cog, make_interaction(4104, 900, admin=True), "BRV"))
        s = by_tag(did)
        self.assertEqual([(t, s[t]["position"], s[t]["count"], s[t]["status"]) for t in ("BRV", "CRN", "DLT")],
                         [("BRV", 2, 5, "waiting"), ("CRN", 3, 5, "waiting"), ("DLT", 4, 4, "waiting")])

    def test_amend_rechecked_after_the_ranking_changed(self):
        did = setup_running_draft(4105, SPEC)
        snapshot(did)
        draft_row = db.get_draft_sync(did)
        amend = {"id": 1, "new": json.dumps({}), "agreed": "{}", "created_at": time.time() - 60}
        cog = cog_for()
        cog.amend_shortfall = AsyncMock(return_value=True)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=4105), did, 2))
        with patch.object(draft, "amend_check", return_value=({}, [], [])), \
                patch.object(db, "update_amend", AsyncMock()):
            errors = asyncio.run(cog._apply_amend(draft_row, amend))
        self.assertEqual(errors, [draft.t("draft_amend_recheck_short")])


class QodaLostTests(unittest.TestCase):
    def test_lost_in_the_qoda_phase_counts_as_pass_and_starts_when_the_other_answered(self):
        did = setup_running_draft(4201, SPEC)
        snapshot(did)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="pending")
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=4201), did, 2))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["b_choice"]), ("running", "lost"))
        self.assertEqual(draft.qoda_role(d, "ALP"), "solo")                       # ALP muss Qoda nehmen
        self.assertEqual(draft.qoda_passed(d), ["BRV"])
        self.assertIn("BRV (passed (lost))", "\n".join(draft.qoda_history_lines([], d)).replace("[", "").replace("]", ""))
        cog._strip_qoda_question.assert_awaited()
        self.assertEqual(len(db.open_cards_sync(4201, did, "qoda_lost")), 1)

    def test_a_lost_after_both_picked_gives_b_qoda_instead_of_nujord(self):
        did = setup_running_draft(4202, SPEC)
        snapshot(did)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="A", picks=json.dumps([I["Q"], I["G"], I["C"], I["B"], I["A"]]),
                            picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", qoda="B", picks=json.dumps([I["E"], I["F"], I["H"]]), picked_at=2.0)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=4202), did, 1))
        s = by_tag(did)
        self.assertEqual(set(json.loads(s["BRV"]["picks"])), {I["F"], I["H"], I["Q"]})    # Nujord frei, Qoda dazu
        self.assertEqual(s["ALP"]["status"], "dissolved")
        [card] = db.open_cards_sync(4202, did, "qoda_lost")
        self.assertEqual(json.loads(card["data"])["check"], 2)                    # nicht zusammenhängend -> T8

    def test_repick_frees_b_and_makes_it_next(self):
        did = setup_running_draft(4203, SPEC)
        snapshot(did)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="BRV", a_choice="lost", b_choice="keep")
        db.update_slot_sync(did, 2, status="done", qoda="solo", picks=json.dumps([I["F"], I["Q"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        asyncio.run(cog.qoda_repick(MagicMock(id=4203), db.get_draft_sync(did), {"check": 2}, "<@1>"))
        s = by_tag(did)
        self.assertEqual((s["BRV"]["status"], s["BRV"]["picks"]), ("waiting", "[]"))
        self.assertEqual(s["CRN"]["status"], "waiting")
        self.assertEqual(draft.next_slot(db.get_draft_sync(did), db.draft_slots_sync(did))["tag"], "BRV")

    def test_a_picked_b_on_turn_becomes_solo_with_a_new_card(self):
        did = setup_running_draft(4204, SPEC)
        snapshot(did)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="A", picks=json.dumps([I["Q"], I["G"], I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="active", qoda="B", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=4204), did, 1))
        self.assertEqual(by_tag(did)["BRV"]["qoda"], "solo")
        notes = [c.kwargs.get("note", ("",))[0] for c in cog.post_turn.await_args_list]
        self.assertIn("draft_turn_now_solo", notes)

    def test_card_buttons(self):
        did = setup_running_draft(4205, SPEC)
        cid = db.open_card_sync(4205, did, "qoda_lost", data={"tag": "ALP", "side": "A", "why": "dissolved"})
        cog = cog_for()
        inter = make_interaction(4205, 900, admin=True)
        inter.response.edit_message = AsyncMock()
        asyncio.run(cog.qoda_lost_click(inter, cid, "note"))
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        self.assertIn("stays as it is", cog._admin.call_args.args[1])
        cid2 = db.open_card_sync(4205, did, "qoda_lost", data={"tag": "ALP", "side": "A", "why": "dissolved"})
        votes = MagicMock()
        votes.start_draft_restart_vote = AsyncMock(return_value=(77, "https://x", None))
        cog.bot.get_cog = MagicMock(side_effect=lambda n: votes if n == "VotesCog" else None)
        cog.active_restart_vote = AsyncMock(return_value=None)
        asyncio.run(cog.qoda_lost_click(make_interaction(4205, 900, admin=True), cid2, "senate48"))
        self.assertEqual(votes.start_draft_restart_vote.call_args.args[5], 48)
        self.assertEqual(db.get_draft_sync(did)["restart_vote_id"], 77)


class MergeTests(unittest.TestCase):
    def test_lower_alliance_takes_the_higher_place_and_nobody_in_between_slips(self):
        did = setup_running_draft(4301, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            self.assertEqual(asyncio.run(cog.apply_merge(MagicMock(id=4301), did, keep_init_rank=4,
                                                         drop_init_rank=2)), "merged")
        s = by_tag(did)
        self.assertEqual(s["BRV"]["status"], "merged")
        self.assertEqual((s["DLT"]["position"], s["DLT"]["count"]), (2, 5))      # höherer Platz mit dessen Zahl
        self.assertEqual(s["CRN"]["position"], 3)                                 # dazwischen: bleibt
        self.assertEqual((s["ECH"]["position"], s["ECH"]["count"]), (4, 4))       # darunter: rückt auf

    def test_a_merges_into_b_after_both_picked_pauses_with_a_qoda_card(self):
        """R17-1b [N]: Pause, Karte „eigener Satz oder A's Satz“ (eine Zugzeit), ohne Antwort der Satz mit Qoda."""
        did = setup_running_draft(4302, SPEC)
        snapshot(did)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="CRN", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="A", picks=json.dumps([I["Q"], I["G"], I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 3, status="done", qoda="B", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 2, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        cog._post_merge_choice_card = AsyncMock()
        with patch.object(draft, "_channel", return_value=None):
            res = asyncio.run(cog.apply_merge(MagicMock(id=4302), did, keep_init_rank=3, drop_init_rank=1))
        self.assertEqual(res, "choice")
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], json.loads(d["pause_reasons"])), ("paused", ["qoda_merge"]))
        [choice] = db.pending_merge_choices_sync(did)
        hours = asyncio.run(cog.draft_values(d))["hours"]
        self.assertEqual(choice["qoda"], 1)
        self.assertAlmostEqual(choice["deadline"], time.time() + float(hours) * 3600, delta=60)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.resolve_merge_choice(MagicMock(id=4302), choice["id"], "timeout"))
        d, s = db.get_draft_sync(did), by_tag(did)
        self.assertEqual((d["qoda_a"], d["a_choice"], d["qoda_b"], d["b_choice"]), ("CRN", "keep", "ALP", "lost"))
        self.assertEqual(sorted(json.loads(s["CRN"]["picks"])), sorted([I["Q"], I["G"], I["A"]]))
        self.assertEqual(s["CRN"]["qoda"], "A")
        self.assertEqual(d["status"], "running")

    def test_new_alliance_keeps_both_contacts_until_verified(self):
        did = setup_running_draft(4303, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        sheet = MagicMock(alliances={})
        cog.bot.get_cog = MagicMock(side_effect=lambda n: sheet if n == "SheetCog" else None)
        groups = {"BRV": ([11], [12], []), "CRN": ([21], [], [23])}
        cog.contact_groups = AsyncMock(side_effect=lambda g, tag: groups.get(tag, ([], [], [])))
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_merge(MagicMock(id=4303), did, keep_init_rank=2, drop_init_rank=3,
                                        new_tag="ZED", new_stfc_id=5555))
        s = by_tag(did)
        self.assertEqual(json.loads(s["ZED"]["contacts"]), {"territory": [11, 21], "admiral": [12], "vice": [23]})
        self.assertIn("not verified yet", cog._admin.call_args_list[0].args[1])
        real = draft.DraftCog.contact_groups.__get__(cog)
        guild = MagicMock(id=4303)
        guild.get_member = MagicMock(return_value=MagicMock())
        self.assertEqual(asyncio.run(real(guild, "ZED")), ([11, 21], [12], [23]))

    def test_merge_card_freezes_in_a_pause(self):
        did = setup_running_draft(4304, SPEC)
        cid = db.create_merge_choice_sync(did, 1, 2, "ALP", "BRV", time.time() + 100)
        db.pause_draft_sync(did, "manual", now=1000.0)
        self.assertIsNotNone(db.get_merge_choice_sync(cid)["paused_left"])
        self.assertEqual([c for c in db.due_merge_choices_sync(time.time() + 10 ** 6) if c["draft_id"] == did], [])
        cog = cog_for()
        self.assertIsNone(asyncio.run(cog.resolve_merge_choice(MagicMock(id=4304), cid, "timeout")))
        self.assertEqual(db.get_merge_choice_sync(cid)["status"], "pending")      # nicht verworfen
        left = db.get_merge_choice_sync(cid)["paused_left"]
        db.unpause_draft_sync(did, now=5000.0)
        choice = db.get_merge_choice_sync(cid)
        self.assertIsNone(choice["paused_left"])
        self.assertAlmostEqual(choice["deadline"], 5000.0 + left)


class QodaDeadlineTests(unittest.TestCase):
    def test_undo_window_start(self):
        import datetime as dt
        ts = lambda h, m=0: dt.datetime(2027, 1, 11, h, m, tzinfo=dt.timezone.utc).timestamp()   # noqa: E731
        self.assertEqual(draft.undo_window_start(ts(3)), ts(6))              # 3 h bis 06:00
        self.assertEqual(draft.undo_window_start(ts(4, 30)), ts(18))         # < 2 h bis 06:00 -> 18:00
        self.assertEqual(draft.undo_window_start(ts(17)), ts(6) + 86400)     # < 2 h bis 18:00 -> nächster Tag 06:00

    def test_timeout_counts_as_pass_and_waits_for_the_window(self):
        did = setup_running_draft(4401, SPEC)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="pending",
                             qoda_force_at=time.time() - 1)
        cog = cog_for()
        cog.open_qoda_card = AsyncMock()
        guild = MagicMock(id=4401)
        self.assertEqual([d["id"] for d in db.qoda_deadline_due_sync(time.time()) if d["id"] == did], [did])
        asyncio.run(cog.qoda_timeout(guild, db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["b_choice"]), ("qoda", "timeout"))   # W1: noch nicht los
        self.assertGreater(d["qoda_start_at"], time.time() + 2 * 3600 - 5)
        self.assertEqual(draft.qoda_role(d, "ALP"), "solo")
        self.assertEqual(cog.open_qoda_card.call_args.args[2:], ("qoda_undo", "b", "BRV"))
        cog.say.assert_awaited()

    def test_undo_asks_again_and_window_end_starts_the_draft(self):
        did = setup_running_draft(4402, SPEC)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="timeout",
                             qoda_start_at=time.time() + 3600)
        cid = db.open_card_sync(4402, did, "qoda_undo", ref="b", data={"side": "b", "tag": "BRV", "season": "15"})
        cog = cog_for()
        cog.schedule_qoda_reminders = AsyncMock()
        cog.first_ping = AsyncMock(return_value=[5])
        inter = make_interaction(4402, 900, admin=True)
        inter.response.edit_message = AsyncMock()
        asyncio.run(cog.qoda_undo_click(inter, cid, "undo"))
        d = db.get_draft_sync(did)
        self.assertEqual((d["b_choice"], d["qoda_start_at"]), ("pending", None))
        self.assertGreater(d["qoda_force_at"], time.time() + 3600)
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        # erneut Fristablauf -> Fenster, danach beginnt die Gebietswahl
        db.update_draft_sync(did, b_choice="timeout", qoda_start_at=time.time() - 1)
        cog.begin_after_qoda = AsyncMock()
        [due] = [x for x in db.qoda_start_due_sync(time.time()) if x["id"] == did]
        asyncio.run(cog.qoda_window_over(MagicMock(id=4402), due))
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        cog.begin_after_qoda.assert_awaited_once()

    def test_pause_moves_the_window_and_extend_moves_the_deadline(self):
        did = setup_running_draft(4403, SPEC)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="timeout",
                             qoda_start_at=1000.0)
        db.pause_draft_sync(did, "manual", now=900.0)
        db.unpause_draft_sync(did, now=10 ** 9)
        self.assertEqual(db.get_draft_sync(did)["qoda_start_at"], db.undo_window_start(10 ** 9))
        db.update_draft_sync(did, b_choice="pending", qoda_start_at=None, qoda_force_at=time.time() + 600)
        cog = cog_for()
        cog.schedule_qoda_reminders = AsyncMock()
        cog._announce = AsyncMock()
        cog.turn_hours = AsyncMock(return_value=16)
        asyncio.run(draft.DraftCog.extend.callback(cog, make_interaction(4403, 900, admin=True), 4))
        self.assertGreater(db.get_draft_sync(did)["qoda_force_at"], time.time() + 4 * 3600)
        self.assertEqual(cog._announce.call_args.args[1], "draft_qoda_extended")


if __name__ == "__main__":
    unittest.main()


SPEC8 = [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4), (5, "ECH", 4), (6, "FOX", 4), (7, "GLF", 3),
         (8, "HTL", 3)]


class MissedHolderTests(unittest.TestCase):
    """G1 [N]: Qoda-Halter verpasst die Gebiets-Zugfrist."""

    def run_missed(self, gid, did, rank, cog=None):
        cog = cog or cog_for()
        cog.post_auto = AsyncMock()
        slot = next(s for s in db.draft_slots_sync(did) if s["rank"] == rank)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.missed(MagicMock(id=gid), db.get_draft_sync(did), slot))
        return cog

    def test_a_misses_roles_swap_and_a_moves_down_one(self):
        did = setup_running_draft(4401, SPEC8)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="CRN", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="active", qoda="A", deadline=time.time() - 1)
        cog = self.run_missed(4401, did, 1)
        d, s = db.get_draft_sync(did), by_tag(did)
        self.assertEqual((d["qoda_a"], d["qoda_b"], d["qoda_swapped"]), ("CRN", "ALP", 1))
        self.assertEqual((s["ALP"]["status"], s["ALP"]["position"], s["ALP"]["qoda"]), ("waiting", 2, None))
        self.assertEqual(s["BRV"]["position"], 1)
        self.assertEqual(draft.next_slot(d, db.draft_slots_sync(did))["tag"], "CRN")   # neuer A zuerst
        self.assertEqual(draft.qoda_role(d, "ALP"), "B")
        cog.next_turn.assert_awaited()

    def test_second_a_miss_after_swap_swaps_back_with_an_admin_ping(self):
        """R17-3 [N]: jedes weitere Versäumnis des neuen A tauscht wieder zurück, mit Admin-Ping (mögliche Schleife)."""
        did = setup_running_draft(4402, SPEC8)
        db.update_draft_sync(did, qoda_a="CRN", qoda_b="ALP", a_choice="keep", b_choice="keep", qoda_swapped=1)
        db.update_slot_sync(did, 3, status="active", qoda="A", deadline=time.time() - 1)
        cog = self.run_missed(4402, did, 3)
        d, s = db.get_draft_sync(did), by_tag(did)
        self.assertEqual((d["qoda_a"], d["qoda_b"], d["qoda_swapped"]), ("ALP", "CRN", 2))
        self.assertEqual(s["CRN"]["status"], "waiting")
        self.assertTrue(cog._admin.call_args.kwargs.get("ping"))
        self.assertIn("swap 2", cog._admin.call_args.args[1])

    def test_b_chain_moves_down_with_four_more_hours_while_four_or_five(self):
        did = setup_running_draft(4403, SPEC8)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="DLT", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="A", picks=json.dumps([I["Q"], I["G"], I["C"], I["B"], I["A"]]),
                            picked_at=1.0)
        db.update_slot_sync(did, 4, status="active", qoda="B", deadline=time.time() - 1)
        before = time.time()
        cog = self.run_missed(4403, did, 4)
        s = by_tag(did)
        self.assertEqual((s["DLT"]["status"], s["DLT"]["position"], s["DLT"]["count"]), ("active", 5, 4))
        self.assertEqual(s["ECH"]["position"], 4)
        self.assertAlmostEqual(s["DLT"]["deadline"], before + draft.QODA_MISS_HOURS * 3600, delta=60)
        kw = cog.post_turn.call_args.kwargs
        self.assertTrue(kw["ping_all"])
        self.assertEqual(kw["note"][0], "draft_turn_qoda_missed")

    def test_b_at_three_territories_gets_the_fixed_allocation(self):
        did = setup_running_draft(4404, SPEC8)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="FOX", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="A", picks=json.dumps([I["Q"], I["G"], I["C"], I["B"], I["A"]]),
                            picked_at=1.0)
        db.update_slot_sync(did, 6, status="active", qoda="B", deadline=time.time() - 1)
        with patch.dict(draft.QODA_B_FIXED_SETS, {"Framtid": ("Nujord", "Duportas", "Helvi")}):
            cog = self.run_missed(4404, did, 6)
        s = by_tag(did)
        self.assertEqual((s["FOX"]["status"], s["FOX"]["position"]), ("done", 7))
        self.assertEqual(set(json.loads(s["FOX"]["picks"])), {I["E"], I["F"], I["H"]})
        cog.post_auto.assert_awaited_once()

    def test_fixed_allocation_falls_back_to_a_valid_b_choice(self):
        did = setup_running_draft(4405, SPEC8)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="FOX", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="A", picks=json.dumps([I["Q"], I["G"], I["C"], I["B"], I["A"]]),
                            picked_at=1.0)
        db.update_slot_sync(did, 6, status="active", qoda="B", deadline=time.time() - 1)
        self.run_missed(4405, did, 6)                       # Testkarte: Aylus/Hrojost gibt es nicht
        s = by_tag(did)
        self.assertEqual(s["FOX"]["status"], "done")
        self.assertEqual(set(json.loads(s["FOX"]["picks"])), {I["E"], I["F"], I["H"]})

    def test_solo_holder_still_only_loses_the_first_pick(self):
        did = setup_running_draft(4406, SPEC8)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="CRN", a_choice="keep", b_choice="pass")
        db.update_slot_sync(did, 1, status="active", qoda="solo", deadline=time.time() - 1)
        self.run_missed(4406, did, 1)
        d = db.get_draft_sync(did)
        self.assertEqual(d["a_choice"], "missed")
        self.assertEqual(by_tag(did)["ALP"]["position"] or 1, 1)


class SeasonStartPingTests(unittest.TestCase):
    """X6/F16: läuft der Draft am Season-Start noch, genau ein Admin-Ping."""

    def test_pings_admins_once_after_season_start(self):
        did = setup_running_draft(4501, SPEC)
        cog = cog_for()
        cog.season_started = AsyncMock(return_value=True)
        d = db.get_draft_sync(did)
        self.assertTrue(asyncio.run(cog.season_start_ping(MagicMock(id=4501), d)))
        self.assertFalse(asyncio.run(cog.season_start_ping(MagicMock(id=4501), d)))
        cog._admin.assert_awaited_once()
        self.assertTrue(cog._admin.call_args.kwargs["ping"])
        self.assertNotIn(did, [x["id"] for x in db.season_ping_due_sync()])

    def test_no_ping_before_season_start(self):
        did = setup_running_draft(4502, SPEC)
        cog = cog_for()
        cog.season_started = AsyncMock(return_value=False)
        self.assertFalse(asyncio.run(cog.season_start_ping(MagicMock(id=4502), db.get_draft_sync(did))))
        cog._admin.assert_not_awaited()
        self.assertIn(did, [x["id"] for x in db.season_ping_due_sync()])


class RenameCarryTests(unittest.TestCase):
    """4.3: rename_alliance zieht initial_ranking, offene Admin-Karten und Erinnerungen mit."""

    def test_rename_carries_initial_ranking_cards_and_reminders(self):
        did = setup_running_draft(4601, SPEC)
        db.update_draft_sync(did, initial_ranking=json.dumps([{"rank": 1, "tag": "ALP"}, {"rank": 2, "tag": "BRV"}]))
        cid = db.open_card_sync(4601, did, "qoda_lost", ref="BRV", data={"tag": "BRV", "other": ["ALP", "BRV"]})
        db.create_reminder_sync(4601, "qoda_answer", "start", time.time() + 60, [1], ref="BRV", draft_id=did,
                                data={"tags": ["BRV"]})
        res = db.rename_alliance_sync(4601, None, "BRV", "BRX", "Bravo X")
        self.assertTrue(res["ok"])
        d = db.get_draft_sync(did)
        self.assertEqual([i["tag"] for i in json.loads(d["initial_ranking"])], ["ALP", "BRX"])
        card = db.get_card_sync(cid)
        self.assertEqual((card["ref"], json.loads(card["data"])), ("BRX", {"tag": "BRX", "other": ["ALP", "BRX"]}))
        with db._conn() as conn:
            ref, data = conn.execute("SELECT ref, data FROM reminders WHERE draft_id = ?", (did,)).fetchone()
        self.assertEqual((ref, json.loads(data)), ("BRX", {"tags": ["BRX"]}))
