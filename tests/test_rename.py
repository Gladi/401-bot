"""Namensänderung/Abgleich: Datenbank-Migration, Verknüpfung, Auswahl der abzugleichenden Mitglieder (offline)."""
import os
import sqlite3
import tempfile
import unittest

import _testenv  # noqa: F401

from bot401 import db  # noqa: E402
from bot401.cogs import rename  # noqa: E402


class MigrationTests(unittest.TestCase):
    def test_old_members_table_gets_column(self):
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE members (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, server INTEGER, "
                     "tag TEXT, name TEXT NOT NULL, player_id INTEGER, verified_at REAL NOT NULL, "
                     "PRIMARY KEY (guild_id, user_id))")
        conn.execute("INSERT INTO members VALUES (1, 2, NULL, 'ABC', 'Old', 5, 0)")
        conn.commit()
        conn.close()
        old, db.DB_FILE = db.DB_FILE, path
        try:
            db.init()
            row = db.get_member_sync(1, 2)
            self.assertIn("missing_since", row)
            self.assertIsNone(row["missing_since"])
        finally:
            db.DB_FILE = old


class MemberTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_missing_and_lookup(self):
        db.save_member_sync(7, 70, None, "ABC", "Nova", 700)
        self.assertEqual(db.member_by_player_sync(7, 700)["user_id"], 70)
        db.set_missing_sync(7, 70, 123.0)
        self.assertEqual(db.get_member_sync(7, 70)["missing_since"], 123.0)
        db.save_member_sync(7, 70, None, "XYZ", "Nova", 700)          # neuer Stand setzt "vermisst" zurück
        self.assertIsNone(db.get_member_sync(7, 70)["missing_since"])
        self.assertEqual([r["user_id"] for r in db.list_members_sync(7)], [70])

    def test_home_filter(self):
        self.assertTrue(rename.is_home({"tag": "ABC", "server": None}))
        self.assertTrue(rename.is_home({"tag": "ABC", "server": 401}))
        self.assertFalse(rename.is_home({"tag": "ABC", "server": 78}))
        self.assertFalse(rename.is_home({"tag": None, "server": None}))


if __name__ == "__main__":
    unittest.main()
