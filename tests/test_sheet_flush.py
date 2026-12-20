"""Offline Part B measurements & Red-Before-Fix test for SheetCog.flush() concurrency bug."""
import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock

_TMP = tempfile.mkdtemp(prefix="r34_sheet_")

from bot401 import db, sheets
from bot401.cogs import sheet as sheet_mod

db.DB_FILE = os.path.join(_TMP, "r34_sheet.db")


class OutboxMeasurementAndRaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def setUp(self):
        # Clean sheet_outbox between tests
        with db._conn() as conn:
            conn.execute("DELETE FROM sheet_outbox")

    def _cog(self, client):
        c = sheet_mod.SheetCog.__new__(sheet_mod.SheetCog)
        c.client = client
        c._layout_checked = True
        c.alliances = {}
        c.report_types = []
        c.settings = {}
        c.bot = MagicMock(guilds=[])
        return c

    def test_1_set_cells_mid_sequence_error_no_duplicate_no_loss_preserves_order(self):
        """Part B.3: 5 queued set_cells; #3 raises RuntimeError.
        Verify: #1 and #2 are NOT re-executed on next flush, #3-#5 are NOT lost, order 1..5 is preserved."""
        executed = []
        fail_once = {"done": False}

        async def fake_set_cells(tab, key, values):
            if key == "K3" and not fail_once["done"]:
                fail_once["done"] = True
                raise RuntimeError("simulated Google 429")
            executed.append((tab, key, values))
            return True

        client = MagicMock()
        client.set_cells = AsyncMock(side_effect=fake_set_cells)
        client.append_rows = AsyncMock()
        c = self._cog(client)

        async def run():
            for i in range(1, 6):
                await c.queue_cells(sheets.REPORTS, f"K{i}", {"Status": f"s{i}"})
            ok1 = await c.flush()
            self.assertFalse(ok1)
            # #1 and #2 dropped; #3, #4, #5 still pending
            still = [r[2][0] for r in await db.pending_rows()]
            self.assertEqual(still, ["K3", "K4", "K5"])
            # Next tick succeeds for remaining 3
            ok2 = await c.flush()
            self.assertTrue(ok2)
            self.assertEqual(await db.pending_rows(), [])

        asyncio.run(run())
        self.assertEqual([x[1] for x in executed], ["K1", "K2", "K3", "K4", "K5"])

    def test_2_set_cells_exact_gspread_call_count(self):
        """Part B.1: Measure exact gspread calls inside SheetClient._set_cells."""
        calls = []

        class FakeWS:
            row_count = 100
            col_count = 10
            def get_all_values(self):
                calls.append("get_all_values")
                return [
                    ["Name", "Tag", "Admiral", "Admiral ID", "Deputy", "Deputy ID", "RoE Confirmed", "Confirmed By"],
                    ["Alpha", "ALP", "Kirk", "100", "", "", "", ""],
                ]
            def update_cells(self, cells, value_input_option="RAW"):
                calls.append(f"update_cells({len(cells)})")

        class FakeSheet:
            def worksheet(self, title):
                calls.append(f"worksheet({title}) [fetches metadata]")
                return FakeWS()

        sc = sheets.SheetClient("dummy", "dummy")
        sc._sheet = FakeSheet()
        ok = sc._set_cells(sheets.ALLIANCES, "ALP", {"RoE Confirmed": "2026-12-13", "Confirmed By": "Kirk (100)"})
        self.assertTrue(ok)
        # 1 worksheet() metadata read + 1 get_all_values() read + 1 update_cells() write = 3 API calls
        self.assertEqual(len(calls), 3, calls)
        self.assertEqual(calls, ["worksheet(Alliances) [fetches metadata]", "get_all_values", "update_cells(2)"])

    def test_3_concurrent_flush_from_writer_and_sync_must_not_duplicate_append_rows(self):
        """Part B.4 (RED-BEFORE-FIX): Concurrent flush() calls (minute writer loop + sync()/:167)
        must NOT append the same queued row twice to Google Sheets!"""
        appended = []
        entered = 0
        both_in = asyncio.Event()

        async def slow_append(tab, rows):
            nonlocal entered
            appended.append((tab, list(rows)))
            await asyncio.sleep(0.05)

        client = MagicMock()
        client.append_rows = AsyncMock(side_effect=slow_append)
        client.set_cells = AsyncMock(return_value=True)
        c = self._cog(client)

        async def run_race():
            await c.queue(sheets.REPORTS, ["ROE-0001", "2026-12-13", "ALP", "Reporter", "BRV", "Bob", "UPC", "desc", "open", ""])
            # writer() and sync() call flush() concurrently
            r1, r2 = await asyncio.gather(c.flush(), c.flush())
            self.assertTrue(r1 and r2)

        asyncio.run(run_race())
        # MUST be appended ONCE, not twice!
        self.assertEqual(len(appended), 1, f"DUPLICATE APPEND! append_rows called {len(appended)} times: {appended}")

    def test_4_concurrent_flush_must_not_duplicate_set_cells(self):
        """Part B.4 (RED-BEFORE-FIX): Concurrent flush() calls must NOT execute the same set_cells twice."""
        updates = []

        async def slow_set_cells(tab, key, values):
            updates.append((tab, key, dict(values)))
            await asyncio.sleep(0.05)
            return True

        client = MagicMock()
        client.append_rows = AsyncMock()
        client.set_cells = AsyncMock(side_effect=slow_set_cells)
        c = self._cog(client)

        async def run_race():
            await c.queue_alliance_cells("ALP", {"RoE Confirmed": "2026-12-13"})
            r1, r2 = await asyncio.gather(c.flush(), c.flush())
            self.assertTrue(r1 and r2)

        asyncio.run(run_race())
        self.assertEqual(len(updates), 1, f"DUPLICATE SET_CELLS! set_cells called {len(updates)} times: {updates}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
