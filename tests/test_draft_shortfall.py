"""To-do 34 (2026-12-20): Prüfung, ob nach einer Wahl noch alle folgenden Ränge ihre volle Anzahl bekommen können;
wenn nicht, doppelte Bestätigung ("Bist du sicher?" - "Wirklich?")."""
import asyncio
import itertools
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_territory import I, M  # noqa: E402

T1 = {t for t in M.territories if M.territories[t].tier == 1}


def brute(sizes, taken):
    """Vergleich: alle Kombinationen zusammenhängender Auswahlen mit T1 durchprobieren."""
    free = M.selectable - set(taken)
    sizes = [k for k in sizes if k > 0]
    if not sizes:
        return True
    k, rest = sizes[0], sizes[1:]
    return any(sub & T1 and brute(rest, set(taken) | sub) for sub in M._connected_subsets(free, k))


class CanFillTests(unittest.TestCase):
    def test_matches_brute_force(self):
        ids = sorted(M.selectable)
        for sizes in ([3, 2, 2], [2, 2, 2], [3, 3], [4, 2], [2, 2, 2, 2], [5, 2], [1, 1, 1, 1], [9], [2]):
            for n in range(0, 3):
                for taken in itertools.combinations(ids, n):
                    with self.subTest(sizes=sizes, taken=taken):
                        self.assertEqual(M.can_fill(sizes, set(taken)), brute(sizes, set(taken)))

    def test_example_and_budget(self):
        self.assertTrue(M.can_fill([3, 2, 2], set()))
        self.assertFalse(M.can_fill([2, 2], {I["A"], I["E"], I["F"]}))     # nur noch Duro als T1
        self.assertTrue(M.can_fill([], {I["A"]}))
        self.assertIsNone(M.can_fill([2, 2, 2, 2], set(), budget=0))       # zu groß -> unbekannt, keine Warnung


def setup_draft(gid, later=3):
    """later: Zahl im Slot von BRV - sie bestimmt die Reichweite nach dem Zug (reach_of ohne die Allianz am Zug).
    3 = Reichweite wie vorher (nur Fehlbestand), 2 = echte Werte (dann isoliert A,E,F ein Gebiet, Review R7)."""
    db.init()
    did = db.create_draft_sync(gid, "15", "202701212000", [(7, "ALP", 3), (11, "BRV", later), (12, "CRN", 2)])
    db.update_draft_sync(did, status="running")
    db.update_slot_sync(did, 7, status="active", deadline=time.time() + 3600)
    return did


def cog():
    return make_cog(
        map=M,
        image=AsyncMock(return_value=None),
        post=AsyncMock(),
        write_sheet=AsyncMock(),
        next_turn=AsyncMock(),
        _admin=AsyncMock(),
        _close_turn_message=AsyncMock(),
        link=MagicMock(return_value="https://territory.example"),
    )


def inter():
    i = MagicMock(locale="en-US", user=MagicMock(id=5, mention="<@5>"))
    i.followup.send = AsyncMock()
    i.response.edit_message = AsyncMock()
    return i


def names(*keys):
    return ", ".join(M.territories[I[k]].name for k in keys)


class FlowTests(unittest.TestCase):
    def preview(self, c, did, *keys):
        i = inter()

        async def run():
            await c.check_submission(i, did, 7, names(*keys))
            return i.followup.send.await_args.kwargs
        return asyncio.run(run())

    def test_warning_and_double_confirmation(self):
        did, c = setup_draft(71), cog()
        sent = self.preview(c, did, "A", "E", "F")               # danach nur noch Duro als T1 für zwei Allianzen
        view, embed = sent["view"], sent["embed"]
        self.assertTrue(view.short)
        self.assertIn("full number", embed.fields[0].name)
        self.assertEqual(view.confirm.label, "Confirm anyway")

        async def click(i):
            await view.confirm.callback(i)
        c.confirm = AsyncMock()
        i1, i2, i3 = inter(), inter(), inter()
        asyncio.run(click(i1))
        self.assertIn("Are you sure", i1.response.edit_message.await_args.kwargs["content"])
        asyncio.run(click(i2))
        self.assertIn("Really", i2.response.edit_message.await_args.kwargs["content"])
        c.confirm.assert_not_awaited()
        asyncio.run(click(i3))
        self.assertTrue(c.confirm.await_args.kwargs["short_ok"])

    def test_confirm_needs_the_double_ok(self):
        did, c = setup_draft(72), cog()
        picks = [I["A"], I["E"], I["F"]]
        with patch.object(draft, "_channel", return_value=None):
            lonely = [I["H"]]                                                    # Helvi verliert den letzten Nachbarn
            asyncio.run(c.confirm(inter(), did, 7, picks, lonely))               # ohne Rückfragen: abgelehnt
            self.assertEqual(db.draft_slots_sync(did)[0]["status"], "active")
            asyncio.run(c.confirm(inter(), did, 7, picks, lonely, short_ok=True))
        self.assertEqual(json.loads(db.draft_slots_sync(did)[0]["picks"]), picks)
        self.assertIn("full number", c._admin.await_args.args[1])

    def test_reach_after_the_pick_counts_only_later_alliances(self):
        did, c = setup_draft(74, later=2), cog()
        i = inter()
        asyncio.run(c.check_submission(i, did, 7, names("A", "E", "F")))
        sent = i.followup.send.await_args
        self.assertNotIn("view", sent.kwargs)                    # abgelehnt: Regel 4.2 für die 2er danach
        self.assertIn("isolated", sent.args[0])

    def test_no_warning_for_a_harmless_pick(self):
        did, c = setup_draft(73), cog()
        sent = self.preview(c, did, "D", "C", "G")
        self.assertFalse(sent["view"].short)
        self.assertEqual(sent["view"].confirm.label, "Confirm")


if __name__ == "__main__":
    unittest.main()
