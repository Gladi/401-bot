"""/draft ranking schedule (Nutzer 2026-12-20): Rangliste zu einem festen Zeitpunkt (UTC) automatisch ins Sheet."""
import asyncio
import datetime as dt
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft  # noqa: E402

NOW = dt.datetime(2026, 12, 20, 21, 0, tzinfo=dt.timezone.utc)


class ParseTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(draft.parse_when("2027-01-07 13:00", NOW), dt.datetime(2027, 1, 7, 13, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(draft.parse_when("07.01.2027 9:30", NOW), dt.datetime(2027, 1, 7, 9, 30, tzinfo=dt.timezone.utc))
        self.assertEqual(draft.parse_when("2027-01-07", NOW).hour, draft.RANKING_HOUR)
        for bad in ("tomorrow", "2027-01-07 25:00", "2027-01-07 13:00 extra", "7.1."):
            with self.assertRaises(ValueError, msg=bad) as ctx:
                draft.parse_when(bad, NOW)
            self.assertEqual(str(ctx.exception), "date")
        with self.assertRaises(ValueError) as ctx:
            draft.parse_when("2026-12-20 20:00", NOW)
        self.assertEqual(str(ctx.exception), "past")


def cog(alliances=None):
    c = make_cog(bot=MagicMock(), _admin=AsyncMock())
    rename, sheet = MagicMock(), MagicMock()
    rename.pro.alliances = AsyncMock(return_value=alliances)
    sheet.client.replace = AsyncMock()
    c.bot.get_cog.side_effect = lambda name: {"RenameCog": rename, "SheetCog": sheet}[name]
    return c


def inter(gid):
    i = MagicMock(guild_id=gid, guild=MagicMock(id=gid), user=MagicMock(id=9, mention="<@9>"))
    i.response.defer, i.followup.send = AsyncMock(), AsyncMock()
    return i


class FlowTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_schedule_and_cancel(self):
        c, i = cog(), inter(81)
        asyncio.run(draft.DraftCog.ranking.callback(c, i, "2099-01-07"))
        self.assertIn("scheduled", i.followup.send.await_args.args[0])
        config = db.get_config_sync(81)
        self.assertEqual((config["ranking_by"], int(config["ranking_at"])),
                         ("9", int(dt.datetime(2099, 1, 7, 13, tzinfo=dt.timezone.utc).timestamp())))
        c.sheet.client.replace.assert_not_awaited()                       # noch nichts geschrieben
        asyncio.run(draft.DraftCog.ranking.callback(c, inter(81), "cancel"))
        self.assertNotIn("ranking_at", db.get_config_sync(81))
        self.assertIn("cancelled", c._admin.await_args.args[1])

    def test_runs_when_due(self):
        info = lambda tag, power: MagicMock(tag=tag, power=power)          # noqa: E731
        c = cog({"ALP": info("ALP", 5), "BRV": info("BRV", 9), "NOF": info("NOF", 7)})
        guild = MagicMock(id=82)
        db.set_config_sync(82, {"ranking_at": str(int(time.time()) + 600), "ranking_by": "9"})
        with unittest.mock.patch.object(draft, "forum_map", return_value={"ALP": 1, "BRV": 2}):
            asyncio.run(c.scheduled_ranking(guild))                      # noch nicht fällig
            c.sheet.client.replace.assert_not_awaited()
            asyncio.run(c.scheduled_ranking(guild, now=time.time() + 700))
        rows = c.sheet.client.replace.await_args.args[1]
        self.assertEqual([r[2] for r in rows], ["BRV", "ALP"])          # nach Stärke, nur mit RoE-Forum
        self.assertNotIn("ranking_at", db.get_config_sync(82))
        self.assertIn("<@9>", c._admin.await_args.args[1])

    def test_retry_and_busy(self):
        c = cog(None)                                                     # stfc.pro nicht erreichbar
        guild = MagicMock(id=83)
        db.set_config_sync(83, {"ranking_at": "1000"})
        asyncio.run(c.scheduled_ranking(guild, now=5000))
        self.assertEqual(db.get_config_sync(83)["ranking_at"], str(5000 + draft.RANKING_RETRY))
        db.create_draft_sync(83, "15", "202701212000", [(1, "ALP", 5)])
        asyncio.run(c.scheduled_ranking(guild, now=9999))
        self.assertNotIn("ranking_at", db.get_config_sync(83))
        self.assertIn("running", c._admin.await_args.args[1])
        c.sheet.client.replace.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
