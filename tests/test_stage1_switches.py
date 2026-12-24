"""Stufe 1: Schalter für die v6-Automatik (b3/b4 und c1-c3) und v6-Korrektur (wieder da, Snapshot-Upsert,
frische Prüfung vor der Ausführung)."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, sheets, stfc  # noqa: E402
from bot401.cogs import draft, rename  # noqa: E402
from test_draft_amend_hardening import make_cog, setup_running_draft  # noqa: E402
from test_territory import I  # noqa: E402

DAY = 24 * 3600


def _alliance(aid: int, tag: str, name: str, players: int = 20):
    return stfc.AllianceInfo(alliance_id=aid, tag=tag, name=name, server=401, power=1000, rank=1, players=players)


SPEC = [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4)]
SNAP = [(1, "ALP", 1001, 11, [11, 12, 13, 14, 15]),
        (2, "BRV", 1002, 21, [21, 22, 23, 24, 25]),
        (3, "CRN", 1003, 31, [31, 32, 33, 34, 35]),
        (4, "DLT", 1004, 41, [41, 42, 43, 44, 45])]
ALL = {"ALP": _alliance(1001, "ALP", "Alpha"), "BRV": _alliance(1002, "BRV", "Bravo"),
       "CRN": _alliance(1003, "CRN", "Carina"), "DLT": _alliance(1004, "DLT", "Delta")}


def _cog_with(alliances):
    fake_rename = MagicMock()
    fake_rename.pro.players = AsyncMock(return_value={})
    fake_rename.pro.alliances = AsyncMock(return_value=alliances)
    cog = make_cog()
    cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)
    return cog, fake_rename


def _texts(cog):
    return [c.args[1] for c in cog._admin.await_args_list]


class Switch1Tests(unittest.TestCase):
    def test_on_by_default_since_package_4(self):
        self.assertTrue(draft.AUTO_HEALTH_ACTIONS)

    @patch.object(draft, "AUTO_HEALTH_ACTIONS", False)
    def test_off_reports_dissolution_but_changes_nothing(self):
        did = setup_running_draft(1901, SPEC)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps([I["E"], I["F"]]), picked_at=2.0)
        db.save_draft_snapshot_sync(did, SNAP)
        missing = {k: v for k, v in ALL.items() if k != "BRV"}
        cog, _ = _cog_with(missing)
        guild = MagicMock(id=1901)
        with patch.object(draft, "HEALTH_PAUSE", 0):
            asyncio.run(cog.check_draft_health(guild, now=1000.0))
            res = asyncio.run(cog.check_draft_health(guild, now=1000.0 + DAY + 60))
        self.assertEqual(res["dissolved"], 1)
        self.assertTrue(any("missing on stfc.pro" in x for x in _texts(cog)))
        slot = db.draft_slots_sync(did)[1]
        self.assertEqual(slot["status"], "done")                # nichts ausgeführt
        self.assertEqual(json.loads(slot["picks"]), [I["E"], I["F"]])
        self.assertIsNone(db.draft_snapshot_sync(did)[2]["action_applied_at"])
        # direkter Aufruf (z. B. über /draft resume) tut ebenfalls nichts
        self.assertFalse(asyncio.run(cog.apply_dissolution(guild, did, 2)))
        self.assertEqual(asyncio.run(cog.apply_merge(guild, did, 1, 2)), "skipped")

    def test_back_needs_two_observations_a_day_apart_then_clears_alert(self):
        did = setup_running_draft(1902, SPEC)
        db.save_draft_snapshot_sync(did, SNAP)
        db.update_slot_identity_sync(did, 2, dissolve_alerted_at=500.0, missing_since=100.0, missing_obs=3)
        cog, _ = _cog_with(ALL)
        guild = MagicMock(id=1902)
        with patch.object(draft, "HEALTH_PAUSE", 0):
            asyncio.run(cog.check_draft_health(guild, now=10_000.0))
            snap = db.draft_snapshot_sync(did)[2]
            self.assertEqual(snap["present_obs"], 1)
            self.assertIsNotNone(snap["dissolve_alerted_at"])  # eine Beobachtung reicht nicht
            asyncio.run(cog.check_draft_health(guild, now=10_000.0 + 3600))
            self.assertIsNotNone(db.draft_snapshot_sync(did)[2]["dissolve_alerted_at"])  # Abstand zu kurz
            asyncio.run(cog.check_draft_health(guild, now=10_000.0 + DAY + 1))
        snap = db.draft_snapshot_sync(did)[2]
        self.assertIsNone(snap["dissolve_alerted_at"])
        self.assertEqual(snap["present_obs"], 0)
        self.assertTrue(any("is back on stfc.pro" in x for x in _texts(cog)))

    def test_back_counter_resets_when_missing_again(self):
        did = setup_running_draft(1903, SPEC)
        db.save_draft_snapshot_sync(did, SNAP)
        db.update_slot_identity_sync(did, 2, dissolve_alerted_at=500.0, missing_since=100.0, missing_obs=3)
        cog, fake = _cog_with(ALL)
        guild = MagicMock(id=1903)
        with patch.object(draft, "HEALTH_PAUSE", 0):
            asyncio.run(cog.check_draft_health(guild, now=10_000.0))
            fake.pro.alliances = AsyncMock(return_value={k: v for k, v in ALL.items() if k != "BRV"})
            asyncio.run(cog.check_draft_health(guild, now=10_000.0 + 3600))
            self.assertEqual(db.draft_snapshot_sync(did)[2]["present_obs"], 0)
            fake.pro.alliances = AsyncMock(return_value=ALL)
            asyncio.run(cog.check_draft_health(guild, now=10_000.0 + DAY + 1))
        self.assertIsNotNone(db.draft_snapshot_sync(did)[2]["dissolve_alerted_at"])

    @patch.object(draft, "AUTO_HEALTH_ACTIONS", False)    # nur Erkennung: Alarm wird zurückgesetzt, nichts ausgeführt
    def test_merge_back_requires_more_than_five_and_under_sixty_percent_at_target(self):
        did = setup_running_draft(1904, SPEC)
        db.save_draft_snapshot_sync(did, SNAP)
        ev = {"kind": "into_draft", "src_rank": 2, "src_tag": "BRV", "dst_rank": 1, "dst_tag": "ALP", "ratio": 0.8}
        db.update_slot_identity_sync(did, 2, merge_alerted_tag="ALP", merge_event_json=json.dumps(ev))
        cog, fake = _cog_with(ALL)                          # BRV wieder mit 20 Mitgliedern
        guild = MagicMock(id=1904)
        fake.pro.players = AsyncMock(return_value={21: 1, 22: 1, 23: 1, 24: 1, 99: 1})   # 4/5 = 80 % noch bei ALP
        with patch.object(draft, "HEALTH_PAUSE", 0):
            asyncio.run(cog.check_draft_health(guild, now=10_000.0))
            asyncio.run(cog.check_draft_health(guild, now=10_000.0 + DAY + 1))
            self.assertEqual(db.draft_snapshot_sync(did)[2]["merge_alerted_tag"], "ALP")
            fake.pro.players = AsyncMock(return_value={21: 1, 99: 1, 98: 1})             # 1/5 = 20 %
            asyncio.run(cog.check_draft_health(guild, now=20_000.0 + 2 * DAY))
            asyncio.run(cog.check_draft_health(guild, now=20_000.0 + 3 * DAY + 1))
        self.assertIsNone(db.draft_snapshot_sync(did)[2]["merge_alerted_tag"])

    def test_back_after_executed_action_hints_restore_once(self):
        did = setup_running_draft(1905, SPEC)
        db.save_draft_snapshot_sync(did, SNAP)
        db.update_slot_sync(did, 2, status="dissolved", picks="[]")
        db.update_slot_identity_sync(did, 2, dissolve_alerted_at=500.0, action_applied_at=600.0)
        cog, _ = _cog_with(ALL)
        guild = MagicMock(id=1905)
        with patch.object(draft, "HEALTH_PAUSE", 0):
            for now in (10_000.0, 10_000.0 + DAY + 1, 10_000.0 + 2 * DAY + 2):
                asyncio.run(cog.check_draft_health(guild, now=now))
        hints = [x for x in _texts(cog) if "/draft restore BRV" in x]
        self.assertEqual(len(hints), 1)
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "dissolved")

    @patch.object(draft, "AUTO_HEALTH_ACTIONS", True)
    def test_flush_checks_fresh_before_executing(self):
        did = setup_running_draft(1906, SPEC)
        db.save_draft_snapshot_sync(did, SNAP)
        db.update_slot_identity_sync(did, 2, dissolve_alerted_at=500.0, missing_since=100.0, missing_obs=3)
        cog, fake = _cog_with(ALL)                          # beim Nachholen ist BRV wieder da
        guild = MagicMock(id=1906)
        asyncio.run(cog.flush_pending_health_actions(guild, did))
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "waiting")
        fake.pro.alliances = AsyncMock(return_value=None)   # stfc.pro nicht erreichbar -> auch nichts
        asyncio.run(cog.flush_pending_health_actions(guild, did))
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "waiting")
        fake.pro.alliances = AsyncMock(return_value={k: v for k, v in ALL.items() if k != "BRV"})
        asyncio.run(cog.flush_pending_health_actions(guild, did))
        self.assertEqual(db.draft_slots_sync(did)[1]["status"], "dissolved")


class SnapshotUpsertTests(unittest.TestCase):
    def test_upsert_keeps_alerts_backups_and_never_blanks_members(self):
        did = setup_running_draft(1911, SPEC)
        self.assertEqual(db.save_draft_snapshot_sync(did, SNAP), 4)
        db.update_slot_identity_sync(did, 2, prev_picks='["x"]', dissolve_alerted_at=5.0)
        n = db.save_draft_snapshot_sync(did, [(2, "BRV", None, None, []), (3, "CRN", 1003, 31, [31, 36])])
        self.assertEqual(n, 4)
        snap = db.draft_snapshot_sync(did)
        self.assertEqual(snap[2]["prev_picks"], '["x"]')
        self.assertEqual(snap[2]["dissolve_alerted_at"], 5.0)
        self.assertEqual(snap[2]["stfc_id"], 1002)
        self.assertEqual(snap[2]["members"], [21, 22, 23, 24, 25])
        self.assertEqual(snap[3]["members"], [31, 36])
        self.assertEqual(len(snap), 4)

    def test_missing_start_snapshot_is_caught_up_in_health_check(self):
        did = setup_running_draft(1912, SPEC)
        db.save_draft_snapshot_sync(did, [(1, "ALP", None, None, []), (2, "BRV", None, None, []),
                                          (3, "CRN", 1003, 31, [31, 32]), (4, "DLT", None, None, [])])
        db.update_slot_identity_sync(did, 2, prev_picks='["keep"]')
        cog, fake = _cog_with(ALL)
        fake.pro.players = AsyncMock(return_value={7: MagicMock(rank="Admiral", player_id=7),
                                                   8: MagicMock(rank="Operative", player_id=8)})
        guild = MagicMock(id=1912)
        with patch.object(draft, "HEALTH_PAUSE", 0), patch.object(draft, "SNAPSHOT_PAUSE", 0):
            asyncio.run(cog.check_draft_health(guild, now=1000.0))
        snap = db.draft_snapshot_sync(did)
        self.assertTrue(all(db.snapshot_complete(e) for e in snap.values()))
        self.assertEqual(snap[2]["prev_picks"], '["keep"]')
        self.assertEqual(snap[3]["members"], [31, 32])     # vollständige Ränge werden nicht neu geholt
        self.assertTrue(any("completed later" in x for x in _texts(cog)))

    def test_snapshot_keeps_ranking_tag_after_rename(self):
        did = setup_running_draft(1913, SPEC)
        renamed = dict(ALL)
        renamed.pop("BRV")
        renamed["BRV2"] = _alliance(1002, "BRV2", "Bravo Two")
        with db._conn() as conn:
            conn.execute("UPDATE drafts SET initial_ranking = ? WHERE id = ?", (json.dumps(
                [{"rank": r, "tag": t, "stfc_id": sid} for r, t, sid, _a, _m in SNAP]), did))
        cog, fake = _cog_with(renamed)
        fake.pro.players = AsyncMock(return_value={8: MagicMock(rank="Operative", player_id=8)})
        with patch.object(draft, "SNAPSHOT_PAUSE", 0):
            asyncio.run(cog.capture_snapshot(MagicMock(id=1913), did))
        self.assertEqual(db.draft_snapshot_sync(did)[2]["tag"], "BRV")   # Slot-Kürzel, sonst findet b3 den Slot nicht

    def test_kickoff_pings_admins_when_snapshot_incomplete(self):
        did = setup_running_draft(1914, SPEC)
        db.update_draft_sync(did, status="launching")
        cog = make_cog()
        cog.capture_snapshot = AsyncMock(return_value=0)
        cog.post_ranking = AsyncMock()
        cog.refresh_qoda_history = AsyncMock()
        asyncio.run(cog.kickoff(MagicMock(id=1914), did, []))
        call = next(c for c in cog._admin.await_args_list if "incomplete" in c.args[1])
        self.assertTrue(call.kwargs.get("ping"))


class Switch2Tests(unittest.TestCase):
    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("alliance_identities", "alliances", "members", "state", "roe_pending",
                        "pending_admiral_links"):
                try:
                    conn.execute(f"DELETE FROM {tbl}")
                except Exception:
                    pass

    def _cog(self, gid, alliances, players):
        bot = MagicMock()
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"ALP": sheets.Alliance("Alpha Prime", "ALP", "AdmOne", 101)}
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)
        cog.pro.alliances = AsyncMock(return_value=alliances)
        cog.pro.players = AsyncMock(return_value=players)
        guild = MagicMock(id=gid, forums=[])
        guild.get_member = MagicMock(return_value=None)
        guild.get_channel = MagicMock(return_value=None)
        return cog, guild, fake_sheet

    def test_off_reports_rename_once_and_keeps_applied_tag(self):
        self.assertFalse(rename.AUTO_ALLIANCE_ACTIONS)
        gid = 1921
        db.upsert_alliance_identities_sync([(1010, "ALP", "Alpha Prime")])
        db.save_alliances_sync([("ALP", "Alpha Prime", "AdmOne", 101, "", None)])
        db.save_member_sync(gid, 101, 401, "ALP", "AdmOne", 1101)
        cog, guild, fake_sheet = self._cog(gid, {"ALP2": stfc.AllianceInfo(1010, "ALP2", "Alpha Two", 401)}, {})
        admin_ch = MagicMock(send=AsyncMock())
        with patch.object(rename, "admin_channel", return_value=admin_ch), patch.object(rename, "PAUSE_SECONDS", 0):
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 0)
            self.assertEqual(asyncio.run(cog.check_alliance_changes(guild)), 0)
        self.assertEqual(admin_ch.send.await_count, 1)
        self.assertIn("switched off", admin_ch.send.await_args.kwargs["embed"].description)
        self.assertEqual(db.get_member_sync(gid, 101)["tag"], "ALP")
        self.assertIn("ALP", fake_sheet.alliances)
        self.assertEqual(db.get_alliance_identity_sync(1010)["applied_tag"], "ALP")
        cog.pro.players.assert_not_awaited()
        self.assertEqual(db.pending_roe_rows_sync(gid), [])

    def test_off_reports_stable_leader_change_once_without_handover(self):
        gid = 1922
        t0 = 1_700_000_000.0
        db.upsert_alliance_identities_sync([(2001, "ALP", "Alpha Prime")])
        db.update_alliance_identity_sync(2001, admiral_player_id=1001, admiral_name="OldAdm")
        db.save_alliances_sync([("ALP", "Alpha Prime", "AdmOne", 101, "", None)])
        new_adm = stfc.Player(player_id=2002, name="NewAdm", tag="ALP", rank="Admiral", level=50,
                              joined="2026-01-01", server=401)
        cog, guild, fake_sheet = self._cog(gid, {"ALP": stfc.AllianceInfo(2001, "ALP", "Alpha Prime", 401)},
                                           {2002: new_adm})
        cog.apply_leadership_change = AsyncMock()
        admin_ch = MagicMock(send=AsyncMock())
        with patch.object(rename, "admin_channel", return_value=admin_ch), patch.object(rename, "PAUSE_SECONDS", 0):
            for now in (t0, t0 + 49 * 3600, t0 + 73 * 3600):
                self.assertEqual(asyncio.run(cog.check_leadership_changes(guild, now=now)), 0)
        cog.apply_leadership_change.assert_not_awaited()
        self.assertEqual(admin_ch.send.await_count, 1)
        self.assertIn("NewAdm", admin_ch.send.await_args.kwargs["embed"].description)
        self.assertEqual(db.get_alliance_identity_sync(2001)["admiral_player_id"], 1001)

    def test_off_skips_roe_pending_reminders_and_link_resolution(self):
        gid = 1923
        db.add_roe_pending_sync(gid, "ALP", 1010, "rename_and_leader", requested_at=time.time() - 10 * 86400)
        cog, guild, _ = self._cog(gid, {}, {})
        self.assertEqual(asyncio.run(cog.process_roe_pending_reminders(guild)), 0)
        self.assertEqual(db.pending_roe_rows_sync(gid)[0]["reminders"], 0)
        self.assertEqual(asyncio.run(cog.resolve_pending_admiral_links(guild)), 0)


if __name__ == "__main__":
    unittest.main()
