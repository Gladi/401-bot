"""To-do 37 (2026-12-20): sichtbare Nummern PROP-0001 / VOTE-0001, Karten neu posten, gelöschte Karten erkennen."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

import discord  # noqa: E402

from bot401 import db, votes as vt  # noqa: E402
from bot401.cogs import votes  # noqa: E402
from bot401.texts import T  # noqa: E402


def not_found():
    return discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Message")


class RefTests(unittest.TestCase):
    def test_refs(self):
        self.assertEqual(vt.prop_ref(1), "PROP-0001")
        self.assertEqual(vt.vote_ref(12345), "VOTE-12345")

    def test_parse(self):
        for text, want in (("PROP-0003", ("prop", 3)), ("prop-3", ("prop", 3)), ("VOTE-0012", ("vote", 12)),
                           ("vote 7", ("vote", 7)), ("#4", ("prop", 4)), ("4", ("prop", 4)), (" 0005 ", ("prop", 5))):
            self.assertEqual(vt.parse_ref(text), want, text)
        for text in ("", "ROE-0001", "PROP-", "0", "VOTE-0", "abc", "PROP-1x", None):
            self.assertIsNone(vt.parse_ref(text), text)


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def cog(self, channel):
        c = votes.VotesCog.__new__(votes.VotesCog)
        c._error_notice, c._seat_check, c._support_retry = {}, {}, {}
        c._seat_lock, c._card_locks = asyncio.Lock(), {}
        c._channel_missing, c._pending_refresh = set(), set()
        c._admin = AsyncMock()
        c.card = AsyncMock(return_value=(MagicMock(), MagicMock()))
        c.vote_message = AsyncMock(return_value=(MagicMock(), MagicMock()))
        c.vote_channel = MagicMock(return_value=channel)
        votes._channel = MagicMock(return_value=channel)
        return c

    @staticmethod
    def channel(new_id=900):
        ch = MagicMock()
        ch.send = AsyncMock(return_value=MagicMock(id=new_id, jump_url="https://discord.example/m"))
        old = MagicMock()
        old.delete = AsyncMock()
        old.edit = AsyncMock(side_effect=not_found())
        ch.get_partial_message = MagicMock(return_value=old)
        ch.fetch_message = AsyncMock(side_effect=not_found())
        return ch

    def setUp(self):
        self._orig_channel = votes._channel

    def tearDown(self):
        votes._channel = self._orig_channel

    def test_deleted_proposal_card_is_posted_again(self):
        ch = self.channel(901)
        c = self.cog(ch)
        pid = db.create_proposal_sync(41, "senate", 1, "FED", "Title", "Text", '["Yes", "No"]', False)
        db.update_proposal_sync(pid, message_id=500)
        asyncio.run(c.refresh_card(MagicMock(id=41), pid))          # edit -> 404 -> neu posten
        self.assertEqual(db.get_proposal_sync(pid)["message_id"], 901)
        self.assertEqual(c._admin.await_args.args[1].title, T["votelog_t_card_missing"])
        self.assertIn("PROP-", c._admin.await_args.args[1].fields[0].value)

    def test_closed_proposal_card_gone_is_only_forgotten(self):
        ch = self.channel()
        c = self.cog(ch)
        pid = db.create_proposal_sync(42, "senate", 1, "FED", "Title", "Text", '["Yes", "No"]', False)
        db.update_proposal_sync(pid, message_id=500, status="expired", closed_at=time.time())
        asyncio.run(c.refresh_card(MagicMock(id=42), pid))
        self.assertIsNone(db.get_proposal_sync(pid)["message_id"])
        ch.send.assert_not_awaited()
        c._admin.assert_not_awaited()

    def test_running_vote_card_check_reposts_and_keeps_vote(self):
        ch = self.channel(902)
        c = self.cog(ch)
        now = time.time()
        pid = db.create_proposal_sync(43, "senate", 1, "FED", "Title", "Text", '["Yes", "No"]', False)
        vid = db.create_vote_sync(43, "senate", pid, "Title", '["Yes", "No"]', False, now, now + 3600, "[]", "", "{}")
        db.update_vote_sync(vid, message_id=600)
        p, v = db.get_proposal_sync(pid), db.get_vote_sync(vid)
        asyncio.run(c.check_card(MagicMock(id=43), p, v))
        v2 = db.get_vote_sync(vid)
        self.assertEqual(v2["message_id"], 902)
        self.assertEqual((v2["status"], v2["end_at"]), (v["status"], v["end_at"]))
        self.assertIn("VOTE-", c._admin.await_args.args[1].fields[0].value)

    def test_card_check_without_rights_does_nothing(self):
        ch = self.channel()
        ch.fetch_message = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="x"), "no"))
        c = self.cog(ch)
        pid = db.create_proposal_sync(44, "senate", 1, "FED", "Title", "Text", '["Yes", "No"]', False)
        db.update_proposal_sync(pid, message_id=500)
        asyncio.run(c.check_card(MagicMock(id=44), db.get_proposal_sync(pid), None))
        ch.send.assert_not_awaited()
        self.assertEqual(db.get_proposal_sync(pid)["message_id"], 500)

    def test_existing_card_is_left_alone(self):
        ch = self.channel()
        ch.fetch_message = AsyncMock(return_value=MagicMock())
        c = self.cog(ch)
        pid = db.create_proposal_sync(45, "senate", 1, "FED", "Title", "Text", '["Yes", "No"]', False)
        db.update_proposal_sync(pid, message_id=500)
        asyncio.run(c.check_card(MagicMock(id=45), db.get_proposal_sync(pid), None))
        ch.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()


class EveryoneTests(unittest.TestCase):
    """To-do 29 (2026-12-20): Admin-Abstimmung für alle, die den Kanal sehen."""

    @classmethod
    def setUpClass(cls):
        db.init()

    @staticmethod
    def member(uid, bot=False):
        return MagicMock(id=uid, bot=bot)

    def setup_guild(self, gid, members, can_see):
        channel = MagicMock(id=7)
        channel.permissions_for = lambda m: MagicMock(view_channel=m.id in can_see)
        channel.send = AsyncMock(return_value=MagicMock(id=1))
        guild = MagicMock(id=gid, members=members)
        guild.get_channel = MagicMock(return_value=channel)
        return guild, channel

    def cog(self):
        c = votes.VotesCog.__new__(votes.VotesCog)
        c._error_notice, c._seat_check, c._support_retry = {}, {}, {}
        c._seat_lock, c._card_locks = asyncio.Lock(), {}
        c._channel_missing, c._pending_refresh = set(), set()
        c._admin = AsyncMock()
        return c

    def test_start_snapshot_and_later_voter(self):
        ms = [self.member(1), self.member(2), self.member(3, bot=True), self.member(4)]
        guild, channel = self.setup_guild(51, ms, can_see={1, 2, 3})
        c = self.cog()
        o = {"voters": "everyone", "channel": 7, "mode": "open", "quorum": False}
        seats = asyncio.run(c.seats_for(guild, o, []))
        self.assertEqual(sorted(seats), ["1", "2"])                      # kein Bot, nur wer den Kanal sieht
        self.assertEqual(vt.eligible_at_end("everyone", seats), 2)
        now = time.time()
        pid = db.create_proposal_sync(51, "admin", 1, "Admin", "T", "X", '["Yes", "No"]', False)
        vid = db.create_vote_sync(51, "admin", pid, "T", '["Yes", "No"]', False, now, now + 99, "[]", "",
                                  json.dumps(seats))
        db.update_vote_sync(vid, settings=json.dumps(o))
        v = db.get_vote_sync(vid)
        c.vote_channel = MagicMock(return_value=channel)
        self.assertIsNone(asyncio.run(c.everyone_seat(guild, v, o, ms[3])))   # sieht den Kanal (noch) nicht
        channel.permissions_for = lambda m: MagicMock(view_channel=True)       # später Zugang bekommen
        self.assertEqual(asyncio.run(c.everyone_seat(guild, v, o, ms[3]))[0], "4")
        self.assertIsNone(asyncio.run(c.everyone_seat(guild, v, o, ms[2])))   # Bots nie
        seats_now = json.loads(db.get_vote_sync(vid)["seats"])
        self.assertEqual(vt.eligible_at_end("everyone", seats_now), 3)        # Basis wächst mit, nie über 100 %
        self.assertEqual(asyncio.run(c.check_seats(guild, db.get_vote_sync(vid))), [])   # kein Sitzabgleich

    def test_reminder_pings_here(self):
        ms = [self.member(1)]
        guild, channel = self.setup_guild(52, ms, can_see={1})
        c = self.cog()
        c.vote_channel = MagicMock(return_value=channel)
        now = time.time()
        pid = db.create_proposal_sync(52, "admin", 1, "Admin", "T", "X", '["Yes", "No"]', False)
        vid = db.create_vote_sync(52, "admin", pid, "T", '["Yes", "No"]', False, now, now + 99, "[]", "", '{"1": "–"}')
        db.update_vote_sync(vid, settings='{"voters": "everyone", "channel": 7, "mode": "open", "quorum": false}')
        asyncio.run(c.remind(guild, db.get_vote_sync(vid)))
        text = channel.send.await_args.args[0]
        mentions = channel.send.await_args.kwargs["allowed_mentions"]
        self.assertTrue(text.startswith("⏰ @here "))
        self.assertTrue(mentions.everyone)
        self.assertFalse(mentions.roles)
