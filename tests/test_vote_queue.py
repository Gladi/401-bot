"""Paket 9: Warteschleife im Admin-Votes-Panel - Zeitpunkt und Grund je wartendem Vorschlag, „Start now“ mit
Rückfrage, Pause überspringbar, 30-Tage-RoE-Sperre nur mit Begründung, nie zwei laufende in einer Kammer, dringende
Neustart-Abstimmungen mit Hinweis parallel."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, panels, votes as vt  # noqa: E402
from bot401.cogs import votes as votes_mod  # noqa: E402
from bot401.texts import T  # noqa: E402

DAY = vt.DAY
NOW = 1_800_000_000.0


def vote(kind, status, start, end, roe=False, result=None, runoff_of=None):
    return {"kind": kind, "status": status, "start_at": start, "end_at": end, "roe": roe,
            "result": json.dumps(result) if result else None, "runoff_of": runoff_of}


class BlockerTests(unittest.TestCase):
    def test_reasons(self):
        passed = {"tag": vt.TAG_PASSED}
        b = vt.start_blockers("senate", False, [vote("senate", "done", NOW - 3 * DAY, NOW - 2 * DAY)], NOW, 7)
        self.assertEqual(b, {"running": False, "roe_running": False, "gap_until": NOW + 5 * DAY, "roe_until": None})
        b = vt.start_blockers("senate", False, [vote("senate", "running", NOW - DAY, NOW + DAY)], NOW, 7)
        self.assertTrue(b["running"])
        b = vt.start_blockers("senate", True, [vote("admiral", "running", NOW - DAY, NOW + DAY, roe=True)], NOW, 7)
        self.assertEqual((b["running"], b["roe_running"]), (False, True))
        b = vt.start_blockers("senate", False, [vote("admiral", "running", NOW - DAY, NOW + DAY, roe=True)], NOW, 7)
        self.assertFalse(b["roe_running"])                                    # keine RoE-Änderung: andere Kammer egal
        b = vt.start_blockers("senate", True, [vote("admiral", "done", NOW - 10 * DAY, NOW - 9 * DAY, True, passed)],
                              NOW, 7)
        self.assertEqual((b["gap_until"], b["roe_until"]), (None, NOW + 20 * DAY))
        b = vt.start_blockers("senate", False, [vote("senate", "done", NOW - 3 * DAY, NOW - 2 * DAY, runoff_of=1)],
                              NOW, 7)
        self.assertIsNone(b["gap_until"])                                      # Stichwahl zählt nicht für die Pause
        # gleiche Regeln wie earliest_start
        hist = [vote("senate", "done", NOW - 10 * DAY, NOW - 2 * DAY, True, passed)]
        b = vt.start_blockers("senate", True, hist, NOW, 7)
        self.assertEqual(vt.earliest_start("senate", True, hist, NOW, 7), max(b["gap_until"], b["roe_until"]))

    def test_panel_has_queue_button(self):
        _embed, view = panels.panel_message("admin")
        self.assertIn("b401:panel:admin:queue", [c.custom_id for c in view.children])
        self.assertIn("Vote queue", _embed.description)


class QueueFlowTests(unittest.TestCase):
    gid = 9101

    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("votes", "vote_proposals", "sheet_settings"):
                conn.execute(f"DELETE FROM {tbl}")
        self.cog = votes_mod.VotesCog(MagicMock())
        self.cog.start_vote = AsyncMock(return_value=77)
        self.cog._admin = AsyncMock()
        self.patch = patch.object(votes_mod, "is_admin", return_value=True)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def proposal(self, kind="senate", roe=False):
        pid = db.create_proposal_sync(self.gid, kind, 1, "ABC", f"Prop {kind}", "Text", json.dumps(["Yes", "No"]), roe)
        db.update_proposal_sync(pid, status="queued", requested_at=time.time())
        return pid

    def done_vote(self, kind, days_ago, roe=False, passed=False):
        pid = db.create_proposal_sync(self.gid, kind, 1, "ABC", "Old", "T", json.dumps(["Yes", "No"]), roe)
        now = time.time()
        vid = db.create_vote_sync(self.gid, kind, pid, "Old", json.dumps(["Yes", "No"]), roe, now - days_ago * DAY - DAY,
                                  now - days_ago * DAY, "[]", "", "{}")
        db.update_vote_sync(vid, status="done", result=json.dumps({"tag": vt.TAG_PASSED if passed else vt.TAG_DECLINED}))
        return vid

    def interaction(self):
        i = MagicMock()
        i.guild_id, i.user.id, i.user.mention = self.gid, 5, "<@5>"
        i.guild.id = self.gid
        i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
        i.response.send_modal, i.edit_original_response = AsyncMock(), AsyncMock()
        return i

    def test_list_shows_time_and_reason(self):
        self.done_vote("senate", 2)
        self.proposal("senate")
        i = self.interaction()
        asyncio.run(self.cog.open_queue(i))
        embed = i.response.send_message.call_args.kwargs["embed"]
        self.assertIn("PROP-", embed.description)
        self.assertIn("pause after the last vote", embed.description)
        view = i.response.send_message.call_args.kwargs["view"]
        self.assertEqual(len(view.children), 1)                                 # Auswahl „Start now“

    def test_empty_and_admin_only(self):
        i = self.interaction()
        asyncio.run(self.cog.open_queue(i))
        self.assertEqual(i.response.send_message.call_args.kwargs["embed"].description, T["vote_queue_empty"])
        with patch.object(votes_mod, "is_admin", return_value=False):
            i = self.interaction()
            asyncio.run(self.cog.open_queue(i))
            self.assertEqual(i.response.send_message.call_args.args[0], T["admin_only"])

    def test_start_now_skips_the_pause(self):
        self.done_vote("senate", 2)
        pid = self.proposal("senate")
        i = self.interaction()
        asyncio.run(self.cog.queue_start_prompt(i, pid))
        text = i.response.send_message.call_args.args[0]
        self.assertIn("skips the pause", text)
        view = i.response.send_message.call_args.kwargs["view"]
        self.assertIsNone(view.reason)
        asyncio.run(self.cog.start_queued_now(self.interaction(), pid))
        self.cog.start_vote.assert_awaited_once()
        log = self.cog._admin.call_args.args[1]
        self.assertEqual(log.title, T["votelog_t_queue_started"])

    def test_roe_lock_needs_a_reason(self):
        self.done_vote("admiral", 10, roe=True, passed=True)                   # Sperre kammerübergreifend
        pid = self.proposal("senate", roe=True)
        i = self.interaction()
        asyncio.run(self.cog.queue_start_prompt(i, pid))
        modal = i.response.send_modal.call_args.args[0]
        self.assertIsInstance(modal, votes_mod.RoeOverrideModal)
        i = self.interaction()                                                  # ohne Begründung: wieder das Formular
        asyncio.run(self.cog.start_queued_now(i, pid))
        i.response.send_modal.assert_awaited_once()
        self.cog.start_vote.assert_not_awaited()
        asyncio.run(self.cog.start_queued_now(self.interaction(), pid, "War declared, cannot wait 30 days"))
        self.cog.start_vote.assert_awaited_once()
        log = self.cog._admin.call_args.args[1]
        self.assertEqual(log.title, T["votelog_t_roe_overridden"])
        self.assertIn("War declared", str(log.to_dict()))

    def test_never_two_in_one_chamber(self):
        pid_run = db.create_proposal_sync(self.gid, "senate", 1, "ABC", "Run", "T", json.dumps(["Yes", "No"]), False)
        db.create_vote_sync(self.gid, "senate", pid_run, "Run", json.dumps(["Yes", "No"]), False, time.time(),
                            time.time() + DAY, "[]", "", "{}")
        pid = self.proposal("senate")
        i = self.interaction()
        asyncio.run(self.cog.queue_start_prompt(i, pid))
        self.assertIn(T["vote_queue_cannot"], i.response.send_message.call_args.args[0])
        asyncio.run(self.cog.start_queued_now(self.interaction(), pid))
        self.cog.start_vote.assert_not_awaited()
        # die andere Kammer ist frei
        pid2 = self.proposal("admiral")
        i = self.interaction()
        asyncio.run(self.cog.queue_start_prompt(i, pid2))
        self.assertIn("Start the vote", i.response.send_message.call_args.args[0])

    def test_urgent_restart_vote_shows_parallel_note(self):
        pid_run = db.create_proposal_sync(self.gid, "senate", 1, "ABC", "Run", "T", json.dumps(["Yes", "No"]), False)
        running = db.create_vote_sync(self.gid, "senate", pid_run, "Run", json.dumps(["Yes", "No"]), False,
                                      time.time(), time.time() + DAY, "[]", "", "{}")
        pid = db.create_proposal_sync(self.gid, "admin", 1, "Admin", "Restart?", "T", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(self.gid, "admin", pid, "Restart?", json.dumps(["Yes", "No"]), False, time.time(),
                                  time.time() + DAY, "[]", "", "{}")
        db.update_vote_sync(vid, draft_restart_id=3, settings=json.dumps(
            {"voters": "senate", "mode": "secret", "quorum": True, "channel": 1}))
        guild = MagicMock(id=self.gid)
        embed, _view = asyncio.run(self.cog.vote_message(guild, db.get_vote_sync(vid), db.get_proposal_sync(pid)))
        note = [f.value for f in embed.fields if f.name == "⚡"]
        self.assertEqual(note, [T["vote_parallel_note"].format(refs=vt.vote_ref(running))])
        embed, _view = asyncio.run(self.cog.vote_message(guild, db.get_vote_sync(running), db.get_proposal_sync(pid_run)))
        self.assertFalse([f for f in embed.fields if f.name == "⚡"])


if __name__ == "__main__":
    unittest.main()
