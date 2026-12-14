"""Verifizierung: Eingaben, Nicknames, stfc.pro-Parser und -Abgleich, Rechte, Datenbank (offline)."""
import asyncio
import json
import time
import unittest

import _testenv  # noqa: F401

from bot401 import db, names, stfc  # noqa: E402
from bot401.cogs import verify  # noqa: E402
from bot401.sheets import Alliance  # noqa: E402


def page(key, items) -> str:
    """Nachbau einer stfc.pro-Seite: Next.js-Payload in zwei self.__next_f.push-Stücken."""
    payload = '1:["$","div",null,{"' + key + '":' + json.dumps(items, ensure_ascii=False) + '}]'
    esc = json.dumps(payload, ensure_ascii=False)[1:-1]
    half = len(esc) // 2
    while esc[half - 1] == "\\":
        half += 1
    return f'<script>self.__next_f.push([1,"{esc[:half]}"])</script><script>self.__next_f.push([1,"{esc[half:]}"])</script>'


SERVER = page("alliances", [{"id": 11, "tag": "abc", "name": "Alpha"}, {"id": 22, "tag": "KØRN", "name": "Korn"}])
PLAYERS = page("players", [{"playerid": 1, "owner": "TrekRunner", "rankdesc": "Admiral", "level": 60, "ajoined": "2025-01-02"},
                           {"playerid": 2, "owner": "★Nova★", "rankdesc": "Agent", "level": 40, "ajoined": "2026-03-04"},
                           {"playerid": 1, "owner": "TrekRunner", "rankdesc": "Admiral", "level": 60}])


class InputTests(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(names.clean_tag(" [kørn] "), "KØRN")
        self.assertIsNone(names.clean_tag(""))
        self.assertEqual(names.clean_server("S78"), 78)
        self.assertEqual(names.clean_server("[401]"), 401)
        self.assertIsNone(names.clean_server(" "))
        for bad in ("abc", "0", "12345"):
            with self.assertRaises(ValueError):
                names.clean_server(bad)
        with self.assertRaises(ValueError):
            names.clean_name("   ")

    def test_guest_and_nickname(self):
        self.assertFalse(names.is_guest(None, "ABC"))
        self.assertFalse(names.is_guest(401, "ABC"))
        self.assertTrue(names.is_guest(78, "ABC"))
        self.assertFalse(names.is_guest(None, None))            # 401 ohne Allianz = Mitglied (2026-12-13)
        self.assertFalse(names.is_guest(401, None))
        self.assertTrue(names.is_guest(78, None))
        self.assertEqual(names.nickname(None, "ABC", "Name"), "[ABC] Name")
        self.assertEqual(names.nickname(78, "ABC", "Name"), "[78] [ABC] Name")
        self.assertEqual(names.nickname(78, None, "Name"), "[78] Name")
        self.assertEqual(names.nickname(None, None, "Name"), "Name")
        self.assertEqual(names.nickname(401, "ABC", "Name"), "[ABC] Name")
        long = names.nickname(78, "ABCDEF", "N" * 40)
        self.assertEqual(len(long), names.MAX_NICK)
        self.assertTrue(long.startswith("[78] [ABCDEF] "))


class ParserTests(unittest.TestCase):
    def test_server_and_players(self):
        alliances = stfc.parse_server(SERVER, 401)
        self.assertEqual(sorted(alliances), ["ABC", "KØRN"])
        self.assertEqual(alliances["ABC"].alliance_id, 11)
        players = stfc.parse_players(PLAYERS)
        self.assertEqual(sorted(players), [1, 2])
        self.assertEqual(players[1].rank, "Admiral")
        self.assertEqual(players[2].joined, "2026-03-04")

    def test_brackets_in_names(self):
        """Einzelne [ oder ] in Namen dürfen die Liste nicht abschneiden (früher: Klammern gezählt -> Liste leer)."""
        html = page("players", [{"playerid": 1, "owner": "Ab]c", "rankdesc": "Admiral"},
                                {"playerid": 2, "owner": "x[y", "rankdesc": "Agent"},
                                {"playerid": 3, "owner": "[x] ok", "rankdesc": "Agent"}])
        players = stfc.parse_players(html)
        self.assertEqual(sorted(p.name for p in players.values()), ["Ab]c", "[x] ok", "x[y"])
        alliances = stfc.parse_server(page("alliances", [{"id": 5, "tag": "A]B", "name": "Weird [ name"}]), 401)
        self.assertEqual(alliances["A]B"].name, "Weird [ name")

    def test_broken_piece_is_skipped(self):
        payload = '"players":[{"playerid": 1, "owner": "Broken"' + ' "players":[{"playerid": 2, "owner": "Ok"}]'
        self.assertEqual(list(stfc._arrays(payload, "players")), [[{"playerid": 2, "owner": "Ok"}]])


class FakePro:
    def __init__(self, alliances, players):
        self._a, self._p = alliances, players

    async def alliances(self, server=401):
        return self._a

    async def players(self, alliance_id, max_age=0):
        return self._p


class StfcCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_only_when_allowed(self):
        pro = stfc.StfcPro()
        pro._cache["/alliances/1"] = (time.monotonic() - 99999, {1: "old"})
        pro._failed["/alliances/1"] = time.monotonic()               # gerade fehlgeschlagen: kein neuer Abruf
        self.assertEqual(await pro.players(1), {1: "old"})
        self.assertIsNone(await pro.players(1, stale_ok=False))
        self.assertNotIn("/alliances/2", pro._failed)                # Fehler gelten je Seite


class LookupTests(unittest.TestCase):
    def run_lookup(self, pro, server, tag, name):
        sub = verify.Submission(server, tag, name, b"", "s.png")
        return asyncio.run(verify.lookup(pro, sub)), sub

    def test_cases(self):
        pro = FakePro(stfc.parse_server(SERVER, 401), stfc.parse_players(PLAYERS))
        problem, sub = self.run_lookup(pro, None, "ABC", "trekrunner")
        self.assertIsNone(problem)
        self.assertEqual((sub.stfc, sub.player.name, sub.player.rank), ("found", "TrekRunner", "Admiral"))
        self.assertFalse(sub.guest)
        problem, sub = self.run_lookup(pro, None, "XYZ", "Someone")
        self.assertIn("no alliance **[XYZ]** on server 401", problem)
        problem, sub = self.run_lookup(pro, None, "ABC", "TrekRuner")
        self.assertIn("Pick your name", problem)
        self.assertEqual([p.name for p in sub.hints], ["TrekRunner"])
        problem, sub = self.run_lookup(pro, None, "ABC", "Zzzzzz")
        self.assertIn("Please check the spelling", problem)
        problem, sub = self.run_lookup(pro, 78, None, "Guesty")                 # Gast ohne Allianz: kein Abgleich
        self.assertIsNone(problem)
        self.assertEqual(sub.stfc, "no_check")
        self.assertTrue(sub.guest)
        problem, sub = self.run_lookup(FakePro(None, None), None, "ABC", "X")   # stfc.pro nicht erreichbar
        self.assertIsNone(problem)
        self.assertEqual(sub.stfc, "unavailable")


class _Perms:
    def __init__(self, admin):
        self.administrator = admin


class _Member:
    def __init__(self, uid, admin=False, roles=()):
        self.id, self.roles = uid, list(roles)
        self.guild_permissions = _Perms(admin)
        self.guild = type("G", (), {"get_role": lambda self, rid: None})()


class RightsTests(unittest.TestCase):
    def setUp(self):
        self.cog = verify.VerifyCog.__new__(verify.VerifyCog)
        sheet = type("S", (), {"alliances": {"ABC": Alliance("Alpha", "ABC", "Adm", 100, "Dep", 200)}})()
        self.cog.bot = type("B", (), {"get_cog": lambda self, name: sheet})()

    def denied(self, member, tag="ABC", guest=0, register=False, stfc="found"):
        return self.cog._denied(member, {"tag": tag, "guest": guest, "stfc": stfc}, {}, register)

    def test_rights(self):
        self.assertIsNone(self.denied(_Member(1, admin=True)))
        self.assertIsNone(self.denied(_Member(1, admin=True), register=True))
        self.assertIsNone(self.denied(_Member(100)))                   # Admiral der Allianz
        self.assertIsNotNone(self.denied(_Member(100), stfc="not_found"))   # nicht auf stfc.pro: nur Admins
        self.assertIsNone(self.denied(_Member(200)))                   # Vize
        self.assertIn("Admiral or Vice Admiral", self.denied(_Member(300)))
        self.assertIn("Only admins", self.denied(_Member(100), register=True))
        self.assertIn("Only admins", self.denied(_Member(100), guest=1))
        self.assertIn("Only admins", self.denied(_Member(100), tag="NEW"))


class AdminIdsTests(unittest.TestCase):
    def test_admin_role_members(self):
        from types import SimpleNamespace as NS
        role = NS(members=[NS(id=1, bot=False), NS(id=2, bot=True), NS(id=3, bot=False)])
        guild = NS(get_role=lambda rid: role if rid == 9 else None)
        self.assertEqual(verify.admin_ids(guild, {"role_admin": "9"}, exclude=[3]), [1])
        self.assertEqual(verify.admin_ids(guild, {}), [])


class LogEntryTests(unittest.TestCase):
    def test_all_results(self):
        v = {"id": 7, "user_id": 5, "created_at": 1700000000, "name": "Zed", "tag": "ABC", "alliance_name": "Alpha",
             "server": None, "stfc": "found"}
        for result in verify.LOG_STYLE:
            e = verify.log_entry(v, result, None, note="why" if "rejected" in result else "")
            fields = {f.name: f.value for f in e.fields}
            self.assertEqual(fields["🆔 Ticket ID"], "#7")
            self.assertEqual(fields["🕐 Open Time"], "<t:1700000000:f>")
        self.assertEqual(fields["📝 Reason"], "Left the server")                      # letzter Eintrag: left
        guest = dict(v, server=78, stfc="no_check")
        fields = {f.name: f.value for f in verify.log_entry(guest, "approved", None).fields}
        self.assertEqual(fields["🛡️ Alliance"], "[ABC] Alpha · Server 78")
        self.assertNotIn("📝 Reason", fields)

    def test_name_entry(self):
        from bot401.cogs import rename
        from types import SimpleNamespace as NS
        for kind in ("button", "ingame", "moved", "left"):
            e = rename.name_entry(kind, NS(mention="<@5>"), "[ABC] Old", "[XYZ] New",
                                  [{"role": "diplomat", "tag": "ABC"}] if kind == "moved" else [])
            self.assertTrue(e.title)
        self.assertEqual(e.fields[-1].value, "Daily stfc.pro check")


class DbTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_ticket_lifecycle(self):
        vid = db.create_verification_sync(5, 7, guest=0, name="TrekRunner", tag="ABC", stfc="found")
        self.assertEqual(db.open_verification_sync(5, 7)["id"], vid)
        self.assertTrue(db.close_verification_sync(vid, "rejected", from_status=("open",), decided_at=1.0, reason="x"))
        self.assertFalse(db.close_verification_sync(vid, "approved", from_status=("open",)))   # nicht zweimal
        self.assertEqual([v["id"] for v in db.expired_rejections_sync(2.0)], [vid])
        self.assertTrue(db.close_verification_sync(vid, "expired"))
        self.assertIsNone(db.open_verification_sync(5, 7))

    def test_final_rejection_keeps_thread_48_hours(self):
        vid = db.create_verification_sync(5, 9, guest=0, name="B", tag="ABC", stfc="found", lang="de")
        db.update_verification_sync(vid, thread_id=77)
        self.assertTrue(db.close_verification_sync(vid, "rejected_final", from_status=("open",), decided_at=10.0))
        self.assertEqual(db.get_verification_sync(vid)["lang"], "de")
        self.assertEqual(db.final_rejections_sync(5.0), [])                       # noch keine 48 Stunden
        self.assertEqual([v["id"] for v in db.final_rejections_sync(11.0)], [vid])
        self.assertEqual(db.expired_rejections_sync(11.0), [])                    # wird nicht nochmal geloggt
        db.update_verification_sync(vid, thread_id=None)                          # Thread gelöscht
        self.assertEqual(db.final_rejections_sync(11.0), [])
        self.assertIsNone(db.open_verification_sync(5, 9))                        # neuer Versuch möglich

    def test_one_ticket_at_a_time(self):
        vid = db.create_verification_sync(5, 8, guest=0, name="A", tag="ABC", stfc="found")
        self.assertIsNone(db.create_verification_sync(5, 8, guest=0, name="A", tag="ABC", stfc="found"))
        db.close_verification_sync(vid, "approved")
        self.assertIsNotNone(db.create_verification_sync(5, 8, guest=0, name="A", tag="ABC", stfc="found"))

    def test_outbox_and_member(self):
        db.queue_row_sync("Verifications", ["a", "b"])
        rows = db.pending_rows_sync()
        self.assertEqual(rows[-1][1:], ("Verifications", ["a", "b"]))
        db.drop_rows_sync([r[0] for r in rows])
        self.assertEqual(db.pending_rows_sync(), [])
        db.save_member_sync(5, 7, None, "ABC", "TrekRunner", 1)
        self.assertEqual(db.get_member_sync(5, 7)["player_id"], 1)


if __name__ == "__main__":
    unittest.main()
