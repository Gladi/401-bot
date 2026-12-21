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


class _SimulatedCrash(BaseException):
    """Simulierter harter Prozessabbruch (SIGKILL/Neustart) an Schritt k im Fault-Injection-Harness."""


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


class AmendRulesAndShortfallTests(unittest.TestCase):
    def test_f1b_empty_done_slot_allowed_with_warning_including_qoda(self):
        """Nutzer 2026-12-21: eine Allianz darf alles abgeben - nur Warnung; bei Qoda A/B mit Hinweis auf Neustart."""
        did = setup_running_draft(701, [(1, "ALPHA", 5), (2, "BRAVO", 2), (3, "CHARLIE", 2)])
        db.update_slot_sync(
            did, 1, status="done", qoda="A",
            picks=json.dumps([I["Q"], I["G"], I["C"], I["B"], I["A"]]), picked_at=1.0,
        )
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active")
        slots = db.draft_slots_sync(did)
        base = {s["tag"]: json.loads(s["picks"]) for s in slots}
        cog = make_cog()
        guild = MagicMock(id=701)

        changed_a, errs_a, _ = draft.amend_check(M, dict(base, ALPHA=[]), slots, "15")
        self.assertEqual(errs_a, [])
        self.assertEqual(changed_a, {"ALPHA": []})
        warn_a = asyncio.run(cog.amend_warnings(guild, slots, changed_a))
        self.assertIn(draft.t("draft_amend_empty_qoda", tag="ALPHA"), warn_a)

        changed_b, errs_b, _ = draft.amend_check(M, dict(base, BRAVO=[]), slots, "15")
        self.assertEqual(errs_b, [])
        warn_b = asyncio.run(cog.amend_warnings(guild, slots, changed_b))
        self.assertIn(draft.t("draft_amend_empty", tag="BRAVO"), warn_b)
        self.assertNotIn(draft.t("draft_amend_empty_qoda", tag="BRAVO"), warn_b)

    def test_isolated_t1_needs_post_anyway_and_recheck(self):
        """Nutzer 2026-12-21: schließt eine Änderung ein T1 ein, Warnung + "Post anyway"; ändert sich die Lage nach
        der Vorschau so, dass ein neues T1 eingeschlossen wird, muss der Admin neu prüfen."""
        did = setup_running_draft(711, [(1, "ALPHA", 5), (11, "BRAVO", 2), (12, "CHARLIE", 2)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 11, status="active")
        db.update_slot_sync(did, 12, status="waiting")
        slots = db.draft_slots_sync(did)
        new = {"ALPHA": [I["A"], I["B"], I["C"]]}         # C belegt -> Duro (T1) hat keinen freien Nachbarn mehr
        self.assertEqual(draft.amend_isolates(M, slots, new), [I["D"]])
        self.assertEqual(draft.amend_isolates(M, slots, {"ALPHA": [I["A"]]}), [])

        cog = make_cog()
        url = M.encode_link([("ALPHA", 0, new["ALPHA"]), ("BRAVO", 10, []), ("CHARLIE", 11, [])], 401, "202701212000")
        inter = make_interaction(711, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter, url))
        embed = inter.followup.send.call_args.kwargs["embed"]
        view = inter.followup.send.call_args.kwargs["view"]
        self.assertEqual(view.go.label, "Post anyway")
        self.assertEqual(view.isolates, [I["D"]])
        self.assertTrue(any(f.name == draft.t("draft_isolates_title") for f in embed.fields))

        # Vorschau ohne Einschluss bestätigt, inzwischen schließt die Änderung aber ein T1 ein -> abgelehnt
        inter2 = make_interaction(711, 900, admin=True)
        asyncio.run(cog.post_amend(inter2, did, new, []))
        cog.post.assert_not_called()
        self.assertIn("Run /draft amend again", inter2.followup.send.call_args.args[0])
        self.assertEqual(db.pending_amends_sync(did), [])

        # bestätigt -> gepostet, Karte zeigt die Warnung (ohne Protokoll "bewusst bestätigt")
        inter3 = make_interaction(711, 900, admin=True)
        asyncio.run(cog.post_amend(inter3, did, new, view.isolates))
        cog.post.assert_called_once()
        card = cog.post.call_args.args[1]("en")[1]
        warn = next(f for f in card.fields if f.name == draft.t("draft_correct_warnings"))
        self.assertIn("Duro", warn.value)

    def test_affected_alliance_without_contact_is_warned(self):
        did = setup_running_draft(712, [(1, "ALPHA", 5), (2, "BRAVO", 5), (11, "CHARLIE", 2)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 11, status="active")
        cog = make_cog(contacts_map={"ALPHA": [101]})        # BRAVO hat niemanden, der zustimmen kann
        url = M.encode_link([("ALPHA", 0, [I["A"], I["B"]]), ("BRAVO", 1, [I["E"], I["F"], I["H"]]),
                             ("CHARLIE", 10, [])], 401, "202701212000")
        inter = make_interaction(712, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter, url))
        embed = inter.followup.send.call_args.kwargs["embed"]
        warn = next(f for f in embed.fields if f.name == draft.t("draft_correct_warnings"))
        self.assertIn(draft.t("draft_amend_no_contact", tag="BRAVO"), warn.value)
        self.assertNotIn("[ALPHA]", warn.value)

    def test_f2ab_shortfall_warning_in_preview_and_card_without_triple_confirm(self):
        did = setup_running_draft(702, [(1, "ALPHA", 5), (11, "BRAVO", 2), (12, "CHARLIE", 2)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 11, status="active")
        db.update_slot_sync(did, 12, status="waiting")

        cog = make_cog()
        # 1) Änderungs-Link, der 3 von 4 T1 belegt -> can_fill([2, 2]) kippt True -> False
        short_url = M.encode_link(
            [("ALPHA", 0, [I["A"], I["E"], I["F"], I["H"]]), ("BRAVO", 10, []), ("CHARLIE", 11, [])],
            401, "202701212000",
        )
        inter_prev = make_interaction(702, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter_prev, short_url))
        prev_embed = inter_prev.followup.send.call_args.kwargs["embed"]
        prev_view = inter_prev.followup.send.call_args.kwargs["view"]
        self.assertIsInstance(prev_view, draft.AmendView)
        self.assertEqual(len(prev_view.children), 1)  # keine dreifache Rückfrage
        self.assertTrue(any(f.name == draft.t("draft_short_title") for f in prev_embed.fields))

        # 2) Posten der Änderungskarte -> Karte enthält das Shortfall-Warnfeld für die Allianzen
        inter_post = make_interaction(702, 900, admin=True)
        asyncio.run(cog.post_amend(inter_post, did, {"ALPHA": [I["A"], I["E"], I["F"], I["H"]]}))
        build_fn = cog.post.call_args.args[1]
        _, card_embed = build_fn("en")
        self.assertTrue(any(f.name == draft.t("draft_short_title") for f in card_embed.fields))

        # 3) Harmlose Änderung ohne Unterdeckung ([A] -> [A, B], lässt [D, C] und [E, F, H] frei) -> KEIN Warnfeld
        did_ok = setup_running_draft(703, [(1, "ALPHA", 5), (11, "BRAVO", 2), (12, "CHARLIE", 2)])
        db.update_slot_sync(did_ok, 1, status="done", picks=json.dumps([I["A"]]), picked_at=1.0)
        db.update_slot_sync(did_ok, 11, status="active")
        db.update_slot_sync(did_ok, 12, status="waiting")
        ok_url = M.encode_link(
            [("ALPHA", 0, [I["A"], I["B"]]), ("BRAVO", 10, []), ("CHARLIE", 11, [])],
            401, "202701212000",
        )
        inter_ok = make_interaction(703, 900, admin=True)
        asyncio.run(cog.amend.callback(cog, inter_ok, ok_url))
        ok_embed = inter_ok.followup.send.call_args.kwargs["embed"]
        self.assertFalse(any(f.name == draft.t("draft_short_title") for f in ok_embed.fields))


class AmendRecoveryAndAtomicityTests(unittest.TestCase):
    def test_f3a_post_failure_and_none_immediately_cancel_amend(self):
        # Fall 1: self.post() wirft HTTPException
        did1 = setup_running_draft(711)
        db.update_slot_sync(did1, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did1, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did1, 3, status="active")
        cog1 = make_cog()
        cog1.post = AsyncMock(side_effect=discord.HTTPException(MagicMock(status=500, reason="err"), "500"))
        asyncio.run(cog1.post_amend(make_interaction(711, 900, admin=True), did1, {"ALPHA": [I["D"], I["C"], I["G"]]}))
        self.assertEqual(db.pending_amends_sync(did1), [])

        # Fall 2: self.post() liefert None
        did2 = setup_running_draft(712)
        db.update_slot_sync(did2, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did2, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did2, 3, status="active")
        cog2 = make_cog()
        cog2.post = AsyncMock(return_value=None)
        asyncio.run(cog2.post_amend(make_interaction(712, 900, admin=True), did2, {"ALPHA": [I["D"], I["C"], I["G"]]}))
        self.assertEqual(db.pending_amends_sync(did2), [])

        # Danach ist ein neuer /draft amend sofort wieder möglich
        cog2.post = AsyncMock(return_value=MagicMock(id=9112, jump_url="https://example.invalid/msg/9112"))
        asyncio.run(cog2.post_amend(make_interaction(712, 900, admin=True), did2, {"ALPHA": [I["D"], I["C"], I["G"]]}))
        self.assertEqual(len(db.pending_amends_sync(did2)), 1)
        self.assertEqual(db.pending_amends_sync(did2)[0]["message_id"], 9112)

    def test_f3a_restart_recovers_orphan_amend_without_message_id(self):
        did = setup_running_draft(713)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="active")
        aid = db.create_amend_sync(did, {"ALPHA": [I["D"], I["C"], I["G"]]}, ["ALPHA"], ["diff"], 900)
        self.assertIsNone(db.get_amend_sync(aid)["message_id"])

        cog = make_cog()
        cog.bot.guilds = [MagicMock(id=713)]
        asyncio.run(cog.recover_after_restart())
        self.assertEqual(db.get_amend_sync(aid)["status"], "cancelled")
        self.assertEqual(db.pending_amends_sync(did), [])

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
        self.assertEqual(db.pending_amends_sync(did1), [])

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

    def test_f4c_post_amend_rechecks_after_preview_window(self):
        did = setup_running_draft(724)
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        # Inzwischen hat CHARLIE [A, B] gewählt -> B ist nicht mehr frei!
        db.update_slot_sync(did, 3, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=3.0)
        cog = make_cog()
        asyncio.run(cog.post_amend(make_interaction(724, 900, admin=True), did, {"ALPHA": [I["D"], I["C"], I["B"]]}))
        self.assertEqual(db.pending_amends_sync(did), [])
        cog.post.assert_not_awaited()

    def test_f6abc_lifecycle_closes_pending_amends_and_removes_buttons(self):
        # Hilfsfunktion: Mock-Channel mit editierbarer Nachricht
        def make_channel_mock():
            msg_mock = MagicMock(edit=AsyncMock())
            ch = MagicMock()
            ch.get_partial_message = MagicMock(return_value=msg_mock)
            return ch, msg_mock

        # 1) finish() schließt pending Amend, entfernt Buttons, und /draft undo (reopen) belebt ihn NICHT wieder
        did1 = setup_running_draft(731)
        db.update_slot_sync(did1, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did1, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did1, 3, status="done", picks=json.dumps([I["A"], I["E"]]), picked_at=3.0)
        aid1 = db.create_amend_sync(did1, {"ALPHA": [I["D"], I["C"], I["G"]]}, ["ALPHA"], ["diff"], 900)
        db.update_amend_sync(aid1, message_id=7310)
        cog1 = make_cog()
        ch1, msg1 = make_channel_mock()
        with patch.object(draft, "_channel", return_value=ch1):
            asyncio.run(cog1.finish(MagicMock(id=731), did1))
        self.assertEqual(db.get_amend_sync(aid1)["status"], "cancelled")
        self.assertEqual(db.pending_amends_sync(did1), [])
        msg1.edit.assert_awaited_once()
        self.assertIsNone(msg1.edit.call_args.kwargs["view"])

        # Reopen via /draft undo + Klick auf alten Agree-Button darf NICHT mehr anwenden
        asyncio.run(cog1.undo.callback(cog1, make_interaction(731, 900, admin=True)))
        asyncio.run(cog1.amend_agree(make_interaction(731, 101), aid1))
        self.assertEqual(db.get_amend_sync(aid1)["status"], "cancelled")
        self.assertEqual(json.loads(db.draft_slots_sync(did1)[0]["picks"]), [I["D"], I["C"]])

        # 2) /draft undo während laufendem Draft schließt pending Amend -> kein Stale Consent für BRAVO!
        did2 = setup_running_draft(732)
        db.update_slot_sync(did2, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did2, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did2, 3, status="active")
        aid2 = db.create_amend_sync(
            did2,
            {"ALPHA": [I["D"], I["C"], I["G"]], "BRAVO": [I["H"], I["F"], I["E"]]},
            ["ALPHA", "BRAVO"],
            ["diff"],
            900,
        )
        db.update_amend_sync(aid2, message_id=7320)
        cog2 = make_cog()
        ch2, msg2 = make_channel_mock()
        with patch.object(draft, "_channel", return_value=ch2):
            asyncio.run(cog2.amend_agree(make_interaction(732, 202), aid2))  # BRAVO stimmt zu
            asyncio.run(cog2.undo.callback(cog2, make_interaction(732, 900, admin=True)))  # Undo nimmt BRAVO zurück
        self.assertEqual(db.get_amend_sync(aid2)["status"], "cancelled")
        self.assertIsNone(msg2.edit.call_args.kwargs["view"])
        # BRAVO wählt neu [A, B]; späterer Klick von ALPHA auf alten Button darf BRAVO NICHT überschreiben!
        db.update_slot_sync(did2, 2, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=10.0)
        asyncio.run(cog2.amend_agree(make_interaction(732, 101), aid2))
        self.assertEqual(json.loads(db.draft_slots_sync(did2)[1]["picks"]), [I["A"], I["B"]])

        # 3) /draft cancel schließt pending Amend und entfernt Buttons
        did3 = setup_running_draft(733)
        db.update_slot_sync(did3, 1, status="done", picks=json.dumps([I["D"], I["C"]]), picked_at=1.0)
        db.update_slot_sync(did3, 2, status="active")
        aid3 = db.create_amend_sync(did3, {"ALPHA": [I["D"], I["C"], I["G"]]}, ["ALPHA"], ["diff"], 900)
        db.update_amend_sync(aid3, message_id=7330)
        cog3 = make_cog()
        ch3, msg3 = make_channel_mock()
        with patch.object(draft, "_channel", return_value=ch3):
            asyncio.run(cog3.cancel.callback(cog3, make_interaction(733, 900, admin=True)))
        self.assertEqual(db.get_amend_sync(aid3)["status"], "cancelled")
        self.assertEqual(db.pending_amends_sync(did3), [])
        self.assertIsNone(msg3.edit.call_args.kwargs["view"])


class FaultInjectionHarnessTests(unittest.TestCase):
    """Teil C: Zeichnet einen vollständigen Durchlauf (post_amend -> amend_agree(ALPHA) -> amend_agree(BRAVO) ->
    _apply_amend) auf und bricht danach an jedem einzelnen DB-/Discord-Schritt k ab (simulierter Neustart)."""

    def _setup_swap_draft(self, gid: int):
        # Echter Gebietstausch: ALPHA=[A, E] nimmt F von BRAVO=[H, F] -> jede Teil-Übernahme erzeugt sofort Duplikat F!
        did = setup_running_draft(gid, [(1, "ALPHA", 5), (2, "BRAVO", 4), (3, "CHARLIE", 4)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["E"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["H"], I["F"]]), picked_at=2.0)
        db.update_slot_sync(did, 3, status="active")
        return did, {"ALPHA": [I["A"], I["E"], I["F"]], "BRAVO": [I["H"]]}

    async def _run_full_flow(self, gid: int, did: int, new: dict, fail_at=None, log_steps=None):
        cog = make_cog()
        cog._edit_amend = AsyncMock()
        step = [0]

        def wrap_async(name, orig):
            async def wrapped(*args, **kwargs):
                step[0] += 1
                if log_steps is not None:
                    log_steps.append(name)
                if fail_at is not None and step[0] == fail_at:
                    raise _SimulatedCrash(f"abort at step {step[0]} ({name})")
                return await orig(*args, **kwargs)
            return wrapped

        cog.post = wrap_async("discord.post", cog.post)
        cog._edit_amend = wrap_async("discord.edit_amend", cog._edit_amend)
        cog.write_sheet = wrap_async("sheet.write", cog.write_sheet)

        patches = [
            patch.object(db, "create_amend", side_effect=wrap_async("db.create_amend", db.create_amend)),
            patch.object(db, "update_amend", side_effect=wrap_async("db.update_amend", db.update_amend)),
            patch.object(db, "update_slot", side_effect=wrap_async("db.update_slot", db.update_slot)),
        ]
        if hasattr(db, "apply_amend"):
            patches.append(patch.object(db, "apply_amend", side_effect=wrap_async("db.apply_amend", db.apply_amend)))

        for p in patches:
            p.start()
        try:
            await cog.post_amend(make_interaction(gid, 900, admin=True), did, new)
            pending = await db.pending_amends(did)
            if not pending:
                return
            aid = pending[0]["id"]
            await cog.amend_agree(make_interaction(gid, 101), aid)
            await cog.amend_agree(make_interaction(gid, 202), aid)
        finally:
            for p in patches:
                p.stop()

    def test_every_step_abort_is_consistent_and_recoverable_without_sql(self):
        # 1) Einmal vollständig durchlaufen und alle DB-/Discord-Schritte zählen
        did0, new0 = self._setup_swap_draft(750)
        steps = []
        asyncio.run(self._run_full_flow(750, did0, new0, fail_at=None, log_steps=steps))
        self.assertGreaterEqual(len(steps), 5, f"Zu wenige aufgezeichnete Schritte: {steps}")
        self.assertEqual(db.pending_amends_sync(did0), [])
        assert_db_invariants(self, did0)

        # 2) Für jeden Schritt k = 1..len(steps) Abbruch simulieren, Neustart mit leerer self.map (=None) ausführen
        #    und Invariante (1) Konsistenz + Invariante (2) ohne SQL wiederherstellbar prüfen!
        for k, step_name in enumerate(steps, start=1):
            gid = 750 + k
            did, new = self._setup_swap_draft(gid)
            with self.subTest(step=k, op=step_name):
                try:
                    asyncio.run(self._run_full_flow(gid, did, new, fail_at=k))
                except _SimulatedCrash:
                    pass

                # Simulierter Bot-Neustart: neue Cog-Instanz (ohne Map im RAM), gleiche DB
                restarted = make_cog(with_map=False)
                restarted._edit_amend = AsyncMock()
                restarted.bot.guilds = [MagicMock(id=gid)]
                asyncio.run(restarted.recover_after_restart())

                # Invariante 1: Keine Doppel-Gebiete, kein offener Slot mit Gebieten
                assert_db_invariants(self, did)

                # Invariante 2: Ohne SQL wieder auflösbar!
                pending = db.pending_amends_sync(did)
                if not pending:
                    # Bereits abgeschlossen oder beim Neustart aufgeräumt -> neuer Amend oder sauber angewendet
                    slots = {s["tag"]: json.loads(s["picks"]) for s in db.draft_slots_sync(did)}
                    if slots["ALPHA"] != new["ALPHA"]:
                        # Noch Ausgangsstand -> ein neuer /draft amend muss sofort klappen (kein Deadlock!)
                        restarted.map = M
                        asyncio.run(restarted.post_amend(make_interaction(gid, 900, admin=True), did, new))
                        self.assertEqual(len(db.pending_amends_sync(did)), 1)
                else:
                    # Noch offen -> MUSS eine message_id besitzen (sonst kein Button -> Deadlock!)
                    self.assertEqual(len(pending), 1)
                    aid = pending[0]["id"]
                    self.assertIsNotNone(
                        pending[0]["message_id"],
                        f"Deadlock nach Abbruch an Schritt {k} ({step_name}): pending ohne message_id!",
                    )
                    # Weiterklicken der Betroffenen auf der neugestarteten Cog (inkl. Map-Reload) muss sauber zum Ende führen!
                    asyncio.run(restarted.amend_agree(make_interaction(gid, 101), aid))
                    if db.get_amend_sync(aid)["status"] == "pending":
                        asyncio.run(restarted.amend_agree(make_interaction(gid, 202), aid))
                    self.assertEqual(
                        db.get_amend_sync(aid)["status"], "applied",
                        f"Zombie nach Abbruch an Schritt {k} ({step_name}): agreed={db.get_amend_sync(aid)['agreed']}",
                    )
                    self.assertEqual(db.pending_amends_sync(did), [])
                    assert_db_invariants(self, did)


if __name__ == "__main__":
    unittest.main()
