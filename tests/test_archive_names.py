"""Vote archive: people as a list, each line = mention + fixed server name (no pings)."""
import asyncio
import json
import os
import tempfile
import time
import unittest
from unittest import mock
from unittest.mock import AsyncMock, MagicMock

import discord

_TMP = tempfile.mkdtemp(prefix="arch_names_")

from bot401 import db
from bot401.cogs import votes

db.DB_FILE = os.path.join(_TMP, "arch_names.db")


def _member(name):
    return MagicMock(display_name=name)


def _user(global_name, name):
    u = MagicMock(global_name=global_name)
    u.name = name                                   # MagicMock(name=...) would only name the mock
    return u


def _cog(members=None, users=None, fetch_error=None):
    """Cog without __init__; guild members by id, bot.get_user/fetch_user for people who left."""
    members, users = members or {}, users or {}
    c = votes.VotesCog.__new__(votes.VotesCog)
    c._admin = AsyncMock()
    c._result_text = lambda result, options: "Result"
    c.bot = MagicMock()
    c.bot.get_user = MagicMock(return_value=None)
    if fetch_error is not None:
        c.bot.fetch_user = AsyncMock(side_effect=fetch_error)
    else:
        c.bot.fetch_user = AsyncMock(side_effect=lambda uid: users[uid])
    guild = MagicMock(id=int(time.time() * 1000) % 10 ** 9)
    guild.get_member = lambda uid: _member(members[uid]) if uid in members else None
    return c, guild


class WhoTests(unittest.TestCase):
    def test_server_name_contains_tag_no_duplicate(self):
        c, g = _cog({1: "[KRN] Vegar"})
        self.assertEqual(asyncio.run(c.who(g, 1, "KRN")), "<@1> ([KRN] Vegar)")

    def test_tag_of_the_vote_added_when_name_has_another(self):
        c, g = _cog({1: "[NEW] Vegar"})
        self.assertEqual(asyncio.run(c.who(g, 1, "KRN")), "<@1> ([NEW] Vegar) [KRN]")

    def test_left_server_uses_global_name(self):
        c, g = _cog(users={2: _user("Tolvar", "tolvar5521")})
        self.assertEqual(asyncio.run(c.who(g, 2, "VYRE")), "<@2> (Tolvar) [VYRE]")

    def test_left_server_without_global_name_uses_username(self):
        c, g = _cog(users={2: _user(None, "tolvar5521")})
        self.assertEqual(asyncio.run(c.who(g, 2)), "<@2> (tolvar5521)")

    def test_unknown_user_mention_only(self):
        c, g = _cog(fetch_error=discord.NotFound(MagicMock(status=404), "unknown"))
        self.assertEqual(asyncio.run(c.who(g, 3, "MRK")), "<@3> [MRK]")
        self.assertEqual(asyncio.run(c.who(g, 3)), "<@3>")

    def test_markdown_in_names_escaped(self):
        c, g = _cog({4: "[ZØRN] kira_lund_northshore"})
        self.assertEqual(asyncio.run(c.who(g, 4, "ZØRN")), "<@4> ([ZØRN] kira\\_lund\\_northshore)")


class ArchiveListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def _vote(self, gid, kind="senate", settings=None):
        pid = db.create_proposal_sync(gid, kind, 10, "KRN", "Title", "Body", '["Yes", "No"]', False)
        now = time.time()
        vid = db.create_vote_sync(gid, kind, pid, "Title", '["Yes", "No"]', False, now - 3600, now,
                                  '["KRN", "VYRE"]', "", "{}")
        v = dict(db.get_vote_sync(vid))
        if settings:
            v["settings"] = json.dumps(settings)
        return dict(db.get_proposal_sync(pid)), v

    def test_secret_vote_voters_one_per_line(self):
        c, g = _cog({10: "[KRN] Author", 11: "[KRN] Vegar", 12: "[VYRE] Tolvar"})
        p, v = self._vote(g.id)
        result = {"total": 2, "eligible": 2, "participation": 1.0, "counts": [1, 1],
                  "voters": [[11, "KRN"], [12, "VYRE"]]}
        lines = asyncio.run(c.archive_lines(g, p, v, result))
        i = lines.index("👥 Voted (the choice is not stored):")
        self.assertEqual(lines[i + 1:i + 3], ["<@11> ([KRN] Vegar)", "<@12> ([VYRE] Tolvar)"])
        self.assertIn("📝 Proposed by <@10> ([KRN] Author) on", lines[0])

    def test_open_vote_block_per_option(self):
        c, g = _cog({11: "[KRN] Vegar", 12: "[VYRE] Tolvar"})
        p, v = self._vote(g.id, "admin", {"voters": "senate", "mode": "open", "quorum": False})
        result = {"total": 2, "eligible": 2, "participation": 1.0, "counts": [1, 1],
                  "voters": [[11, "KRN", 0], [12, "VYRE", 1]]}
        lines = asyncio.run(c.archive_lines(g, p, v, result))
        i = lines.index("🔓 **Yes**:")
        self.assertEqual(lines[i + 1], "<@11> ([KRN] Vegar)")
        j = lines.index("🔓 **No**:")
        self.assertEqual(lines[j + 1], "<@12> ([VYRE] Tolvar)")

    def test_empty_list_shows_dash(self):
        c, g = _cog()
        p, v = self._vote(g.id)
        result = {"total": 0, "eligible": 2, "participation": 0.0, "counts": [0, 0], "voters": []}
        lines = asyncio.run(c.archive_lines(g, p, v, result))
        i = lines.index("👥 Voted (the choice is not stored):")
        self.assertEqual(lines[i + 1], "–")

    def test_support_as_lists(self):
        c, g = _cog({21: "[KRN] Pro", 22: "[VYRE] Contra"})
        p, _v = self._vote(g.id)
        db.set_support_sync(p["id"], 21, "KRN", "for")
        db.set_support_sync(p["id"], 22, "VYRE", "against")
        db.update_proposal_sync(p["id"], status="expired")
        p = dict(db.get_proposal_sync(p["id"]))
        lines = asyncio.run(c.archive_lines(g, p, None, None))
        i = lines.index("👍 Supporters:")
        self.assertEqual(lines[i + 1], "<@21> ([KRN] Pro)")
        j = lines.index("👎 Opponents:")
        self.assertEqual(lines[j + 1], "<@22> ([VYRE] Contra)")


class NoPingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def test_archive_posts_never_ping(self):
        c, g = _cog({11: "[KRN] Vegar"})
        c._tags = AsyncMock(return_value=[])
        c.archive_lines = AsyncMock(return_value=["<@11> ([KRN] Vegar)"] * 200 + ["<@&5> @everyone"])
        forum = MagicMock(spec=discord.ForumChannel)
        thread = MagicMock()
        thread.send = AsyncMock()
        forum.create_thread = AsyncMock(return_value=MagicMock(thread=thread))
        p = {"kind": "senate", "title": "T"}
        with mock.patch.object(votes, "_channel", return_value=forum):
            out = asyncio.run(c.archive(g, p, None, None, "Passed"))
        self.assertIs(out, thread)
        kw = forum.create_thread.await_args.kwargs
        self.assertEqual(kw["allowed_mentions"], votes.NONE)
        self.assertTrue(thread.send.await_count >= 1)                    # long list -> more messages
        for call in thread.send.await_args_list:
            self.assertEqual(call.kwargs["allowed_mentions"], votes.NONE)
        none = discord.AllowedMentions.none()
        self.assertEqual((votes.NONE.users, votes.NONE.roles, votes.NONE.everyone),
                         (none.users, none.roles, none.everyone))


if __name__ == "__main__":
    unittest.main()
