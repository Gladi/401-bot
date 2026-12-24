"""Paket 2.5: Regel 4.2 mit Stufe 1 („1* or higher“) - ein freies T1 ohne freien Nachbarn ist ein Fehler, sofern noch
jemand mehr als 1 Gebiet wählt; Stufe aus den eingefrorenen Regelwerten des Drafts. Erfundene Karte aus
test_territory, erfundene Kürzel."""
import asyncio
import json
import unittest

import _testenv  # noqa: F401

from bot401 import db, suggest  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, setup_running_draft  # noqa: E402
from test_territory import I, M  # noqa: E402


class IsolatedStageTests(unittest.TestCase):
    def test_isolated_by_stage(self):
        taken = {I["A"], I["C"]}
        self.assertEqual(M.isolated(taken), {I["B"], I["G"], I["Q"]})
        self.assertEqual(M.isolated(taken, min_tier=3), {I["Q"]})              # T2 dürfen isoliert werden
        self.assertEqual(M.isolated(taken, min_tier=1), {I["B"], I["G"], I["Q"], I["D"]})   # + T1 ohne Nachbarn
        self.assertEqual(M.isolated(taken, reach=1, min_tier=1) & {I["D"]}, set())        # nur noch 1er-Wahlen

    def test_validate_stage1_rejects_lonely_t1(self):
        picks = [I["E"], I["F"]]                     # nimmt Helvis einzigen Nachbarn
        self.assertEqual(M.validate(picks, 2, set())[0], [])                     # Stufe 2: erlaubt (Warnung)
        errors = M.validate(picks, 2, set(), min_tier=1)[0]
        self.assertEqual([e.key for e in errors], ["terr_isolated_t1"])
        self.assertIn("Helvi", errors[0])
        self.assertEqual(M.validate(picks, 2, set(), reach=1, min_tier=1)[0], [])
        self.assertEqual(M.validate(picks, 2, set(), strict=False, min_tier=1)[0], [])   # keine andere Wahl
        self.assertEqual(M.stranded(set(), set(picks), min_tier=1), [I["H"]])

    def test_already_lonely_t1_does_not_count_again(self):
        taken = {I["F"]}                              # Helvi hat schon keinen freien Nachbarn
        self.assertEqual(M.validate([I["E"]], 1, taken, min_tier=1)[0], [])

    def test_max_possible_and_candidates_follow_stage(self):
        taken = {I["A"], I["B"], I["C"], I["G"], I["Q"]}   # frei: D, E, F, H (+ Tola)
        self.assertEqual(M.max_possible(2, taken), 2)
        self.assertEqual(M.max_possible(2, taken, min_tier=1), 1)                # jede 2er-Wahl isoliert ein T1
        found = suggest.candidates(M, 2, taken, min_tier=1)
        self.assertEqual(found, [])
        self.assertTrue(suggest.candidates(M, 2, taken))
        # Review R12 H1 (Z40): volle Zahl nur mit 4.2-Verstoß -> Vorschlag mit Warnung statt keiner (wie unavoidable)
        self.assertIn(sorted(suggest.suggest(M, "community", 2, taken, min_tier=1)),
                      [sorted(x) for x in suggest.candidates(M, 2, taken)])

    def test_message_is_translated(self):
        msg = M.validate([I["E"], I["F"]], 2, set(), min_tier=1)[0][0]
        self.assertIn("Helvi", msg.tr("de"))
        self.assertNotEqual(msg.tr("de"), str(msg))


class DraftValuesTests(unittest.TestCase):
    def test_frozen_values_win_and_defaults_fill_gaps(self):
        did = setup_running_draft(9301)
        rid = db.create_ranking_sync(9301, "15", 2_000_000_000.0, None, None, 1)
        db.update_ranking_sync(rid, rule_values=json.dumps({"min_tier": 1, "bands": [[1, 2, 3], [3, 3, 1]]}))
        db.update_draft_sync(did, ranking_id=rid)
        cog = make_cog()
        values = asyncio.run(cog.draft_values(db.get_draft_sync(did)))
        self.assertEqual((values["min_tier"], values["bands"]), (1, [[1, 2, 3], [3, 3, 1]]))
        plain = asyncio.run(cog.draft_values({"guild_id": 9301, "ranking_id": None}))
        self.assertEqual(plain["min_tier"], 2)

    def test_correction_uses_bands_and_stage(self):
        slots = [{"rank": 1, "tag": "ALP", "status": "done", "picks": json.dumps([I["A"]]), "qoda": None},
                 {"rank": 2, "tag": "BRV", "status": "done", "picks": json.dumps([I["D"]]), "qoda": None}]
        entries = {"ALP": [I["A"]], "BRV": [I["D"], I["C"]]}
        _new, errors, _hints = draft.correction(M, entries, slots, "15",
                                                values={"bands": [[1, 1, 3], [2, 2, 1]], "min_tier": 2})
        self.assertTrue(any("BRV" in e and "rank 2" in e for e in errors))
        _new, errors, hints = draft.correction(M, {"ALP": [I["A"]], "BRV": [I["E"], I["F"]]}, slots, "15",
                                               values={"bands": [[1, 2, 3]], "min_tier": 1})
        self.assertEqual(errors, [])
        self.assertTrue(any("Helvi" in h for h in hints))


if __name__ == "__main__":
    unittest.main()
