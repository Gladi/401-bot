"""To-do 31 (2026-12-20): /draft amend - einvernehmliche Änderung bestätigter Wahlen während des Drafts, gültig erst,
wenn jede betroffene Allianz per Button zugestimmt hat."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_territory import I, M  # noqa: E402


def setup_draft(gid):
    db.init()
    did = db.create_draft_sync(gid, "15", "202701212000", [(1, "ALP", 5), (2, "BRV", 4), (3, "CRN", 4)])
    db.update_draft_sync(did, status="running")
    db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
    db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
    db.update_slot_sync(did, 3, status="active")
    return did


def entries(did, **change):
    out = {s["tag"]: json.loads(s["picks"]) for s in db.draft_slots_sync(did)}
    out.update(change)
    return out


class CheckTests(unittest.TestCase):
    def test_only_confirmed_picks_change(self):
        did = setup_draft(61)
        slots = db.draft_slots_sync(did)
        new, errors, _ = draft.amend_check(M, entries(did, ALP=[I["D"], I["C"], I["G"]]), slots, "15")
        self.assertEqual((new, errors), ({"ALP": [I["D"], I["C"], I["G"]]}, []))
        _, errors, _ = draft.amend_check(M, entries(did, CRN=[I["A"]]), slots, "15")
        self.assertTrue(any("[CRN] has not picked yet" in e for e in errors))
        _, errors, _ = draft.amend_check(M, entries(did, ALP=[I["D"], I["C"], I["F"]]), slots, "15")
        self.assertTrue(errors)                                              # doppelt vergeben
        new, errors, _ = draft.amend_check(M, entries(did), slots, "15")
        self.assertEqual((new, errors), ({}, []))                            # nichts geändert


class FlowTests(unittest.TestCase):
    def cog(self):
        return make_cog(
            map=M,
            contacts=AsyncMock(side_effect=lambda guild, tag: {"ALP": [100], "BRV": [200]}.get(tag, [])),
            post=AsyncMock(return_value=MagicMock(id=555, jump_url="https://discord.example/555")),
            image=AsyncMock(return_value=None),
            _admin=AsyncMock(),
            write_sheet=AsyncMock(),
        )

    @staticmethod
    def inter(user_id, gid):
        i = MagicMock(guild=MagicMock(id=gid), guild_id=gid, user=MagicMock(id=user_id, mention=f"<@{user_id}>"),
                      locale="en-US")
        i.response.defer, i.response.send_message, i.followup.send = AsyncMock(), AsyncMock(), AsyncMock()
        return i

    def post(self, c, did, gid, new):
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(c.post_amend(self.inter(1, gid), did, new))
        return db.pending_amends_sync(did)[0]

    def test_applies_after_every_affected_alliance_agreed(self):
        did, c = setup_draft(62), self.cog()
        new = {"ALP": [I["D"]], "BRV": [I["H"], I["F"], I["E"]]}             # ALP gibt Corva ab, BRV nimmt Nujord
        amend = self.post(c, did, 62, new)
        self.assertEqual(json.loads(amend["affected"]), ["ALP", "BRV"])
        self.assertEqual(c.post.await_args.kwargs["ping"], [100, 200])
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(c.amend_agree(self.inter(999, 62), amend["id"]))     # gehört zu keiner Allianz
            asyncio.run(c.amend_agree(self.inter(100, 62), amend["id"]))
            asyncio.run(c.amend_agree(self.inter(100, 62), amend["id"]))     # zweimal: schon zugestimmt
            self.assertEqual(json.loads(db.draft_slots_sync(did)[0]["picks"]), [I["D"], I["C"]])   # noch nicht
            asyncio.run(c.amend_agree(self.inter(200, 62), amend["id"]))
        picks = {s["tag"]: json.loads(s["picks"]) for s in db.draft_slots_sync(did)}
        self.assertEqual(picks["ALP"], [I["D"]])
        self.assertEqual(picks["BRV"], [I["H"], I["F"], I["E"]])
        self.assertEqual(db.get_amend_sync(amend["id"])["status"], "applied")
        c.write_sheet.assert_awaited_once()
        self.assertIn("applied", c._admin.await_args.args[1])

    def test_not_applied_when_the_draft_changed_meanwhile(self):
        did, c = setup_draft(63), self.cog()
        amend = self.post(c, did, 63, {"ALP": [I["D"], I["C"], I["G"]]})
        db.update_slot_sync(did, 2, picks=json.dumps([I["H"], I["F"]]))
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["G"], I["Q"]]), picked_at=3.0)   # Gamma weg
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(c.amend_agree(self.inter(100, 63), amend["id"]))
        self.assertEqual(db.get_amend_sync(amend["id"])["status"], "failed")
        self.assertEqual(json.loads(db.draft_slots_sync(did)[0]["picks"]), [I["D"], I["C"]])
        c.write_sheet.assert_not_awaited()

    def test_only_admins_cancel_and_one_change_at_a_time(self):
        did, c = setup_draft(64), self.cog()
        amend = self.post(c, did, 64, {"ALP": [I["D"], I["C"], I["G"]]})
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(c.post_amend(self.inter(1, 64), did, {"ALP": [I["D"]]}))       # zweite: abgelehnt
            self.assertEqual(len(db.pending_amends_sync(did)), 1)
            with patch.object(draft, "is_admin", return_value=False):
                asyncio.run(c.amend_cancel(self.inter(100, 64), amend["id"]))
            self.assertEqual(db.get_amend_sync(amend["id"])["status"], "pending")
            with patch.object(draft, "is_admin", return_value=True):
                asyncio.run(c.amend_cancel(self.inter(1, 64), amend["id"]))
            self.assertEqual(db.get_amend_sync(amend["id"])["status"], "cancelled")
            asyncio.run(c.amend_agree(self.inter(100, 64), amend["id"]))               # zu spät: nichts passiert
        self.assertEqual(json.loads(db.draft_slots_sync(did)[0]["picks"]), [I["D"], I["C"]])


if __name__ == "__main__":
    unittest.main()
