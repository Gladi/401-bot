"""Runde 46 Stufe a1: /draft amend-Härtung (0 Kontakte = Fehler, partielle Qoda-Abgabe, Warnungen in
Diskussionskanälen) – rein offline, nur erfundene Kürzel (ALPHA, BRAVO, CHARLIE)."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: F401, E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402
from test_territory import I, M  # noqa: E402


class AmendHardeningR46Tests(unittest.TestCase):
    def test_zero_contacts_is_hard_error_in_preview_and_post(self):
        did = setup_running_draft(761, [(1, "ALPHA", 5), (2, "BRAVO", 4), (11, "CHARLIE", 2)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 11, status="active")

        cog = make_cog(contacts_map={"ALPHA": [101]})  # BRAVO hat 0 Kontakte
        url_bravo = M.encode_link(
            [("ALPHA", 0, [I["A"], I["B"]]), ("BRAVO", 1, [I["E"], I["F"], I["H"]]), ("CHARLIE", 10, [])],
            401, "202701212000",
        )
        inter = make_interaction(761, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter, url_bravo))
        # Keine Vorschau / kein View, harter Fehler statt Warnung
        self.assertNotIn("view", inter.followup.send.call_args.kwargs)
        self.assertEqual(db.pending_amends_sync(did), [])

        # Direktes post_amend lehnt ebenfalls ab, wenn Kontakte inzwischen weggefallen sind
        inter_post = make_interaction(761, 900, admin=True)
        asyncio.run(cog.post_amend(inter_post, did, {"BRAVO": [I["E"], I["F"], I["H"]]}))
        cog.post.assert_not_called()
        self.assertEqual(db.pending_amends_sync(did), [])

        # Unveränderte Allianz ohne Kontakte (BRAVO) blockiert eine Änderung an ALPHA NICHT
        url_alpha = M.encode_link(
            [("ALPHA", 0, [I["A"], I["B"], I["C"]]), ("BRAVO", 1, [I["E"], I["F"]]), ("CHARLIE", 10, [])],
            401, "202701212000",
        )
        inter_ok = make_interaction(761, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter_ok, url_alpha))
        self.assertIsInstance(inter_ok.followup.send.call_args.kwargs.get("view"), draft.AmendView)

    def test_partial_qoda_drop_detected_and_warned(self):
        did = setup_running_draft(762, [(1, "ALPHA", 5), (2, "BRAVO", 4), (11, "CHARLIE", 2)])
        # ALPHA = Qoda A mit Qoda + Framtid + Bimasa + Corva + Gamma
        db.update_slot_sync(
            did, 1, status="done", qoda="A",
            picks=json.dumps([I["Q"], I["A"], I["B"], I["C"], I["G"]]), picked_at=1.0,
        )
        # BRAVO = Qoda B mit Nujord + Duportas + Helvi
        db.update_slot_sync(
            did, 2, status="done", qoda="B",
            picks=json.dumps([I["E"], I["F"], I["H"]]), picked_at=2.0,
        )
        db.update_slot_sync(did, 11, status="active")
        slots = db.draft_slots_sync(did)

        # ALPHA gibt nur Qoda ab, behält aber 4 andere Gebiete -> "qoda"
        drops_a = draft.qoda_dropped(M, slots, {"ALPHA": [I["A"], I["B"], I["C"], I["G"]]})
        self.assertEqual(drops_a, {"ALPHA": "qoda"})

        # ALPHA gibt Framtid (QODA_A_SECOND) ab, behält Qoda -> "qoda"
        drops_a2 = draft.qoda_dropped(M, slots, {"ALPHA": [I["Q"], I["B"], I["C"], I["G"]]})
        self.assertEqual(drops_a2, {"ALPHA": "qoda"})

        # ALPHA gibt nur normales Nicht-Qoda-Gebiet (Bimasa) ab -> KEIN Qoda-Drop
        drops_ok = draft.qoda_dropped(M, slots, {"ALPHA": [I["Q"], I["A"], I["C"], I["G"]]})
        self.assertEqual(drops_ok, {})

        # BRAVO gibt Nujord ab -> "qoda"
        drops_b = draft.qoda_dropped(M, slots, {"BRAVO": [I["F"], I["H"]]})
        self.assertEqual(drops_b, {"BRAVO": "qoda"})

        # ALPHA gibt ALLES ab -> "all"
        drops_all = draft.qoda_dropped(M, slots, {"ALPHA": []})
        self.assertEqual(drops_all, {"ALPHA": "all"})

        # amend_warnings enthält Warnung bei partiellem Qoda-Drop
        cog = make_cog()
        warns = asyncio.run(cog.amend_warnings(MagicMock(id=762), slots, {"ALPHA": [I["A"], I["B"], I["C"], I["G"]]}))
        self.assertTrue(any("ALPHA" in w and "Qoda" in w for w in warns), warns)

    def test_warnings_mirrored_to_both_discussion_channels(self):
        did = setup_running_draft(763, [(1, "ALPHA", 5), (11, "BRAVO", 2), (12, "CHARLIE", 2)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 11, status="active")
        db.update_slot_sync(did, 12, status="waiting")

        main = MagicMock(id=1)
        main.send = AsyncMock(return_value=MagicMock(id=777, jump_url="https://example.invalid/777"))
        en, de = MagicMock(id=2, send=AsyncMock()), MagicMock(id=3, send=AsyncMock())
        chans = {"territory": main, "territory_discuss_en": en, "territory_discuss_de": de}

        cog = make_cog()
        cog.post = draft.DraftCog.post.__get__(cog, draft.DraftCog)
        cog.notify_discussion = draft.DraftCog.notify_discussion.__get__(cog, draft.DraftCog)

        # C belegt -> schließt Duro (T1) ein -> Warnung in Karte UND beiden Diskussionskanälen
        with patch.object(draft, "_channel", side_effect=lambda _g, _c, k: chans.get(k)):
            asyncio.run(cog.post_amend(make_interaction(763, 900, admin=True), did,
                                       {"ALPHA": [I["A"], I["B"], I["C"]]}, isolates=[I["D"]]))

        self.assertEqual(en.send.await_count, 1)
        self.assertEqual(de.send.await_count, 1)
        self.assertIn("Duro", en.send.await_args.args[0])
        self.assertIn("Duro", de.send.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
