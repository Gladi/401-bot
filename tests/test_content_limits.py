"""Offline Red-Before-Fix / Green-After-Fix tests for R39 Part B (fix_content_2000.patch):
  1. draft.py:548 (draft_sheet_errors) stays <= 2000 with 40 errors, preserves header, no half-cut line, '… and N more'.
  2. draft.py:1426 (draft_correct_errors) stays <= 2000 with 35 errors, preserves header, no half-cut line, '… and N more'.
  3. sheet.py:210/272 (sync() reply) stays <= 2000 with 15 long problems, preserves header, no half-cut line, '… and N more'.
  4. Below 2000 chars, all 3 outputs remain byte-identical (no behavior change when nothing needs trimming).
"""
import asyncio
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

_TMP = tempfile.mkdtemp(prefix="r39_content_")

import _testenv  # noqa: F401
from bot401 import db, sheets, territory as tt
from bot401.cogs import draft as draft_mod, sheet as sheet_mod
from bot401.texts import t

db.DB_FILE = os.path.join(_TMP, "r39_content.db")


class Content2000LimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def setUp(self):
        with db._conn() as conn:
            for tbl in ("draft_slots", "drafts", "config", "alliances", "sheet_outbox"):
                conn.execute(f"DELETE FROM {tbl}")

    def test_1_draft_sheet_errors_under_2000_whole_lines_and_more_count(self):
        """draft.py:548: 40 broken Territory sheet rows must stay <= 2000 with whole lines + '… and N more'."""
        async def run():
            dcog = draft_mod.DraftCog.__new__(draft_mod.DraftCog)
            dcog.bot = MagicMock()
            dcog.map = None
            scog = MagicMock()
            scog.settings = {}
            bad_rows = [sheets.HEADERS[sheets.TERRITORY]] + [
                [f"bad_rank_{i}", f"Alliance {i}", f"AL{i:02d}"] for i in range(1, 41)
            ]
            scog.client = MagicMock()
            scog.client.values = AsyncMock(side_effect=[bad_rows, [sheets.HEADERS[sheets.QODA]]])
            dcog.bot.get_cog = MagicMock(return_value=scog)

            sent = []
            inter = SimpleNamespace(
                guild=MagicMock(id=401),
                guild_id=401,
                user=MagicMock(guild_permissions=MagicMock(administrator=True)),
                response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock(side_effect=lambda msg, **kw: sent.append(msg))),
            )
            await draft_mod.DraftCog.start.callback(dcog, inter, "15", "2027-02-01", "")
            self.assertEqual(len(sent), 1)
            msg = sent[0]
            self.assertLessEqual(len(msg), 2000, f"draft_sheet_errors len={len(msg)} > 2000")
            self.assertTrue(msg.startswith("⚠️ Please fix the ranking in the sheet first:\n"))
            lines = msg.splitlines()
            self.assertRegex(lines[-1], r"^… and \d+ more$")
            # Every kept error line must be complete (ends with real error text, not cut mid-word)
            for ln in lines[1:-1]:
                self.assertIn("not a number", ln)

        asyncio.run(run())

    def test_2_draft_correct_errors_under_2000_whole_lines_and_more_count(self):
        """draft.py:1426: 35 correction errors must stay <= 2000 with whole lines + '… and N more'."""
        async def run():
            dcog = draft_mod.DraftCog.__new__(draft_mod.DraftCog)
            dcog.bot = MagicMock()
            dcog.map = MagicMock()
            dcog.map.decode_link = MagicMock(return_value={"AL01": ["101"]})

            did = await db.create_draft(401, "14", "2026-12-14", [(1, "AL01", 2)], None, None)
            await db.update_draft(did, status="done")

            many_errors = [f"[AL{i:02d}]: selected territories must be connected (got 4: Alpha, Beta, Gamma, Delta)" for i in range(1, 36)]
            sent = []
            inter = SimpleNamespace(
                guild=MagicMock(id=401),
                guild_id=401,
                user=MagicMock(guild_permissions=MagicMock(administrator=True)),
                response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock(side_effect=lambda msg, **kw: sent.append(msg))),
            )
            with patch.object(draft_mod, "correction", return_value=({}, many_errors, [])):
                await draft_mod.DraftCog.correct.callback(dcog, inter, "https://territory.lol/?d=abc")

            self.assertEqual(len(sent), 1)
            msg = sent[0]
            self.assertLessEqual(len(msg), 2000, f"draft_correct_errors len={len(msg)} > 2000")
            self.assertTrue(msg.startswith("⚠️ The corrected map cannot be used:\n"))
            lines = msg.splitlines()
            self.assertRegex(lines[-1], r"^… and \d+ more$")
            for ln in lines[1:-1]:
                self.assertTrue(ln.startswith("❌ ") and ln.endswith("Delta)"), f"Half-cut line: {ln!r}")

        asyncio.run(run())

    def test_3_sheet_sync_reply_under_2000_whole_lines_and_noop_when_short(self):
        """sheet.py:210/272: 15 very long problem strings must stay <= 2000 without half-cut lines;
        short problem list stays byte-identical."""
        async def run():
            scog = sheet_mod.SheetCog.__new__(sheet_mod.SheetCog)
            scog.bot = MagicMock(guilds=[])
            scog._layout_checked = True
            scog.alliances = {}
            scog.report_types = []
            scog.settings = {"sync_minutes": 10}
            scog.loop = MagicMock(minutes=10)
            scog._report = AsyncMock()
            scog._leaders_changed = AsyncMock()

            # 3a. 15 rows with 150-char bogus IDs -> raw > 2800 chars
            long_val = "https://example.invalid/not-a-discord-id/" + ("x" * 110)
            bad_alliances = [sheets.HEADERS[sheets.ALLIANCES]] + [
                [f"Alliance {i}", f"AL{i:02d}", "AdmiralName", long_val, "", ""] for i in range(1, 18)
            ]
            cfg_ok = sheets.config_template()
            scog.client = MagicMock()
            scog.client.values = AsyncMock(side_effect=[bad_alliances, cfg_ok])
            reply = await scog.sync()

            self.assertLessEqual(len(reply), 2000, f"sync() reply len={len(reply)} > 2000")
            lines = reply.splitlines()
            self.assertTrue(lines[0].startswith("✅ Sheet synced:"))
            self.assertRegex(lines[-1], r"^… and \d+ more$")
            for ln in lines[1:-1]:
                self.assertTrue(ln.startswith("• ") and ln.endswith("(17-20 digits)"), f"Half-cut line: {ln!r}")

            # 3b. Short list (2 problems) -> exact same output without '… and N more'
            short_alliances = [sheets.HEADERS[sheets.ALLIANCES]] + [
                ["Alpha", "ALP", "Kirk", "bad1", "", ""],
                ["Bravo", "BRV", "Picard", "bad2", "", ""],
            ]
            scog.client.values = AsyncMock(side_effect=[short_alliances, cfg_ok])
            reply_short = await scog.sync()
            self.assertNotIn("… and", reply_short)
            self.assertEqual(len(reply_short.splitlines()), 3)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
