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


class EveryoneBaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    @staticmethod
    def member(uid, bot=False):
        return MagicMock(id=uid, bot=bot)

    def make_guild(self, gid, members, can_see, chunked=True):
        ch = FakeVoteChannel(7000 + gid % 100)
        ch.permissions_for = lambda m: MagicMock(
            view_channel=(m.id in can_see or m.id == 9999), send_messages=True, embed_links=True
        )
        g = MagicMock(id=gid, members=members, me=self.member(9999, bot=True), chunked=chunked)
        g.get_channel = MagicMock(return_value=ch)
        g.get_channel_or_thread = MagicMock(return_value=None)
        return g, ch

    def test_f5a_show_my_vote_does_not_inflate_everyone_base(self):
        gid = 8201
        can_see = {1, 2}
        ms = [self.member(1), self.member(2), self.member(3), self.member(4)]
        g, ch = self.make_guild(gid, ms, can_see, chunked=True)
        c = make_votes_cog(g)
        c.vote_channel = MagicMock(return_value=ch)
        c.archive = AsyncMock(return_value=MagicMock(id=8882, jump_url="https://example.invalid/arch/8882"))
        o = {"voters": "everyone", "mode": "open", "quorum": True, "channel": ch.id}
        now = time.time()
        pid = db.create_proposal_sync(gid, "admin", 1, "Admin", "Quorum Vote", "Body", '["Yes", "No"]', False)
        vid = db.create_vote_sync(gid, "admin", pid, "Quorum Vote", '["Yes", "No"]', False,
                                  now, now + 3600, "[]", "", json.dumps({"1": "ALPHA", "2": "BRAVO"}))
        db.update_vote_sync(vid, message_id=100, settings=json.dumps(o))
        db.put_ballot_sync(vid, "1", 1, "ALPHA", "open:0")
        db.put_ballot_sync(vid, "2", 2, "BRAVO", "open:0")

        # Nachzügler 3 & 4 klicken nur "Show my vote" (opt='m') -> Basis darf NICHT wachsen!
        can_see.update({3, 4})
        for uid in (3, 4):
            inter = MagicMock(guild_id=gid, guild=g, user=self.member(uid), locale="en-US")
            inter.response = MagicMock(send_message=AsyncMock())
            asyncio.run(c.on_ballot(inter, vid, "m"))
        self.assertEqual(sorted(json.loads(db.get_vote_sync(vid)["seats"])), ["1", "2"])

        asyncio.run(c.end_vote(g, db.get_vote_sync(vid)))
        res = json.loads(db.get_vote_sync(vid)["result"])
        self.assertEqual(res["tag"], vt.TAG_PASSED)
        self.assertEqual((res["total"], res["eligible"]), (2, 2))

    def test_f5b_incomplete_member_cache_blocks_everyone_vote_start(self):
        gid = 8202
        ms = [self.member(1), self.member(2)]
        g_not_ready, ch = self.make_guild(gid, ms, {1, 2}, chunked=False)
        c = make_votes_cog(g_not_ready)
        o = {"voters": "everyone", "mode": "open", "quorum": True, "channel": ch.id}
        problem = asyncio.run(c.admin_vote_problem(g_not_ready, o))
        self.assertNotEqual(problem, "")

        pid = db.create_proposal_sync(gid, "admin", 1, "Admin", "Cache Test", "Body", '["Yes", "No"]', False)
        vid_blocked = asyncio.run(c.start_vote(g_not_ready, db.get_proposal_sync(pid), settings=o))
        self.assertIsNone(vid_blocked)

        g_not_ready.chunked = True
        self.assertEqual(asyncio.run(c.admin_vote_problem(g_not_ready, o)), "")

    def test_verdacht1_end_vote_serializes_with_late_everyone_ballot(self):
        gid = 8203
        can_see = {1, 2, 10}
        ms = [self.member(1), self.member(2), self.member(10)]
        g, ch = self.make_guild(gid, ms, can_see, chunked=True)
        c = make_votes_cog(g)
        c.vote_channel = MagicMock(return_value=ch)
        c.archive = AsyncMock(return_value=MagicMock(id=8883, jump_url="https://example.invalid/arch/8883"))
        o = {"voters": "everyone", "mode": "open", "quorum": False, "channel": ch.id}
        now = time.time()
        pid = db.create_proposal_sync(gid, "admin", 1, "Admin", "Race Vote", "Body", '["Yes", "No"]', False)
        vid = db.create_vote_sync(gid, "admin", pid, "Race Vote", '["Yes", "No"]', False,
                                  now, now + 3600, "[]", "", json.dumps({"1": "ALPHA", "2": "BRAVO"}))
        db.update_vote_sync(vid, message_id=100, settings=json.dumps(o))
        db.put_ballot_sync(vid, "1", 1, "ALPHA", "open:0")

        inter_late = MagicMock(guild_id=gid, guild=g, user=self.member(10), locale="en-US")
        inter_late.response = MagicMock(send_message=AsyncMock())

        async def race():
            await asyncio.gather(
                c.on_ballot(inter_late, vid, "0"),
                c.end_vote(g, await db.get_vote(vid)),
            )

        asyncio.run(race())
        res = json.loads(db.get_vote_sync(vid)["result"])
        # Beteiligung niemals > 100 %, und wenn 10 in seats aufgenommen wurde, zählt seine Stimme auch mit!
        self.assertLessEqual(res["participation"], 1.0)
        voter_ids = {x[0] for x in res["voters"]}
        seats_final = json.loads(db.get_vote_sync(vid)["seats"])
        if "10" in seats_final:
            self.assertIn(10, voter_ids)
        else:
            self.assertNotIn(10, voter_ids)


if __name__ == "__main__":
    unittest.main()
