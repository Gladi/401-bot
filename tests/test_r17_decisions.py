"""Entscheidungen des Nutzers zu Prüfrunde 17 (2026-12-25, R17-1a…6): Qoda-Neuwahl bei Fusion der Halter, Restore
gibt den Zug zurück (Restzeit), Restore eines Qoda-Halters nur in der Qoda-Phase, Revoke bis zur neuen Bestätigung,
Tausch-Vermerk in der Qoda History. Offline, erfundene Kürzel."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft, rename  # noqa: E402
from test_draft_amend_hardening import setup_running_draft  # noqa: E402
from test_paket4 import SPEC, by_tag, cog_for, snapshot  # noqa: E402
from test_territory import I  # noqa: E402


def setUpModule():
    draft.AUTO_HEALTH_ACTIONS = True


def user():
    return MagicMock(id=1, mention="<@1>")


class QodaReaskTests(unittest.TestCase):
    def test_holders_merge_in_the_qoda_phase_reasks_both(self):
        gid = 18101
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="pending",
                             qoda_force_at=time.time() + 3600)
        cog = cog_for()
        cog.qoda_history = AsyncMock(return_value=[])
        cog.ask_qoda = AsyncMock()
        cog._strip_card = AsyncMock()
        with patch.object(draft, "_channel", return_value=None):
            res = asyncio.run(cog.apply_merge(MagicMock(id=gid), did, keep_init_rank=1, drop_init_rank=2))
        self.assertEqual(res, "merged")
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["qoda_a"], d["a_choice"], d["qoda_b"], d["b_choice"]),
                         ("qoda", "ALP", "pending", "CRN", "pending"))
        cog.ask_qoda.assert_awaited_once()
        self.assertEqual(by_tag(did)["BRV"]["status"], "merged")


class RestoreTurnBackTests(unittest.TestCase):
    def test_restored_alliance_gets_the_turn_and_the_other_keeps_its_time(self):
        gid = 18201
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["H"]]), picked_at=2.0)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 3))              # CRN fällt weg
            db.update_slot_sync(did, 4, status="active", deadline=time.time() + 1000)   # DLT ist am Zug
            asyncio.run(cog.restore_slot(MagicMock(id=gid), "CRN", user()))
        s = by_tag(did)
        self.assertEqual((s["CRN"]["position"], s["CRN"]["status"]), (3, "waiting"))
        self.assertEqual((s["DLT"]["position"], s["DLT"]["status"]), (4, "waiting"))
        self.assertAlmostEqual(s["DLT"]["resume_left"], db.MIN_RESUME_LEFT, delta=30)   # R18-13: mind. 1 h
        cog.next_turn.assert_awaited()
        self.assertEqual(cog.say.await_args.args[1], "draft_restore_turn_back")
        # der nächste Zug geht an CRN (volle Zeit), danach DLT mit der Restzeit
        real = draft.DraftCog.next_turn.__get__(cog)
        cog.spawn_feasible = MagicMock()
        cog.check_remind = AsyncMock(return_value=None)
        asyncio.run(real(MagicMock(id=gid), did))
        s = by_tag(did)
        hours = asyncio.run(cog.turn_hours(db.get_draft_sync(did)))
        self.assertEqual(s["CRN"]["status"], "active")
        self.assertAlmostEqual(s["CRN"]["deadline"], time.time() + hours * 3600, delta=60)
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["E"]]), picked_at=time.time())
        asyncio.run(real(MagicMock(id=gid), did))
        s = by_tag(did)
        self.assertEqual(s["DLT"]["status"], "active")
        self.assertAlmostEqual(s["DLT"]["deadline"], time.time() + db.MIN_RESUME_LEFT, delta=60)   # R18-13
        self.assertIsNone(s["DLT"]["resume_left"])


class RestoreQodaClaimTests(unittest.TestCase):
    def test_lost_holder_gets_its_claim_back_in_the_qoda_phase(self):
        gid = 18301
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_draft_sync(did, status="qoda", qoda_a="ALP", qoda_b="BRV", a_choice="pending", b_choice="keep",
                             qoda_force_at=time.time() + 600)
        cog = cog_for()
        cog.schedule_qoda_reminders = AsyncMock()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 2))
            self.assertEqual(db.get_draft_sync(did)["b_choice"], "lost")
            asyncio.run(cog.restore_slot(MagicMock(id=gid), "BRV", user()))
        d = db.get_draft_sync(did)
        hours = asyncio.run(cog.turn_hours(d))
        self.assertEqual((d["status"], d["b_choice"]), ("qoda", "pending"))
        self.assertAlmostEqual(d["qoda_force_at"], time.time() + hours * 3600, delta=60)
        self.assertEqual(cog.say.await_args.args[1], "draft_qoda_restored")

    def test_after_the_qoda_phase_the_claim_stays_lost(self):
        gid = 18302
        did = setup_running_draft(gid, SPEC)
        snapshot(did)
        db.update_draft_sync(did, qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 1, status="active", qoda="A", deadline=time.time() + 3600)
        cog = cog_for()
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(cog.apply_dissolution(MagicMock(id=gid), did, 2))
            asyncio.run(cog.restore_slot(MagicMock(id=gid), "BRV", user()))
        self.assertEqual(db.get_draft_sync(did)["b_choice"], "lost")
        self.assertIn("stays lost", cog._admin.await_args.args[1])


class RevokeTests(unittest.TestCase):
    gid = 18401

    def setUp(self):
        db.init()
        with db._conn() as conn:
            conn.execute("DELETE FROM roe_revoked WHERE guild_id = ?", (self.gid,))
            conn.execute("DELETE FROM roe_confirmations WHERE guild_id = ?", (self.gid,))

    def test_revoke_lasts_until_a_new_confirmation(self):
        bot = MagicMock()
        bot.get_cog = MagicMock(return_value=None)
        rcog = rename.RenameCog(bot)
        rcog._admin_note = AsyncMock()
        rcog.ping_roles_check = AsyncMock()
        asyncio.run(rcog.revoke_eligibility(MagicMock(id=self.gid), "CRN", user()))
        self.assertEqual([r["tag"] for r in db.revoked_sync(self.gid)], ["CRN"])
        cog = cog_for()
        entries = [{"rank": r, "tag": t, "stfc_id": 9000 + r} for r, t in ((1, "ALP"), (2, "CRN"), (3, "DLT"))]
        out = asyncio.run(cog.without_revoked(MagicMock(id=self.gid), entries))
        self.assertEqual([(e["rank"], e["tag"]) for e in out], [(1, "ALP"), (2, "DLT")])
        self.assertIn("[CRN]", cog._admin.await_args.args[1])
        self.assertTrue(db.add_confirmation_sync(self.gid, "CRN", 5, "x", ""))
        self.assertEqual(db.revoked_sync(self.gid), [])
        self.assertEqual(len(asyncio.run(cog.without_revoked(MagicMock(id=self.gid), entries))), 3)


class HistoryNoteTests(unittest.TestCase):
    def test_swap_is_noted_in_plain_words(self):
        note = draft.qoda_sheet_note({"qoda_a": "ALP", "qoda_b": "BRV", "a_choice": "keep", "b_choice": "keep",
                                      "qoda_swapped": 2}, [])
        self.assertIn("A/B swapped 2x - missed turn", note)
        self.assertNotIn("G1", note)
        self.assertNotIn("swapped", draft.qoda_sheet_note({"qoda_a": "ALP", "qoda_b": "BRV", "a_choice": "keep",
                                                           "b_choice": "keep", "qoda_swapped": 0}, []))


if __name__ == "__main__":
    unittest.main()
