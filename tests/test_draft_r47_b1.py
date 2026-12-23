"""Runde 47 Stufe b1_v2 (vor a3_v2): ID-Speicherung bei /draft ranking, ID-basierte Ranking-Prüfung (2b: Umbenennung
wird NICHT gestrichen!), unveränderliche initial_ranking gegen missed()-Tausch (2a-Basis), Start-Snapshot (stfc_id +
player_id in Bot-DB, nicht im Sheet) – rein offline, nur erfundene Kürzel (ALP, BRV, CRN, DLT, BRV2)."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, stfc  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import make_cog, make_interaction, setup_running_draft  # noqa: E402


def _alliance(aid: int, tag: str, name: str, power: int = 1000):
    return stfc.AllianceInfo(alliance_id=aid, tag=tag, name=name, server=401, power=power, rank=1, players=20)


def _player(pid: int, name: str, tag: str, rank: str = "Operative"):
    return stfc.Player(player_id=pid, name=name, tag=tag, rank=rank, level=50, joined="2026-01-01")


class IdentitySnapshotAndRankingR47Tests(unittest.TestCase):
    @patch.object(__import__('bot401.cogs.rename', fromlist=['x']), "AUTO_ALLIANCE_ACTIONS", True)  # v6: Umbenennung umgesetzt
    def test_write_ranking_stores_stfc_ids_and_renamed_alliance_is_kept_not_dropped(self):
        db.init()
        cog = make_cog(with_map=True)
        fake_sheet = MagicMock()
        fake_sheet.settings = {"draft_hours": 16, "draft_remind_hours": 8, "draft_lead_days": 10}
        fake_sheet.client.replace = AsyncMock()
        fake_rename = MagicMock()
        # 1) Beim /draft ranking am 07.01. heißen die Allianzen ALP, BRV, CRN, DLT
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": _alliance(1001, "ALP", "Alpha", 4000),
            "BRV": _alliance(1002, "BRV", "Bravo", 3000),
            "CRN": _alliance(1003, "CRN", "Carina", 2000),
            "DLT": _alliance(1004, "DLT", "Delta", 1000),
        })
        cog.bot.get_cog = MagicMock(side_effect=lambda name: (
            fake_sheet if name == "SheetCog" else fake_rename if name == "RenameCog" else None
        ))
        with patch.object(draft, "forum_map", return_value={"ALP": 1, "BRV": 2, "CRN": 3, "DLT": 4}):
            rows = asyncio.run(cog.write_ranking(MagicMock(id=791)))
        self.assertEqual([r[2] for r in rows], ["ALP", "BRV", "CRN", "DLT"])
        self.assertEqual(db.alliance_id_map_sync()["BRV"], 1002)

        # 2) Bis zum /draft start benennt sich BRV (ID 1002) in BRV2 um, und CRN (ID 1003) löst sich auf!
        fake_sheet.client.values = AsyncMock(side_effect=lambda tab: (
            [["Rank", "Territories", "Alliance", "Picks", "Status"],
             ["1", "5", "ALP", "", ""],
             ["2", "5", "BRV", "", ""],
             ["3", "5", "CRN", "", ""],
             ["4", "4", "DLT", "", ""]]
            if tab == "Territory Draft"
            else [["Season", "Alliance A", "Alliance B", "Passed", "Note"]]
        ))
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": _alliance(1001, "ALP", "Alpha", 4000),
            "BRV2": _alliance(1002, "BRV2", "Bravo Renamed", 3100),  # gleiche stfc_id 1002!
            "DLT": _alliance(1004, "DLT", "Delta", 1000),
        })

        inter = make_interaction(791, 900, admin=True)
        asyncio.run(draft.DraftCog.start.callback(cog, inter, "15", "2027-02-01"))
        view = inter.followup.send.call_args.kwargs["view"]
        # BRV2 bleibt auf Rang 2 erhalten (NICHT gestrichen!), CRN fliegt raus, DLT rückt auf Rang 3 (5 Gebiete)
        self.assertEqual(view.plan["slots"], [(1, "ALP", 5), (2, "BRV2", 5), (3, "DLT", 5)])
        self.assertEqual(view.plan["dropped"], ["CRN"])
        self.assertEqual(view.plan["renamed"], [("BRV", "BRV2")])
        self.assertEqual([(e["rank"], e["tag"], e["stfc_id"]) for e in view.plan["initial_ranking"]],
                         [(1, "ALP", 1001), (2, "BRV2", 1002), (3, "DLT", 1004)])

    def test_capture_snapshot_and_initial_ranking_survive_slot_swaps_and_outage(self):
        did = setup_running_draft(792, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)])
        fake_rename = MagicMock()
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": _alliance(1001, "ALP", "Alpha"),
            "BRV": _alliance(1002, "BRV", "Bravo"),
            "CRN": _alliance(1003, "CRN", "Carina"),
        })
        fake_rename.pro.players = AsyncMock(side_effect=lambda aid, **_kw: {
            1001: {11: _player(11, "AdmA", "ALP", "Admiral"), 12: _player(12, "MemA", "ALP")},
            1002: {21: _player(21, "AdmB", "BRV", "Admiral"), 22: _player(22, "MemB", "BRV")},
            1003: {31: _player(31, "AdmC", "CRN", "Admiral")},
        }.get(aid))
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)

        with patch.object(draft, "SNAPSHOT_PAUSE", 0):
            saved = asyncio.run(cog.capture_snapshot(MagicMock(id=792), did))
        self.assertEqual(saved, 3)

        # Verpasste Frist tauscht Rang 1 und 2 in draft_slots
        db.swap_slots_sync(did, 1, 2)
        self.assertEqual([s["tag"] for s in db.draft_slots_sync(did)], ["BRV", "ALP", "CRN"])

        # initial_ranking und Start-Snapshot bleiben UNVERÄNDERT auf der ursprünglich gezogenen Rangliste!
        init = json.loads(db.get_draft_sync(did)["initial_ranking"])
        self.assertEqual([(e["rank"], e["tag"], e["stfc_id"]) for e in init],
                         [(1, "ALP", 1001), (2, "BRV", 1002), (3, "CRN", 1003)])
        snap = db.draft_snapshot_sync(did)
        self.assertEqual((snap[1]["tag"], snap[1]["stfc_id"], snap[1]["admiral_player_id"], sorted(snap[1]["members"])),
                         ("ALP", 1001, 11, [11, 12]))

        # Bei stfc.pro-Ausfall bleibt der gespeicherte Snapshot erhalten
        fake_rename.pro.alliances = AsyncMock(return_value=None)
        self.assertEqual(asyncio.run(cog.capture_snapshot(MagicMock(id=792), did)), 0)
        self.assertEqual(db.draft_snapshot_sync(did)[1]["stfc_id"], 1001)

    def test_2c_and_2e2_snapshot_pauses_between_players_and_clean_tag_retirement(self):
        db.init()
        # 2e.2: Allianz 5001 hatte Tag ZED1; später übernimmt 5002 das Tag ZED1 (5001 nicht mehr gelistet)
        db.upsert_alliance_identities_sync([(5001, "ZED1", "Old Zed")])
        db.upsert_alliance_identities_sync([(5002, "ZED1", "New Zed")])
        with db._conn() as conn:
            old_tag = conn.execute("SELECT tag FROM alliance_identities WHERE stfc_id = 5001").fetchone()[0]
        self.assertFalse(old_tag.startswith("__REASSIGN_"), old_tag)
        self.assertEqual(old_tag, "#5001:ZED1")
        self.assertEqual(db.alliance_id_map_sync()["ZED1"], 5002)
        self.assertNotIn("#5001:ZED1", db.alliance_id_map_sync())

        # 2c: capture_snapshot legt zwischen den pro.players()-Aufrufen eine Pause (SNAPSHOT_PAUSE) ein
        did = setup_running_draft(793, [(1, "ZED1", 5), (2, "ZED2", 5)])
        fake_rename = MagicMock()
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ZED1": _alliance(5002, "ZED1", "New Zed"),
            "ZED2": _alliance(5003, "ZED2", "Zed Two"),
        })
        fake_rename.pro.players = AsyncMock(return_value={})
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)
        sleeps = []

        async def fake_sleep(sec):
            sleeps.append(sec)

        with patch.object(draft.asyncio, "sleep", side_effect=fake_sleep):
            asyncio.run(cog.capture_snapshot(MagicMock(id=793), did))
        self.assertEqual(len(sleeps), 1)
        self.assertGreater(sleeps[0], 0)


if __name__ == "__main__":
    unittest.main()
