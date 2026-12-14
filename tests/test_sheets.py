"""Google Sheet: Prüfen der Blätter Alliances und Config, Vorlage, Forum-Zuordnung, Datenbank (offline)."""
import unittest

import _testenv  # noqa: F401

from bot401 import db, settings as st, sheets  # noqa: E402
from bot401.texts import T  # noqa: E402

HEAD = sheets.HEADERS[sheets.ALLIANCES]
A = "123456789012345678"
B = "223456789012345678"


class AllianceTests(unittest.TestCase):
    def test_valid_rows(self):
        rows = [HEAD, ["Alpha Brigade", "abc", "AlphaAdmiral", A, "", ""],
                ["Xeno Yard", "[XYZ]", "Xeno", "'" + B, "Deputy", A], ["", "", "", "", "", ""]]
        alliances, errors, broken = sheets.parse_alliances(rows)
        self.assertEqual(errors, [])
        self.assertEqual([a.tag for a in alliances], ["ABC", "XYZ"])
        self.assertEqual(alliances[1].admiral_id, int(B))
        self.assertEqual(alliances[1].deputy_id, int(A))
        self.assertIsNone(alliances[0].deputy_id)

    def test_alliance_without_admiral(self):
        rows = [HEAD, ["Alpha", "ABC", "", "", "Deputy", A]]                # Admiral entfernt, Vize bleibt
        alliances, errors, broken = sheets.parse_alliances(rows)
        self.assertEqual(errors, [])
        self.assertIsNone(alliances[0].admiral_id)
        db.init()
        db.save_alliances_sync([("ABC", "Alpha", "", None, "Deputy", int(A))])
        self.assertIsNone(db.load_alliances_sync()[0][3])

    def test_rounded_id_is_explained(self):
        rows = [HEAD, ["Alpha", "ABC", "Adm", "1.23457E+17", "", ""]]
        alliances, errors, broken = sheets.parse_alliances(rows)
        self.assertEqual(alliances, [])
        self.assertIn("turned into a number", errors[0])
        self.assertEqual(broken, ["ABC"])                        # letzter gültiger Stand gilt weiter

    def test_other_errors(self):
        rows = [HEAD, ["A", "TOOLONG7", "Adm", A, "", ""], ["B", "XYZ", "", A, "", ""],
                ["C", "DEF", "Adm", A, "Dep", ""], ["D", "GHI", "Adm", A, "", ""], ["E", "ghi", "Adm", B, "", ""]]
        alliances, errors, broken = sheets.parse_alliances(rows)
        self.assertEqual([a.tag for a in alliances], ["GHI"])
        text = "\n".join(errors)
        for part in ("1-6 letters", "admiral name is missing", "(deputy): Discord ID is missing", "appears twice"):
            self.assertIn(part, text)
        self.assertEqual(sorted(broken), ["DEF", "XYZ"])

    def test_header_changed(self):
        with self.assertRaises(ValueError):
            sheets.parse_alliances([["Name", "Tag"]])
        with self.assertRaises(ValueError):
            sheets.parse_alliances([])


class ConfigTests(unittest.TestCase):
    def test_template_is_valid(self):
        types, settings, errors = sheets.parse_config(sheets.config_template())
        self.assertEqual(errors, [])
        self.assertEqual(types, sheets.DEFAULT_TYPES)
        self.assertEqual(settings, {"sync_minutes": 10, "unrepresented_days": 7, "inactive_days": 14,
                                    "answer_days": 7, "closed_delete_days": 21, "draft_hours": 16, "draft_lead_days": 10, "draft_remind_hours": 8,
                                    "vote_min_members": 10, "vote_discussion_days": 4, "vote_min_support": 5, "vote_min_margin": 3,
                                    "rules_roe_votes": 1, "rules_territory_votes": 1})

    def test_order_active_and_settings(self):
        head = sheets.CONFIG_TYPES_HEADER + [""] + sheets.CONFIG_SETTINGS_HEADER
        rows = [head, ["UPC", "TRUE", "2", "", "Sync interval (minutes)", "5"], ["Insult", "yes", "1", "", "", ""],
                ["Old rule", "no", "3", "", "Unrepresented: delete after days", "999"], ["Typo", "maybe", "", "", "", ""],
                ["upc", "yes", "4", "", "Colour", "red"]]
        types, settings, errors = sheets.parse_config(rows)
        self.assertEqual(types, ["Insult", "UPC"])                # sortiert, inaktiv/doppelt raus
        self.assertEqual(settings["sync_minutes"], 5)
        self.assertEqual(settings["unrepresented_days"], 7)       # 999 ungültig -> Standard
        text = "\n".join(errors)
        for part in ('"Active" must be yes or no', "from 1 to 90", 'unknown setting "Colour"'):
            self.assertIn(part, text)

    def test_duplicate_setting(self):
        head = sheets.CONFIG_TYPES_HEADER + [""] + sheets.CONFIG_SETTINGS_HEADER
        rows = [head, ["UPC", "yes", "1", "", "Votes: minimum supporters", "6"],
                ["", "", "", "", "Votes: discussion days", "5"], ["", "", "", "", "votes:  minimum supporters", "9"]]
        _types, settings, errors = sheets.parse_config(rows)
        self.assertEqual(settings["vote_min_support"], 6)        # die erste Zeile gilt
        self.assertEqual(errors, ['Config row 4: "votes:  minimum supporters" is already in row 2 - '
                                  'this row is ignored, please delete it'])

    def test_limits(self):
        head = sheets.CONFIG_TYPES_HEADER + [""] + sheets.CONFIG_SETTINGS_HEADER
        types, _s, errors = sheets.parse_config([head] + [[f"T{i}", "yes", str(i)] for i in range(30)])
        self.assertEqual(len(types), 25)
        self.assertIn("more than 25", errors[0])
        types, _s, errors = sheets.parse_config([head, ["X", "no", "1"]])
        self.assertIn("no active report types", errors[0])


class ForumTagTests(unittest.TestCase):
    def test_channel_tag(self):
        self.assertEqual(st.channel_tag("✅〢abc"), "ABC")
        self.assertEqual(st.channel_tag("✅〢bigx"), "BIGX")
        self.assertEqual(st.channel_tag("xyz"), "XYZ")
        self.assertIsNone(st.channel_tag("❌〢unrepresented-roe-violations"))
        self.assertIsNone(st.channel_tag("❓〢report-template"))


class DbTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_snapshot_roundtrip(self):
        db.save_alliances_sync([("ABC", "Alpha", "Adm", int(A), "", None)])
        db.save_config_sheet_sync(["UPC", "Other"], {"sync_minutes": 10})
        self.assertEqual(db.load_alliances_sync(), [("ABC", "Alpha", "Adm", int(A), "", None)])
        self.assertEqual(db.load_config_sheet_sync(), (["UPC", "Other"], {"sync_minutes": 10}))
        db.mark_synced_sync(2)
        self.assertEqual(db.get_state_sync()["errors"], "2")

    def test_missing(self):
        self.assertEqual(len(st.missing({})), len(st.ROLE_KEYS) + len(st.CHANNEL_KEYS) - len(st.OPTIONAL_CHANNELS))


class TextTests(unittest.TestCase):
    def test_all_texts_exist(self):
        import glob
        import re
        for path in glob.glob(_testenv.ROOT + "/bot401/**/*.py", recursive=True):
            with open(path, encoding="utf-8") as fh:
                src = fh.read()
            for key in set(re.findall(r'\bt\("([a-z_]+)"\s*[,)]', src)):
                self.assertIn(key, T, f"{path}: {key}")


if __name__ == "__main__":
    unittest.main()


class TerritorySheetTests(unittest.TestCase):
    def test_ranking(self):
        head = sheets.HEADERS[sheets.TERRITORY]
        ranking, errors = sheets.parse_ranking([head, ["1", "5", "[zest]"], ["2", "5", "QRK"], ["3", "5", ""]])
        self.assertEqual((ranking, errors), ([(1, "ZEST"), (2, "QRK")], []))
        _r, errors = sheets.parse_ranking([head, ["1", "5", "ZEST"], ["3", "5", "QRK"], ["x", "", "ZA"]])
        self.assertTrue(any("not a number" in e for e in errors) and any("without gaps" in e for e in errors))
        with self.assertRaises(ValueError):
            sheets.parse_ranking([["foo"]])

    def test_qoda_rotation(self):
        top = ["ZEST", "QRK", "ZA", "VXN", "HUTS", "KØRN", "PYX"]
        history = sheets.parse_qoda_history([sheets.HEADERS[sheets.QODA], ["13", "ZEST", "QRK", "QRK", ""]])
        self.assertEqual(sheets.qoda_proposal(history, top), ("ZA", "VXN"))
        # ZEST fällt auf Rang 4 - ändert nichts (gesperrt), QRK hat gepasst und wartet
        self.assertEqual(sheets.qoda_proposal(history, ["QRK", "ZA", "VXN", "ZEST", "HUTS", "KØRN"]), ("ZA", "VXN"))
        history += [("14", "ZA", "VXN", []), ("15", "HUTS", "KØRN", [])]
        # alle sechs durch -> neuer Durchlauf; gesperrt sind die Halter der letzten zwei Saisons
        self.assertEqual(sheets.qoda_proposal(history, top), ("ZEST", "QRK"))
        self.assertEqual(sheets.qoda_proposal([], top), ("ZEST", "QRK"))
        # Stand für die Karte im Qoda-Kanal
        done, held, start = sheets.qoda_rotation(history[:2], top)
        self.assertEqual((done, held, start), (["ZEST", "QRK", "ZA", "VXN"], {"ZEST", "ZA", "VXN"}, "13"))
        self.assertEqual(sheets.qoda_rotation(history, top), ([], {"ZA", "VXN", "HUTS", "KØRN"}, None))
