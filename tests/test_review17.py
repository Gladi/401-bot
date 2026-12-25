"""Prüfrunde 17: Qoda-Halter fällt im Rücknahme-Fenster bzw. in einer Pause der Qoda-Phase weg, /draft restore ändert
die Zahl der Allianz am Zug, Ausschluss der Allianz mit offener Hilfe-Karte, G1-Kettenmeldung mit Rolle, Warteschlange
der Abstimmungen (Anzeige, kein Doppelstart). Zweiter Teil (Opus): Amend-Grenze = behaltene Zahl, mehrere Restores,
Hintergrundprüfung mit Ausnahmetest, Panel-Umzug, W1-Fenster (Pause, einmal je Allianz, geplantes Fristende),
Nocontact-Karte, „Fewer“ mit gleicher Zahl. Offline, erfundene Kürzel."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft, setup as setup_mod, votes as votes_mod  # noqa: E402
from bot401.texts import T, t  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_paket4 import SPEC, SPEC8, by_tag, cog_for, snapshot  # noqa: E402
from test_territory import I, M  # noqa: E402


def setUpModule():
    draft.AUTO_HEALTH_ACTIONS = True


class QodaLostTests(unittest.TestCase):
    def test_holder_lost_in_the_undo_window_keeps_the_window(self):
        gid = 17101
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="timeout", b_choice="pending",
                             qoda_start_at=None)
        cid = db.open_card_sync(gid, did, "qoda_undo", ref="a", data={"side": "a", "tag": "ALP"})
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 2))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"], d["b_choice"]), ("qoda", "timeout", "lost"))
        self.assertIsNotNone(d["qoda_start_at"])                                # W1: Fenster läuft weiter
        self.assertEqual(db.get_card_sync(cid)["status"], "open")               # A's Pass bleibt rücknehmbar
        cog.next_turn.assert_not_awaited()

    def test_timeout_holder_lost_closes_its_undo_card_and_starts(self):
        gid = 17102
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="timeout", b_choice="keep",
                             qoda_start_at=time.time() + 3600)
        cid = db.open_card_sync(gid, did, "qoda_undo", ref="a", data={"side": "a", "tag": "ALP"})
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 1))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"], d["b_choice"]), ("running", "lost", "keep"))
        self.assertIsNone(d["qoda_start_at"])
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")             # kein Neufragen einer Weggefallenen
        cog.next_turn.assert_awaited()

    def test_holder_excluded_while_paused_from_qoda_ends_the_phase(self):
        gid = 17103
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="pending",
                             qoda_force_at=time.time() + 3600)
        db.pause_draft_sync(did, "manual")
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            self.assertTrue(asyncio.run(cog.drop_excluded(MagicMock(id=gid), did, "BRV")))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["paused_from"], d["b_choice"]), ("paused", "running", "lost"))
        db.unpause_draft_sync(did, ["manual"])
        self.assertEqual(db.get_draft_sync(did)["status"], "running")          # nicht mehr in qoda ohne Antwort


class RestoreAndDropTests(unittest.TestCase):
    def test_restore_reposts_the_turn_card_when_the_count_changes(self):
        gid = 17201
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["H"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["E"]]), picked_at=3.0)
        db.update_slot_sync(did, 4, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 1))
            self.assertEqual(by_tag(did)["DLT"]["count"], 5)
            cog.post_turn.reset_mock()
            asyncio.run(cog.restore_slot(MagicMock(id=gid), "ALP", MagicMock(mention="<@1>")))
        s = by_tag(did)
        self.assertEqual((s["DLT"]["position"], s["DLT"]["count"], s["DLT"]["status"]), (4, 4, "active"))
        cog.post_turn.assert_awaited_once()
        self.assertEqual(cog.post_turn.call_args.kwargs["note"], ("draft_turn_count_changed", {"count": 4}))

    def test_excluding_the_alliance_with_an_open_help_card_resumes(self):
        gid = 17202
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        db.pause_draft_sync(did, "help")
        cid = db.open_card_sync(gid, did, "help", ref="1", data={"rank": 1, "tag": "ALP", "kind": "d"})
        cog = cog_for()
        cog._strip_card = AsyncMock()
        with patch.object(draft, "_channel", return_value=None):
            self.assertTrue(asyncio.run(cog.drop_excluded(MagicMock(id=gid), did, "ALP")))
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        self.assertEqual(by_tag(did)["ALP"]["status"], "excluded")
        cog.next_turn.assert_awaited()


class MissedChainTextTests(unittest.TestCase):
    def test_chain_message_names_the_role(self):
        gid = 17301
        did = setup_running_draft(gid, SPEC8)
        db.update_draft_sync(did, qoda_a="CRN", qoda_b="ALP", a_choice="keep", b_choice="keep", qoda_swapped=1)
        db.update_slot_sync(did, 1, status="done", qoda="B", picks=json.dumps([I["E"]]), picked_at=1.0)  # B fertig
        db.update_slot_sync(did, 3, status="active", qoda="A", deadline=time.time() - 1)
        cog = cog_for()
        cog.post_auto = AsyncMock()
        cog._say_moved = AsyncMock()
        slot = next(s for s in db.draft_slots_sync(did) if s["rank"] == 3)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.missed(MagicMock(id=gid), db.get_draft_sync(did), slot))
        key, kw = cog._say_moved.call_args.args[1], cog._say_moved.call_args.kwargs
        self.assertEqual((key, kw["role"]), ("draft_missed_qoda_chain", "A"))
        self.assertIn("as Qoda A.", t(key, tag="CRN", role="A", hours=4))


class VoteQueueTests(unittest.TestCase):
    gid = 17401

    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("votes", "vote_proposals", "sheet_settings"):
                conn.execute(f"DELETE FROM {tbl}")
        self.cog = votes_mod.VotesCog(MagicMock())
        self.cog.start_vote = AsyncMock(return_value=77)
        self.cog._admin = AsyncMock()
        self.patch = patch.object(votes_mod, "is_admin", return_value=True)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def proposal(self, kind="senate"):
        pid = db.create_proposal_sync(self.gid, kind, 1, "ABC", f"Prop {kind}", "Text", json.dumps(["Yes", "No"]), False)
        db.update_proposal_sync(pid, status="queued", requested_at=time.time())
        return pid

    def interaction(self):
        i = MagicMock()
        i.guild_id, i.user.id, i.user.mention = self.gid, 5, "<@5>"
        i.guild.id = self.gid
        i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
        i.response.send_modal, i.edit_original_response = AsyncMock(), AsyncMock()
        return i

    def test_second_ready_proposal_of_a_chamber_waits_for_the_first(self):
        first = self.proposal("senate")
        self.proposal("senate")
        i = self.interaction()
        asyncio.run(self.cog.open_queue(i))
        text = i.response.send_message.call_args.kwargs["embed"].description
        self.assertEqual(text.count(T["vote_queue_why_ready"]), 1)
        ref = votes_mod.vt.prop_ref(first)
        self.assertIn(t("vote_queue_why_ahead", ref=ref), text)

    def test_start_now_does_not_start_a_proposal_the_minute_tick_just_started(self):
        pid = self.proposal("senate")
        real = self.cog.blockers_for

        async def started_meanwhile(guild, p):
            res = await real(guild, p)
            db.update_proposal_sync(pid, status="voting")                       # Minutentakt war schneller
            return res

        self.cog.blockers_for = started_meanwhile
        i = self.interaction()
        asyncio.run(self.cog.start_queued_now(i, pid))
        self.cog.start_vote.assert_not_awaited()
        self.assertEqual(i.edit_original_response.call_args.kwargs["content"], T["vote_queue_gone"])


class AmendLimitTests(unittest.TestCase):
    def test_picked_alliance_keeps_its_count_as_amend_limit(self):
        slot = {"rank": 4, "tag": "GOL", "status": "done", "picks": json.dumps([I["A"]]), "qoda": None,
                "position": 3, "count": 4, "allowed": 1}
        _new, errors, _hints = draft.correction(M, {"GOL": [I["A"], I["G"]]}, [slot], "15", values={"bands": None})
        self.assertIn(t("draft_correct_count", tag="GOL", n=2, rank=3, count=1), errors)
        self.assertEqual(draft.amend_limit(None, dict(slot, status="waiting")), draft.band_count(None, 3))

    def test_confirm_stores_the_count_of_the_place(self):
        from test_paket26 import SPEC as SPEC26, cog_for as cog26
        gid = 17501
        did = setup_running_draft(gid, SPEC26)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog26(stage1=False)
        cog.shortfall_with_notice = AsyncMock(return_value=False)
        cog.after_pick = AsyncMock()
        asyncio.run(cog.confirm(make_interaction(gid, 7), did, 1, [I["E"]]))
        slot = db.draft_slots_sync(did)[0]
        bands = asyncio.run(cog.draft_values(db.get_draft_sync(did)))["bands"]
        self.assertEqual((slot["status"], slot["allowed"]), ("done", draft.band_count(bands, 1)))


class RestoreOrderTests(unittest.TestCase):
    def _two_drops(self, gid):
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 3))       # CRN
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 4))       # DLT (jetzt auf Platz 3)
        return did, cog

    def _order(self, did):
        return [s["tag"] for s in sorted(db.draft_slots_sync(did), key=draft.pos)
                if s["status"] not in ("dissolved", "merged", "excluded")]

    def test_restores_in_the_order_of_the_drops(self):
        did, cog = self._two_drops(17601)
        with patch.object(draft, "_channel", return_value=None):
            for tag in ("CRN", "DLT"):
                asyncio.run(cog.restore_slot(MagicMock(id=17601), tag, MagicMock(mention="<@1>")))
        self.assertEqual(self._order(did), ["ALP", "BRV", "CRN", "DLT", "ECH"])
        self.assertEqual([draft.pos(s) for s in sorted(db.draft_slots_sync(did), key=draft.pos)], [1, 2, 3, 4, 5])

    def test_restores_in_reverse_order(self):
        did, cog = self._two_drops(17602)
        with patch.object(draft, "_channel", return_value=None):
            for tag in ("DLT", "CRN"):
                asyncio.run(cog.restore_slot(MagicMock(id=17602), tag, MagicMock(mention="<@1>")))
        self.assertEqual(self._order(did), ["ALP", "BRV", "CRN", "DLT", "ECH"])


class BackgroundCheckTests(unittest.TestCase):
    def test_background_check_uses_the_exception_test(self):
        gid = 17701
        did = setup_running_draft(gid, SPEC)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.pause_draft_sync(did, "unknown_check")
        cid = db.open_card_sync(gid, did, "unknown_check", ref="1", data={"rank": 1, "tag": "ALP", "picks": [I["A"]],
                                                                           "state": "checking"})
        cog = cog_for()
        cog.shortfall = AsyncMock(return_value=False)        # Fehlbestand war ohnehin unvermeidbar
        cog.finish_background_check = AsyncMock()
        asyncio.run(cog._background_check(MagicMock(id=gid), cid, 60))
        before = cog.shortfall.await_args.args[1]
        self.assertEqual([(s["status"], s["picks"]) for s in before if s["rank"] == 1], [("active", "[]")])
        self.assertIs(cog.finish_background_check.await_args.args[2], True)


class PanelMoveTests(unittest.TestCase):
    gid = 17801

    def _run(self, post):
        db.init()
        for row in db.cleanups_sync(self.gid):
            db.drop_cleanup_sync(row["channel_id"], row["message_id"])
        db.set_config_sync(self.gid, {"panel_roe": "555"})
        bot = MagicMock()
        bot.get_cog = MagicMock(return_value=None)
        cog = setup_mod.SetupCog(bot)
        with patch("bot401.panels.post_panels", post), patch("bot401.cogs.votes.sweep_cleanup", AsyncMock()):
            asyncio.run(cog.move_after_change(MagicMock(id=self.gid), {"roe_confirm": (111, 222)}))
        return [(r["channel_id"], r["message_id"]) for r in db.cleanups_sync(self.gid)]

    def test_old_panel_stays_when_the_new_one_was_not_posted(self):
        self.assertEqual(self._run(AsyncMock(side_effect=RuntimeError("forbidden"))), [])

    def test_old_panel_is_cleaned_up_after_the_new_one_is_saved(self):
        async def post(guild):
            db.set_config_sync(self.gid, {"panel_roe": "666"})
            return ["#roe"], []
        self.assertEqual(self._run(post), [(111, 555)])


class QodaWindowTests(unittest.TestCase):
    def _qoda(self, gid, **fields):
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", **fields)
        cog = cog_for()
        cog._strip_card = AsyncMock()
        cog.begin_after_qoda = AsyncMock()
        cog.may_act = AsyncMock(return_value=True)
        return did, cog

    def test_pause_keeps_a_window_start_in_the_future(self):
        start = db.undo_window_start(time.time()) + 12 * 3600
        did, _cog = self._qoda(17901, a_choice="timeout", b_choice="keep", qoda_start_at=start)
        db.pause_draft_sync(did, "manual")
        db.unpause_draft_sync(did, ["manual"])
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["qoda_start_at"]), ("qoda", start))

    def test_second_timeout_after_an_undo_gets_no_card_and_starts(self):
        did, cog = self._qoda(17902, a_choice="pending", b_choice="keep", qoda_force_at=time.time() - 5)
        old = db.open_card_sync(17902, did, "qoda_undo", ref="a", data={"side": "a", "tag": "ALP"})
        db.close_card_sync(old, "undo")
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.qoda_timeout(MagicMock(id=17902), db.get_draft_sync(did)))
        self.assertEqual(db.open_cards_sync(17902, did, "qoda_undo"), [])
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        cog.begin_after_qoda.assert_awaited()
        self.assertIn("no second undo", cog._admin.await_args.args[1])

    def test_window_counts_from_the_planned_deadline(self):
        import datetime as dt
        now = dt.datetime(2027, 1, 12, 16, 0, 30, tzinfo=dt.timezone.utc).timestamp()
        planned = now - 60                                                  # Takt eine Minute zu spät
        did, cog = self._qoda(17903, a_choice="pending", b_choice="keep", qoda_force_at=planned)
        with patch.object(draft, "_channel", return_value=None), patch.object(draft.time, "time", return_value=now):
            asyncio.run(cog.qoda_timeout(MagicMock(id=17903), db.get_draft_sync(did)))
        expected = dt.datetime(2027, 1, 12, 18, 0, tzinfo=dt.timezone.utc).timestamp()
        self.assertEqual(db.get_draft_sync(did)["qoda_start_at"], expected)

    def test_undo_keeps_the_window_while_the_other_card_is_open(self):
        start = time.time() + 5 * 3600
        did, cog = self._qoda(17904, a_choice="timeout", b_choice="timeout", qoda_start_at=start)
        cid = db.open_card_sync(17904, did, "qoda_undo", ref="a", data={"side": "a", "tag": "ALP"})
        db.open_card_sync(17904, did, "qoda_undo", ref="b", data={"side": "b", "tag": "BRV"})
        cog.schedule_qoda_reminders = AsyncMock()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.qoda_undo_click(make_interaction(17904, 1, admin=True), cid, "undo"))
        d = db.get_draft_sync(did)
        self.assertEqual((d["a_choice"], d["qoda_start_at"]), ("pending", start))

    def test_answer_closes_the_nocontact_card_of_that_side(self):
        did, cog = self._qoda(17905, a_choice="keep", b_choice="pending", qoda_force_at=time.time() + 3600)
        cid = db.open_card_sync(17905, did, "qoda_nocontact", ref="b", data={"side": "b", "tag": "BRV"})
        inter = make_interaction(17905, 1)
        inter.channel.send, inter.message.edit = AsyncMock(), AsyncMock()
        asyncio.run(cog.qoda_answer(inter, did, "b", "keep"))
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")
        cog.begin_after_qoda.assert_awaited()

    def test_extend_after_the_side_answered_changes_nothing(self):
        force = time.time() + 3600
        did, cog = self._qoda(17906, a_choice="pending", b_choice="keep", qoda_force_at=force)
        cid = db.open_card_sync(17906, did, "qoda_nocontact", ref="b", data={"side": "b", "tag": "BRV"})
        cog.schedule_qoda_reminders = AsyncMock()
        asyncio.run(cog.qoda_undo_click(make_interaction(17906, 1, admin=True), cid, "extend"))
        self.assertEqual(db.get_draft_sync(did)["qoda_force_at"], force)
        self.assertEqual(db.get_card_sync(cid)["status"], "closed")

    def test_old_question_button_after_the_deadline_says_deadline_passed(self):
        did, cog = self._qoda(17907, a_choice="timeout", b_choice="keep")
        inter = make_interaction(17907, 1)
        asyncio.run(cog.qoda_answer(inter, did, "a", "keep"))
        self.assertEqual(inter.response.send_message.await_args.args[0], T["draft_qoda_deadline_passed"])


class HelpCardTextTests(unittest.TestCase):
    def test_fewer_with_the_same_count_says_full_count_again(self):
        gid = 17951
        did = setup_running_draft(gid, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600, deadend=1)
        db.pause_draft_sync(did, "help")
        cid = db.open_card_sync(gid, did, "help", ref="1", data={"rank": 1, "tag": "ALP", "kind": "d"})
        cog = cog_for()
        cog.fewer_count = AsyncMock(return_value=5)
        asyncio.run(cog.help_card_click(make_interaction(gid, 1, admin=True), cid, "fewer"))
        slot = db.draft_slots_sync(did)[0]
        self.assertEqual((slot["count"], slot["deadend"]), (5, 0))
        self.assertEqual(cog.post_turn.await_args.kwargs["note"], ("draft_turn_full_again", {"count": 5}))

    def test_deadend_turn_card_does_not_repeat_the_fewer_sentence(self):
        gid = 17952
        did = setup_running_draft(gid, SPEC)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600, deadend=1)
        cog = make_cog()
        slots = db.draft_slots_sync(did)
        asyncio.run(cog.post_turn(MagicMock(id=gid), db.get_draft_sync(did), slots[0], slots,
                                  note=("draft_turn_deadend", {})))
        _title, embed = cog.post.await_args.args[1]("en")
        text = embed.description or ""
        self.assertIn(T["draft_turn_deadend"][:40], text)
        self.assertNotIn(T["draft_turn_fewer"].split("{")[0][:30], text)


if __name__ == "__main__":
    unittest.main()
