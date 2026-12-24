"""Runde 48 Stufe b3_v3 (Phase 2): Automatisches Handeln bei Auflösung + /draft restore <tag> + Qoda-Hook:
- Nur bei draft.status == 'running' (NICHT bei paused/qoda/done/cancelled)
- Paket 4.1: der Platz entfällt, alle darunter rücken auf (neue Zahl nur ohne Wahl); Gebiete werden frei, active-Zug
  springt weiter, nur Amends mit der Allianz werden geschlossen
- Paket 4.2: Qoda-Halter fällt weg -> zählt wie Pass („lost“), Admin-Karte
- /draft restore <tag>: stellt ohne Konflikt wieder her; bei Konflikt nach Wartezeit Ablehnung mit Konfliktliste (Q6-A)
Rein offline, nur erfundene Kürzel (ALP, BRV, CRN, DLT)."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_territory import I  # noqa: E402


# Diese v6-Tests prüfen die automatischen Eingriffe - im Code ist der Schalter bis zum jeweiligen Paket aus.
_SWITCH = draft.AUTO_HEALTH_ACTIONS


def setUpModule():
    draft.AUTO_HEALTH_ACTIONS = True


def tearDownModule():
    draft.AUTO_HEALTH_ACTIONS = _SWITCH


class AutoDissolveAndRestoreR48Tests(unittest.TestCase):
    def test_auto_dissolve_frees_done_picks_advances_active_and_moves_everyone_up(self):
        did = setup_running_draft(801, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active", deadline=9999999.0)
        db.save_draft_snapshot_sync(did, [
            (1, "ALP", 1001, 11, [11, 12]),
            (2, "BRV", 1002, 21, [21, 22]),
            (3, "CRN", 1003, 31, [31, 32]),
            (4, "DLT", 1004, 41, [41, 42]),
        ])
        # Offenes Amend auf BRV muss bei Auflösung sauber geschlossen werden, eines ohne BRV bleibt
        aid = db.create_amend_sync(did, {"BRV": [I["E"]]}, ["BRV"], ["diff"], 900)
        db.update_amend_sync(aid, message_id=701)
        other = db.create_amend_sync(did, {"ALP": [I["A"]]}, ["ALP"], ["diff"], 900)

        cog = make_cog()
        guild = MagicMock(id=801)
        with patch.object(draft, "_channel", return_value=None):
            ok = asyncio.run(cog.apply_dissolution(guild, did, 2))
        self.assertTrue(ok)

        slots = db.draft_slots_sync(did)
        # 4.1: CRN rückt auf Position 2 (Zahl 5 bleibt), DLT auf Position 3 und bekommt die 5 von Rang 3
        self.assertEqual([(s["rank"], s["tag"], s["position"], s["count"]) for s in slots],
                         [(1, "ALP", 1, 5), (2, "BRV", 2, 5), (3, "CRN", 2, 5), (4, "DLT", 3, 5)])
        self.assertEqual(db.get_amend_sync(other)["status"], "pending")
        self.assertEqual(slots[1]["status"], "dissolved")
        self.assertEqual(json.loads(slots[1]["picks"]), [])
        self.assertEqual(db.get_amend_sync(aid)["status"], "cancelled")
        # Alter Zustand für /draft restore gesichert
        snap2 = db.draft_snapshot_sync(did)[2]
        self.assertEqual(snap2["prev_status"], "done")
        self.assertEqual(json.loads(snap2["prev_picks"]), [I["E"], I["F"]])

        # Aktiver Zug (CRN, jetzt Position 2) löst sich auf -> Zug wird geschlossen und next_turn() aufgerufen
        with patch.object(draft, "_channel", return_value=None):
            ok_active = asyncio.run(cog.apply_dissolution(guild, did, 3))
        self.assertTrue(ok_active)
        crn = next(s for s in db.draft_slots_sync(did) if s["tag"] == "CRN")
        self.assertEqual(crn["status"], "dissolved")
        dlt = next(s for s in db.draft_slots_sync(did) if s["tag"] == "DLT")
        self.assertEqual((dlt["position"], dlt["count"]), (2, 5))
        cog._close_turn_message.assert_awaited_once()
        cog.next_turn.assert_awaited_once()

    def test_paused_draft_waits_and_a_lost_qoda_holder_counts_as_pass(self):
        did = setup_running_draft(802, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        db.update_draft_sync(did, qoda_a="ALP", a_choice="keep")
        db.update_slot_sync(did, 1, status="done", qoda="solo", picks=json.dumps([I["Q"], I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="waiting")
        db.save_draft_snapshot_sync(did, [(1, "ALP", 1001, 11, [11]), (2, "BRV", 1002, 21, [21]),
                                          (3, "CRN", 1003, 31, [31])])
        cog = make_cog()
        cog.refresh_qoda_history = AsyncMock()
        cog.post_registered_card = AsyncMock(return_value=True)
        guild = MagicMock(id=802)

        # 1) Qoda A (alleiniger Halter, gewählt) fällt weg: 4.2 - zählt als Pass, Gebiete inkl. Qoda frei (4.1)
        with patch.object(draft, "_channel", return_value=None):
            self.assertTrue(asyncio.run(cog.apply_dissolution(guild, did, 1)))
        self.assertEqual(db.draft_slots_sync(did)[0]["status"], "dissolved")
        self.assertEqual(db.get_draft_sync(did)["a_choice"], "lost")
        self.assertEqual(draft.qoda_passed(db.get_draft_sync(did)), ["ALP"])       # Historie: passed (lost)
        cards = db.open_cards_sync(802, did, "qoda_lost")
        self.assertEqual(len(cards), 1)
        cog.post_registered_card.assert_awaited_once()

        # 2) Übergangstest (2a): BRV fehlt 25 h während paused -> erkannt, NICHT angefasst -> nach /draft resume sofort dissolved!
        db.update_draft_sync(did, status="paused")
        from bot401 import stfc
        fake_rename = MagicMock()
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": stfc.AllianceInfo(1001, "ALP", "Alpha", 401, 1000, 1, 20),
            "CRN": stfc.AllianceInfo(1003, "CRN", "Carina", 401, 1000, 1, 20),
        })
        fake_rename.pro.players = AsyncMock(return_value={})
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)
        with patch.object(draft, "HEALTH_PAUSE", 0), patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.check_draft_health(guild, now=1000.0))
            asyncio.run(cog.check_draft_health(guild, now=1000.0 + 25 * 3600))
        # Während paused erkannt (alerted), aber Slot noch unangetastet ('waiting')!
        self.assertIsNotNone(db.draft_snapshot_sync(did)[2]["dissolve_alerted_at"])
        self.assertEqual(next(s for s in db.draft_slots_sync(did) if s["tag"] == "BRV")["status"], "waiting")

        # Jetzt /draft resume -> aufgestaute Auflösung wird sofort nachgeholt!
        inter_res = make_interaction(802, 900, admin=True)
        cog.say = AsyncMock()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(draft.DraftCog.resume.callback(cog, inter_res))
        self.assertEqual(db.get_draft_sync(did)["status"], "running")
        self.assertEqual(next(s for s in db.draft_slots_sync(did) if s["tag"] == "BRV")["status"], "dissolved")
        self.assertIsNotNone(db.draft_snapshot_sync(did)[2]["action_applied_at"])

    def test_restore_works_when_free_and_rejects_with_conflicts_after_wait(self):
        did = setup_running_draft(803, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active")
        db.save_draft_snapshot_sync(did, [
            (1, "ALP", 1001, 11, [11]), (2, "BRV", 1002, 21, [21]), (3, "CRN", 1003, 31, [31]),
        ])
        cog = make_cog()
        guild = MagicMock(id=803)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(guild, did, 2))

        # Fall 1 (Wartezeit-Konflikt, Q6-A): CRN hat inzwischen Nujord (E) gewählt -> /draft restore lehnt ab!
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["E"], I["H"]]), picked_at=3.0)
        inter_conflict = make_interaction(803, 900, admin=True)
        asyncio.run(draft.DraftCog.restore.callback(cog, inter_conflict, "BRV"))
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "dissolved")
        self.assertIn("Nujord", inter_conflict.followup.send.call_args.args[0])

        # Fall 2: Gebiete sind wieder frei -> /draft restore stellt BRV sauber wieder her!
        db.update_slot_sync(did, 3, status="waiting", picks="[]")
        inter_ok = make_interaction(803, 900, admin=True)
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(draft.DraftCog.restore.callback(cog, inter_ok, "BRV"))
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "done")
        self.assertEqual(json.loads(db.draft_slots_sync(did)[1]["picks"]), [I["E"], I["F"]])
        self.assertIsNone(db.draft_snapshot_sync(did)[2]["dissolve_alerted_at"])


if __name__ == "__main__":
    unittest.main()
