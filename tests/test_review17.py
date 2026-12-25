"""Prüfrunde 17: Qoda-Halter fällt im Rücknahme-Fenster bzw. in einer Pause der Qoda-Phase weg, /draft restore ändert
die Zahl der Allianz am Zug, Ausschluss der Allianz mit offener Hilfe-Karte, G1-Kettenmeldung mit Rolle, Warteschlange
der Abstimmungen (Anzeige, kein Doppelstart). Offline, erfundene Kürzel."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft, votes as votes_mod  # noqa: E402
from bot401.texts import T, t  # noqa: E402
from test_draft_amend_hardening import setup_running_draft  # noqa: E402
from test_paket4 import SPEC, SPEC8, by_tag, cog_for, snapshot  # noqa: E402
from test_territory import I  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
