"""Offline verification for R36 Section 2:
Simulates a bot restart (fresh DraftCog instance) mid-draft with an active slot
on 789eb3f + Bundle 1 (fix_sheet_flush_lock + fix_qoda_history_dedup + fix_2_next_turn_finish_race).
Proves:
  1. Active slot, deadline, remind_at, and turn_message_id remain completely unchanged after restart.
  2. No duplicate turn message or finish() is triggered on restart while a slot is active.
  3. If a crash happened right between confirm() and next_turn() (0 active slots), recover_after_restart()
     cleanly advances to the next waiting slot exactly once.
"""
import asyncio
import io
import json
import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

_TMP = tempfile.mkdtemp(prefix="r36_restart_")

import _testenv  # noqa: F401

import discord  # noqa: E402
from bot401 import db, territory as tt
from bot401.cogs import draft as draft_mod

db.DB_FILE = os.path.join(_TMP, "r36_restart.db")

SLOTS = [
    (1, "ALP", 4), (2, "BRV", 4), (3, "DLT", 4), (4, "CRN", 4),
    (5, "HAV", 4), (6, "KØRN", 4), (7, "FOX", 3), (8, "ECH", 3),
    (9, "UFP", 3), (10, "KDF", 3), (11, "ROM", 3), (12, "QRK", 3),
    (13, "S31", 3), (14, "NOVA", 2), (15, "STAR", 2), (16, "VULC", 2),
    (17, "ANDR", 2), (18, "TELL", 2),
]


def _make_guild(gid: int = 401):
    ch = MagicMock()
    ch.id = 9001
    ch.name = "territory"
    ch.mention = "#territory"
    ch.send = AsyncMock(return_value=SimpleNamespace(id=777001, jump_url="https://discord.com/channels/401/9001/777001"))
    guild = MagicMock()
    guild.id = gid
    guild.get_channel = MagicMock(side_effect=lambda cid: ch if cid == 9001 else None)
    guild.get_channel_or_thread = guild.get_channel
    guild.get_member = MagicMock(return_value=None)
    return guild, ch


def _fresh_cog(guild):
    """Fresh DraftCog instance as after a full container restart (empty in-memory state)."""
    bot = MagicMock()
    bot.guilds = [guild]
    bot.get_guild = MagicMock(return_value=guild)
    bot.get_cog = MagicMock(return_value=None)
    cog = draft_mod.DraftCog.__new__(draft_mod.DraftCog)
    cog.bot = bot
    cog.lock = asyncio.Lock()
    cog.start_lock = asyncio.Lock()
    cog.launching = set()
    # Minimal valid TerritoryMap loaded on startup
    cog.map = tt.TerritoryMap(
        static={
            "territories": {
                "101": {"name": "Alpha", "tier": 1, "neighbors": ["102"]},
                "102": {"name": "Beta", "tier": 2, "neighbors": ["101", "103"]},
                "103": {"name": "Gamma", "tier": 3, "neighbors": ["102"]},
                "201": {"name": "Delta", "tier": 1, "neighbors": ["202"]},
                "202": {"name": "Epsilon", "tier": 2, "neighbors": ["201"]},
            }
        },
        coords={},
        season="14",
    )
    cog.image = AsyncMock(side_effect=lambda *a, **k: discord.File(io.BytesIO(b"png"), filename="map.png"))
    cog.write_sheet = AsyncMock()
    cog.post_final = AsyncMock()
    cog.refresh_qoda_history = AsyncMock()
    cog._admin = AsyncMock()
    cog.contacts = AsyncMock(return_value=[])
    return cog


class MidSlotRestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def setUp(self):
        with db._conn() as conn:
            conn.execute("DELETE FROM draft_slots")
            conn.execute("DELETE FROM drafts")
            conn.execute("DELETE FROM config")

    def test_1_restart_mid_active_slot_keeps_slot_and_deadline_intact(self):
        """Bot restarts while Season 14 Rank 5 (HOME) is actively picking.
        After Cog reload + unlock_leftovers() + recover_after_restart():
        - Draft stays 'running'
        - Rank 5 stays 'active' with IDENTICAL deadline, remind_at, turn_message_id
        - Ranks 6..18 stay 'waiting'
        - Zero Discord messages posted, zero finish() calls."""
        guild, ch = _make_guild()
        deadline = time.time() + 12 * 3600
        remind_at = time.time() + 4 * 3600
        turn_msg_id = 555005

        async def scenario():
            await db.set_config(guild.id, {"channel_territory": "9001"})
            did = await db.create_draft(guild.id, "14", "2026-12-14", SLOTS, "CRN", "DLT")
            await db.update_draft(did, status="running", a_choice="keep", b_choice="keep")
            # Mark Ranks 1..4 done, Rank 5 active with concrete deadline & remind_at
            for rank in range(1, 5):
                await db.update_slot(did, rank, status="done", picks=json.dumps([]), picked_at=time.time() - 3600)
            await db.update_slot(did, 5, status="active", deadline=deadline, remind_at=remind_at,
                                 turn_message_id=turn_msg_id)

            # Simulate full bot restart -> brand-new DraftCog instance
            cog = _fresh_cog(guild)
            await cog.unlock_leftovers()
            await cog.recover_after_restart()

            draft_after = await db.get_draft(did)
            slots_after = {s["rank"]: s for s in await db.draft_slots(did)}

            self.assertEqual(draft_after["status"], "running")
            self.assertEqual(slots_after[5]["status"], "active")
            self.assertAlmostEqual(slots_after[5]["deadline"], deadline, places=4)
            self.assertAlmostEqual(slots_after[5]["remind_at"], remind_at, places=4)
            self.assertEqual(slots_after[5]["turn_message_id"], turn_msg_id)
            for r in range(1, 5):
                self.assertEqual(slots_after[r]["status"], "done")
            for r in range(6, 19):
                self.assertEqual(slots_after[r]["status"], "waiting")
                self.assertIsNone(slots_after[r]["deadline"])

            self.assertEqual(ch.send.await_count, 0, "Restart mid-slot must NOT post a new turn message!")
            self.assertEqual(cog.post_final.await_count, 0)

        asyncio.run(scenario())

    def test_2_restart_between_confirm_and_next_turn_advances_once(self):
        """Bot restarts right after Rank 5 confirmed (0 active slots, Rank 6 waiting).
        recover_after_restart() activates Rank 6 exactly once and sets its deadline."""
        guild, ch = _make_guild()

        async def scenario():
            await db.set_config(guild.id, {"channel_territory": "9001"})
            did = await db.create_draft(guild.id, "14", "2026-12-14",
                                        [(5, "HAV", 1), (6, "KØRN", 1), (7, "FOX", 1)], None, None)
            await db.update_draft(did, status="running")
            await db.update_slot(did, 5, status="done", picks=json.dumps(["101"]), picked_at=time.time() - 10)

            cog = _fresh_cog(guild)
            # Even if recover_after_restart() and next_turn() overlap on startup, Rank 6 starts ONCE
            await asyncio.gather(cog.recover_after_restart(), cog.next_turn(guild, did))

            slots_after = {s["rank"]: s for s in await db.draft_slots(did)}
            self.assertEqual(slots_after[6]["status"], "active")
            self.assertIsNotNone(slots_after[6]["deadline"])
            self.assertEqual(ch.send.await_count, 1, "Rank 6 turn message must be posted exactly once!")

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main(verbosity=2)
