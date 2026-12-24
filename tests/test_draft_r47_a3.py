"""Runde 47 Stufe a3_v2: Senats-Neustart mit allen 4 Korrekturen aus Review 47:
- 2a: Startet von unveränderlicher initial_ranking (missed()/swap_slots-Strafen werden NICHT übernommen)
- 2b: ID-basierte Ranking-Prüfung (umbenannte Allianz bleibt erhalten, nur aufgelöste fällt weg)
- 2c: Zwischenzustand restart_handled=2 + atomares create_restarted_draft + Fault-Injection-Harness mitten im Neustart
- 2d: Background-Task in end_vote() blockiert andere Abstimmungen nicht
Rein offline, nur erfundene Kürzel (ALP, BRV, BRV2, CRN, DLT, ECH)."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, sheets, stfc, votes as vt  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from test_draft_amend_hardening import _SimulatedCrash, make_cog, setup_running_draft  # noqa: E402
from test_territory import I  # noqa: E402


def _alliance(aid: int, tag: str, name: str):
    return stfc.AllianceInfo(alliance_id=aid, tag=tag, name=name, server=401, power=1000, rank=1, players=20)


def _create_restart_vote(gid: int, draft_id: int, status: str, result: dict = None) -> int:
    pid = db.create_proposal_sync(gid, "admin", 900, "Admin", "Restart?", "Text", json.dumps(["Yes", "No"]), False)
    vid = db.create_vote_sync(gid, "admin", pid, "Restart?", json.dumps(["Yes", "No"]), False,
                              time.time() - 3600, time.time() - 10, json.dumps(["ALP"]), "", json.dumps({"101": "ALP"}))
    db.update_vote_sync(vid, message_id=8810, draft_restart_id=draft_id)
    if status in ("done", "cancelled"):
        db.finish_vote_sync(vid, status, json.dumps(result or {}))
    db.update_draft_sync(draft_id, restart_vote_id=vid, restart_handled=0)
    return vid


class SenateRestartExecR47Tests(unittest.TestCase):
    @patch.object(__import__('bot401.cogs.rename', fromlist=['x']), "AUTO_ALLIANCE_ACTIONS", True)  # v6: Umbenennung umgesetzt
    def test_2a_and_2b_restart_ignores_missed_swaps_and_keeps_renamed_alliance_by_id(self):
        db.init()
        db.upsert_alliance_identities_sync([
            (1001, "ALP", "Alpha"), (1002, "BRV", "Bravo"), (1003, "CRN", "Carina"),
            (1004, "DLT", "Delta"), (1005, "ECH", "Echo"),
        ])
        did = setup_running_draft(781, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4), (5, "ECH", 4)])
        # 2a: CRN (Rang 3) verpasst zweimal die Frist und rutscht in draft_slots auf Rang 5 ab!
        db.swap_slots_sync(did, 3, 4)               # Paket 4: feste Zeilen - CRN (Zeile 3) tauscht zweimal die Position
        db.swap_slots_sync(did, 3, 5)
        self.assertEqual([s["tag"] for s in db.draft_slots_sync(did)], ["ALP", "BRV", "DLT", "ECH", "CRN"])

        # 2b: BRV (ID 1002) benennt sich in BRV2 um; DLT (ID 1004) löst sich auf!
        vid = _create_restart_vote(781, did, "done", {"tag": vt.TAG_PASSED, "winner": 0})
        fake_rename = MagicMock()
        fake_rename.pro.alliances = AsyncMock(return_value={
            "ALP": _alliance(1001, "ALP", "Alpha"),
            "BRV2": _alliance(1002, "BRV2", "Bravo New"),   # gleiche ID 1002!
            "CRN": _alliance(1003, "CRN", "Carina"),
            "ECH": _alliance(1005, "ECH", "Echo"),
        })
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_rename if name == "RenameCog" else None)
        cog.reset_channels = AsyncMock(return_value=[])
        cog.kickoff = AsyncMock()
        guild = MagicMock(id=781)

        cog.ranking_post_of = AsyncMock(return_value=(4242,))    # Rangliste vom Einfrieren
        with patch.object(draft, "_channel", return_value=None):
            restarted = asyncio.run(cog.handle_restart_vote(guild, db.get_vote_sync(vid)))
        self.assertTrue(restarted)
        self.assertEqual(cog.reset_channels.await_args.kwargs["keep_territory"], (4242,))   # bleibt beim Neustart

        new_d = db.current_draft_sync(781)
        self.assertIsNotNone(new_d)
        self.assertNotEqual(new_d["id"], did)
        # 2a: CRN steht wieder auf Rang 3 (5 Gebiete), NICHT auf Rang 5!
        # 2b: BRV2 bleibt auf Rang 2 erhalten (NICHT gestrichen!), DLT fliegt raus, ECH rückt auf Rang 4 (4 Gebiete)!
        self.assertEqual([(s["rank"], s["tag"], s["count"]) for s in db.draft_slots_sync(new_d["id"])],
                         [(1, "ALP", 5), (2, "BRV2", 5), (3, "CRN", 5), (4, "ECH", 4)])
        old_d = db.get_draft_sync(did)
        self.assertEqual(old_d["status"], "cancelled")
        self.assertEqual(old_d["restart_handled"], 1)
        self.assertEqual(old_d["restart_new_draft_id"], new_d["id"])

    def test_2c_fault_injection_crash_between_cancel_and_create_recovers_cleanly(self):
        did = setup_running_draft(782, [(1, "ALP", 5), (2, "BRV", 5)])
        vid = _create_restart_vote(782, did, "done", {"tag": vt.TAG_PASSED, "winner": 0})
        guild = MagicMock(id=782)

        # Prozess 1: stürzt exakt in check_ranking_live (NACH Abbruch, VOR create_restarted_draft) ab!
        cog1 = make_cog()
        cog1.check_ranking_live = AsyncMock(side_effect=_SimulatedCrash("SIGKILL mid-restart"))
        cog1.reset_channels = AsyncMock(return_value=[])
        cog1.kickoff = AsyncMock()

        with self.assertRaises(_SimulatedCrash):
            asyncio.run(cog1.handle_restart_vote(guild, db.get_vote_sync(vid)))

        # Erwarteter Zustand direkt nach dem Absturz (2c):
        # alter Draft cancelled, restart_handled == 2 (in_progress), restart_new_draft_id IS NULL,
        # Admin-Log bereits geschrieben, keine Locks gehalten!
        mid = db.get_draft_sync(did)
        self.assertEqual(mid["status"], "cancelled")
        self.assertEqual(mid["restart_handled"], 2)
        self.assertIsNone(mid["restart_new_draft_id"])
        self.assertIsNone(db.current_draft_sync(782))
        self.assertFalse(cog1.start_lock.locked())
        self.assertFalse(cog1.lock.locked())
        cog1._admin.assert_awaited()

        # Prozess 2 (Neustart des Bots): recover_after_restart() vollendet den Neustart genau einmal!
        cog2 = make_cog()
        cog2.bot.guilds = [guild]
        cog2.reset_channels = AsyncMock(return_value=[])
        cog2.kickoff = AsyncMock()
        asyncio.run(cog2.recover_after_restart())

        after = db.get_draft_sync(did)
        new_d = db.current_draft_sync(782)
        self.assertIsNotNone(new_d)
        self.assertEqual(after["restart_handled"], 1)
        self.assertEqual(after["restart_new_draft_id"], new_d["id"])
        cog2.kickoff.assert_awaited_once()

        # Zweites recover_after_restart() ist ein No-Op (kein Duplikat!)
        cog2.kickoff.reset_mock()
        asyncio.run(cog2.recover_after_restart())
        cog2.kickoff.assert_not_awaited()

    def test_2d_schedule_restart_vote_runs_as_background_task_non_blocking(self):
        did = setup_running_draft(783, [(1, "ALP", 5), (2, "BRV", 5)])
        vid = _create_restart_vote(783, did, "done", {"tag": vt.TAG_DECLINED, "winner": 1})
        guild = MagicMock(id=783)

        async def run():
            gate = asyncio.Event()
            done = asyncio.Event()
            cog = make_cog()

            async def slow_handle(g, v):
                await gate.wait()
                res = await draft.DraftCog.handle_restart_vote(cog, g, v)
                done.set()
                return res

            cog.handle_restart_vote = slow_handle
            task = cog.schedule_restart_vote(guild, db.get_vote_sync(vid))
            self.assertIsInstance(task, asyncio.Task)
            # Sofort zurückgekehrt, obwohl handle_restart_vote noch auf gate wartet (non-blocking für end_vote!)
            self.assertFalse(task.done())
            gate.set()
            await asyncio.wait_for(done.wait(), timeout=2.0)
            await task
            self.assertEqual(db.get_draft_sync(did)["restart_handled"], 1)
            self.assertEqual(len(cog._restart_tasks), 0)

        asyncio.run(run())

    def test_senate_yes_after_done_cleans_qoda_outbox_and_marks_final_post(self):
        did = setup_running_draft(784, [(1, "ALP", 5), (2, "BRV", 5)])
        db.update_draft_sync(did, status="done", finished_at=time.time() - 10, final_message_id=9901,
                             qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="keep")
        db.queue_row_sync(sheets.QODA, ["15", "ALP", "BRV", "", "added by the bot"])
        vid = _create_restart_vote(784, did, "done", {"tag": vt.TAG_PASSED, "winner": 0})

        cog = make_cog()
        cog.reset_channels = AsyncMock(return_value=[])
        cog.kickoff = AsyncMock()
        final_ch = MagicMock()
        final_msg = MagicMock(edit=AsyncMock())
        final_ch.get_partial_message.return_value = final_msg

        with patch.object(draft, "_channel", return_value=final_ch):
            asyncio.run(cog.handle_restart_vote(MagicMock(id=784), db.get_vote_sync(vid)))

        self.assertEqual(db.get_draft_sync(did)["status"], "cancelled")
        self.assertEqual([r for _id, tab, r in db.pending_rows_sync() if tab == sheets.QODA], [])
        final_msg.edit.assert_awaited_once()
        self.assertIsNotNone(db.current_draft_sync(784))

    def test_2a_wait_race_manual_cancel_and_new_draft_not_overwritten_by_old_yes(self):
        # Wartezeit-Test (24 h Abstimmung): Admin bricht manuell ab und startet Draft #2, bevor die Abstimmung endet.
        did1 = setup_running_draft(785, [(1, "ALP", 5), (2, "BRV", 5)])
        vid = _create_restart_vote(785, did1, "running")
        cog = make_cog()
        cog.reset_channels = AsyncMock(return_value=[])
        cog.kickoff = AsyncMock()
        guild = MagicMock(id=785)

        # Admin macht /draft cancel -> entwaffnet die laufende Neustart-Abstimmung
        inter = MagicMock(guild_id=785, guild=guild, user=MagicMock(id=900, mention="<@900>"))
        inter.response = MagicMock(send_message=AsyncMock(), is_done=MagicMock(return_value=False))
        with patch.object(draft, "_channel", return_value=None):
            asyncio.run(draft.DraftCog.cancel.callback(cog, inter))
        self.assertEqual(db.get_draft_sync(did1)["status"], "cancelled")
        self.assertEqual(db.get_draft_sync(did1)["restart_handled"], 1)

        # Admin startet manuell Draft #2
        did2 = setup_running_draft(785, [(1, "ALP", 5), (2, "BRV", 5)])

        # Später endet die alte Abstimmung mit Ja (und selbst wenn restart_handled noch 0 wäre!)
        db.update_draft_sync(did1, restart_handled=0)
        db.finish_vote_sync(vid, "done", json.dumps({"tag": vt.TAG_PASSED, "winner": 0}))
        restarted = asyncio.run(cog.handle_restart_vote(guild, db.get_vote_sync(vid)))
        self.assertFalse(restarted)
        cog.reset_channels.assert_not_awaited()
        cog.kickoff.assert_not_awaited()
        # Es läuft weiterhin exakt nur der manuelle Draft #2!
        self.assertEqual(db.current_draft_sync(785)["id"], did2)
        self.assertEqual(db.get_draft_sync(did2)["status"], "running")
        self.assertEqual(db.get_draft_sync(did1)["restart_handled"], 1)

    def test_2b_wait_race_done_draft_qoda_history_already_synced_keeps_same_season_qoda(self):
        # Wartezeit-Test (24 h Abstimmung): Draft #1 beendet und Qoda History schon ins Sheet synchronisiert ("15, ALP, BRV").
        did = setup_running_draft(786, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4)])
        db.update_draft_sync(did, status="done", finished_at=time.time() - 60,
                             qoda_a="ALP", qoda_b="BRV", a_choice="keep", b_choice="keep")
        vid = _create_restart_vote(786, did, "done", {"tag": vt.TAG_PASSED, "winner": 0})

        fake_sheet = MagicMock()
        # Qoda History enthält schon Saison 15 (bereits vor Senats-Entscheidung gesynct!)
        fake_sheet.client.values = AsyncMock(return_value=[
            ["Season", "Alliance A", "Alliance B", "Passed", "Note"],
            ["14", "ZED1", "ZED2", "", "old"],
            ["15", "ALP", "BRV", "", "added by the bot"],
        ])
        cog = make_cog()
        cog.bot.get_cog = MagicMock(side_effect=lambda name: fake_sheet if name == "SheetCog" else None)
        cog.reset_channels = AsyncMock(return_value=[])
        cog.kickoff = AsyncMock()

        with patch.object(draft, "_channel", return_value=None):
            restarted = asyncio.run(cog.handle_restart_vote(MagicMock(id=786), db.get_vote_sync(vid)))
        self.assertTrue(restarted)
        new_d = db.current_draft_sync(786)
        # Saison 15 wurde aus der Historie gefiltert -> ALP und BRV bleiben Qoda A/B (NICHT CRN/DLT!)
        self.assertEqual((new_d["qoda_a"], new_d["qoda_b"]), ("ALP", "BRV"))

    def test_2d_and_2e3_tick_schedules_background_task_and_cancelled_vote_logs_cancelled(self):
        did = setup_running_draft(787, [(1, "ALP", 5), (2, "BRV", 5)])
        vid = _create_restart_vote(787, did, "cancelled", {})
        guild = MagicMock(id=787)

        async def run():
            cog = make_cog()
            scheduled = []
            orig = cog.schedule_restart_vote

            def spy(g, v):
                t = orig(g, v)
                scheduled.append(t)
                return t

            cog.schedule_restart_vote = spy
            await cog._check_pending_restarts(guild, inline=False)
            self.assertEqual(len(scheduled), 1)
            await scheduled[0]
            self.assertEqual(db.get_draft_sync(did)["restart_handled"], 1)
            self.assertEqual(db.get_draft_sync(did)["status"], "running")
            # 2e.3: abgebrochene Abstimmung meldet "cancelled", nicht "did not pass"
            msg = cog._admin.await_args.args[1]
            self.assertIn("cancelled", msg.casefold())

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
