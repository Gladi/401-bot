"""RoE-Meldungen: IDs, Titel, Hinweise, Datenbank (Status, unrepresented, Abschluss-Anfragen) - offline."""
import datetime as dt
import time
import unittest

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import reports  # noqa: E402


class HelperTests(unittest.TestCase):
    def test_ids_titles_hints(self):
        self.assertEqual(db.public_id(7), "ROE-0007")
        self.assertEqual(db.public_id(12345), "ROE-12345")
        draft = reports.Draft("ABC", "XYZ", "Zed", "UPC", "text")
        self.assertEqual(reports.thread_title(7, draft, dt.datetime(2026, 10, 26)), "[ROE-0007] UPC – Zed – 2026-10-26")
        self.assertLessEqual(len(reports.thread_title(7, reports.Draft("A", "B", "N" * 99, "R", ""),
                                                      dt.datetime(2026, 1, 1))), 100)
        self.assertEqual(reports.tag_hints("XYY", {"XYZ", "ABC", "NOF"}), ["XYZ"])

    def test_starter_embed_names_both_alliances(self):
        from types import SimpleNamespace
        from bot401 import sheets
        sheet = SimpleNamespace(alliances={"OAK": sheets.Alliance("Outlaws", "OAK", "", None),
                                           "EXC": sheets.Alliance("Example Coalition", "EXC", "", None)})
        bot = SimpleNamespace(get_cog=lambda name: sheet if name == "SheetCog" else None)
        cog = reports.ReportsCog(bot)
        report = {"id": 12, "rule": "1A", "description": "text", "created_at": 0, "player": "Zed",
                  "target_tag": "EXC", "reporter_tag": "OAK"}
        fields = {f.name: f.value for f in cog.starter_embed(report, SimpleNamespace(mention="<@1>")).fields}
        self.assertEqual(fields, {"Reported player": "Zed", "Reported alliance": "[EXC] Example Coalition",
                                  "Reporting alliance": "[OAK] Outlaws", "Reported by": "<@1>"})
        report["reporter_tag"] = "NEW"
        fields = {f.name: f.value for f in cog.starter_embed(report, SimpleNamespace(mention="<@1>")).fields}
        self.assertEqual(fields["Reporting alliance"], "[NEW]")


class DbTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_report_lifecycle(self):
        rid = db.create_report_sync(1, 10, "ABC", "XYZ", "Zed", "UPC", "text")
        db.update_report_sync(rid, thread_id=99, unrepresented=0)
        self.assertEqual(db.report_by_thread_sync(99)["id"], rid)
        self.assertTrue(db.set_report_status_sync(rid, "progress"))
        self.assertTrue(db.set_report_status_sync(rid, "resolved", resolved_at=time.time()))
        self.assertFalse(db.set_report_status_sync(rid, "resolved"))            # schon gelöst
        with self.assertRaises(ValueError):
            db.update_report_sync(rid, reporter_id=3)

    def test_unrepresented_expiry(self):
        rid = db.create_report_sync(2, 10, "ABC", "NOF", "Zed", "UPC", "text")
        db.update_report_sync(rid, unrepresented=1)
        self.assertEqual(db.expired_unrepresented_sync(time.time() - 3600), [])
        self.assertEqual([r["id"] for r in db.expired_unrepresented_sync(time.time() + 1)], [rid])
        db.set_report_status_sync(rid, "deleted", from_status=("open",))
        self.assertEqual(db.expired_unrepresented_sync(time.time() + 1), [])

    def test_close_requests(self):
        rid = db.create_report_sync(3, 10, "ABC", "XYZ", "Zed", "UPC", "text")
        req = db.create_close_request_sync(rid, "reporter", 10)
        self.assertIsNotNone(req)
        self.assertIsNone(db.create_close_request_sync(rid, "target", 20))      # nur eine offene Anfrage
        self.assertEqual(db.open_close_request_sync(rid)["id"], req)
        self.assertTrue(db.decide_close_request_sync(req, "declined", 20, "not yet"))
        self.assertFalse(db.decide_close_request_sync(req, "agreed", 20))
        self.assertIsNone(db.open_close_request_sync(rid))
        self.assertIsNotNone(db.create_close_request_sync(rid, "target", 20))

    def test_deadline_queries(self):
        rid = db.create_report_sync(4, 10, "ABC", "XYZ", "Zed", "UPC", "text")
        db.update_report_sync(rid, thread_id=444, last_activity=5.0)
        self.assertIn(rid, [r["id"] for r in db.active_reports_sync()])
        self.assertEqual(db.get_report_sync(rid)["last_activity"], 5.0)
        req = db.create_close_request_sync(rid, "target", 20)
        db.set_reminded_sync(req, 123.0)
        self.assertEqual([r["reminded_at"] for r in db.open_close_requests_sync() if r["id"] == req], [123.0])
        db.set_report_status_sync(rid, "unsolved", resolved_at=1000.0)
        self.assertNotIn(rid, [r["id"] for r in db.active_reports_sync()])
        self.assertEqual(db.closed_reports_sync(999.0), [])
        self.assertIn(rid, [r["id"] for r in db.closed_reports_sync(1001.0)])
        db.update_report_sync(rid, deleted_at=1002.0)
        self.assertNotIn(rid, [r["id"] for r in db.closed_reports_sync(1001.0)])


if __name__ == "__main__":
    unittest.main()
