"""Absicherung von /draft amend (Runde 41): atomare Übernahme, Sperren, Lebenszyklus, Fülltest und
Fault-Injection-Harness — rein offline, ausschließlich mit erfundenen Allianz-Kürzeln (ALPHA, BRAVO, CHARLIE, DELTA)."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_territory import I, M  # noqa: E402


def make_interaction(gid: int, uid: int, admin: bool = False):
    inter = MagicMock()
    inter.guild_id = gid
    inter.guild = MagicMock(id=gid)
    user = MagicMock(id=uid, mention=f"<@{uid}>")
    user.guild_permissions = MagicMock(administrator=admin, manage_roles=admin)
    user.roles = []
    inter.user = user
    inter.locale = "en-US"
    inter.response = MagicMock(
        defer=AsyncMock(),
        send_message=AsyncMock(),
        edit_message=AsyncMock(),
        is_done=MagicMock(return_value=False),
    )
    inter.followup = MagicMock(send=AsyncMock())
    return inter


def make_cog(with_map: bool = True, contacts_map=None):
    bot = MagicMock()
    bot.guilds = []
    bot.get_cog = MagicMock(return_value=None)
    cog = draft.DraftCog(bot)
    cog.map = M if with_map else None
    cog.load_map = AsyncMock(side_effect=lambda refresh=False: setattr(cog, "map", M) or M)
    cog.post = AsyncMock(return_value=MagicMock(id=9001, jump_url="https://example.invalid/msg/9001"))
    cog.post_final = AsyncMock(return_value=MagicMock(id=9002, jump_url="https://example.invalid/msg/9002"))
    cog._admin = AsyncMock()
    cog.write_sheet = AsyncMock()
    cog.image = AsyncMock(return_value=MagicMock())
    cog.next_turn = AsyncMock()
    cog._close_turn_message = AsyncMock()
    cog._mark_reopened = AsyncMock()
    cog.say = AsyncMock()
    cmap = contacts_map or {"ALPHA": [101], "BRAVO": [202], "CHARLIE": [303], "DELTA": [404]}
    cog.contacts = AsyncMock(side_effect=lambda _g, tag: list(cmap.get(tag, [])))
    return cog


def setup_running_draft(gid: int, slots_spec=None):
    db.init()
    spec = slots_spec or [(1, "ALPHA", 5), (2, "BRAVO", 4), (3, "CHARLIE", 4)]
    did = db.create_draft_sync(gid, "15", "202701212000", spec)
    db.update_draft_sync(did, status="running")
    return did


def assert_db_invariants(testcase: unittest.TestCase, did: int):
    """Prüft harte DB-Invarianten: keine doppelten Gebiete, kein offener Slot mit Gebieten."""
    slots = db.draft_slots_sync(did)
    seen = {}
    for s in slots:
        picks = json.loads(s["picks"])
        if s["status"] != "done":
            testcase.assertEqual(picks, [], f"Nicht-done Slot {s['tag']} ({s['status']}) hat picks={picks}")
        else:
            for tid in picks:
                testcase.assertNotIn(tid, seen, f"Gebiet {tid} doppelt vergeben an {seen.get(tid)} und {s['tag']}")
                seen[tid] = s["tag"]


class AmendRecoveryAndAtomicityTests(unittest.TestCase):
    def test_f3b_restart_without_map_reloads_and_never_creates_zombie(self):
        did = setup_running_draft(714)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active")
        aid = db.create_amend_sync(
            did,
            {"ALPHA": [I["D"], I["C"], I["G"]], "BRAVO": [I["H"], I["F"], I["E"]]},
            ["ALPHA", "BRAVO"],
            ["diff"],
            900,
        )
        db.update_amend_sync(aid, message_id=7140, agreed=json.dumps({"ALPHA": 101}))

        # Fall 1: Karte lässt sich vorübergehend nicht laden -> agreed darf NICHT geschrieben werden
        cog_fail = make_cog(with_map=False)
        cog_fail.load_map = AsyncMock(return_value=None)
        asyncio.run(cog_fail.amend_agree(make_interaction(714, 202), aid))
        self.assertEqual(db.get_amend_sync(aid)["status"], "pending")
        self.assertEqual(json.loads(db.get_amend_sync(aid)["agreed"]), {"ALPHA": 101})

        # Fall 2: Neustart mit fehlender Karte, load_map() lädt sie nach -> Übernahme klappt im ersten Klick
        cog_ok = make_cog(with_map=False)
        cog_ok._edit_amend = AsyncMock()
        asyncio.run(cog_ok.amend_agree(make_interaction(714, 202), aid))
        self.assertEqual(db.get_amend_sync(aid)["status"], "applied")
        self.assertEqual(json.loads(db.draft_slots_sync(did)[0]["picks"]), [I["D"], I["C"], I["G"]])
        self.assertEqual(json.loads(db.draft_slots_sync(did)[1]["picks"]), [I["H"], I["F"], I["E"]])
        assert_db_invariants(self, did)

    def test_f3c_apply_amend_is_atomic_rollback_on_stale_slot(self):
        did = setup_running_draft(715)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["E"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="waiting", picks="[]")  # Slot 2 ist NICHT done!
        aid = db.create_amend_sync(
            did,
            {"ALPHA": [I["A"], I["E"], I["F"]], "BRAVO": [I["H"]]},
            ["ALPHA", "BRAVO"],
            ["diff"],
            900,
        )
        ok = db.apply_amend_sync(aid, did, {"ALPHA": 101, "BRAVO": 202}, {1: [I["A"], I["E"], I["F"]], 2: [I["H"]]})
        self.assertFalse(ok)
        # Rollback: weder draft_amends noch Slot 1 wurden geändert
        self.assertEqual(db.get_amend_sync(aid)["status"], "pending")
        self.assertEqual(json.loads(db.get_amend_sync(aid)["agreed"]), {})
        self.assertEqual(json.loads(db.draft_slots_sync(did)[0]["picks"]), [I["A"], I["E"]])
        assert_db_invariants(self, did)


class AmendConcurrencyAndLifecycleTests(unittest.TestCase):
    def test_f4a_cancel_and_agree_are_serialized(self):
        did = setup_running_draft(721)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="active")
        aid = db.create_amend_sync(did, {"ALPHA": [I["D"], I["C"], I["G"]]}, ["ALPHA"], ["diff"], 900)
        db.update_amend_sync(aid, message_id=7210)
        cog = make_cog()
        cog._edit_amend = AsyncMock()

        async def run():
            with patch.object(draft, "is_admin", return_value=True):
                await asyncio.gather(
                    cog.amend_agree(make_interaction(721, 101), aid),
                    cog.amend_cancel(make_interaction(721, 900, admin=True), aid),
                )

        asyncio.run(run())
        status = db.get_amend_sync(aid)["status"]
        self.assertIn(status, ("applied", "cancelled"))
        # _edit_amend wurde genau einmal aufgerufen — und mit exakt dem finalen DB-Status
        edit_states = [call.args[3] for call in cog._edit_amend.call_args_list]
        self.assertEqual(edit_states, [status])
        assert_db_invariants(self, did)

    def test_f4b_undo_serialized_with_amend_and_confirm(self):
        # 1) undo vs. amend_agree: niemals status='waiting' mit gefüllten picks
        did1 = setup_running_draft(722)
        db.update_slot_sync(did1, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did1, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did1, 3, status="active")
        aid = db.create_amend_sync(
            did1,
            {"ALPHA": [I["D"], I["C"], I["G"]], "BRAVO": [I["H"], I["F"], I["E"]]},
            ["ALPHA", "BRAVO"],
            ["diff"],
            900,
        )
        db.update_amend_sync(aid, message_id=7220, agreed=json.dumps({"ALPHA": 101}))
        cog1 = make_cog()
        cog1._edit_amend = AsyncMock()

        async def run_undo_vs_amend():
            await asyncio.gather(
                cog1.amend_agree(make_interaction(722, 202), aid),
                cog1.undo.callback(cog1, make_interaction(722, 900, admin=True)),
            )

        asyncio.run(run_undo_vs_amend())
        assert_db_invariants(self, did1)

        # 2) undo vs. confirm: wenn confirm zuerst durchläuft, nimmt undo genau diesen bestätigten Slot sauber zurück
        #    (keine zurückgesetzten picks auf einem done-Slot, keine nicht-leeren picks auf einem waiting-Slot)
        did2 = setup_running_draft(723)
        db.update_slot_sync(did2, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did2, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did2, 3, status="active", count=3)
        cog2 = make_cog()

        async def run_undo_vs_confirm():
            await asyncio.gather(
                cog2.confirm(make_interaction(723, 303), did2, 3, [I["B"], I["A"], I["E"]], short_ok=True),
                cog2.undo.callback(cog2, make_interaction(723, 900, admin=True)),
            )

        asyncio.run(run_undo_vs_confirm())
        assert_db_invariants(self, did2)


if __name__ == "__main__":
    unittest.main()
