"""Gebietswahl: Namen, Links, Regeln (zusammenhängend, T1, Regel 4.2, Qoda), mögliche Anzahl - mit erfundener Karte."""
import unittest

import _testenv  # noqa: F401

from bot401 import territory as tt  # noqa: E402

#   A1(T1) - B2(T2) - C3(T3) - D1(T1)
#     |                  |
#   E1(T1) - F2(T2) - H1(T1)    G2(T2) - Q(T4, Qoda-ID)
EDGES = [("A", "B"), ("B", "C"), ("C", "D"), ("A", "E"), ("E", "F"), ("F", "H"), ("C", "G"), ("G", "Q")]
NAMES = {"A": ("Tier 1_ Zone 1 - Framtid", 1), "B": ("Tier 2_Zone 1 - Bimasa", 2), "C": ("Tier 3_Zone 1 - Corva", 3),
         "D": ("Tier 1_ Zone 2 - Duro", 1), "E": ("Tier 1_ Zone 3 - Nujord", 1), "F": ("Tier 2_Zone 2 - Duportas", 2),
         "G": ("Tier 2_Zone 3 - Gamma", 2), "Q": ("Tier 4_Zone 2 - Qoda", 4), "H": ("Tier 1_ Zone 4 - Helvi", 1),
         "T": ("Tutorial_Zone - Tola", 1)}
IDS = {"A": "10", "B": "20", "C": "30", "D": "40", "E": "50", "F": "60", "G": "70", "Q": tt.QODA_ID, "H": "80",
       "T": "90"}


def make_map():
    nb = {k: [] for k in NAMES}
    for a, b in EDGES:
        nb[a].append(IDS[b])
        nb[b].append(IDS[a])
    static = {"territories": {IDS[k]: {"name": n, "tier": tier, "neighbors": nb[k]} for k, (n, tier) in NAMES.items()}}
    coords = {"territories": [{"id": int(IDS[k]), "points": f"{i*10} 0 {i*10+9} 0 {i*10+9} 9"}
                              for i, k in enumerate(NAMES)], "warp_paths": []}
    return tt.TerritoryMap(static, coords, "T")


M = make_map()
I = {k: IDS[k] for k in IDS}


class NameAndLinkTests(unittest.TestCase):
    def test_ranks(self):
        self.assertEqual([tt.count_for_rank(r) for r in (1, 3, 4, 6, 7, 10, 11, 18, 19)], [5, 5, 4, 4, 3, 3, 2, 2, 0])

    def test_names_with_typos(self):
        tids, unknown = M.parse_names("framtid (T1), Bimassa and  Corva\nfoo")
        self.assertEqual(tids, [I["A"], I["B"], I["C"]])
        self.assertEqual(len(unknown), 1)
        self.assertEqual(M.parse_names("Nujord 1*, Duportas 2*")[0], [I["E"], I["F"]])

    def test_link_roundtrip_and_order(self):
        self.assertEqual(M.order[-1], tt.QODA_ID)                     # Qoda bekommt den letzten Index
        url = M.encode_link([("KØRN", 4, [I["A"], I["B"]]), ("XYZ", 20, [])], 401, "202610011600")
        self.assertTrue(url.startswith("https://territory.lol/?d="))
        back = M.decode_link(url)
        self.assertEqual(sorted(back["KØRN"]), sorted([I["A"], I["B"]]))
        self.assertEqual(back["XYZ"], [])
        with self.assertRaises(ValueError):
            M.decode_link("https://territory.lol/?nav=x")

    def test_broken_links_are_refused_not_reread(self):
        """Gemini R25: rohes Komma im Namen, "-1--2", Indizes außerhalb der Karte."""
        import base64

        def link(raw):
            return "https://territory.lol/?d=" + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
        first = tt._b36(M.order.index(I["A"]))
        self.assertEqual(M.decode_link(link(f"401|000000000000|A,B,0,0,{first}")), {"A,B": [I["A"]]})
        saved = M.order                                  # Basis 36 in Großbuchstaben ("B" = 11, Gemini R28 d)
        try:
            M.order = list(saved) + [f"X{i}" for i in range(5)]
            self.assertEqual(M.decode_link(link("401|000000000000|A,0,0,B"))["A"], ["X1"])
        finally:
            M.order = saved
        for bad in ("-1--2", "1--2", "zz", "1-", "x!"):
            with self.assertRaises(ValueError, msg=bad):
                M.decode_link(link(f"401|000000000000|ABC,0,0,{bad}"))
        with self.assertRaises(ValueError):
            M.decode_link("https://territory.lol/?d=" + "A" * 20_001)

    def test_subsets_same_order_every_run(self):
        """Vorschläge dürfen nicht vom Hash-Seed des Prozesses abhängen (Gemini R25)."""
        import subprocess
        import sys
        code = ("import sys; sys.path[:0] = ['tests', '.']; import _testenv; from test_territory import M; "
                "print([sorted(s) for s in M._connected_subsets(M.selectable, 3)])")
        runs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                               env={"PYTHONHASHSEED": seed, "PATH": "/usr/bin:/bin"}).stdout for seed in ("1", "2", "3")}
        self.assertEqual(len(runs), 1)


class RuleTests(unittest.TestCase):
    def test_basic_rules(self):
        self.assertEqual(M.validate([I["A"], I["B"]], 2, set())[0], [])
        errors = M.validate([I["A"], I["D"]], 2, set())[0]
        self.assertTrue(any("connected" in e for e in errors))
        errors = M.validate([I["B"], I["C"]], 2, set())[0]
        self.assertTrue(any("Tier 1" in e for e in errors))
        self.assertEqual(M.validate([I["A"]], 2, set())[0], [])          # Paket 8.1: weniger erlaubt
        errors = M.validate([I["A"], I["B"], I["C"]], 2, set())[0]
        self.assertTrue(any("Choose 1 to 2" in e for e in errors))
        errors = M.validate([], 2, set())[0]
        self.assertTrue(any("Choose 1 to 2" in e for e in errors))
        errors = M.validate([I["A"], I["B"]], 1, set())[0]
        self.assertTrue(any("exactly 1" in e for e in errors))
        errors = M.validate([I["A"], I["B"]], 2, {I["B"]})[0]
        self.assertTrue(any("Already taken" in e for e in errors))

    def test_rule_4_2_isolation(self):
        # D1 + C3 nehmen: G2 hängt dann nur noch an Q (T4) - von keinem freien T1 erreichbar -> verboten
        errors = M.validate([I["D"], I["C"]], 2, {I["B"]})[0]
        self.assertTrue(any("Rule 4.2" in e and "Gamma" in e for e in errors), errors)

    def test_rule_4_2_unavoidable(self):
        # frei nur noch die Kette A1 - B2 - C3, 2 Gebiete: jede Wahl lässt ein Gebiet ab T2 zurück
        taken = {I["D"], I["E"], I["F"], I["G"], I["Q"], I["H"]}
        self.assertEqual(M.max_possible(2, taken), 0)
        self.assertEqual(M.max_possible(2, taken, strict=False), 2)
        self.assertTrue(any("Rule 4.2" in e for e in M.validate([I["A"], I["B"]], 2, taken)[0]))
        self.assertEqual(M.validate([I["A"], I["B"]], 2, taken, strict=False)[0], [])
        self.assertEqual(M.stranded(taken, {I["A"], I["B"]}), [I["C"]])
        self.assertTrue(M.validate([I["B"], I["C"]], 2, taken, strict=False)[0])     # T1 bleibt Pflicht

    def test_rule_4_2_only_protects_what_someone_can_still_reach(self):
        # frei nur noch D1 - C3 - G2 - Q4: G2 liegt 3 Gebiete vom T1 entfernt
        taken = {I["A"], I["B"], I["E"], I["F"], I["H"]}
        self.assertTrue(any("Rule 4.2" in e for e in M.validate([I["D"], I["C"]], 2, taken)[0]))
        self.assertEqual(M.max_possible(2, taken), 0)
        # wählen nur noch Allianzen mit 2 Gebieten, kann G2 ohnehin keiner nehmen: D1 + C3 ist erlaubt
        self.assertEqual(M.validate([I["D"], I["C"]], 2, taken, reach=2)[0], [])
        self.assertEqual(M.max_possible(2, taken, reach=2), 2)
        self.assertEqual(M.stranded(taken, {I["D"], I["C"]}, reach=2), [])
        self.assertEqual(M.isolated(taken, reach=2), {I["G"], I["Q"]})
        # wählt noch jemand 3, bleibt G2 geschützt
        self.assertTrue(any("Rule 4.2" in e and "Gamma" in e
                            for e in M.validate([I["D"], I["C"]], 2, taken, reach=3)[0]))
        self.assertEqual(M.isolated(taken, reach=3), {I["Q"]})

    def test_qoda(self):
        errors = M.validate([I["A"], I["B"], I["C"], I["G"], I["Q"]], 5, set(), qoda="A")[0]
        self.assertEqual(errors, [])                                    # Qoda + Framtid
        errors = M.validate([I["A"], I["E"], I["B"], I["C"], I["G"], I["Q"]], 6, set(), qoda="A")[0]
        self.assertTrue(any("reserved for Alliance B" in e for e in errors))   # Nujord gehört B
        errors = M.validate([I["D"], I["C"], I["G"], I["Q"]], 4, set(), qoda="A")[0]
        self.assertTrue(any("3.5.2" in e for e in errors))             # ohne Framtid/Duportas
        errors = M.validate([I["E"], I["F"]], 2, {I["A"]}, qoda="B", qoda_taken=[I["A"]])[0]
        self.assertEqual(errors, [])                                    # Nujord + Duportas (Framtid hat A)
        self.assertEqual(M.validate([I["E"], I["A"]], 2, set(), qoda="B", qoda_taken=[I["F"]])[0], [])
        errors = M.validate([I["E"], I["H"]], 2, {I["A"]}, qoda="B", qoda_taken=[I["A"]])[0]
        self.assertTrue(any("3.5.3" in e for e in errors))             # ohne Duportas

    def test_hints_and_max_possible(self):
        errors, hints = M.validate([I["A"], I["E"]], 2, set())          # Framtid + Nujord
        self.assertEqual(errors, [])
        self.assertTrue(any("Bimasa can then only be claimed together with Corva" in h for h in hints), hints)
        self.assertTrue(any("Duportas can then only be claimed together with Helvi" in h for h in hints), hints)
        self.assertEqual(M.max_possible(5, set()), 5)
        taken = {I["A"], I["B"], I["C"], I["D"], I["G"], I["Q"]}
        self.assertEqual(M.max_possible(2, taken), 2)                   # Nujord + Duportas
        self.assertEqual(M.max_possible(2, taken | {I["F"]}), 1)        # nur noch einzelne T1

    def test_tutorial_zone(self):
        self.assertNotIn(I["T"], M.selectable)
        errors = M.validate([I["T"]], 1, set())[0]
        self.assertTrue(any("tutorial zone" in e for e in errors))
        self.assertNotIn(I["T"], M.isolated(set()))                     # zählt nicht als isoliert

    def test_lonely_t1(self):
        # Framtid + Bimasa: Nujord hat noch Duportas -> nicht isoliert; Nujord + Duportas nehmen -> Helvi isoliert
        self.assertEqual(M.lonely_t1(set(), {I["A"], I["B"]}), [])
        self.assertEqual(M.lonely_t1({I["A"]}, {I["E"], I["F"]}), [I["H"]])

    def test_no_capture_order_hint(self):
        """To-do 33: im Spiel reicht T1 + zusammenhängend, es gibt keine Tier-Stufen-Regel -> kein Hinweis mehr."""
        for picks in ([I["D"], I["C"], I["B"]], [I["A"], I["B"], I["C"]]):
            hints = M.validate(picks, 3, set())[1]
            self.assertFalse(any("Capture order" in h for h in hints), picks)


if __name__ == "__main__":
    unittest.main()
