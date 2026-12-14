"""RoE-Bestätigung: wer darf für welche Allianz handeln, Datenbank, Forum-Namen (offline)."""
import unittest

import _testenv  # noqa: F401

from bot401 import access, db, settings as st  # noqa: E402
from bot401.cogs import roe  # noqa: E402
from bot401.sheets import Alliance  # noqa: E402

ALLIANCES = {"ABC": Alliance("Alpha", "ABC", "AlphaAdmiral", 1001, "AlphaDeputy", 1002),
             "XYZ": Alliance("Xeno", "XYZ", "XenoAdmiral", 2001)}


class AccessTests(unittest.TestCase):
    def test_leaders_and_grants(self):
        self.assertEqual(access.leader_tags(ALLIANCES, 1001), ["ABC"])
        self.assertEqual(access.leader_tags(ALLIANCES, 1002), ["ABC"])
        self.assertEqual(access.leader_tags(ALLIANCES, 9), [])
        grants = [{"tag": "XYZ", "role": "commodore"}, {"tag": "ABC", "role": "diplomat"},
                  {"tag": "OLD", "role": "commodore"}]
        self.assertEqual(access.acting_tags(ALLIANCES, 1001, grants, ["commodore"]), ["ABC", "XYZ"])
        self.assertEqual(access.acting_tags(ALLIANCES, 9, grants, ["commodore"]), ["XYZ"])   # OLD steht nicht im Sheet
        self.assertEqual(access.acting_tags(ALLIANCES, 9, grants, ["diplomat"]), ["ABC"])

    def test_leader_rights_follow_the_link(self):
        a = ALLIANCES["ABC"]
        self.assertTrue(access.leads(a, 1001))                                # nicht verknüpft: Sheet gilt
        self.assertTrue(access.leads(a, 1001, {"tag": "ABC"}))
        self.assertFalse(access.leads(a, 1001, {"tag": "XYZ"}))              # gewechselt: Rechte ruhen
        self.assertFalse(access.leads(a, 1002, {"tag": None}))
        self.assertEqual(access.leader_tags(ALLIANCES, 1001, {"tag": "XYZ"}), [])

    def test_leader_roles_follow_sheet_and_link(self):
        home = {"tag": "ABC", "server": None}
        self.assertEqual(access.leader_roles(ALLIANCES, 1001, home), {"admiral"})
        self.assertEqual(access.leader_roles(ALLIANCES, 1002, home | {"server": 401}), {"vice_admiral"})
        self.assertEqual(access.leader_roles(ALLIANCES, 1002, None), set())                 # erst nach Verifizierung
        self.assertEqual(access.leader_roles(ALLIANCES, 1002, {"tag": "XYZ", "server": None}), set())  # gewechselt
        self.assertEqual(access.leader_roles(ALLIANCES, 1002, {"tag": "ABC", "server": 78}), set())    # Gast
        self.assertEqual(access.leader_roles(ALLIANCES, 9, home), set())
        both = {"ABC": Alliance("Alpha", "ABC", "A", 5, "A", 5)}                                # Sheet-Fehler: beides
        self.assertEqual(access.leader_roles(both, 5, home), {"admiral", "vice_admiral"})

    def test_vice_admiral_is_a_leader_role_not_grantable(self):
        self.assertIn("vice_admiral", st.ROLE_KEYS)
        self.assertEqual(st.LEADER_ROLES, ["admiral", "vice_admiral"])
        self.assertNotIn("vice_admiral", st.GRANTABLE)


class DbTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_confirmation_once(self):
        self.assertTrue(db.add_confirmation_sync(1, "ABC", 1001, "admiral", "ok"))
        self.assertFalse(db.add_confirmation_sync(1, "ABC", 1002, "deputy", ""))
        db.update_confirmation_sync(1, "ABC", forum_id=5, card_id=6)
        row = db.get_confirmation_sync(1, "ABC")
        self.assertEqual((row["user_id"], row["forum_id"], row["comment"]), (1001, 5, "ok"))
        with self.assertRaises(ValueError):
            db.update_confirmation_sync(1, "ABC", user_id=3)
        db.delete_confirmation_sync(1, "ABC")
        self.assertIsNone(db.get_confirmation_sync(1, "ABC"))

    def test_grants(self):
        gid = db.add_grant_sync(1, "XYZ", 77, "commodore", 2001)
        self.assertIsNotNone(gid)
        self.assertIsNone(db.add_grant_sync(1, "XYZ", 77, "commodore", 2001))      # schon vergeben
        self.assertEqual([g["tag"] for g in db.active_grants_sync(1, user_id=77)], ["XYZ"])
        self.assertTrue(db.revoke_grant_sync(gid, 2001, "test"))
        self.assertFalse(db.revoke_grant_sync(gid, 2001))
        self.assertEqual(db.active_grants_sync(1, user_id=77), [])
        self.assertIsNotNone(db.add_grant_sync(1, "XYZ", 77, "commodore", 2001))   # nach Entzug wieder möglich

    def test_grant_limit(self):
        self.assertIsNotNone(db.add_grant_sync(1, "XYZ", 81, "senate", 2001, limit=2))
        self.assertIsNotNone(db.add_grant_sync(1, "XYZ", 82, "senate", 2001, limit=2))
        self.assertEqual(db.add_grant_sync(1, "XYZ", 83, "senate", 2001, limit=2), db.GRANT_LIMIT_REACHED)
        self.assertIsNotNone(db.add_grant_sync(1, "ABC", 83, "senate", 2001, limit=2))   # andere Allianz


class NamesTests(unittest.TestCase):
    def test_forum_name_roundtrip(self):
        for tag in ("ABC", "KØRN", "A1"):
            self.assertEqual(st.channel_tag(roe.forum_name(tag)), tag)
        self.assertEqual(roe.forum_name("ABC"), "✅〢abc")

    def test_neighbour(self):
        tags = ["AVX", "KORN", "EXC"]
        self.assertEqual(roe.neighbour("ABC", tags), "AVX")
        self.assertEqual(roe.neighbour("hqx", tags), "KORN")
        self.assertIsNone(roe.neighbour("ZZZ", tags))


if __name__ == "__main__":
    unittest.main()


class ConfirmerLabelTests(unittest.TestCase):
    def test_role_and_server_profile_name(self):
        a = Alliance("Base", "CORE", "Veneziano61", 11, "Deputy", 22)
        self.assertEqual(access.confirmer_label(a, 11, "[CORE] Veneziano61"), "Admiral [CORE] Veneziano61")
        self.assertEqual(access.confirmer_label(a, 22, "[CORE] Dep"), "Vice Admiral [CORE] Dep")
        self.assertEqual(access.confirmer_label(a, 33, "[CORE] Com"), "Commodore [CORE] Com")
        self.assertEqual(access.confirmer_label(None, 33, "X"), "Commodore X")

