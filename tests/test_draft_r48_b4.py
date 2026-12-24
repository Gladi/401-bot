"""Runde 49 Stufe b4_v4 (Phase 2): Automatisches Handeln bei Fusion (B -> A sowie A + B -> neue Allianz C):
- 2a: Fusion während 'paused' erkannt -> nach /draft resume sofort ausgeführt!
- 2b: Draft endet während 24-h-Fusionskarte offen -> next_turn() wartet auf Entscheidung/Timeout, danach automatisch finish() (B hat NIE Gebiete im Endergebnis!)
- 2c: Qoda A als keep_slot verliert per Fusionskarte 'Keep [B]' niemals still Qoda (delegiert an handle_qoda_alliance_lost)
- 2d.2: /draft restore funktioniert auch für 'merged' (mit Konfliktprüfung Q6-A)
- Wartezeit- & Crash-Recovery-Tests inklusive.
Rein offline, nur erfundene Kürzel (ALP, BRV, CRN, DLT, NEWC)."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, stfc  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_territory import I  # noqa: E402


# Diese v6-Tests prüfen die automatischen Eingriffe - im Code ist der Schalter bis zum jeweiligen Paket aus.
_SWITCH = draft.AUTO_HEALTH_ACTIONS


def setUpModule():
    draft.AUTO_HEALTH_ACTIONS = True


def tearDownModule():
    draft.AUTO_HEALTH_ACTIONS = _SWITCH


class AutoMergeR49Tests(unittest.TestCase):
    def test_merge_ba_only_b_done_frees_b_and_leaves_a_waiting_and_restore_works(self):
        did = setup_running_draft(811, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        db.update_slot_sync(did, 1, status="waiting")
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=1.0)
        db.update_slot_sync(did, 3, status="active")
        db.save_draft_snapshot_sync(did, [
            (1, "ALP", 1001, 11, [11]), (2, "BRV", 1002, 21, [21]), (3, "CRN", 1003, 31, [31]),
        ])
        cog = make_cog()
        guild = MagicMock(id=811)
        with patch.object(draft, "_channel", return_value=None):
            res = asyncio.run(cog.apply_merge(guild, did, keep_init_rank=1, drop_init_rank=2))
        self.assertEqual(res, "merged")
        slots = db.draft_slots_sync(did)
        self.assertEqual(slots[0]["status"], "waiting")
        self.assertEqual(slots[1]["status"], "merged")
        self.assertEqual(json.loads(slots[1]["picks"]), [])
        self.assertEqual(db.pending_merge_choices_sync(did), [])

        # 2d.2: /draft restore stellt auch ein versehentliches 'merged' wieder her, wenn Gebiete noch frei sind!
        inter_res = make_interaction(811, 900, admin=True)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(draft.DraftCog.restore.callback(cog, inter_res, "BRV"))
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "done")
        self.assertEqual(json.loads(db.draft_slots_sync(did)[1]["picks"]), [I["E"], I["F"]])

    def test_merge_ba_both_done_posts_24h_choice_and_pick_b_swaps_territories(self):
        did = setup_running_draft(812, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active")
        db.save_draft_snapshot_sync(did, [
            (1, "ALP", 1001, 11, [11]), (2, "BRV", 1002, 21, [21]), (3, "CRN", 1003, 31, [31]),
        ])
        cog = make_cog(contacts_map={"ALP": [101, 102]})
        cog.contact_groups = AsyncMock(return_value=([102], [101], [103]))
        guild = MagicMock(id=812)

        with patch.object(draft, "_channel", return_value=None):
            res = asyncio.run(cog.apply_merge(guild, did, keep_init_rank=1, drop_init_rank=2))
        self.assertEqual(res, "choice")
        cid = db.pending_merge_choices_sync(did)[0]["id"]
        self.assertEqual(set(cog.post.call_args.kwargs["ping"]), {101, 102})
        self.assertEqual(draft.taken_by(db.draft_slots_sync(did)), {I["A"], I["B"], I["E"], I["F"]})

        inter = make_interaction(812, 101)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.merge_choice_click(inter, cid, "b"))
        slots = db.draft_slots_sync(did)
        self.assertEqual(json.loads(slots[0]["picks"]), [I["E"], I["F"]])
        self.assertEqual(slots[1]["status"], "merged")
        self.assertEqual(json.loads(slots[1]["picks"]), [])
        self.assertEqual(db.get_merge_choice_sync(cid)["status"], "kept_b")

    def test_2b_transition_draft_waits_for_open_merge_choice_then_finishes_without_b(self):
        # Übergangstest (2b): Alle Züge fertig (ALP, BRV, CRN = done) während 24-h-Fusionskarte offen ist!
        did = setup_running_draft(813, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["H"]]), picked_at=3.0)
        cid = db.create_merge_choice_sync(did, 1, 2, "ALP", "BRV", time.time() + 86400)
        db.update_merge_choice_sync(cid, message_id=9101)

        cog = make_cog()
        cog.next_turn = draft.DraftCog.next_turn.__get__(cog, draft.DraftCog)
        cog.finish = draft.DraftCog.finish.__get__(cog, draft.DraftCog)
        guild = MagicMock(id=813)

        # 1) next_turn() darf NICHT finish() aufrufen, solange die Fusionskarte offen ist!
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.next_turn(guild, did))
        self.assertEqual(db.get_draft_sync(did)["status"], "running")

        # 2) Nach Entscheidung / Timeout löst resolve_merge_choice() B auf UND ruft danach automatisch finish() auf!
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.resolve_merge_choice(guild, cid, "timeout"))
        self.assertEqual(db.get_draft_sync(did)["status"], "done")
        slots = db.draft_slots_sync(did)
        self.assertEqual(json.loads(slots[0]["picks"]), [I["A"], I["B"]])
        self.assertEqual(slots[1]["status"], "merged")
        self.assertEqual(json.loads(slots[1]["picks"]), [])         # BRV hat KEINE Gebiete im Endergebnis!
        self.assertEqual(json.loads(slots[2]["picks"]), [I["H"]])

    def test_2c_qoda_a_cannot_silently_lose_qoda_via_merge_choice(self):
        did = setup_running_draft(814, [(1, "ALP", 5), (2, "BRV", 5)])
        db.update_draft_sync(did, qoda_a="ALP", a_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="A",
                            picks=json.dumps([I["Q"], I["A"], I["B"], I["C"], I["G"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.save_draft_snapshot_sync(did, [(1, "ALP", 1001, 11, [11]), (2, "BRV", 1002, 21, [21])])
        cog = make_cog()
        guild = MagicMock(id=814)

        # 1) 4.3 [A]: ALP ist Qoda-Halter mit Claim - die 24-h-Karte kommt, „BRV's Satz“ ist aber gesperrt (8.2)
        cog._post_merge_choice_card = AsyncMock()
        res = asyncio.run(cog.apply_merge(guild, did, keep_init_rank=1, drop_init_rank=2))
        self.assertEqual(res, "choice")
        [choice] = db.pending_merge_choices_sync(did)
        self.assertTrue(cog._merge_b_blocked(db.get_draft_sync(did), db.draft_slots_sync(did), choice))

        # 2) Selbst bei direktem resolve_merge_choice(..., "b") bleibt Qoda geschützt!
        out = asyncio.run(cog.resolve_merge_choice(guild, choice["id"], "b"))
        self.assertIsNone(out)
        self.assertIn(I["Q"], json.loads(db.draft_slots_sync(did)[0]["picks"]))
        # Klick auf „BRV's Satz“ wird mit Hinweis abgelehnt
        inter = MagicMock()
        inter.response.defer, inter.followup.send = AsyncMock(), AsyncMock()
        cog.may_act = AsyncMock(return_value=True)
        asyncio.run(cog.merge_choice_click(inter, choice["id"], "b"))
        self.assertIn("Qoda", inter.followup.send.call_args.args[0])

    def test_2a_transition_merge_detected_while_paused_executes_on_resume_and_c_and_cancel(self):
        # 2a-Übergangstest für Fusion: während 'paused' erkannt -> nach /draft resume sofort ausgeführt!
        did = setup_running_draft(815, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        db.update_draft_sync(did, status="paused")
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="waiting")
        db.update_slot_sync(did, 3, status="active")
        db.save_draft_snapshot_sync(did, [
            (1, "ALP", 1001, 11, [11, 12, 13, 14, 15]),
            (2, "BRV", 1002, 21, [21, 22, 23, 24, 25]),
            (3, "CRN", 1003, 31, [31, 32, 33, 34, 35]),
        ])
        fake_rename = MagicMock()
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": stfc.AllianceInfo(1001, "ALP", "Alpha", 401, 1000, 1, 25),
            "BRV": stfc.AllianceInfo(1002, "BRV", "Bravo", 401, 100, 2, 2),
            "CRN": stfc.AllianceInfo(1003, "CRN", "Carina", 401, 900, 3, 20),
        })
        fake_rename.pro.players = AsyncMock(side_effect=lambda aid, **_kw: {
            1001: {p: stfc.Player(p, f"P{p}", "ALP", "Operative", 50, "2026-01-01") for p in (11, 12, 13, 21, 22, 23)},
            1003: {p: stfc.Player(p, f"P{p}", "CRN", "Operative", 50, "2026-01-01") for p in (31, 32, 33)},
        }.get(aid, {}))
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)
        guild = MagicMock(id=815)

        with patch.object(draft, "HEALTH_PAUSE", 0), patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.check_draft_health(guild, now=5000.0))
        self.assertEqual(db.draft_snapshot_sync(did)[2]["merge_alerted_tag"], "ALP")
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "waiting")   # während paused noch unangetastet!

        # Nach /draft resume wird die aufgestaute Fusion sofort ausgeführt!
        inter_res = make_interaction(815, 900, admin=True)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(draft.DraftCog.resume.callback(cog, inter_res))
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "merged")

        # Fall A + B -> neue Allianz C + Cancel während Choice + Orphan-Recovery
        did2 = setup_running_draft(816, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        db.update_slot_sync(did2, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did2, 2, status="waiting")
        db.update_slot_sync(did2, 3, status="active")
        db.save_draft_snapshot_sync(did2, [
            (1, "ALP", 1001, 11, [11]), (2, "BRV", 1002, 21, [21]), (3, "CRN", 1003, 31, [31]),
        ])
        cog2 = make_cog(contacts_map={"NEWC": [101]})
        guild2 = MagicMock(id=816)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog2._on_merge_detected(guild2, db.get_draft_sync(did2), {
                "kind": "into_new", "target_id": 9001, "target_tag": "NEWC",
                "sources": [(2, "BRV", 0.8), (1, "ALP", 0.8)],
            }))
        self.assertEqual(db.draft_slots_sync(did2)[0]["tag"], "NEWC")
        self.assertEqual(db.draft_slots_sync(did2)[1]["status"], "merged")

        # Orphan-Recovery + /draft cancel während offener Choice
        cid_o = db.create_merge_choice_sync(did2, 1, 3, "NEWC", "CRN", time.time() + 86400)
        cog2.bot.guilds = [guild2]
        cog2.contact_groups = AsyncMock(return_value=([102], [101], []))
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog2.recover_after_restart())
        self.assertEqual(db.get_merge_choice_sync(cid_o)["message_id"], 9001)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(draft.DraftCog.cancel.callback(cog2, make_interaction(816, 900, admin=True)))
        self.assertEqual(db.get_merge_choice_sync(cid_o)["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
