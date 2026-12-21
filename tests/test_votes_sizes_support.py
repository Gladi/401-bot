"""To-dos 15 and 18 (Gemini R30, adapted 2026-12-20 to the fail-safe variant: dropped clicks stay with valid=0).
Red-Before-Fix / Green-After-Fix tests for R30 (To-do 15 + To-do 18) against 401-bot 789eb3f."""
import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

_TMP = tempfile.mkdtemp(prefix="r30_todo_")

from bot401 import db, sheets
from bot401.cogs import votes
from bot401.stfc import AllianceInfo
from bot401.texts import T

db.DB_FILE = os.path.join(_TMP, "r30_todo.db")


class Todo15SizesAndSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def _cog(self, alliances, found, players):
        c = votes.VotesCog.__new__(votes.VotesCog)
        c._sizes_at = time.time()
        c._sizes_notice = 0.0
        c._admin = AsyncMock()
        c.pro = MagicMock()
        c.pro.alliances = AsyncMock(return_value=found)
        c.pro.players = AsyncMock(side_effect=lambda aid, stale_ok=False: players.get(aid))
        sheet = MagicMock(alliances=alliances)
        c.bot = MagicMock(get_cog=MagicMock(return_value=sheet))
        return c

    def test_todo15_1_all_players_none_triggers_30min_retry_and_admin_notice(self):
        """To-do 15.1: pro.alliances succeeds, but EVERY pro.players() returns None.
        Must schedule SIZES_RETRY (30 min) and send throttled admin notice."""
        db.save_alliance_size_sync("BIG", 55)
        found = {"BIG": AllianceInfo(1, "BIG", "Big", 401), "TINY": AllianceInfo(2, "TINY", "Tiny", 401)}
        c = self._cog({"BIG": None, "TINY": None}, found, {})  # players returns None for all
        t_start = time.time()
        c._sizes_at = t_start
        with patch.object(votes.asyncio, "sleep", AsyncMock()):
            asyncio.run(c.refresh_sizes(MagicMock()))
            asyncio.run(c.refresh_sizes(MagicMock()))  # second call within 24h must not spam admin
        # Old size stays intact
        self.assertEqual(db.alliance_sizes_sync()["BIG"], 55)
        # Retry scheduled in ~SIZES_RETRY (30 min), NOT SIZES_EVERY (6 h)
        next_run_in = (c._sizes_at + votes.SIZES_EVERY) - time.time()
        self.assertLessEqual(next_run_in, votes.SIZES_RETRY + 5.0)
        # Admin notified once (throttled by SIZES_NOTICE_GAP)
        self.assertEqual(c._admin.await_count, 1)
        self.assertEqual(c._admin.await_args.args[1].title, T["votelog_t_sizes"])

    def test_todo15_1b_partial_players_failure_schedules_retry_without_total_alarm(self):
        """To-do 15.1b: One alliance succeeds, one fails -> save working one, retry in 30 min, no total-outage alarm."""
        found = {"BIG": AllianceInfo(1, "BIG", "Big", 401), "TINY": AllianceInfo(2, "TINY", "Tiny", 401)}
        c = self._cog({"BIG": None, "TINY": None}, found, {1: {i: object() for i in range(42)}})
        c._sizes_at = time.time()
        with patch.object(votes.asyncio, "sleep", AsyncMock()):
            asyncio.run(c.refresh_sizes(MagicMock()))
        self.assertEqual(db.alliance_sizes_sync()["BIG"], 42)
        next_run_in = (c._sizes_at + votes.SIZES_EVERY) - time.time()
        self.assertLessEqual(next_run_in, votes.SIZES_RETRY + 5.0)
        c._admin.assert_not_awaited()

    def test_todo15_2_add_missing_settings_no_duplicate_on_rename(self):
        """To-do 15.2: If the new setting name ALREADY exists alongside the old name,
        _add_missing_settings must NOT rename the old row into a duplicate."""
        rows = [sheets.CONFIG_TYPES_HEADER + [""] + sheets.CONFIG_SETTINGS_HEADER]
        rows += [["", "", "", "", name, str(v[1])] for name, v in sheets.SETTINGS.items()]
        rows += [["", "", "", "", "Votes: minimum verified members", "7"]]
        ws = MagicMock(row_count=100)
        ws.get_all_values = MagicMock(return_value=rows)
        sheets.SheetClient("x", "y")._add_missing_settings(ws)
        ws.update_cells.assert_not_called()

    def test_todo15_3_empty_sheet_alliances_resets_timer_for_immediate_sync(self):
        """To-do 15.3: When sheet.alliances is empty (fresh install or before first Sheet sync),
        refresh_sizes must NOT delay 30 minutes or alert admins — it resets _sizes_at to 0.0."""
        c = self._cog({}, {}, {})
        c._sizes_at = time.time()
        asyncio.run(c.refresh_sizes(MagicMock()))
        c.pro.alliances.assert_not_awaited()
        c._admin.assert_not_awaited()
        # Next tick once alliances load must fire immediately (next_run_in <= 0)
        self.assertEqual(c._sizes_at, 0.0)


class Todo18SupportRecheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def _setup_guild_and_cog(self, gid: int, alliances: dict, member_ids: list[int],
                             sizes: dict[str, int], confirmed: list[str],
                             grants: list[tuple[int, str]], links: dict[int, str]):
        for tag, sz in sizes.items():
            db.save_alliance_size_sync(tag, sz)
        for tag in confirmed:
            db.add_confirmation_sync(gid, tag, 1, "Adm", "ok")
        for uid, tag in links.items():
            db.save_member_sync(gid, uid, 401, tag, f"User{uid}", None)
        grant_ids = {}
        for uid, tag in grants:
            grant_ids[(uid, tag)] = db.add_grant_sync(gid, tag, uid, "senate", 1)

        guild = MagicMock(id=gid)
        present = set(member_ids)
        guild.get_member = lambda uid: MagicMock(id=uid) if uid in present else None

        c = votes.VotesCog.__new__(votes.VotesCog)
        c._error_notice, c._seat_check, c._support_retry = {}, {}, {}
        c._seat_lock, c._card_locks = asyncio.Lock(), {}
        c._channel_missing, c._pending_refresh = set(), set()
        c._admin = AsyncMock()
        c.queue = AsyncMock()
        c.close_proposal = AsyncMock()
        c.process_queue = AsyncMock()
        sheet = MagicMock(alliances=alliances)
        c.bot = MagicMock(get_cog=MagicMock(return_value=sheet))
        return guild, c, grant_ids

    def _expired_proposal(self, gid: int, kind: str = "senate", author_id: int = 100) -> int:
        pid = db.create_proposal_sync(gid, kind, author_id, "FED", "Test Prop", "Body", '["Yes", "No"]', False)
        # Backdate created_at beyond 4-day discussion period (created_at is intentionally not in PROPOSAL_FIELDS)
        with db._conn() as conn:
            conn.execute("UPDATE vote_proposals SET created_at = ? WHERE id = ?", (time.time() - 5 * 86400, pid))
        return pid

    def test_todo18_1_lost_senate_seat_drops_support_below_threshold(self):
        """To-do 18.1: 5 Senators click 👍, then Senator 5 loses their seat before discussion ends.
        Proposal must expire (4 < 5), drop invalid support, and record a note for author/card."""
        gid = 701
        alliances = {f"A{i}": sheets.Alliance(f"All{i}", f"A{i}", f"Adm{i}", 1000 + i) for i in range(1, 7)}
        uids = [201, 202, 203, 204, 205]
        guild, c, grant_ids = self._setup_guild_and_cog(
            gid,
            alliances=alliances,
            member_ids=uids,
            sizes={f"A{i}": 20 for i in range(1, 7)},
            confirmed=[f"A{i}" for i in range(1, 7)],
            grants=[(201, "A1"), (202, "A2"), (203, "A3"), (204, "A4"), (205, "A5")],
            links={201: "A1", 202: "A2", 203: "A3", 204: "A4", 205: "A5"},
        )
        pid = self._expired_proposal(gid, "senate")
        for i, uid in enumerate(uids, start=1):
            db.set_support_sync(pid, uid, f"A{i}", "for")

        # Senator 205 loses Senate seat before discussion ends
        db.revoke_grant_sync(grant_ids[(205, "A5")], 1, "revoked")

        asyncio.run(c._tick_kind(guild, "senate"))
        c.queue.assert_not_awaited()
        c.close_proposal.assert_awaited_once()
        self.assertEqual(c.close_proposal.await_args.args[2], "expired")
        # Invalid supporter removed from DB so card & archive match the real count (4)
        remaining_ids = [s["user_id"] for s in db.support_sync(pid) if s["valid"]]
        self.assertEqual(remaining_ids, [201, 202, 203, 204])
        # Author/card gets visible explanation in p["note"]
        p = db.get_proposal_sync(pid)
        self.assertTrue(p["note"], "Expected explanation note when support dropped")
        self.assertIn("<@205>", p["note"])

    def test_todo18_2_alliance_falls_below_min_members_drops_support(self):
        """To-do 18.2: Alliance of supporter 5 drops to 7 members (< 10) -> ineligible -> proposal expires."""
        gid = 702
        alliances = {f"B{i}": sheets.Alliance(f"All{i}", f"B{i}", f"Adm{i}", 1100 + i) for i in range(1, 7)}
        uids = [301, 302, 303, 304, 305]
        guild, c, _ = self._setup_guild_and_cog(
            gid,
            alliances=alliances,
            member_ids=uids,
            sizes={f"B{i}": 20 for i in range(1, 7)},
            confirmed=[f"B{i}" for i in range(1, 7)],
            grants=[(301, "B1"), (302, "B2"), (303, "B3"), (304, "B4"), (305, "B5")],
            links={301: "B1", 302: "B2", 303: "B3", 304: "B4", 305: "B5"},
        )
        pid = self._expired_proposal(gid, "senate")
        for i, uid in enumerate(uids, start=1):
            db.set_support_sync(pid, uid, f"B{i}", "for")

        # B5 shrinks below minimum (e.g. TTE 7 members)
        db.save_alliance_size_sync("B5", 7)

        asyncio.run(c._tick_kind(guild, "senate"))
        c.queue.assert_not_awaited()
        c.close_proposal.assert_awaited_once()
        self.assertEqual(c.close_proposal.await_args.args[2], "expired")
        self.assertNotIn(305, [s["user_id"] for s in db.support_sync(pid) if s["valid"]])

    def test_todo18_3_lost_seat_on_opponent_side_drops_symmetrically(self):
        """To-do 18.3: 5 👍 vs 3 👎 (margin 2 < 3), then 1 opponent loses their seat -> 5 👍 vs 2 👎 (margin 3) -> queues!"""
        gid = 703
        alliances = {f"C{i}": sheets.Alliance(f"All{i}", f"C{i}", f"Adm{i}", 1200 + i) for i in range(1, 9)}
        uids = [401, 402, 403, 404, 405, 406, 407, 408]
        guild, c, grant_ids = self._setup_guild_and_cog(
            gid,
            alliances=alliances,
            member_ids=uids,
            sizes={f"C{i}": 20 for i in range(1, 9)},
            confirmed=[f"C{i}" for i in range(1, 9)],
            grants=[(400 + i, f"C{i}") for i in range(1, 9)],
            links={400 + i: f"C{i}" for i in range(1, 9)},
        )
        pid = self._expired_proposal(gid, "senate")
        for i in range(1, 6):
            db.set_support_sync(pid, 400 + i, f"C{i}", "for")
        for i in range(6, 9):
            db.set_support_sync(pid, 400 + i, f"C{i}", "against")

        # Opponent 408 loses seat -> only 2 valid opponents remain -> margin is 5 - 2 = 3 -> passes!
        db.revoke_grant_sync(grant_ids[(408, "C8")], 1, "revoked")

        asyncio.run(c._tick_kind(guild, "senate"))
        c.close_proposal.assert_not_awaited()
        c.queue.assert_awaited_once()
        self.assertNotIn(408, [s["user_id"] for s in db.support_sync(pid) if s["valid"]])

    def test_todo18_4_alliance_tag_rename_keeps_supporter_valid(self):
        """To-do 18.4: Alliance renames tag OLD -> NEW while supporter stays Senator of NEW.
        Recheck by user_id (NOT stale tag) keeps vote valid and refreshes stored tag to NEW."""
        gid = 704
        alliances = {f"D{i}": sheets.Alliance(f"All{i}", f"D{i}", f"Adm{i}", 1300 + i) for i in range(1, 5)}
        alliances["NEW"] = sheets.Alliance("Renamed", "NEW", "Adm5", 1305)
        uids = [501, 502, 503, 504, 505]
        guild, c, _ = self._setup_guild_and_cog(
            gid,
            alliances=alliances,
            member_ids=uids,
            sizes={**{f"D{i}": 20 for i in range(1, 5)}, "NEW": 20},
            confirmed=[f"D{i}" for i in range(1, 5)] + ["NEW"],
            grants=[(501, "D1"), (502, "D2"), (503, "D3"), (504, "D4"), (505, "NEW")],
            links={501: "D1", 502: "D2", 503: "D3", 504: "D4", 505: "NEW"},
        )
        pid = self._expired_proposal(gid, "senate")
        for i in range(1, 5):
            db.set_support_sync(pid, 500 + i, f"D{i}", "for")
        # Supporter 505 clicked back when the alliance was still called "OLD"
        db.set_support_sync(pid, 505, "OLD", "for")

        asyncio.run(c._tick_kind(guild, "senate"))
        c.queue.assert_awaited_once()
        c.close_proposal.assert_not_awaited()
        row_505 = next(s for s in db.support_sync(pid) if s["user_id"] == 505)
        self.assertEqual(row_505["tag"], "NEW")

    def test_todo18_5_admiral_proposal_drops_former_admiral(self):
        """To-do 18.5: Admiral clicks 👍, then steps down (another Admiral takes over in Sheet).
        Using the same seats()/seat_of() source as on_proposal_button, the former Admiral no longer counts."""
        gid = 705
        alliances = {f"E{i}": sheets.Alliance(f"All{i}", f"E{i}", f"Adm{i}", 600 + i) for i in range(1, 5)}
        # E5 now has new Admiral 699 instead of former Admiral 605
        alliances["E5"] = sheets.Alliance("All5", "E5", "NewAdm", 699)
        uids = [601, 602, 603, 604, 605, 699]
        guild, c, _ = self._setup_guild_and_cog(
            gid,
            alliances=alliances,
            member_ids=uids,
            sizes={f"E{i}": 20 for i in range(1, 6)},
            confirmed=[f"E{i}" for i in range(1, 6)],
            grants=[],
            links={601: "E1", 602: "E2", 603: "E3", 604: "E4", 605: "E5", 699: "E5"},
        )
        pid = self._expired_proposal(gid, "admiral")
        for i in range(1, 6):
            db.set_support_sync(pid, 600 + i, f"E{i}", "for")

        asyncio.run(c._tick_kind(guild, "admiral"))
        c.queue.assert_not_awaited()
        c.close_proposal.assert_awaited_once()
        self.assertEqual(c.close_proposal.await_args.args[2], "expired")
        self.assertNotIn(605, [s["user_id"] for s in db.support_sync(pid) if s["valid"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
