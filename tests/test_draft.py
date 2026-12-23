"""Gebietswahl: Zugreihenfolge mit Qoda, Rollen nach Regel 3, Datenbank inkl. Rangtausch (offline)."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402


def slots(*specs):
    return [{"rank": r, "tag": tag, "status": st, "picks": json.dumps(p), "qoda": None} for r, tag, st, p in specs]



def no_discussion(channel):
    """_channel-Ersatz: ein Kanal für alles außer den Diskussionskanälen (die zählen eigene Tests)."""
    return lambda guild, config, key: None if key.startswith("territory_discuss") else channel

class OrderTests(unittest.TestCase):
    def test_reach_is_the_largest_count_still_to_pick(self):
        s = [{"rank": 1, "count": 5, "status": "done"}, {"rank": 2, "count": 3, "status": "active"},
             {"rank": 3, "count": 2, "status": "waiting"}, {"rank": 4, "count": 4, "status": "skipped"}]
        self.assertEqual(draft.reach_of(s), 3)
        self.assertEqual(draft.reach_of(s[:1]), 0)
        top = max(s, key=lambda x: x["count"] if x["status"] in ("active", "waiting") else -1)
        self.assertLessEqual(draft.reach_of(s, top["rank"]), draft.reach_of(s))

    def test_qoda_first_then_rank(self):
        d = {"qoda_a": "CRN", "qoda_b": "DLT", "a_choice": "keep", "b_choice": "keep"}
        s = slots((1, "ALP", "waiting", []), (2, "BRV", "waiting", []), (3, "CRN", "waiting", []),
                  (4, "DLT", "waiting", []))
        self.assertEqual(draft.next_slot(d, s)["tag"], "CRN")
        self.assertEqual((draft.qoda_role(d, "CRN"), draft.qoda_role(d, "DLT"), draft.qoda_role(d, "ALP")),
                         ("A", "B", None))
        s[2]["status"] = "done"
        self.assertEqual(draft.next_slot(d, s)["tag"], "DLT")
        s[3]["status"] = "done"
        self.assertEqual(draft.next_slot(d, s)["tag"], "ALP")

    def test_one_passes(self):
        d = {"qoda_a": "CRN", "qoda_b": "DLT", "a_choice": "pass", "b_choice": "keep"}
        s = slots((1, "ALP", "waiting", []), (3, "CRN", "waiting", []), (4, "DLT", "waiting", []))
        self.assertEqual(draft.next_slot(d, s)["tag"], "DLT")           # B wählt allein zuerst
        self.assertIsNone(draft.qoda_role(d, "DLT"))                    # 3.5 entfällt (3.4.4)
        d["b_choice"] = "pass"
        self.assertEqual(draft.next_slot(d, s)["tag"], "ALP")

    def test_taken_and_dates(self):
        s = slots((1, "ALP", "done", ["1", "2"]), (2, "BRV", "active", []), (3, "CRN", "done", ["3"]))
        self.assertEqual(draft.taken_by(s), {"1", "2", "3"})
        self.assertEqual(draft.taken_by(s, except_rank=1), {"3"})


class StartPlanTests(unittest.TestCase):
    NOW = draft.dt.datetime(2026, 12, 12, 21, 0, tzinfo=draft.dt.timezone.utc)

    def plan(self, season_start, draft_start=""):
        return draft.start_plan(season_start, draft_start, 10, self.NOW)

    def test_fixed_hours_and_rule_day(self):
        p = self.plan("2026-12-24", "14.12.2026")
        self.assertEqual(p["when"], "202612242000")                     # Saisonbeginn 20:00 UTC
        self.assertEqual(p["begin_at"], draft.at_hour(draft.dt.date(2026, 12, 14), 12).timestamp())
        self.assertEqual(p["rule_day"], p["begin_at"])                   # 10 Tage vorher, 12:00 UTC
        self.assertFalse(p["early"])

    def test_early_needs_confirmation(self):
        self.assertTrue(self.plan("2026-12-24")["early"])                # sofort am 12.12. = 2 Tage zu früh
        self.assertTrue(self.plan("2026-12-24", "2026-12-13")["early"])
        self.assertFalse(self.plan("2026-12-24", "2026-12-20")["early"])
        self.assertFalse(self.plan("2026-12-20")["early"])               # Regeltag ist heute -> nicht zu früh
        self.assertIsNone(self.plan("2026-12-20")["begin_at"])

    def test_wrong_input(self):
        for args, reason in ((("2026-12-24 20:00",), "date"), (("24/12/2026",), "date"),
                             (("2026-12-24", "2026-12-12"), "past"),     # heute 12:00 ist schon vorbei
                             (("2026-12-24", "2026-12-24"), "late"), (("2026-12-24", "2026-12-30"), "late")):
            with self.assertRaises(ValueError) as ctx:
                self.plan(*args)
            self.assertEqual(str(ctx.exception), reason, args)


class QodaHistoryTests(unittest.TestCase):
    def test_sheet_plus_running_decision(self):
        history = [("13", "ZEST", "QRK", ["QRK"])]
        d = {"season": "14", "status": "running", "qoda_a": "CRN", "qoda_b": "DLT", "a_choice": "keep",
             "b_choice": "missed"}
        lines = draft.qoda_history_lines(history, d)
        self.assertEqual(len(lines), 2)
        self.assertIn("**[ZEST]**", lines[0])
        self.assertIn("[QRK] (passed)", lines[0])
        self.assertIn("Season 14", lines[1])
        self.assertIn("[DLT] (passed)", lines[1])

    def test_open_cancelled_or_already_in_sheet(self):
        history = [("14", "CRN", "DLT", [])]
        base = {"season": "15", "status": "qoda", "qoda_a": "ECH", "qoda_b": "FOX", "a_choice": "keep",
                "b_choice": "pending"}
        self.assertEqual(len(draft.qoda_history_lines(history, base)), 1)            # B hat noch nicht geantwortet
        done = dict(base, b_choice="pass", status="cancelled")
        self.assertEqual(len(draft.qoda_history_lines(history, done)), 1)            # abgebrochen zählt nicht
        dup = dict(base, season="14", b_choice="keep", status="done")
        self.assertEqual(len(draft.qoda_history_lines(history, dup)), 1)             # steht schon im Sheet
        self.assertEqual(draft.qoda_history_lines([], None), [])


class CorrectionTests(unittest.TestCase):
    def test_give_to_last_rank(self):
        from test_territory import M, I
        s = slots((1, "ALP", "done", [I["A"], I["B"], I["C"]]), (18, "BRV", "done", [I["D"]]))
        # ALP gibt Corva ab, damit Rang 18 sein zweites Gebiet bekommt
        new, errors, hints = draft.correction(M, {"ALP": [I["A"], I["B"]], "BRV": [I["D"], I["C"]], "IBEX": []},
                                              s, "14")
        self.assertEqual(errors, [])
        self.assertEqual(draft.changes(M, s, new), ["[ALP] −Corva", "[BRV] +Corva"])
        self.assertTrue(any("claimable by nobody" in h and "Gamma" in h for h in hints), hints)
        self.assertEqual(draft.changes(M, s, {"ALP": [I["C"], I["B"], I["A"]], "BRV": [I["D"]]}), [])

    def test_rules_still_apply(self):
        from test_territory import M, I
        s = slots((1, "ALP", "done", [I["A"], I["B"]]), (18, "BRV", "done", [I["D"], I["C"]]))
        errors = draft.correction(M, {"ALP": [I["A"], I["C"]], "BRV": [I["D"], I["B"]]}, s, "14")[1]   # Tausch
        self.assertTrue(any("[ALP]" in e and "connected" in e for e in errors), errors)
        errors = draft.correction(M, {"ALP": [I["A"]], "BRV": [I["D"], I["C"], I["B"]]}, s, "14")[1]
        self.assertTrue(any("rank 18 allows at most 2" in e for e in errors), errors)
        errors = draft.correction(M, {"ALP": [I["B"]], "BRV": [I["D"], I["C"]]}, s, "14")[1]
        self.assertTrue(any("[ALP]" in e and "Tier 1" in e for e in errors), errors)

    def test_errors(self):
        from test_territory import M, I
        s = slots((1, "ALP", "done", [I["A"]]), (2, "BRV", "done", [I["D"]]))
        errors = draft.correction(M, {"ALP": [I["A"], I["T"]], "XYZ": [I["E"]]}, s, "14")[1]
        self.assertTrue(any("XYZ is not part of Season 14" in e for e in errors), errors)
        self.assertTrue(any("Missing in the map: [BRV]" in e for e in errors), errors)
        self.assertTrue(any("tutorial zone" in e for e in errors), errors)
        errors = draft.correction(M, {"ALP": [I["A"]], "BRV": [I["A"], I["D"]]}, s, "14")[1]
        self.assertTrue(any("more than one alliance" in e for e in errors), errors)


class DbTests(unittest.TestCase):
    def test_draft_and_swap(self):
        db.init()
        did = db.create_draft_sync(9, "14", "202701051600", [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)], "CRN", None)
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["a_choice"], d["b_choice"]), ("qoda", "pending", "none"))
        self.assertEqual(db.current_draft_sync(9)["id"], did)
        db.update_slot_sync(did, 1, misses=1)
        db.swap_slots_sync(did, 1, 2)
        s = db.draft_slots_sync(did)
        self.assertEqual([(x["rank"], x["tag"], x["count"], x["misses"]) for x in s[:2]],
                         [(1, "BRV", 5, 0), (2, "ALP", 5, 1)])          # Anzahl bleibt am Rang
        self.assertTrue(db.update_draft_sync(did, only_if={"status": "qoda", "a_choice": "pending"}, a_choice="keep"))
        self.assertFalse(db.update_draft_sync(did, only_if={"status": "qoda", "a_choice": "pending"},
                                              a_choice="pass"))     # zweiter Klick ändert nichts mehr
        self.assertEqual(db.get_draft_sync(did)["a_choice"], "keep")
        db.update_draft_sync(did, status="done")
        self.assertIsNone(db.current_draft_sync(9))

    def test_scheduled_draft(self):
        db.init()
        did = db.create_draft_sync(8, "14", "202612242000", [(1, "ALP", 5)], "ALP", None, begin_at=1000.0)
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["begin_at"], d["a_choice"]), ("scheduled", 1000.0, "pending"))
        self.assertEqual(db.current_draft_sync(8)["id"], did)            # blockiert einen zweiten Start
        self.assertNotIn(did, [x["id"] for x in db.due_drafts_sync(999.0)])
        self.assertIn(did, [x["id"] for x in db.due_drafts_sync(1000.0)])
        self.assertNotIn(did, [x["id"] for x in db.running_drafts_sync()])
        self.assertTrue(db.update_draft_sync(did, only_if={"status": "scheduled"}, status="qoda"))
        self.assertFalse(db.update_draft_sync(did, only_if={"status": "scheduled"}, status="qoda"))  # nur einmal
        self.assertNotIn(did, [x["id"] for x in db.due_drafts_sync(2000.0)])


class ReminderTests(unittest.TestCase):
    """Admins 2026-12-12: Zugbeginn nur Territory-Person (sonst Admiral), nach 8 h Erinnerung an alle drei."""

    def cog(self, groups):
        return make_cog(
            contact_groups=AsyncMock(side_effect=lambda guild, tag: groups[tag]),
            bot=MagicMock(),
        )

    def test_first_ping_and_reminder_ping(self):
        c = self.cog({"ALP": ([1], [2], [3]), "BRV": ([], [4], [5]), "CRN": ([], [], [6]), "DLT": ([], [], [])})
        run = asyncio.run
        self.assertEqual(run(c.first_ping(None, "ALP")), [1])          # nur Territory-Person
        self.assertEqual(run(c.first_ping(None, "BRV")), [4])          # ohne sie nur der Admiral
        self.assertEqual(run(c.first_ping(None, "CRN")), [6])          # ohne beide der Vize
        self.assertEqual(run(c.first_ping(None, "DLT")), [])
        self.assertEqual(run(c.contacts(None, "ALP")), [1, 2, 3])      # Erinnerung: alle drei
        self.assertEqual(run(c.contacts(None, "BRV")), [4, 5])

    def test_turn_reminder_once(self):
        db.init()
        did = db.create_draft_sync(7, "14", "202612242000", [(1, "ALP", 5), (2, "BRV", 5)])
        now = time.time()
        db.update_slot_sync(did, 1, status="active", deadline=now + 8 * 3600, remind_at=now - 1, turn_message_id=55)
        c = self.cog({"ALP": ([1], [2], [3])})
        channel = MagicMock()
        channel.send = AsyncMock()
        channel.get_partial_message = MagicMock(return_value=MagicMock(jump_url="https://discord.com/x/55"))
        guild = MagicMock(id=7)
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(channel)):
            slot = db.draft_slots_sync(did)[0]
            asyncio.run(c.remind_turn(guild, db.get_draft_sync(did), slot))
            asyncio.run(c.remind_turn(guild, db.get_draft_sync(did), slot))     # zweiter Takt: nichts mehr
        self.assertEqual(channel.send.await_count, 1)
        text = channel.send.await_args.args[0]
        self.assertTrue(all(f"<@{u}>" in text for u in (1, 2, 3)), text)
        self.assertIn("https://discord.com/x/55", text)
        self.assertIsNone(db.draft_slots_sync(did)[0]["remind_at"])

    def test_no_reminder_after_deadline_or_pick(self):
        db.init()
        did = db.create_draft_sync(7, "14", "202612242000", [(1, "ALP", 5)])
        now = time.time()
        db.update_slot_sync(did, 1, status="done", deadline=None, remind_at=now - 1)
        c = self.cog({"ALP": ([1], [2], [3])})
        channel = MagicMock()
        channel.send = AsyncMock()
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(channel)):
            asyncio.run(c.remind_turn(MagicMock(id=7), db.get_draft_sync(did), db.draft_slots_sync(did)[0]))
            db.update_slot_sync(did, 1, status="active", deadline=now - 5, remind_at=now - 1)   # Frist schon vorbei
            asyncio.run(c.remind_turn(MagicMock(id=7), db.get_draft_sync(did), db.draft_slots_sync(did)[0]))
        channel.send.assert_not_awaited()

    def test_qoda_reminder_only_open_side(self):
        db.init()
        did = db.create_draft_sync(6, "14", "202612242000", [(1, "ALP", 5), (2, "BRV", 5)], "ALP", "BRV")
        db.update_draft_sync(did, a_choice="keep", qoda_message_id=77, qoda_remind_at=time.time() - 1)
        self.assertIn(did, [d["id"] for d in db.qoda_reminders_due_sync(time.time())])
        c = self.cog({"ALP": ([1], [2], [3]), "BRV": ([4], [5], [6])})
        channel = MagicMock()
        channel.send = AsyncMock()
        channel.get_partial_message = MagicMock(return_value=MagicMock(jump_url="https://discord.com/q/77"))
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(channel)):
            asyncio.run(c.remind_qoda(MagicMock(id=6), db.get_draft_sync(did)))
            asyncio.run(c.remind_qoda(MagicMock(id=6), db.get_draft_sync(did)))       # nur einmal
        self.assertEqual(channel.send.await_count, 1)
        text = channel.send.await_args.args[0]
        self.assertIn("[BRV]", text)
        self.assertNotIn("[ALP]", text)
        self.assertTrue(all(f"<@{u}>" in text for u in (4, 5, 6)) and "<@1>" not in text, text)
        self.assertNotIn(did, [d["id"] for d in db.qoda_reminders_due_sync(time.time())])


class NoPickTests(unittest.TestCase):
    """Gemini R25 + Nutzer 2026-12-13: ohne freies T1 werden alle restlichen Allianzen übersprungen; /draft undo
    (auch nach dem Ende) macht dort weiter, der Reihe nach ab dem zurückgenommenen Rang."""

    def cog(self, possible=0):
        c = make_cog(
            map=MagicMock(),
            hours=MagicMock(return_value=16),
            remind_at=MagicMock(return_value=None),
            check_remind=AsyncMock(return_value=None),
            post_turn=AsyncMock(),
            write_sheet=AsyncMock(),
            _admin=AsyncMock(),
            finish=AsyncMock(),
        )
        c.map.max_possible = MagicMock(return_value=possible)
        return c

    def channel(self):
        ch = MagicMock()
        ch.send = AsyncMock()
        ch.get_partial_message = MagicMock(return_value=MagicMock(edit=AsyncMock()))
        return ch

    def test_no_free_t1_skips_all_remaining_and_finishes(self):
        db.init()
        did = db.create_draft_sync(5, "14", "202612242000", [(16, "VQN", 2), (17, "WRP", 2), (18, "DZG", 2)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 16, status="done", picks=json.dumps(["10"]), picked_at=1.0)
        c, ch = self.cog(0), self.channel()
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(ch)):
            asyncio.run(c.next_turn(MagicMock(id=5), did))
        s = {x["rank"]: x["status"] for x in db.draft_slots_sync(did)}
        self.assertEqual(s, {16: "done", 17: draft.NO_T1, 18: draft.NO_T1})
        self.assertEqual(ch.send.await_count, 2)                      # je Allianz ein Hinweis
        c.post_turn.assert_not_awaited()
        c.finish.assert_awaited_once()

    def test_last_rank_with_one_choice_is_assigned_without_turn(self):
        """To-do 38: letzte Allianz, genau eine gültige Auswahl -> direkt zugeteilt, kein Ping, keine Frist."""
        db.init()
        did = db.create_draft_sync(54, "14", "202612242000", [(17, "VQN", 2), (18, "DZG", 2)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 17, status="done", picks=json.dumps(["10", "11"]), picked_at=1.0)
        c, ch = self.cog(1), self.channel()
        c.post, c.image, c.link = AsyncMock(), AsyncMock(return_value=None), MagicMock(return_value="x")
        c.map.names = MagicMock(return_value="Qeyma")
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(ch)), \
                unittest.mock.patch.object(c.map, "max_possible", return_value=2), \
                unittest.mock.patch.object(draft.suggest, "candidates", return_value=[frozenset({"30", "31"})]):
            asyncio.run(c.next_turn(MagicMock(id=54), did))
        s = {x["rank"]: (x["status"], x["picks"], x["picked_by"], x["deadline"]) for x in db.draft_slots_sync(did)}
        self.assertEqual(s[18], ("done", '["30", "31"]', None, None))
        c.post_turn.assert_not_awaited()
        c.post.assert_awaited_once()
        self.assertIn("only one valid selection", c._admin.await_args.args[1])
        c.finish.assert_awaited_once()

    def test_last_rank_with_one_reduced_choice_gets_a_normal_turn(self):
        """Paket 8.1: automatisch nur mit voller Zahl - ist nur weniger möglich, gibt es eine normale Zugkarte."""
        db.init()
        did = db.create_draft_sync(57, "14", "202612242000", [(17, "VQN", 2), (18, "DZG", 2)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 17, status="done", picks=json.dumps(["10", "11"]), picked_at=1.0)
        c, ch = self.cog(1), self.channel()
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(ch)), \
                unittest.mock.patch.object(c.map, "max_possible", return_value=1), \
                unittest.mock.patch.object(draft.suggest, "candidates", return_value=[frozenset({"30"})]):
            asyncio.run(c.next_turn(MagicMock(id=57), did))
        slot = next(x for x in db.draft_slots_sync(did) if x["rank"] == 18)
        self.assertEqual((slot["status"], slot["count"]), ("active", 1))
        c.post_turn.assert_awaited_once()

    def test_one_choice_but_others_still_waiting_gets_a_normal_turn(self):
        db.init()
        did = db.create_draft_sync(55, "14", "202612242000", [(16, "NOX", 2), (17, "VQN", 2), (18, "DZG", 2)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 16, status="done", picks=json.dumps(["10"]), picked_at=1.0)
        for options in ([frozenset({"30"})], [frozenset({"30"}), frozenset({"31"})]):
            c = self.cog(1)
            with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(self.channel())), \
                    unittest.mock.patch.object(draft.suggest, "candidates", return_value=options):
                asyncio.run(c.next_turn(MagicMock(id=55), did))
            c.post_turn.assert_awaited_once()                         # Rang 17: 18 wartet noch -> normaler Zug
            db.update_slot_sync(did, 17, status="done", picks=json.dumps(["20"]), picked_at=2.0)
            if len(options) == 1:
                db.update_slot_sync(did, 17, status="waiting", picks="[]", picked_at=None)
        c = self.cog(1)                                               # letzter Rang mit zwei Möglichkeiten: Zug
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(self.channel())), \
                unittest.mock.patch.object(draft.suggest, "candidates",
                                           return_value=[frozenset({"30"}), frozenset({"31"})]):
            asyncio.run(c.next_turn(MagicMock(id=55), did))
        c.post_turn.assert_awaited_once()
        self.assertEqual(db.draft_slots_sync(did)[-1]["status"], "active")

    def undo(self, c, did, ch, gid):
        inter = MagicMock(guild_id=gid, guild=MagicMock(id=gid), user=MagicMock(mention="<@1>"))
        inter.response.send_message = AsyncMock()
        inter.response.is_done = MagicMock(return_value=False)
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(ch)):
            asyncio.run(draft.DraftCog.undo.callback(c, inter))
        return inter

    def test_undo_after_end_reopens_and_continues_by_rank(self):
        db.init()
        did = db.create_draft_sync(51, "14", "202612242000",
                                   [(15, "NOX", 2), (16, "VQN", 2), (17, "WRP", 2), (18, "DZG", 2)])
        db.update_slot_sync(did, 15, status="done", picks=json.dumps(["10", "20"]), picked_at=1.0)
        db.update_slot_sync(did, 16, status="done", picks=json.dumps(["50"]), picked_at=2.0, count=1)
        db.update_slot_sync(did, 17, status=draft.NO_T1)
        db.update_slot_sync(did, 18, status="skipped")                 # von Hand übersprungen: bleibt so
        db.update_draft_sync(did, status="done", finished_at=3.0, final_message_id=99)
        c, ch = self.cog(2), self.channel()
        self.undo(c, did, ch, 51)
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["final_message_id"]), ("running", None))
        s = {x["rank"]: (x["status"], x["count"], x["picks"]) for x in db.draft_slots_sync(did)}
        self.assertEqual(s[15][0], "done")
        self.assertEqual(s[16], ("active", 2, "[]"))                   # zurückgenommen: ist wieder dran
        self.assertEqual(s[17][:2], ("waiting", 2))                    # danach der Reihe nach
        self.assertEqual(s[18][0], "skipped")
        ch.get_partial_message.assert_called_with(99)                  # alter Ergebnis-Post: nicht mehr gültig
        self.assertIn("open again", ch.send.await_args_list[0].args[0])

    def test_undo_refused_after_correction(self):
        db.init()
        did = db.create_draft_sync(52, "14", "202612242000", [(1, "ALP", 5)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps(["10"]), picked_at=1.0)
        db.update_draft_sync(did, status="done", finished_at=3.0, corrected_at=4.0)
        inter = self.undo(self.cog(2), did, self.channel(), 52)
        self.assertIn("/draft correct", inter.response.send_message.await_args.args[0])
        self.assertEqual(db.get_draft_sync(did)["status"], "done")

    def test_second_finish_writes_qoda_history_once(self):
        db.init()
        did = db.create_draft_sync(53, "14", "202612242000", [(1, "ALP", 5)], "ALP", None)
        db.update_draft_sync(did, status="running", a_choice="keep")
        c = make_cog(post_final=AsyncMock(), refresh_qoda_history=AsyncMock(), write_sheet=AsyncMock(),
                     _admin=AsyncMock())
        sheet = MagicMock(queue=AsyncMock())
        with unittest.mock.patch.object(draft.DraftCog, "sheet", new_callable=unittest.mock.PropertyMock,
                                        return_value=sheet):
            asyncio.run(c.finish(MagicMock(id=53), did))
            db.update_draft_sync(did, status="running")                # /draft undo
            asyncio.run(c.finish(MagicMock(id=53), did))
        self.assertEqual(sheet.queue.await_count, 1)
        self.assertEqual(c.post_final.await_count, 2)


class LinkSubmitTests(unittest.TestCase):
    """Nutzer 2026-12-13: ein territory.lol-Link, in dem alle anderen Gebiete anders verteilt sind - es zählt nur die
    eigene Allianz, geprüft gegen den echten Stand."""

    def setUp(self):
        from test_territory import I, M
        self.I, self.M = I, M
        self.c = make_cog(map=M)
        self.taken = {I["A"], I["B"]}                                  # echt: ALP hat A + B

    def link(self, entries):
        return self.M.encode_link([(tag, n, [self.I[k] for k in keys]) for n, (tag, keys) in enumerate(entries)])

    def test_only_own_alliance_counts(self):
        url = self.link([("ALP", "DH"), ("BRV", "EF"), ("CRN", "C")])  # ALP/CRN anders als in Wirklichkeit
        picks, problems = self.c.parse(url, "BRV", self.taken)
        self.assertEqual((sorted(picks), problems), (sorted([self.I["E"], self.I["F"]]), []))
        errors, _ = self.M.validate(picks, 2, self.taken)
        self.assertEqual(errors, [])

    def test_own_pick_taken_in_reality_is_rejected(self):
        url = self.link([("BRV", "AE")])                               # A gehört in Wirklichkeit ALP
        picks, problems = self.c.parse(url, "BRV", self.taken)
        errors, _ = self.M.validate(picks, 2, self.taken)
        self.assertTrue(any("Already taken" in e for e in errors), errors)

    def test_unnamed_link_with_several_changes_is_refused(self):
        url = self.link([("XYZ", "EF"), ("QRS", "DH")])                # eigene Allianz nicht zu erkennen
        picks, problems = self.c.parse(url, "BRV", self.taken)
        self.assertEqual(picks, [])
        self.assertIn("[BRV]", problems[0])


class FixesDec13Tests(unittest.TestCase):
    """Gemini R25/R26 (Nutzer 2026-12-13 "mach alles"): KØRN = KORN, Überspringen einer Qoda-Allianz, Verlängern in
    der Pause, Start-Absturz, zu lange Antworten."""

    def inter(self, gid):
        i = MagicMock(guild_id=gid, guild=MagicMock(id=gid), user=MagicMock(mention="<@1>"))
        i.response.send_message = AsyncMock()
        i.response.is_done = MagicMock(return_value=False)
        return i

    def channel(self):
        ch = MagicMock()
        ch.send = AsyncMock()
        ch.get_partial_message = MagicMock(return_value=MagicMock(edit=AsyncMock()))
        return ch

    def test_borg_matches_in_link_and_correction(self):
        from test_territory import I, M
        self.assertEqual(draft.tt._key("KØRN"), draft.tt._key("KORN"))
        self.assertEqual(draft.tt._key("ŁÓDŹ"), "lodz")
        self.assertNotEqual(draft.tt._key("KØRN"), draft.tt._key("KRN"))
        c = make_cog(map=M)
        url = M.encode_link([("ZEST", 0, [I["E"], I["F"]]), ("KORN", 1, [I["D"], I["C"]])])
        picks, problems = c.parse(url, "KØRN", set())
        self.assertEqual((sorted(picks), problems), (sorted([I["C"], I["D"]]), []))
        slots = [{"rank": 1, "tag": "KØRN", "status": "done", "picks": json.dumps([I["A"], I["B"]]), "qoda": None}]
        new, errors, _ = draft.correction(M, {"KORN": [I["A"]]}, slots, "14")
        self.assertEqual((new, errors), ({"KØRN": [I["A"]]}, []))

    def test_skip_qoda_holder_frees_the_other(self):
        db.init()
        did = db.create_draft_sync(61, "14", "202612242000", [(2, "VXN", 5), (3, "ZA", 5)], "VXN", "ZA")
        db.update_draft_sync(did, status="running", a_choice="keep", b_choice="keep")
        db.update_slot_sync(did, 2, status="active", qoda="A", deadline=time.time() + 3600)
        c = make_cog(next_turn=AsyncMock(), write_sheet=AsyncMock(), _admin=AsyncMock(),
                     refresh_qoda_history=AsyncMock())
        with unittest.mock.patch.object(draft, "_channel", side_effect=no_discussion(self.channel())):
            asyncio.run(draft.DraftCog.skip.callback(c, self.inter(61)))
        d = db.get_draft_sync(did)
        self.assertEqual(d["a_choice"], "skipped")
        self.assertEqual(draft.holders(d), ["ZA"])
        self.assertIsNone(draft.qoda_role(d, "ZA"))                      # ZA wählt ohne Regel 3.5
        c.refresh_qoda_history.assert_awaited_once()
        self.assertEqual(draft.qoda_rows([], d)[0][3], ["VXN"])          # Historie: VXN hat Qoda nicht genommen

    def test_extend_refused_while_paused(self):
        db.init()
        did = db.create_draft_sync(62, "14", "202612242000", [(1, "ALP", 5)])
        deadline = time.time() + 3600
        db.update_slot_sync(did, 1, status="active", deadline=deadline)
        db.update_draft_sync(did, status="paused", paused_left=3600)
        c = make_cog()
        inter = self.inter(62)
        asyncio.run(draft.DraftCog.extend.callback(c, inter, 5))
        self.assertIn("not running", inter.response.send_message.await_args.args[0])
        self.assertEqual(db.draft_slots_sync(did)[0]["deadline"], deadline)

    def test_long_problem_list_fits_discord(self):
        from test_territory import M
        db.init()
        did = db.create_draft_sync(63, "14", "202612242000", [(1, "ALP", 5)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        c = make_cog(map=M)
        inter = MagicMock()
        inter.followup.send = AsyncMock()
        asyncio.run(c.check_submission(inter, did, 1, ",".join(["ab"] * 666)))
        self.assertLessEqual(len(inter.followup.send.await_args.args[0]), 2000)

    def test_crashed_launch_fails_after_restart_running_one_untouched(self):
        db.init()
        crashed = db.create_draft_sync(64, "14", "202612242000", [(1, "ALP", 5)], launching=True)
        busy = db.create_draft_sync(65, "14", "202612242000", [(1, "ALP", 5)], launching=True)
        self.assertEqual(db.current_draft_sync(64)["status"], "launching")      # blockiert einen zweiten Start
        c = make_cog(launching={busy}, map=MagicMock(), next_turn=AsyncMock(), _admin=AsyncMock(),
                     bot=MagicMock(guilds=[MagicMock(id=64), MagicMock(id=65)]))
        asyncio.run(c.recover_after_restart())
        self.assertEqual(db.get_draft_sync(crashed)["status"], "failed")
        self.assertEqual(db.get_draft_sync(busy)["status"], "launching")
        self.assertIn("could not start", c._admin.await_args.args[1])

    def test_running_without_turn_gets_its_turn_after_restart(self):
        db.init()
        did = db.create_draft_sync(66, "14", "202612242000", [(1, "ALP", 5)])
        c = make_cog(map=MagicMock(), next_turn=AsyncMock(), _admin=AsyncMock(),
                     bot=MagicMock(guilds=[MagicMock(id=66)]))
        asyncio.run(c.recover_after_restart())
        c.next_turn.assert_awaited_once()
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600)
        c.next_turn.reset_mock()
        asyncio.run(c.recover_after_restart())
        c.next_turn.assert_not_awaited()

    def test_kickoff_sets_status_only_at_the_end(self):
        db.init()
        did = db.create_draft_sync(67, "14", "202612242000", [(1, "ALP", 5)], "ALP", None, launching=True)
        c = make_cog(write_sheet=AsyncMock(), post_ranking=AsyncMock(), refresh_qoda_history=AsyncMock(),
                     _admin=AsyncMock())
        seen = []

        async def ask(*_a):
            seen.append(db.get_draft_sync(did)["status"])
        c.ask_qoda = ask
        with unittest.mock.patch.object(draft.db, "get_config", AsyncMock(return_value={})):
            asyncio.run(c.kickoff(MagicMock(id=67), did, []))
        self.assertEqual((seen, db.get_draft_sync(did)["status"]), (["launching"], "qoda"))

    def test_cancel_waits_for_a_running_start(self):
        db.init()
        did = db.create_draft_sync(68, "14", "202612242000", [(1, "ALP", 5)], launching=True)
        c = make_cog(launching={did}, _admin=AsyncMock())
        inter = self.inter(68)
        asyncio.run(draft.DraftCog.cancel.callback(c, inter))
        self.assertIn("starting", inter.response.send_message.await_args.args[0])
        self.assertEqual(db.get_draft_sync(did)["status"], "launching")
        c.launching = set()                                                 # Rest eines Absturzes: abbrechen geht
        asyncio.run(draft.DraftCog.cancel.callback(c, self.inter(68)))
        self.assertEqual(db.get_draft_sync(did)["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()


class DiscussionTests(unittest.TestCase):
    """Nutzer 2026-12-20: jeder Beitrag im Draft-Kanal bekommt einen kurzen Hinweis mit Link in beiden
    Diskussionskanälen - in deren Sprache, ohne Pings, ohne Buttons und Bild."""

    def setUp(self):
        db.init()
        self.main, self.en, self.de = MagicMock(id=1), MagicMock(id=2), MagicMock(id=3)
        self.main.send = AsyncMock(return_value=MagicMock(jump_url="https://discord.com/channels/5/1/99"))
        self.en.send, self.de.send = AsyncMock(), AsyncMock()
        self.cog = make_cog()
        self.map = {"territory": self.main, "territory_discuss_en": self.en, "territory_discuss_de": self.de}
        self.patch = unittest.mock.patch.object(draft, "_channel", side_effect=lambda g, c, key: self.map.get(key))

    def test_text_notice_in_both_languages_without_pings(self):
        with self.patch:
            asyncio.run(self.cog.say(MagicMock(id=5), "draft_reminder", notify=[7], ping="<@7>", tag="ABC",
                                     when="w", rel="r", link="L"))
        main, en, de = self.main.send.await_args, self.en.send.await_args, self.de.send.await_args
        self.assertIn("Reminder [ABC]", main.args[0])
        self.assertEqual([u.id for u in main.kwargs["allowed_mentions"].users], [7])
        self.assertIn("Reminder [ABC]", en.args[0])
        self.assertIn("Erinnerung [ABC]", de.args[0])
        for call in (en, de):
            self.assertIn("https://discord.com/channels/5/1/99", call.args[0])
            self.assertEqual(call.kwargs["allowed_mentions"].to_dict()["parse"], [])
            self.assertFalse(call.kwargs["allowed_mentions"].users)

    def test_card_stays_in_draft_channel_notice_is_short(self):
        import io
        import discord

        def build(lang):
            return "<@7>", discord.Embed(title=draft.tl(lang, "draft_turn_title", tag="ABC", rank=3),
                                         description="first line\nsecond line")

        image = discord.File(io.BytesIO(b"png"), filename="map.png")
        view = discord.ui.View.__new__(discord.ui.View)
        with self.patch:
            msg = asyncio.run(self.cog.post(MagicMock(id=5), build, image=image, view=view, ping=[7]))
        self.assertIs(msg, self.main.send.return_value)
        main = self.main.send.await_args.kwargs
        self.assertIs(main["view"], view)
        self.assertIs(main["file"], image)
        de = self.de.send.await_args
        self.assertIn("ihr seid dran", de.args[0])
        self.assertIn("first line", de.args[0])
        self.assertNotIn("second line", de.args[0])
        self.assertNotIn("<@7>", de.args[0])
        self.assertEqual(set(de.kwargs), {"allowed_mentions"})          # kein Bild, keine Buttons

    def test_notice_failure_does_not_stop_the_draft(self):
        self.de.send.side_effect = RuntimeError("missing access")
        with self.patch, self.assertLogs("bot401.draft", level="ERROR"):
            msg = asyncio.run(self.cog.say(MagicMock(id=5), "draft_paused", user="U"))
        self.assertIsNotNone(msg)
        self.main.send.assert_awaited_once()
        self.en.send.assert_awaited_once()

    def test_no_discussion_channels_configured(self):
        self.map = {"territory": self.main}
        with self.patch:
            asyncio.run(self.cog.say(MagicMock(id=5), "draft_paused", user="U"))
        self.main.send.assert_awaited_once()
        self.en.send.assert_not_awaited()
        self.de.send.assert_not_awaited()

    def test_reset_clears_only_the_draft_channel_and_qoda(self):
        self.cog.clear_channel = AsyncMock(return_value=0)
        qoda = MagicMock(id=4, mention="#qoda")
        self.main.mention = "#draft"
        self.map["qoda"] = qoda
        with self.patch:
            asyncio.run(self.cog.reset_channels(MagicMock(id=5), {}))
        cleared = [call.args[0] for call in self.cog.clear_channel.await_args_list]
        self.assertIn(self.main, cleared)
        self.assertNotIn(self.en, cleared)
        self.assertNotIn(self.de, cleared)
