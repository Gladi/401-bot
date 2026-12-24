"""Runde 48 Stufe b2_v3: Erkennung & Admin-Meldung (OHNE Mutation an draft_slots!) + 2c stfc.pro-Schonung:
- Auflösung während des Drafts (>= 24 h UND >= 2 Beobachtungen; Plausibilitätscheck >= 50 %; Umbenennung per ID kein Alarm;
  Wartezeit-Test: Wiederauftauchen vor 24 h setzt missing_since zurück)
- Fusion während des Drafts (>= 60 % Start-Mitglieder-Überlappung: B -> A sowie A + B -> neue Allianz C)
- 2c: Pause (HEALTH_PAUSE) zwischen pro.players()-Abrufen, kein erneuter Scan für bereits gemeldete Vorfälle,
  Nicht-Draft-Allianzen erst scannen wenn >= 2 ungematchte Draft-Allianzen betroffen sind.
Rein offline, nur erfundene Kürzel (ALP, BRV, CRN, CRN2, DLT, NEWC, EXTR)."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, stfc  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, setup_running_draft  # noqa: E402
from test_territory import I  # noqa: E402


def _alliance(aid: int, tag: str, name: str, players: int = 20):
    return stfc.AllianceInfo(alliance_id=aid, tag=tag, name=name, server=401, power=1000, rank=1, players=players)


def _player(pid: int, name: str, tag: str):
    return stfc.Player(player_id=pid, name=name, tag=tag, rank="Operative", level=50, joined="2026-01-01")


class DraftHealthDetectR48Tests(unittest.TestCase):
    @patch.object(draft, "AUTO_HEALTH_ACTIONS", True)     # Schritt 3 prüft die Ausführung aus b3
    def test_dissolution_24h_two_obs_recovery_during_wait_and_no_spam(self):
        did = setup_running_draft(795, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4)])
        db.update_slot_sync(did, 1, status="done", picks=json.dumps([I["A"], I["B"]]), picked_at=1.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.save_draft_snapshot_sync(did, [
            (1, "ALP", 1001, 11, [11, 12, 13, 14, 15]),
            (2, "BRV", 1002, 21, [21, 22, 23, 24, 25]),
            (3, "CRN", 1003, 31, [31, 32, 33, 34, 35]),
            (4, "DLT", 1004, 41, [41, 42, 43, 44, 45]),
        ])
        fake_rename = MagicMock()
        fake_rename.pro.players = AsyncMock(return_value={})
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)
        guild = MagicMock(id=795)

        with patch.object(draft, "HEALTH_PAUSE", 0):
            # 1) stfc.pro liefert None ODER unplausibel (< 50 %) -> nichts passiert
            fake_rename.pro.alliances = AsyncMock(return_value=None)
            self.assertEqual(asyncio.run(cog.check_draft_health(guild, now=1000.0))["dissolved"], 0)
            fake_rename.pro.alliances = AsyncMock(return_value={"ALP": _alliance(1001, "ALP", "Alpha")})
            self.assertEqual(asyncio.run(cog.check_draft_health(guild, now=1000.0))["dissolved"], 0)
            self.assertIsNone(db.draft_snapshot_sync(did)[2]["missing_since"])

            # 2) Wartezeit-Test: BRV fehlt bei t=1000 (1. Obs), taucht bei t+12h wieder auf -> missing_since zurückgesetzt!
            live_miss = {
                "ALP": _alliance(1001, "ALP", "Alpha"),
                "CRN2": _alliance(1003, "CRN2", "Carina Renamed"),
                "DLT": _alliance(1004, "DLT", "Delta"),
            }
            fake_rename.pro.alliances = AsyncMock(return_value=live_miss)
            asyncio.run(cog.check_draft_health(guild, now=1000.0))
            self.assertEqual(db.draft_snapshot_sync(did)[2]["missing_obs"], 1)
            self.assertIsNone(db.draft_snapshot_sync(did)[3]["missing_since"])  # Umbenennung kein Fehlen!

            fake_rename.pro.alliances = AsyncMock(return_value=dict(live_miss, BRV=_alliance(1002, "BRV", "Bravo")))
            asyncio.run(cog.check_draft_health(guild, now=1000.0 + 12 * 3600))
            self.assertIsNone(db.draft_snapshot_sync(did)[2]["missing_since"])
            self.assertEqual(db.draft_snapshot_sync(did)[2]["missing_obs"], 0)

            # 3) Jetzt fehlt BRV wirklich >= 24 h (t=50000 -> t+12h -> t+24h+60s)
            fake_rename.pro.alliances = AsyncMock(return_value=live_miss)
            self.assertEqual(asyncio.run(cog.check_draft_health(guild, now=50000.0))["dissolved"], 0)
            self.assertEqual(asyncio.run(cog.check_draft_health(guild, now=50000.0 + 12 * 3600))["dissolved"], 0)
            self.assertEqual(asyncio.run(cog.check_draft_health(guild, now=50000.0 + 24 * 3600 + 60))["dissolved"], 1)
            cog._admin.assert_awaited()
            # Ab b3 (Phase 2) handelt die Automatik bei running: Slot auf dissolved, Gebiete frei!
            slot_brv = db.draft_slots_sync(did)[1]
            self.assertEqual(slot_brv["status"], "dissolved")
            self.assertEqual(json.loads(slot_brv["picks"]), [])

            # 4) 2c: Wiederholter Check nach Meldung ruft pro.players() NICHT erneut auf (0 Last!)
            cog._admin.reset_mock()
            fake_rename.pro.players.reset_mock()
            self.assertEqual(asyncio.run(cog.check_draft_health(guild, now=50000.0 + 30 * 3600))["dissolved"], 0)
            fake_rename.pro.players.assert_not_awaited()
            cog._admin.assert_not_awaited()

    def test_2c_merge_detection_pauses_skips_non_draft_for_single_shrunk_and_detects_ba_and_c(self):
        did = setup_running_draft(796, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4)])
        db.save_draft_snapshot_sync(did, [
            (1, "ALP", 1001, 11, [11, 12, 13, 14, 15]),
            (2, "BRV", 1002, 21, [21, 22, 23, 24, 25]),
            (3, "CRN", 1003, 31, [31, 32, 33, 34, 35]),
            (4, "DLT", 1004, 41, [41, 42, 43, 44, 45]),
        ])
        fake_rename = MagicMock()
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)
        guild = MagicMock(id=796)

        # 2c: Nur 1 Draft-Allianz (BRV) schrumpft -> Nicht-Draft-Allianz EXTR (ID 8888) darf NICHT abgefragt werden,
        # und zwischen den Draft-Abrufen gibt es HEALTH_PAUSE!
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": _alliance(1001, "ALP", "Alpha", players=22),
            "BRV": _alliance(1002, "BRV", "Bravo", players=2),
            "CRN": _alliance(1003, "CRN", "Carina", players=20),
            "DLT": _alliance(1004, "DLT", "Delta", players=20),
            "EXTR": _alliance(8888, "EXTR", "Extra Unrelated", players=30),
        })
        fetched_ids = []

        async def fake_players(aid, **_kw):
            fetched_ids.append(aid)
            return {
                1001: {p: _player(p, f"P{p}", "ALP") for p in (11, 12, 13, 14, 15, 21, 22, 23)},
                1003: {p: _player(p, f"P{p}", "CRN") for p in (31, 32, 33, 34, 35)},
                1004: {p: _player(p, f"P{p}", "DLT") for p in (41, 42, 43, 44, 45)},
            }.get(aid, {})

        fake_rename.pro.players = AsyncMock(side_effect=fake_players)
        sleeps = []
        with patch.object(draft.asyncio, "sleep", side_effect=lambda s: sleeps.append(s)):
            res_ba = asyncio.run(cog.check_draft_health(guild, now=2100.0))
        self.assertEqual(res_ba["merges"], 1)
        self.assertNotIn(8888, fetched_ids)            # 2c: Nicht-Draft-Allianz wurde geschont!
        self.assertGreaterEqual(len(sleeps), 2)        # 2c: Pause zwischen den pro.players()-Abrufen!
        self.assertEqual(db.draft_snapshot_sync(did)[2]["merge_alerted_tag"], "ALP")

        # Danach 0 weitere pro.players()-Abrufe, solange kein neuer Vorfall dazukommt!
        fetched_ids.clear()
        cog._admin.reset_mock()
        with patch.object(draft, "HEALTH_PAUSE", 0):
            self.assertEqual(asyncio.run(cog.check_draft_health(guild, now=2200.0))["merges"], 0)
        self.assertEqual(fetched_ids, [])

        # Fall 3 (A + B -> neue Allianz C): CRN und DLT verschwinden BEIDE -> jetzt wird NEWC (9001) gescannt & erkannt!
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": _alliance(1001, "ALP", "Alpha", players=25),
            "BRV": _alliance(1002, "BRV", "Bravo", players=2),
            "NEWC": _alliance(9001, "NEWC", "New Combined", players=15),
        })
        fake_rename.pro.players = AsyncMock(side_effect=lambda aid, **_kw: {
            1001: {p: _player(p, f"P{p}", "ALP") for p in (11, 12, 13, 14, 15, 21, 22, 23)},
            9001: {p: _player(p, f"P{p}", "NEWC") for p in (31, 32, 33, 41, 42, 43, 44)},
        }.get(aid, {}))
        with patch.object(draft, "HEALTH_PAUSE", 0):
            res_c = asyncio.run(cog.check_draft_health(guild, now=2300.0))
        self.assertEqual(res_c["merges"], 1)
        self.assertEqual(db.draft_snapshot_sync(did)[3]["merge_alerted_tag"], "NEWC")
        self.assertEqual(db.draft_snapshot_sync(did)[4]["merge_alerted_tag"], "NEWC")


if __name__ == "__main__":
    unittest.main()
