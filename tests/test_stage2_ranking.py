"""Stufe 2: Ranking-Datensatz je Season (2.3) - Termine, Season-Name, Einfrieren mit Reserve, Mitgliederlisten,
Season-Werten und Qoda-Vorschlag (Hand-Wahl bleibt nur, solange beide in den Top stehen, W10)."""
import asyncio
import datetime as dt
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, ranking as rk, rule_values as rv  # noqa: E402
from bot401.cogs import draft_ranking  # noqa: E402
from _draftcog import make_cog  # noqa: E402


class PureTests(unittest.TestCase):
    def test_plan_dates_backwards_from_the_season_start(self):
        d = rk.plan_dates(dt.date(2027, 1, 21), 10)
        f = lambda ts: dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")  # noqa: E731
        self.assertEqual((f(d["season_at"]), f(d["ranking_at"]), f(d["draft_at"])),
                         ("2027-01-21 20:00", "2027-01-07 13:00", "2027-01-11 12:00"))
        with self.assertRaises(ValueError):
            rk.plan_dates(dt.date(2027, 1, 21), 14)                  # draft_lead_days muss < 14 sein

    def test_next_season_name(self):
        self.assertEqual(rk.next_season_name(["13", "Season 14", "x"]), "15")
        self.assertEqual(rk.next_season_name([]), "")

    def test_build_entries_reserve_forum_and_applied_tag(self):
        live = [SimpleNamespace(alliance_id=i, tag=f"T{i}", name=f"N{i}", power=1000 - i, players=30) for i in range(40)]
        live.append(SimpleNamespace(alliance_id=99, tag="NEW", name="Renamed", power=5000, players=30))
        eligible = {f"T{i}" for i in range(0, 40, 1) if i != 3} | {"OLD"}
        entries = rk.build_entries(live, eligible, {99: "OLD"})
        self.assertEqual(len(entries), rk.RESERVE)
        self.assertEqual((entries[0]["tag"], entries[0]["stfc_id"]), ("OLD", 99))
        self.assertNotIn("T3", [e["tag"] for e in entries])
        slots = rk.slots_from(entries, rv.DEFAULTS["bands"])
        self.assertEqual((len(slots), slots[0][2], slots[-1]), (18, 5, (18, entries[17]["tag"], 2)))


class FreezeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def cog(self, rosters_missing=()):
        live = {f"A{i}": SimpleNamespace(alliance_id=500 + i, tag=f"A{i}", name=f"Alliance {i}", power=900 - i,
                                         players=30) for i in range(8)}
        pro = MagicMock()
        pro.alliances = AsyncMock(return_value=live)
        rename_cog = SimpleNamespace(pro=pro)
        c = make_cog(_admin=AsyncMock())
        c.bot = MagicMock()
        c.bot.get_cog = MagicMock(side_effect=lambda n: rename_cog if n == "RenameCog" else None)
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: {i * 10 + 1, i * 10 + 2} for i in ids
                                                                   if i not in rosters_missing})
        return c

    def run_freeze(self, c, rid, source="auto"):
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(8)}):
            return asyncio.run(c.freeze_season(MagicMock(id=9801), db.get_ranking_sync(rid), source, by=5))

    def test_freeze_stores_entries_rosters_values_and_proposal(self):
        season = time.time() + 20 * 86400
        rid = db.create_ranking_sync(9801, "15", season, season - 14 * 86400, season - 10 * 86400, 5)
        c = self.cog(rosters_missing={503})
        r = self.run_freeze(c, rid)
        self.assertEqual(r["status"], "frozen")
        entries, rosters, values = c.frozen(r)
        self.assertEqual([e["tag"] for e in entries][:3], ["A0", "A1", "A2"])
        self.assertEqual(sorted(rosters["500"]), [5001, 5002])
        self.assertEqual(json.loads(r["missing_rosters"]), ["A3"])
        self.assertEqual(values["hours"], rv.DEFAULTS["hours"])
        self.assertEqual((r["qoda_a_id"], r["qoda_b_id"], r["qoda_hand"]), (500, 501, 0))
        text = c._admin.await_args.args[1]
        self.assertIn("Member lists missing for [A3]", text)
        self.assertNotIn("later than 14 days", text)

    def test_hand_qoda_kept_only_while_both_in_top_and_late_note(self):
        season = time.time() + 5 * 86400                              # Ranking-Termin schon vorbei
        rid = db.create_ranking_sync(9801, "16", season, season - 14 * 86400, None, 5)
        db.update_ranking_sync(rid, qoda_a_id=502, qoda_b_id=505, qoda_hand=1, qoda_by=7)
        c = self.cog()
        r = self.run_freeze(c, rid, "late")
        self.assertEqual((r["qoda_a_id"], r["qoda_b_id"], r["qoda_hand"]), (502, 505, 1))
        self.assertIn("later than 14 days", c._admin.await_args.args[1])
        db.update_ranking_sync(rid, qoda_a_id=502, qoda_b_id=507, qoda_hand=1)   # A7 = Rang 8, nicht in den Top 6
        r = self.run_freeze(c, rid, "manual")
        # X14 [N, 2026-12-24] statt W10: A2 bleibt, die zweite Rolle aus dem Vorschlag, A/B nach Rang, Karte mit Frist
        self.assertEqual((r["qoda_a_id"], r["qoda_b_id"], r["qoda_hand"]), (500, 502, 1))
        self.assertIsNotNone(r["qoda_wait_until"])
        self.assertIn("only partly fits", c._admin.await_args.args[1])
        db.update_ranking_sync(rid, qoda_a_id=506, qoda_b_id=507, qoda_hand=1)   # beide raus: Vorschlag (W10)
        r = self.run_freeze(c, rid, "manual")
        self.assertEqual((r["qoda_a_id"], r["qoda_b_id"], r["qoda_hand"]), (500, 501, 0))
        self.assertIn("no longer fits", c._admin.await_args.args[1])

    def test_stfc_down_changes_nothing(self):
        season = time.time() + 20 * 86400
        rid = db.create_ranking_sync(9801, "17", season, None, None, 5)
        c = self.cog()
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=None)
        self.assertIsNone(self.run_freeze(c, rid))
        self.assertEqual(db.get_ranking_sync(rid)["status"], "planned")


if __name__ == "__main__":
    unittest.main()
