"""Absicherung Abstimmungen (Runde 44): Kanal-Ausfallsicherheit, everyone-Basis, Kartensperren und Kleinigkeiten.
Rein offline, ausschließlich erfundene Allianz-Kürzel (ALPHA, BRAVO, CHARLIE, DELTA), keine Wortlaut-Tests."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import _testenv  # noqa: F401

from bot401 import db, settings as st, votes as vt  # noqa: E402
from bot401.cogs import votes  # noqa: E402


class FakeVoteChannel:
    def __init__(self, cid: int, fail_delete: bool = False):
        self.id = cid
        self.mention = f"<#{cid}>"
        self.fail_delete = fail_delete
        self.messages = {}
        self._next_id = cid * 10
        self.deleted_attempts = []

    async def send(self, content=None, *, embed=None, view=None, allowed_mentions=None):
        await asyncio.sleep(0.005)
        self._next_id += 1
        mid = self._next_id
        self.messages[mid] = {"content": content, "embed": embed, "view": view,
                              "allowed_mentions": allowed_mentions, "alive": True}
        return MagicMock(id=mid, jump_url=f"https://example.invalid/{self.id}/{mid}")

    async def fetch_message(self, mid: int):
        await asyncio.sleep(0.005)
        if mid not in self.messages or not self.messages[mid]["alive"]:
            raise discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Message")
        return MagicMock(id=mid)

    def get_partial_message(self, mid: int):
        ch = self
        pm = MagicMock(id=mid, jump_url=f"https://example.invalid/{ch.id}/{mid}")

        async def edit(*, embed=None, view=None, content=None):
            await asyncio.sleep(0.005)
            if mid not in ch.messages or not ch.messages[mid]["alive"]:
                raise discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Message")
            ch.messages[mid]["embed"] = embed
            ch.messages[mid]["view"] = view

        async def delete():
            ch.deleted_attempts.append(mid)
            if ch.fail_delete:
                raise discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Permissions")
            if mid not in ch.messages or not ch.messages[mid]["alive"]:
                raise discord.NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Message")
            ch.messages[mid]["alive"] = False

        pm.edit = AsyncMock(side_effect=edit)
        pm.delete = AsyncMock(side_effect=delete)
        return pm


def make_votes_cog(guild=None):
    bot = MagicMock()
    bot.guilds = [guild] if guild is not None else []
    bot.get_cog = MagicMock(return_value=None)
    c = votes.VotesCog(bot)
    c._sizes_at = time.time()
    c._admin = AsyncMock()
    c.notes = AsyncMock()
    return c


class ChannelResilienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def test_f6b_running_vote_finishes_when_channel_missing_and_catches_up_archive_and_card(self):
        gid = 8101
        now = time.time()
        ch_prop = FakeVoteChannel(51)
        ch_vote = FakeVoteChannel(101)
        ch_arch = MagicMock(spec=discord.ForumChannel, id=301)
        ch_map = {51: ch_prop}  # senate_voting (101) und vote_archive (301) fehlen!

        guild = MagicMock(id=gid)
        guild.get_channel = lambda cid: ch_map.get(cid)
        guild.get_channel_or_thread = lambda cid: ch_map.get(cid)

        db.set_config_sync(gid, {
            st.channel_key("senate_proposals"): "51",
            st.channel_key("senate_voting"): "101",
            st.channel_key("vote_archive"): "301",
        })
        pid = db.create_proposal_sync(gid, "senate", 101, "ALPHA", "Missing Channel Vote", "Body", '["Yes", "No"]', False)
        vid = db.create_vote_sync(gid, "senate", pid, "Missing Channel Vote", '["Yes", "No"]', False,
                                  now - 3 * vt.DAY, now - 60, '["ALPHA"]', "", '{"101": "ALPHA"}')
        db.update_vote_sync(vid, message_id=1011,
                            settings=json.dumps({"voters": "senate", "mode": "open", "quorum": False}))
        db.update_proposal_sync(pid, status="voting", vote_id=vid, message_id=511)
        ch_prop.messages[511] = {"embed": MagicMock(), "view": MagicMock(), "alive": True}
        ch_vote.messages[1011] = {"embed": MagicMock(), "view": MagicMock(), "alive": True}
        db.put_ballot_sync(vid, "101", 101, "ALPHA", "open:0")

        c = make_votes_cog(guild)
        c.check_seats = AsyncMock(return_value=[])
        c.archive = AsyncMock(side_effect=lambda g, p, v, r, tag:
                              MagicMock(id=8881, jump_url="https://example.invalid/arch/8881")
                              if 301 in ch_map else None)

        # 1) Laufende Abstimmung wird trotz fehlender Kanäle ausgewertet; Admin-Hinweis genau 1×
        asyncio.run(c.tick.coro(c))
        v_done = db.get_vote_sync(vid)
        self.assertEqual(v_done["status"], "done")
        self.assertIsNone(v_done["archive_id"])
        self.assertEqual(c._admin.await_count, 1)

        # 2) Zweiter Takt bei weiterhin fehlenden Kanälen wiederholt den Admin-Hinweis nicht
        asyncio.run(c.tick.coro(c))
        self.assertEqual(c._admin.await_count, 1)

        # 3) Kanäle sind wieder da -> nächster Takt holt Archiv und Karten-Abschluss nach!
        ch_map[101] = ch_vote
        ch_map[301] = ch_arch
        asyncio.run(c.tick.coro(c))
        self.assertEqual(db.get_vote_sync(vid)["archive_id"], 8881)
        self.assertEqual(db.get_proposal_sync(pid)["archive_id"], 8881)
        self.assertIsNone(ch_vote.messages[1011]["view"])

    def test_f6b_queued_proposal_does_not_start_while_channel_missing(self):
        gid = 8102
        ch_map = {}  # keine Kanäle da
        guild = MagicMock(id=gid)
        guild.get_channel = lambda cid: ch_map.get(cid)
        guild.get_channel_or_thread = lambda cid: ch_map.get(cid)
        db.set_config_sync(gid, {
            st.channel_key("senate_proposals"): "52",
            st.channel_key("senate_voting"): "102",
            st.channel_key("vote_archive"): "302",
        })
        pid = db.create_proposal_sync(gid, "senate", 101, "ALPHA", "Queued Prop", "Body", '["Yes", "No"]', False)
        db.update_proposal_sync(pid, status="queued", requested_at=time.time() - 10)

        c = make_votes_cog(guild)
        c.start_vote = AsyncMock()
        asyncio.run(c.tick.coro(c))
        c.start_vote.assert_not_awaited()
        self.assertEqual(db.get_proposal_sync(pid)["status"], "queued")


if __name__ == "__main__":
    unittest.main()
