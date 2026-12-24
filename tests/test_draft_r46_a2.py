"""Runde 47 Stufe a2_v2: Zwei-Wege-Vorschau ('Post anyway' + 'Ask the Senate'), 5-Komponenten-RestartVoteModal
inkl. Secret/Open-Wahl (2e, Default secret) + Quorum, Verknüpfung Draft <-> Senats-Abstimmung, Hinweis auf neuen Zügen
solange Abstimmung läuft – rein offline, nur erfundene Kürzel (ALPHA, BRAVO, CHARLIE)."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import discord

import _testenv  # noqa: F401

from bot401 import db, votes as vt  # noqa: E402
from bot401.cogs import draft, votes  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_territory import I, M  # noqa: E402


class SenateRestartVoteR47Tests(unittest.TestCase):
    def test_qoda_drop_preview_shows_two_buttons_and_modal_has_secret_open_within_5_components(self):
        did = setup_running_draft(771, [(1, "ALPHA", 5), (2, "BRAVO", 4), (11, "CHARLIE", 2)])
        db.update_slot_sync(
            did, 1, status="done", qoda="A",
            picks=json.dumps([I["Q"], I["A"], I["B"], I["C"], I["G"]]), picked_at=1.0,
        )
        db.update_slot_sync(did, 2, status="done", qoda="B", picks=json.dumps([I["E"], I["F"], I["H"]]), picked_at=2.0)
        db.update_slot_sync(did, 11, status="active")

        cog = make_cog()
        url_qoda = M.encode_link(
            [("ALPHA", 0, [I["A"], I["B"], I["C"], I["G"]]), ("BRAVO", 1, [I["E"], I["F"], I["H"]]),
             ("CHARLIE", 10, [])], 401, "202701212000",
        )
        inter = make_interaction(771, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter, url_qoda))
        view = inter.followup.send.call_args.kwargs["view"]
        self.assertIsInstance(view, draft.AmendView)
        self.assertEqual(len(view.children), 2)
        labels = [c.label for c in view.children]
        self.assertIn("Post anyway", labels)
        self.assertIn(draft.t("draft_amend_ask_senate"), labels)

        # Modal: max 5 Komponenten, Label <= 45, Desc <= 100, Default 24 h, Default secret + quorum (2e)
        modal_q = draft.RestartVoteModal(cog, did, {"ALPHA": [I["A"], I["B"], I["C"], I["G"]]}, [], {"ALPHA": "qoda"})
        self.assertLessEqual(len(modal_q.children), 5)
        self.assertLessEqual(len(modal_q.title), 45)
        for item in modal_q.children:
            if isinstance(item, discord.ui.Label):
                self.assertLessEqual(len(item.text), 45)
                if item.description:
                    self.assertLessEqual(len(item.description), 100)
        self.assertIn("dropping Qoda", modal_q.reason.default)
        self.assertEqual([opt.value for opt in modal_q.duration.options if opt.default], ["86400"])
        self.assertEqual([opt.value for opt in modal_q.mode_quorum.options if opt.default], ["secret:1"])
        self.assertEqual({opt.value for opt in modal_q.mode_quorum.options},
                         {"secret:1", "secret:0", "open:1", "open:0"})

        # Modal für komplettes Leeren -> anderer Reason-Text
        modal_all = draft.RestartVoteModal(cog, did, {"ALPHA": []}, [], {"ALPHA": "all"})
        self.assertIn("dropping all territories", modal_all.reason.default)

        # Normale Nicht-Qoda-Änderung (BRAVO gibt nur Helvi ab, behält Nujord + Duportas) -> nur 1 Button
        url_norm = M.encode_link(
            [("ALPHA", 0, [I["Q"], I["A"], I["B"], I["C"], I["G"]]), ("BRAVO", 1, [I["E"], I["F"]]),
             ("CHARLIE", 10, [])], 401, "202701212000",
        )
        inter_norm = make_interaction(771, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter_norm, url_norm))
        view_norm = inter_norm.followup.send.call_args.kwargs["view"]
        self.assertEqual(len(view_norm.children), 1)

    def test_ask_senate_passes_chosen_mode_and_prevents_duplicates(self):
        did = setup_running_draft(772, [(1, "ALPHA", 5), (2, "BRAVO", 4), (11, "CHARLIE", 2)])
        db.update_slot_sync(
            did, 1, status="done", qoda="A",
            picks=json.dumps([I["Q"], I["A"], I["B"], I["C"], I["G"]]), picked_at=1.0,
        )
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 11, status="active")

        seen_modes = []
        fake_votes = MagicMock()

        async def fake_start_restart(guild, actor, draft_id, title, text, duration, quorum, mode="secret"):
            seen_modes.append((mode, quorum))
            pid = db.create_proposal_sync(guild.id, "admin", actor.id, "Admin", title, text,
                                          json.dumps(["Yes", "No"]), False)
            vid = db.create_vote_sync(guild.id, "admin", pid, title, json.dumps(["Yes", "No"]), False,
                                      time.time(), time.time() + duration, json.dumps(["ALPHA", "BRAVO"]),
                                      "", json.dumps({"101": "ALPHA"}), None)
            db.update_vote_sync(vid, message_id=8801, draft_restart_id=draft_id,
                                settings=json.dumps({"mode": mode, "voters": "senate", "channel": 500,
                                                     "duration": duration, "quorum": quorum}))
            return vid, "https://example.invalid/vote/8801", None

        fake_votes.start_draft_restart_vote = AsyncMock(side_effect=fake_start_restart)
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_votes if name == "VotesCog" else None)

        inter = make_interaction(772, 900, admin=True)
        asyncio.run(cog.ask_senate_restart(
            inter, did, {"ALPHA": [I["A"], I["B"], I["C"], I["G"]]}, [],
            "Restart Season 15 draft?", "ALPHA dropped Qoda.", "Alliance on Qoda rotation dropping Qoda mid draft",
            86400, False, mode="open",
        ))

        self.assertEqual(seen_modes, [("open", False)])
        self.assertEqual(len(db.pending_amends_sync(did)), 1)
        d = db.get_draft_sync(did)
        self.assertIsNotNone(d["restart_vote_id"])
        self.assertEqual(d["restart_handled"], 0)
        v = db.get_vote_sync(d["restart_vote_id"])
        self.assertEqual(v["draft_restart_id"], did)
        self.assertEqual(json.loads(v["settings"])["mode"], "open")
        self.assertEqual(json.loads(v["options"]), ["Yes", "No"])

        # Zweiter Aufruf startet KEINE zweite Abstimmung
        inter2 = make_interaction(772, 900, admin=True)
        asyncio.run(cog.ask_senate_restart(
            inter2, did, {"ALPHA": [I["A"], I["B"], I["C"], I["G"]]}, [],
            "Duplicate?", "Should not start", "Reason", 86400, True, mode="secret",
        ))
        self.assertEqual(fake_votes.start_draft_restart_vote.await_count, 1)

    def test_post_turn_shows_notice_while_restart_vote_running_and_hides_after_close(self):
        did = setup_running_draft(773, [(1, "ALPHA", 5), (2, "BRAVO", 4)])
        pid = db.create_proposal_sync(773, "admin", 900, "Admin", "Restart?", "Text", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(773, "admin", pid, "Restart?", json.dumps(["Yes", "No"]), False,
                                  time.time(), time.time() + 86400, json.dumps(["ALPHA"]), "", json.dumps({"101": "ALPHA"}))
        db.update_vote_sync(vid, message_id=8802, draft_restart_id=did,
                            settings=json.dumps({"mode": "open", "voters": "senate", "channel": 500,
                                                 "duration": 86400, "quorum": True}))
        db.update_draft_sync(did, restart_vote_id=vid, restart_handled=0)
        db.update_slot_sync(did, 2, status="active", deadline=time.time() + 3600)

        cog = make_cog()
        cog.first_ping = AsyncMock(return_value=[202])
        guild = MagicMock(id=773)
        vote_ch = MagicMock()
        vote_ch.get_partial_message.return_value = MagicMock(jump_url="https://example.invalid/vote/8802")
        guild.get_channel = MagicMock(return_value=vote_ch)

        slots = db.draft_slots_sync(did)
        d = db.get_draft_sync(did)
        asyncio.run(cog.post_turn(guild, d, slots[1], slots))
        _, embed_running = cog.post.call_args.args[1]("en")
        self.assertIn("https://example.invalid/vote/8802", embed_running.description)

        db.finish_vote_sync(vid, "done", json.dumps({"tag": vt.TAG_DECLINED}))
        cog.post.reset_mock()
        asyncio.run(cog.post_turn(guild, db.get_draft_sync(did), slots[1], slots))
        _, embed_closed = cog.post.call_args.args[1]("en")
        self.assertNotIn("https://example.invalid/vote/8802", embed_closed.description)

    def test_2e1_qoda_a_cannot_gain_nujord_or_both_pair_territories_via_amend(self):
        did = setup_running_draft(774, [(1, "ALPHA", 5), (2, "BRAVO", 4), (11, "CHARLIE", 2)])
        db.update_slot_sync(
            did, 1, status="done", qoda="A",
            picks=json.dumps([I["Q"], I["A"], I["B"], I["C"], I["G"]]), picked_at=1.0,
        )
        db.update_slot_sync(did, 2, status="done", qoda="B", picks=json.dumps([I["F"], I["H"]]), picked_at=2.0)
        db.update_slot_sync(did, 11, status="active")
        slots = db.draft_slots_sync(did)

        # Qoda A versucht Nujord (E, reserviert für B) neu dazuzunehmen -> harter Fehler!
        entries_nujord = {"ALPHA": [I["A"], I["E"], I["B"], I["C"]], "BRAVO": [I["F"], I["H"]], "CHARLIE": []}
        _, errs_n, _ = draft.amend_check(M, entries_nujord, slots, "15")
        self.assertTrue(any("Nujord" in e for e in errs_n), errs_n)

        # Qoda A darf aber weiterhin Qoda (Q) abgeben ohne Nujord zu nehmen -> kein Fehler (nur Warnung/Senate)
        entries_drop = {"ALPHA": [I["A"], I["B"], I["C"], I["G"]], "BRAVO": [I["F"], I["H"]], "CHARLIE": []}
        _, errs_ok, _ = draft.amend_check(M, entries_drop, slots, "15")
        self.assertEqual(errs_ok, [])


if __name__ == "__main__":
    unittest.main()
