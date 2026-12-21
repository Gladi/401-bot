"""Fehlerpfade (2026-12-12, aus den Gemini-Reviews 7-10): was passiert, wenn ein Schritt auf halbem Weg scheitert -
und was tut danach der nächste Durchlauf bzw. der nächste Befehl?"""
import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

import aiohttp  # noqa: E402
import discord  # noqa: E402
from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from bot401 import api, db, sheets  # noqa: E402
from bot401.cogs import draft, votes  # noqa: E402
from bot401.texts import T  # noqa: E402
from web401 import app as webapp  # noqa: E402

TOKEN = "t" * 40


def forbidden():
    return discord.Forbidden(MagicMock(status=403, reason="Forbidden"), "Missing Permissions")


class VoteStartTests(unittest.TestCase):
    """To-do 10: nie eine Abstimmung ohne Nachricht; ein Eintrag hält die anderen nicht auf."""

    @classmethod
    def setUpClass(cls):
        db.init()

    def cog(self):
        c = votes.VotesCog.__new__(votes.VotesCog)
        c._error_notice, c._seat_check, c._support_retry = {}, {}, {}
        c._seat_lock, c._card_locks = asyncio.Lock(), {}
        c._channel_missing, c._pending_refresh = set(), set()
        c._admin = AsyncMock()
        c.seats_for = AsyncMock(return_value={})
        c.vote_message = AsyncMock(return_value=(MagicMock(), MagicMock()))
        return c

    def test_failed_send_leaves_no_vote(self):
        c = self.cog()
        channel = MagicMock()
        channel.send = AsyncMock(side_effect=forbidden())
        guild = MagicMock(id=31)
        guild.get_channel = MagicMock(return_value=channel)
        pid = db.create_proposal_sync(31, "admin", 1, "Admin", "T", "X", '["Yes", "No"]', False)
        p = db.get_proposal_sync(pid)
        settings = {"voters": "role", "role": 5, "mode": "open", "quorum": False, "channel": 77}
        self.assertIsNone(asyncio.run(c.start_vote(guild, p, settings=settings)))
        self.assertIsNone(asyncio.run(c.start_vote(guild, p, settings=settings)))     # nächster Takt: wieder
        self.assertEqual(db.votes_sync(31), [])                                     # keine Leiche
        self.assertEqual(c._admin.await_count, 1)                                   # höchstens stündlich
        self.assertEqual(c._admin.await_args.args[1].title, T["votelog_t_failed_start"])

    def test_one_broken_vote_does_not_stop_the_others(self):
        c = self.cog()
        now = time.time()
        ids = [db.create_vote_sync(32, "admin", 0, f"V{i}", '["Yes", "No"]', False, now - 10, now - 1, "[]", "", "{}")
               for i in range(2)]
        c.check_seats = AsyncMock()
        c.end_vote = AsyncMock(side_effect=[RuntimeError("boom"), None])
        asyncio.run(c._tick_kind(MagicMock(id=32), "admin"))
        self.assertEqual([call.args[1]["id"] for call in c.end_vote.await_args_list], ids)
        self.assertEqual(c._admin.await_count, 1)

    def test_vote_with_ballots_is_never_deleted(self):
        vid = db.create_vote_sync(33, "admin", 0, "V", '["Yes", "No"]', False, 0, 1, "[]", "", "{}")
        db.put_ballot_sync(vid, "o", 1, "ABC", "x")
        self.assertFalse(db.delete_vote_sync(vid))
        db.update_vote_sync(vid, message_id=5)
        self.assertFalse(db.delete_vote_sync(vid))


class DraftLaunchTests(unittest.TestCase):
    """To-do 11: gescheiterter Start - eigener Status, keine Wiederholung, resume lehnt ab, cancel räumt auf."""

    @classmethod
    def setUpClass(cls):
        db.init()

    def cog(self):
        c = draft.DraftCog.__new__(draft.DraftCog)
        c.start_lock, c.lock = asyncio.Lock(), asyncio.Lock()
        c.launching = set()
        c.load_map = AsyncMock()
        c.reset_channels = AsyncMock(return_value=[])
        c.kickoff = AsyncMock()
        c._admin = AsyncMock()
        return c

    def interaction(self, guild_id):
        i = MagicMock(guild_id=guild_id)
        i.response.send_message = AsyncMock()
        i.response.is_done = MagicMock(return_value=False)
        return i

    def test_failed_channel_reset_stops_and_never_repeats(self):
        c = self.cog()
        c.reset_channels.side_effect = forbidden()
        did = db.create_draft_sync(41, "14", "202612242000", [(1, "VXN", 5), (2, "ZA", 5)], "VXN", "ZA",
                                   begin_at=1000.0)
        guild = MagicMock(id=41)
        for _ in range(3):                                  # drei Minutentakte
            for d in db.due_drafts_sync(2000.0):
                if d["guild_id"] == 41:
                    asyncio.run(c.launch(guild, d))
        self.assertEqual(db.get_draft_sync(did)["status"], "failed")
        self.assertEqual(c.reset_channels.await_count, 1)                           # Kanäle nur einmal angefasst
        c.kickoff.assert_not_awaited()
        self.assertIn("could not start", c._admin.await_args.args[1])
        self.assertIsNone(db.get_draft_sync(did)["qoda_remind_at"])

    def test_failed_kickoff_clears_deadlines(self):
        c = self.cog()
        did = db.create_draft_sync(42, "14", "202612242000", [(1, "VXN", 5)], None, None, begin_at=1000.0)
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600, remind_at=time.time() + 60)

        async def kickoff(*_a):
            raise forbidden()
        c.kickoff = kickoff
        asyncio.run(c.launch(MagicMock(id=42), db.get_draft_sync(did)))
        self.assertEqual(db.get_draft_sync(did)["status"], "failed")
        slot = db.draft_slots_sync(did)[0]
        self.assertEqual((slot["deadline"], slot["remind_at"]), (None, None))
        self.assertNotIn(did, [d["id"] for d in db.running_drafts_sync()])           # keine Frist läuft weiter

    def test_resume_refuses_and_cancel_cleans_up(self):
        c = self.cog()
        did = db.create_draft_sync(43, "14", "202612242000", [(1, "VXN", 5)], "VXN", None, begin_at=1000.0)
        db.update_draft_sync(did, status="failed")
        for command in ("resume", "pause", "skip", "extend"):
            i = self.interaction(43)
            args = (5,) if command == "extend" else ()
            asyncio.run(getattr(draft.DraftCog, command).callback(c, i, *args))
            self.assertEqual(i.response.send_message.await_args.args[0], T["draft_failed"], command)
        self.assertEqual(db.get_draft_sync(did)["status"], "failed")
        self.assertEqual(db.current_draft_sync(43)["id"], did)                       # blockiert einen neuen Start
        i = self.interaction(43)
        asyncio.run(draft.DraftCog.cancel.callback(c, i))
        self.assertEqual(db.get_draft_sync(did)["status"], "cancelled")
        self.assertIn("Failed selection", c._admin.await_args.args[1])
        self.assertIsNone(db.current_draft_sync(43))


class SheetReplaceTests(unittest.TestCase):
    """To-do 8: ein Blatt ohne feste Kopfzeile (Config) wird nie geleert."""

    def test_unknown_tab_is_not_wiped(self):
        ws = MagicMock(row_count=10)
        client = sheets.SheetClient("x", "y")
        client._open = MagicMock(return_value=MagicMock(worksheet=MagicMock(return_value=ws)))
        with self.assertRaises(KeyError):
            client._replace(sheets.CONFIG, [["a"]])
        ws.clear.assert_not_called()
        client._replace(sheets.MEMBERS, [["a"]] * 12)
        ws.add_rows.assert_called_once_with(3)
        ws.update.assert_called_once()
        self.assertEqual(ws.update.call_args.args[0][0], sheets.HEADERS[sheets.MEMBERS])


class WebFixTests(unittest.IsolatedAsyncioTestCase):
    """To-do 2 und 3: unbekannte API-Pfade sind 404; OAuth schickt die Client-Daten als Header."""

    async def test_unknown_api_path_is_404(self):
        bot = MagicMock(guilds=[], get_guild=lambda gid: None, get_cog=lambda n: None)
        client = TestClient(TestServer(api.Api(bot).app(TOKEN)))
        await client.start_server()
        try:
            with self.assertNoLogs("bot401.api", level="ERROR"):
                resp = await client.get("/v1/nothing", headers={"Authorization": f"Bearer {TOKEN}"})
            self.assertEqual(resp.status, 404)
            self.assertEqual((await client.get("/v1/nothing")).status, 401)        # ohne Token weiter 401
        finally:
            await client.close()

    async def test_oauth_sends_client_credentials_as_header(self):
        seen = []
        expected = aiohttp.BasicAuth("123", "secret").encode()

        async def token(request):
            seen.append(("token", request.headers.get("Authorization")))
            return web.json_response({"access_token": "acc"})

        async def me(request):
            return web.json_response({"id": "42", "username": "zed"})

        async def revoke(request):
            seen.append(("revoke", request.headers.get("Authorization")))
            return web.json_response({})
        fake = web.Application()
        fake.router.add_post("/oauth2/token", token)
        fake.router.add_get("/users/@me", me)
        fake.router.add_post("/oauth2/token/revoke", revoke)
        discord_api = TestServer(fake)
        await discord_api.start_server()
        cfg = webapp.Config("http://localhost:8090", "", "http://unused", TOKEN, "123", "secret",
                            os.path.join(tempfile.mkdtemp(), "s.db"), str(discord_api.make_url("")).rstrip("/"))
        client = TestClient(TestServer(webapp.create_app(cfg)))
        await client.start_server()
        try:
            client.session.cookie_jar.update_cookies({webapp.STATE_COOKIE: "s1"})
            resp = await client.get("/callback?state=s1&code=c", allow_redirects=False)
            self.assertEqual(resp.headers["Location"], "/")                          # angemeldet
            self.assertEqual(seen, [("token", expected), ("revoke", expected)])
        finally:
            await client.close()
            await discord_api.close()


if __name__ == "__main__":
    unittest.main()
