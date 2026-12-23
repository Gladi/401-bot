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


class CardLockAndRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def _make_vote(self, gid: int, ch: FakeVoteChannel, msg_id: int):
        now = time.time()
        pid = db.create_proposal_sync(gid, "admin", 101, "ALPHA", "Card Lock Vote", "Body", '["Yes", "No"]', False)
        vid = db.create_vote_sync(gid, "admin", pid, "Card Lock Vote", '["Yes", "No"]', False,
                                  now, now + 3600, "[]", "", json.dumps({"101": "ALPHA", "202": "BRAVO"}))
        db.update_vote_sync(vid, message_id=msg_id,
                            settings=json.dumps({"voters": "everyone", "mode": "open", "quorum": False, "channel": ch.id}))
        db.update_proposal_sync(pid, status="voting", vote_id=vid)
        return pid, vid

    def test_f1a_f1d_concurrent_check_refresh_and_repost_produce_single_card(self):
        # F-1A: check_card + refresh_vote gleichzeitig bei gelöschter Karte -> genau 1 neue Karte, 1 Admin-Log
        ch1 = FakeVoteChannel(8301)
        pid1, vid1 = self._make_vote(8301, ch1, msg_id=600)
        g1 = MagicMock(id=8301)
        c1 = make_votes_cog(g1)
        c1.vote_channel = MagicMock(return_value=ch1)
        p1, v1 = db.get_proposal_sync(pid1), db.get_vote_sync(vid1)

        async def run1():
            await asyncio.gather(c1.check_card(g1, p1, v1), c1.refresh_vote(g1, v1))

        asyncio.run(run1())
        alive1 = [mid for mid, m in ch1.messages.items() if m["alive"]]
        self.assertEqual(len(alive1), 1)
        self.assertEqual(db.get_vote_sync(vid1)["message_id"], alive1[0])
        self.assertEqual(c1._admin.await_count, 1)

        # F-1D: Zwei gleichzeitige repost_vote mit derselben alten message_id -> genau 1 lebende Karte
        ch2 = FakeVoteChannel(8302)
        ch2.messages[600] = {"embed": MagicMock(), "view": MagicMock(), "alive": True}
        _pid2, vid2 = self._make_vote(8302, ch2, msg_id=600)
        g2 = MagicMock(id=8302)
        c2 = make_votes_cog(g2)
        c2.vote_channel = MagicMock(return_value=ch2)
        v2 = db.get_vote_sync(vid2)

        async def run2():
            await asyncio.gather(c2.repost_vote(g2, v2), c2.repost_vote(g2, v2))

        asyncio.run(run2())
        alive2 = [mid for mid, m in ch2.messages.items() if m["alive"]]
        self.assertEqual(len(alive2), 1)
        self.assertEqual(db.get_vote_sync(vid2)["message_id"], alive2[0])

    def test_f1b_f1c_refresh_vote_reads_fresh_from_db_after_repost_and_end_vote(self):
        # F-1B: Stale v nach regulärem repost_vote -> kein falsches card_missing, keine Doppelkarte
        ch1 = FakeVoteChannel(8303)
        ch1.messages[600] = {"embed": MagicMock(), "view": MagicMock(), "alive": True}
        _pid1, vid1 = self._make_vote(8303, ch1, msg_id=600)
        g1 = MagicMock(id=8303)
        c1 = make_votes_cog(g1)
        c1.vote_channel = MagicMock(return_value=ch1)
        stale_v1 = db.get_vote_sync(vid1)

        asyncio.run(c1.repost_vote(g1, stale_v1))
        new_mid = db.get_vote_sync(vid1)["message_id"]
        asyncio.run(c1.refresh_vote(g1, stale_v1))
        alive1 = [mid for mid, m in ch1.messages.items() if m["alive"]]
        self.assertEqual(alive1, [new_mid])
        self.assertEqual(c1._admin.await_count, 0)

        # F-1C: Stale v nach end_vote -> Ergebniskarte behält view=None (Buttons kehren NICHT zurück)
        ch2 = FakeVoteChannel(8304)
        ch2.messages[600] = {"embed": MagicMock(), "view": MagicMock(), "alive": True}
        _pid2, vid2 = self._make_vote(8304, ch2, msg_id=600)
        g2 = MagicMock(id=8304)
        c2 = make_votes_cog(g2)
        c2.vote_channel = MagicMock(return_value=ch2)
        c2.archive = AsyncMock(return_value=MagicMock(id=8884, jump_url="https://example.invalid/arch/8884"))
        stale_v2 = db.get_vote_sync(vid2)
        db.put_ballot_sync(vid2, "101", 101, "ALPHA", "open:0")
        with patch.object(votes, "_channel", return_value=None):
            asyncio.run(c2.end_vote(g2, db.get_vote_sync(vid2)))
        self.assertIsNone(ch2.messages[600]["view"])
        asyncio.run(c2.refresh_vote(g2, stale_v2))
        self.assertIsNone(ch2.messages[600]["view"])

    def test_f2a_failed_delete_removes_buttons_and_stale_click_syncs_official_card(self):
        gid = 8305
        ch = FakeVoteChannel(8305, fail_delete=True)
        ch.messages[500] = {"embed": MagicMock(), "view": MagicMock(), "alive": True}
        g = MagicMock(id=gid)
        g.get_channel_or_thread = MagicMock(return_value=None)
        c = make_votes_cog(g)
        c.current_seat = AsyncMock(return_value=("202", "BRAVO"))
        pid = db.create_proposal_sync(gid, "senate", 101, "ALPHA", "Stale Card Prop", "Body", '["Yes", "No"]', False)
        db.update_proposal_sync(pid, message_id=500)

        with patch.object(votes, "_channel", return_value=ch):
            asyncio.run(c.repost_card(g, db.get_proposal_sync(pid)))
            new_mid = db.get_proposal_sync(pid)["message_id"]
            # Selbst wenn delete an 403 scheitert, verliert #500 per edit(view=None) seine Buttons!
            self.assertIsNone(ch.messages[500]["view"])

            # Selbst wenn doch ein Klick von einer alten Nachricht #500 ankommt: offizielles #new_mid wird synchronisiert!
            inter = MagicMock(guild_id=gid, guild=g, user=MagicMock(id=202), locale="en-US", message=MagicMock(id=500))
            inter.response = MagicMock(edit_message=AsyncMock(), send_message=AsyncMock())
            asyncio.run(c.on_proposal_button(inter, "yes", pid))
            self.assertIsNone(inter.response.edit_message.call_args.kwargs["view"])
            self.assertIsNotNone(ch.messages[new_mid]["embed"])


class VotePolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def test_f4b_remind_escapes_mentions_in_title(self):
        gid = 8401
        now = time.time()
        ch = FakeVoteChannel(8401)
        g = MagicMock(id=gid)
        c = make_votes_cog(g)
        c.vote_channel = MagicMock(return_value=ch)
        pid = db.create_proposal_sync(gid, "admin", 900, "Admin", "Info for @everyone and @here", "Body",
                                      '["Yes", "No"]', False)
        vid = db.create_vote_sync(gid, "admin", pid, "Info for @everyone and @here", '["Yes", "No"]', False,
                                  now, now + 3600, "[]", "", '{"101": "ALPHA"}')
        db.update_vote_sync(vid, settings=json.dumps({"voters": "everyone", "mode": "open", "quorum": False, "channel": ch.id}))
        asyncio.run(c.remind(g, db.get_vote_sync(vid)))
        sent = next(iter(ch.messages.values()))
        # Der eigentliche @here-Ping bleibt am Anfang, aber @everyone im Titel ist entschärft!
        self.assertNotIn("@everyone", sent["content"])
        self.assertTrue(sent["content"].startswith("⏰ @here "))

    def test_f3a_cancel_with_finished_vote_id_does_not_cancel_active_runoff(self):
        gid = 8402
        now = time.time()
        g = MagicMock(id=gid)
        c = make_votes_cog(g)
        c.archive = AsyncMock(return_value=MagicMock(id=8885, jump_url="https://example.invalid/arch/8885"))
        c.refresh_card = AsyncMock()
        c.refresh_rounds = AsyncMock()
        c.vote_channel = MagicMock(return_value=None)
        pid = db.create_proposal_sync(gid, "senate", 101, "ALPHA", "Runoff Vote", "Body", '["A", "B", "C"]', False)
        vid1 = db.create_vote_sync(gid, "senate", pid, "Runoff Vote", '["A", "B", "C"]', False,
                                   now - 3 * vt.DAY, now - 60, '["ALPHA"]', "", '{"101": "ALPHA"}')
        db.finish_vote_sync(vid1, "done", json.dumps({"tag": "Finished", "tie": [0, 1], "runoff": [0, 1]}))
        vid2 = db.create_vote_sync(gid, "senate", pid, "Runoff Vote", '["A", "B"]', False,
                                   now, now + 3 * vt.DAY, '["ALPHA"]', "", '{"101": "ALPHA"}', runoff_of=vid1)
        db.update_proposal_sync(pid, status="voting", vote_id=vid2)

        inter = MagicMock(guild_id=gid, guild=g, user=MagicMock(id=900, mention="<@900>"))
        inter.response = MagicMock(send_message=AsyncMock(), defer=AsyncMock())
        inter.followup = MagicMock(send=AsyncMock())
        asyncio.run(c.cancel.callback(c, inter, vt.vote_ref(vid1)))
        # Abgelehnt! Laufende Stichwahl vid2 bleibt 'running'!
        inter.response.defer.assert_not_awaited()
        self.assertEqual(db.get_vote_sync(vid2)["status"], "running")
        self.assertEqual(db.get_proposal_sync(pid)["status"], "voting")

    def test_f3b_parse_ref_rejects_overflow_and_non_ascii(self):
        self.assertIsNone(vt.parse_ref("PROP-" + "9" * 25))
        self.assertIsNone(vt.parse_ref("VOTE-" + str(2**63)))
        self.assertIsNone(vt.parse_ref("PROP-١٢"))
        self.assertIsNone(vt.parse_ref("PROP-1\n"))
        self.assertEqual(vt.parse_ref("PROP-" + str(2**63 - 1)), ("prop", 2**63 - 1))

    def test_f2b_f3c_admin_vote_repost_after_card_keep_and_vote_ref_on_cancel(self):
        gid = 8403
        now = time.time()
        ch = FakeVoteChannel(8403)
        g = MagicMock(id=gid)
        c = make_votes_cog(g)
        c.vote_channel = MagicMock(return_value=ch)
        c.archive = AsyncMock(return_value=MagicMock(id=8886, jump_url="https://example.invalid/arch/8886"))
        c.refresh_card = AsyncMock()
        c.refresh_rounds = AsyncMock()

        # F-2B: Fertige Admin-Abstimmung > 72h nach Abschluss lässt sich per /votes repost wiederherstellen
        pid1 = db.create_proposal_sync(gid, "admin", 900, "Admin", "Old Admin Poll", "Body", '["Yes", "No"]', False)
        vid1 = db.create_vote_sync(gid, "admin", pid1, "Old Admin Poll", '["Yes", "No"]', False,
                                   now - 5 * vt.DAY, now - 4 * vt.DAY, "[]", "", '{"101": "ALPHA"}')
        res = {"tag": "Passed", "total": 1, "eligible": 1, "participation": 1.0,
               "counts": [1, 0], "voters": [[101, "ALPHA", 0]], "winner": 0, "tie": [], "runoff": []}
        db.update_vote_sync(vid1, status="done", message_id=700, result=json.dumps(res),
                            settings=json.dumps({"voters": "everyone", "mode": "open", "quorum": False, "channel": ch.id}))
        db.update_proposal_sync(pid1, status="done", vote_id=vid1, closed_at=now - vt.CARD_KEEP - 60)

        inter_rep = MagicMock(guild_id=gid, guild=g, user=MagicMock(id=900, mention="<@900>"))
        inter_rep.response = MagicMock(send_message=AsyncMock(), defer=AsyncMock())
        inter_rep.followup = MagicMock(send=AsyncMock())
        # Paket 6.1: Admin-Karten werden CARD_KEEP nach dem Ende bewusst entfernt -> danach kein Repost mehr
        asyncio.run(c.repost.callback(c, inter_rep, vt.vote_ref(vid1)))
        inter_rep.response.defer.assert_not_awaited()
        self.assertEqual(db.get_vote_sync(vid1)["message_id"], 700)
        db.update_vote_sync(vid1, closed_at=now - 3600)                 # innerhalb von CARD_KEEP: Repost geht
        inter_rep.response.send_message.reset_mock()
        asyncio.run(c.repost.callback(c, inter_rep, vt.vote_ref(vid1)))
        inter_rep.response.defer.assert_awaited_once()
        self.assertNotEqual(db.get_vote_sync(vid1)["message_id"], 700)

        # F-3C: Admin-Abstimmung abbrechen nennt VOTE- statt PROP-
        pid2 = db.create_proposal_sync(gid, "admin", 900, "Admin", "Live Admin Poll", "Body", '["Yes", "No"]', False)
        vid2 = db.create_vote_sync(gid, "admin", pid2, "Live Admin Poll", '["Yes", "No"]', False,
                                   now, now + 3600, "[]", "", '{"101": "ALPHA"}')
        db.update_vote_sync(vid2, settings=json.dumps({"voters": "everyone", "mode": "open", "quorum": False, "channel": ch.id}))
        db.update_proposal_sync(pid2, status="voting", vote_id=vid2)
        inter_can = MagicMock(guild_id=gid, guild=g, user=MagicMock(id=900, mention="<@900>"))
        inter_can.response = MagicMock(send_message=AsyncMock(), defer=AsyncMock())
        inter_can.followup = MagicMock(send=AsyncMock())
        asyncio.run(c.cancel.callback(c, inter_can, vt.vote_ref(vid2)))
        self.assertEqual(db.get_vote_sync(vid2)["status"], "cancelled")
        self.assertIn(vt.vote_ref(vid2), inter_can.followup.send.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
