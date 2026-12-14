"""Rohstoffe je Gebiet, Vorschläge (community/isogenite), Namensblöcke im Kartenbild - mit erfundener Karte."""
import json
import unittest

import _testenv  # noqa: F401

from bot401 import suggest, territory as tt  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_territory import EDGES, IDS, NAMES  # noqa: E402

ORE, GAS = "84292608", "1779416627"
# Gebiet -> Rohstoffe seines Systems (Geode zählt nie)
RES = {"A": [tt.ISOGENITE_IDS[1], ORE], "B": [tt.ISOGENITE_IDS[2]], "C": [tt.ISOGENITE_IDS[3]], "E": [tt.ISOGENITE_IDS[1]],
       "F": [GAS], "G": [tt.ISOGENITE_IDS[2]], "Q": [tt.GEODE, tt.ISOGENITE_IDS[3]]}
MATERIALS = [{"id": int(r), "grade": g, "resource_id": f"Resource_TC_Resource_Raw_R{g}", "text": f"{g}⇴ RAW ISOGENITE",
              "path": f"assets/9200{g}.png"} for g, r in tt.ISOGENITE_IDS.items()] + [
    {"id": int(ORE), "grade": 3, "resource_id": "Resource_G3_Ore_Raw", "text": "3★ Raw Ore", "path": "assets/8.png"},
    {"id": int(GAS), "grade": 3, "resource_id": "Resource_G3_Hydrocarbon_Raw", "text": "3★ Raw Gas", "path": "assets/9.png"}]


def make_map():
    nb = {k: [] for k in NAMES}
    for a, b in EDGES:
        nb[a].append(IDS[b])
        nb[b].append(IDS[a])
    static = {"territories": {IDS[k]: {"name": n, "tier": tier, "neighbors": nb[k], "node_ids": [1000 + i]}
                              for i, (k, (n, tier)) in enumerate(NAMES.items())}}
    systems = {str(1000 + i): {"resource": [int(r) for r in RES.get(k, [])]} for i, k in enumerate(NAMES)}
    coords = {"territories": [{"id": int(IDS[k]), "points": f"{i*170} 0 {i*170+160} 0 {i*170+160} 160 {i*170} 160"}
                              for i, k in enumerate(NAMES)], "warp_paths": [], "systems": []}
    return tt.TerritoryMap(static, coords, "T", systems, MATERIALS)


M = make_map()
I = {k: IDS[k] for k in IDS}


class ResourceTests(unittest.TestCase):
    def test_resources_per_territory(self):
        self.assertEqual(M.resources[I["A"]], [tt.ISOGENITE_IDS[1], ORE])       # Isogenit zuerst
        self.assertEqual(M.resources[I["Q"]], [tt.ISOGENITE_IDS[3]])            # ohne Geode
        self.assertEqual(M.iso[I["C"]], {3})
        self.assertEqual(M.iso[I["F"]], set())
        self.assertEqual(suggest.iso_value(M, [I["A"], I["B"], I["E"]]), (2, 0, 1, 2))

    def test_more_grade_3_beats_higher_sum(self):
        """Nutzer 2026-12-13: bei gleicher Abdeckung erst mehr 3⇴, dann 2⇴, dann 1⇴ - nicht die Summe."""
        from types import SimpleNamespace
        m = SimpleNamespace(iso={"a": {3}, "b": {3}, "c": {2}, "d": {2}, "e": {2}, "f": {1}, "g": set()})
        x, y = suggest.iso_value(m, "abcfg"), suggest.iso_value(m, "acdef")      # 3+3+2+1+0 gegen 3+2+2+2+1
        self.assertGreater(x, y)
        self.assertGreater(suggest.iso_value(m, "cf"), suggest.iso_value(m, "aa"))    # zwei Stufen vor einer


class SuggestTests(unittest.TestCase):
    def test_isogenite_best_value(self):
        taken = set()
        pick = suggest.suggest(M, "isogenite", 3, taken)
        self.assertIsNotNone(pick)
        self.assertEqual(M.validate(pick, 3, taken)[0], [])
        best = max(suggest.iso_value(M, s) for s in suggest.candidates(M, 3, taken))
        self.assertEqual(suggest.iso_value(M, pick), best)

    def test_isogenite_unavoidable_rule_4_2(self):
        taken = {I["D"], I["E"], I["F"], I["G"], I["Q"], I["H"]}               # frei nur A1 - B2 - C3
        self.assertEqual(suggest.suggest(M, "isogenite", 2, taken), [I["B"], I["A"]])

    def test_community_avoids_lonely_t1(self):
        taken = set()
        pick = suggest.suggest(M, "community", 2, taken, later=[2, 2])
        self.assertEqual(M.validate(pick, 2, taken)[0], [])
        if any(not M.lonely_t1(taken, set(s)) for s in suggest.candidates(M, 2, taken)):
            self.assertEqual(M.lonely_t1(taken, set(pick)), [])

    def test_none_possible(self):
        self.assertIsNone(suggest.suggest(M, "community", 2, M.selectable - {I["B"]}))

    def test_upcoming_order(self):
        d = {"qoda_a": "CRN", "qoda_b": "DLT", "a_choice": "keep", "b_choice": "keep"}
        s = [{"rank": r, "tag": tag, "status": "waiting", "picks": "[]", "qoda": None}
             for r, tag in ((1, "ALP"), (2, "BRV"), (3, "CRN"), (12, "DLT"))]
        self.assertEqual(draft.upcoming(d, s, 3), [2, 5, 5])                    # DLT (Rang 12) zuerst, dann 1, 2


class LayoutTests(unittest.TestCase):
    def test_block_and_spot(self):
        w, h, _text, placed = tt._block(60, 30, [tt.ISOGENITE_IDS[1], ORE, GAS], 0)
        self.assertEqual(len(placed), 3)
        self.assertGreater(h, 30)
        square = ((0, 0), (200, 0), (200, 200), (0, 200))
        score, (x, y) = tt._free_spot(square, w, h, [], [])
        self.assertTrue(0 < x < 200 and 0 < y < 200)
        self.assertIsNone(tt._free_spot(((0, 0), (20, 0), (20, 20), (0, 20)), w, h, [], []))   # zu klein

    def test_render_with_resources_without_icons(self):
        M.compute_layouts()
        self.assertIn(I["A"], M.layouts["resources"])
        png = M.render({I["A"]: ("ALP", 0)}, title="test", resources=True)
        self.assertTrue(png.startswith(b"\x89PNG"))
        json.dumps(M.layouts)                                                   # speicherbar


if __name__ == "__main__":
    unittest.main()
