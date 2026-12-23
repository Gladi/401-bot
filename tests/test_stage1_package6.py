"""Stufe 1, Paket 6: Erinnerungen aller Abstimmungen beim Ende löschen (6.2, mehrere je Abstimmung) und Karten von
Admin-Abstimmungen CARD_KEEP nach dem Ende entfernen (6.1, nur archiviert und mit erledigtem Neustart)."""
import asyncio
import json
import time
import unittest
from unittest.mock import MagicMock

import _testenv  # noqa: F401

from bot401 import db, votes as vt  # noqa: E402
from bot401.cogs import votes  # noqa: E402
from test_votes_hardening import FakeVoteChannel, make_votes_cog  # noqa: E402


def _admin_vote(gid, ch, end_at, status="done", archive=8800, restart_draft=None):
    pid = db.create_proposal_sync(gid, "admin", 900, "Admin", "Poll", "Body", '["Yes", "No"]', False)
    vid = db.create_vote_sync(gid, "admin", pid, "Poll", '["Yes", "No"]', False, end_at - 3600, end_at, "[]", "",
                              '{"101": "ALPHA"}')
    db.update_vote_sync(vid, status=status, message_id=ch._next_id + 1, archive_id=archive, closed_at=end_at,
                        settings=json.dumps({"voters": "everyone", "mode": "open", "quorum": False, "channel": ch.id}),
                        draft_restart_id=restart_draft)
    ch.messages[ch._next_id + 1] = {"alive": True}
    ch._next_id += 1
    db.update_proposal_sync(pid, status="done", vote_id=vid, closed_at=end_at)
    return vid


class Package6Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def test_reminder_ids_collects_list_and_old_column(self):
        self.assertEqual(votes.reminder_ids({"reminder_ids": "[1, 2]", "reminder_id": 3}), [1, 2, 3])
        self.assertEqual(votes.reminder_ids({"reminder_ids": None, "reminder_id": 2}), [2])
        self.assertEqual(votes.reminder_ids({"reminder_ids": "[2]", "reminder_id": 2}), [2])

    def test_delete_reminders_removes_all_and_keeps_failures_for_retry(self):
        gid, ch = 8601, FakeVoteChannel(8601)
        c = make_votes_cog(MagicMock(id=gid))
        c.vote_channel = MagicMock(return_value=ch)
        vid = _admin_vote(gid, ch, time.time())
        for mid in (11, 12):
            ch.messages[mid] = {"alive": True}
        db.update_vote_sync(vid, reminder_ids="[11, 12]", reminder_id=12)
        self.assertTrue(asyncio.run(c.delete_reminders(MagicMock(id=gid), db.get_vote_sync(vid))))
        row = db.get_vote_sync(vid)
        self.assertEqual((row["reminder_ids"], row["reminder_id"]), (None, None))
        self.assertFalse(ch.messages[11]["alive"] or ch.messages[12]["alive"])
        db.update_vote_sync(vid, reminder_ids="[13]", reminder_id=13)
        ch.fail_delete = True
        self.assertFalse(asyncio.run(c.delete_reminders(MagicMock(id=gid), db.get_vote_sync(vid))))
        self.assertEqual(db.get_vote_sync(vid)["reminder_ids"], "[13]")

    def test_tick_cleanup_deletes_leftover_reminders_of_finished_votes_at_once(self):
        gid, ch = 8602, FakeVoteChannel(8602)
        c = make_votes_cog(MagicMock(id=gid))
        c.vote_channel = MagicMock(return_value=ch)
        now = time.time()
        vid = _admin_vote(gid, ch, now - 60)
        ch.messages[21] = {"alive": True}
        db.update_vote_sync(vid, reminder_id=21)
        asyncio.run(c.remove_closed_cards(MagicMock(id=gid), {}, now))
        self.assertFalse(ch.messages[21]["alive"])
        self.assertIsNotNone(db.get_vote_sync(vid)["message_id"])       # Karte bleibt noch (CARD_KEEP)

    def test_admin_card_goes_after_card_keep_only_when_archived(self):
        gid, ch = 8603, FakeVoteChannel(8603)
        c = make_votes_cog(MagicMock(id=gid))
        c.vote_channel = MagicMock(return_value=ch)
        now = time.time()
        old = _admin_vote(gid, ch, now - vt.CARD_KEEP - 10)
        fresh = _admin_vote(gid, ch, now - vt.CARD_KEEP + 600)
        unarchived = _admin_vote(gid, ch, now - vt.CARD_KEEP - 10, archive=None)
        running = _admin_vote(gid, ch, now - vt.CARD_KEEP - 10, status="running")
        asyncio.run(c.remove_closed_cards(MagicMock(id=gid), {}, now))
        self.assertIsNone(db.get_vote_sync(old)["message_id"])
        for vid in (fresh, unarchived, running):
            self.assertIsNotNone(db.get_vote_sync(vid)["message_id"], vid)

    def test_admin_card_without_closed_at_uses_end_time(self):
        gid, ch = 8604, FakeVoteChannel(8604)
        c = make_votes_cog(MagicMock(id=gid))
        c.vote_channel = MagicMock(return_value=ch)
        now = time.time()
        vid = _admin_vote(gid, ch, now - 5 * vt.DAY)
        with db._conn() as conn:
            conn.execute("UPDATE votes SET closed_at = NULL WHERE id = ?", (vid,))
        asyncio.run(c.remove_closed_cards(MagicMock(id=gid), {}, now))
        self.assertIsNone(db.get_vote_sync(vid)["message_id"])            # wie Karte #1 live: beim ersten Lauf weg

    def test_restart_vote_card_waits_until_restart_handled(self):
        gid, ch = 8605, FakeVoteChannel(8605)
        c = make_votes_cog(MagicMock(id=gid))
        c.vote_channel = MagicMock(return_value=ch)
        now = time.time()
        did = db.create_draft_sync(gid, "15", "202701212000", [(1, "ALPHA", 5)])
        vid = _admin_vote(gid, ch, now - vt.CARD_KEEP - 10, restart_draft=did)
        db.update_draft_sync(did, restart_vote_id=vid, restart_handled=2)
        asyncio.run(c.remove_closed_cards(MagicMock(id=gid), {}, now))
        self.assertIsNotNone(db.get_vote_sync(vid)["message_id"])
        db.update_draft_sync(did, restart_handled=1)
        asyncio.run(c.remove_closed_cards(MagicMock(id=gid), {}, now))
        self.assertIsNone(db.get_vote_sync(vid)["message_id"])


if __name__ == "__main__":
    unittest.main()
