"""Red-against-R30 / Green-against-R31-failsafe tests for To-do 18 (fail-destructive protection + non-destructive audit)."""
import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

_TMP = tempfile.mkdtemp(prefix="r31_fs_")

from bot401 import db, sheets
from bot401.cogs import votes

db.DB_FILE = os.path.join(_TMP, "r31_fs.db")


class Todo18FailSafeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def _setup(self, gid: int, alliances, member_ids, sizes, confirmed, grants, links):
        for tag, sz in sizes.items():
            db.save_alliance_size_sync(tag, sz)
        for tag in confirmed:
            db.add_confirmation_sync(gid, tag, 1, "Adm", "ok")
        for uid, tag in links.items():
            db.save_member_sync(gid, uid, 401, tag, f"User{uid}", None)
        gids = {}
        for uid, tag in grants:
            gids[(uid, tag)] = db.add_grant_sync(gid, tag, uid, "senate", 1)

        guild = MagicMock(id=gid)
        present = set(member_ids)
        guild.get_member = lambda uid: MagicMock(id=uid) if uid in present else None
        guild._present = present

        c = votes.VotesCog.__new__(votes.VotesCog)
        c._error_notice, c._seat_check = {}, {}
        c._support_retry = {}
        c._seat_lock, c._card_locks = asyncio.Lock(), {}
        c._channel_missing, c._pending_refresh = set(), set()
        c._admin = AsyncMock()
        c.queue = AsyncMock()
        c.close_proposal = AsyncMock()
        c.process_queue = AsyncMock()
        sheet = MagicMock(alliances=alliances)
        c.bot = MagicMock(get_cog=MagicMock(return_value=sheet))
        return guild, c, gids

    def _expired_prop(self, gid: int, kind: str = "senate") -> int:
        pid = db.create_proposal_sync(gid, kind, 100, "FED", "FailSafe Prop", "Body", '["Yes", "No"]', False)
        with db._conn() as conn:
            conn.execute("UPDATE vote_proposals SET created_at = ? WHERE id = ?", (time.time() - 5 * 86400, pid))
        return pid

    def test_1_empty_eligible_retries_then_falls_back_without_deleting(self):
        """If eligible() is temporarily empty (e.g. broken RoE/Sheet data), DO NOT drop clicks or expire!
        Retry on next ticks with admin notice; after SUPPORT_RETRY_MAX fall back to counting all clicks."""
        gid = 751
        alliances = {f"F{i}": sheets.Alliance(f"All{i}", f"F{i}", f"Adm{i}", 1000 + i) for i in range(1, 6)}
        uids = [201, 202, 203, 204, 205]
        # confirmed=[] -> eligible() is EMPTY!
        guild, c, _ = self._setup(
            gid, alliances, uids, {f"F{i}": 20 for i in range(1, 6)}, [],
            [(200 + i, f"F{i}") for i in range(1, 6)], {200 + i: f"F{i}" for i in range(1, 6)},
        )
        pid = self._expired_prop(gid)
        for i, uid in enumerate(uids, start=1):
            db.set_support_sync(pid, uid, f"F{i}", "for")

        # Tick 1 & 2: must NOT expire, must NOT queue yet, must NOT delete support rows, must alert admin
        asyncio.run(c._tick_kind(guild, "senate"))
        c.close_proposal.assert_not_awaited()
        c.queue.assert_not_awaited()
        self.assertEqual(len(db.support_sync(pid)), 5)
        self.assertGreaterEqual(c._admin.await_count, 1)

        asyncio.run(c._tick_kind(guild, "senate"))
        c.close_proposal.assert_not_awaited()
        c.queue.assert_not_awaited()
        self.assertEqual(len(db.support_sync(pid)), 5)

        # Tick 3 (max retries reached): fall back to counting all clicks as before -> queue()!
        asyncio.run(c._tick_kind(guild, "senate"))
        c.close_proposal.assert_not_awaited()
        c.queue.assert_awaited_once()
        self.assertEqual(len(db.support_sync(pid)), 5)

    def test_2_over_half_dropped_retries_and_heals_when_member_cache_recovers(self):
        """If >50% of supporters look invalid (e.g. incomplete guild.get_member cache after reconnect),
        wait for next tick; when cache heals, all 5 count and proposal queues normally."""
        gid = 752
        alliances = {f"G{i}": sheets.Alliance(f"All{i}", f"G{i}", f"Adm{i}", 1100 + i) for i in range(1, 6)}
        uids = [301, 302, 303, 304, 305]
        # Only 2 of 5 members in Discord cache (3 of 5 = 60% > 50% would drop!)
        guild, c, _ = self._setup(
            gid, alliances, [301, 302], {f"G{i}": 20 for i in range(1, 6)}, [f"G{i}" for i in range(1, 6)],
            [(300 + i, f"G{i}") for i in range(1, 6)], {300 + i: f"G{i}" for i in range(1, 6)},
        )
        pid = self._expired_prop(gid)
        for i, uid in enumerate(uids, start=1):
            db.set_support_sync(pid, uid, f"G{i}", "for")

        # Tick 1: suspicious (>50% dropped) -> hold off, keep all 5 rows, alert admin
        asyncio.run(c._tick_kind(guild, "senate"))
        c.close_proposal.assert_not_awaited()
        c.queue.assert_not_awaited()
        self.assertEqual(len(db.support_sync(pid)), 5)
        self.assertEqual(c._admin.await_count, 1)

        # Member cache heals before Tick 2!
        guild._present.update(uids)
        asyncio.run(c._tick_kind(guild, "senate"))
        c.close_proposal.assert_not_awaited()
        c.queue.assert_awaited_once()
        self.assertEqual(len(db.support_sync(pid)), 5)

    def test_3_single_lost_seat_not_deleted_shown_separately_in_card_and_archive(self):
        """When 1 of 5 loses their seat (<= 50%), proposal expires, ALL 5 rows stay in vote_support
        (4 valid=1, 1 valid=0), and card() + archive_lines() show counted vs not-counted separately."""
        gid = 753
        alliances = {f"H{i}": sheets.Alliance(f"All{i}", f"H{i}", f"Adm{i}", 1200 + i) for i in range(1, 6)}
        uids = [401, 402, 403, 404, 405]
        guild, c, gids = self._setup(
            gid, alliances, uids, {f"H{i}": 20 for i in range(1, 6)}, [f"H{i}" for i in range(1, 6)],
            [(400 + i, f"H{i}") for i in range(1, 6)], {400 + i: f"H{i}" for i in range(1, 6)},
        )
        pid = self._expired_prop(gid)
        for i, uid in enumerate(uids, start=1):
            db.set_support_sync(pid, uid, f"H{i}", "for")
        db.revoke_grant_sync(gids[(405, "H5")], 1, "revoked")

        asyncio.run(c._tick_kind(guild, "senate"))
        c.queue.assert_not_awaited()
        c.close_proposal.assert_awaited_once()
        self.assertEqual(c.close_proposal.await_args.args[2], "expired")

        # Audit trail preserved: ALL 5 rows still exist in vote_support, with valid flag!
        rows = db.support_sync(pid)
        self.assertEqual(len(rows), 5)
        by_uid = {r["user_id"]: r for r in rows}
        self.assertEqual(by_uid[405]["valid"], 0)
        self.assertTrue(all(by_uid[u]["valid"] == 1 for u in [401, 402, 403, 404]))

        # Card shows 4 counted supporters AND separate not-counted field mentioning <@405>
        db.update_proposal_sync(pid, status="expired")
        p = db.get_proposal_sync(pid)
        embed, _view = asyncio.run(c.card(guild, p))
        fields = {f.name: f.value for f in embed.fields}
        sup_field = next(v for k, v in fields.items() if "Supporters (4)" in k)
        self.assertNotIn("<@405>", sup_field)
        dropped_field = next((v for k, v in fields.items() if "Not counted" in k), "")
        self.assertIn("<@405>", dropped_field)

        # Archive shows counted supporters AND not-counted separately
        arch = "\n".join(asyncio.run(c.archive_lines(guild, p, None, None)))
        self.assertIn("<@401>", arch)
        self.assertIn("<@405>", arch)
        self.assertIn("Not counted", arch)

    def test_4_symmetry_rename_and_admiral_still_work_non_destructively(self):
        """Opponent loss (5 👍 vs 3 👎 -> 5 vs 2 -> queues) and tag rename OLD -> NEW both work without deleting rows."""
        gid = 754
        alliances = {f"K{i}": sheets.Alliance(f"All{i}", f"K{i}", f"Adm{i}", 1300 + i) for i in range(1, 9)}
        alliances["NEW"] = sheets.Alliance("Renamed", "NEW", "Adm1", 1301)
        uids = [501, 502, 503, 504, 505, 506, 507, 508]
        guild, c, gids = self._setup(
            gid, alliances, uids, {**{f"K{i}": 20 for i in range(1, 9)}, "NEW": 20},
            [f"K{i}" for i in range(1, 9)] + ["NEW"],
            [(501, "NEW")] + [(500 + i, f"K{i}") for i in range(2, 9)],
            {501: "NEW", **{500 + i: f"K{i}" for i in range(2, 9)}},
        )
        pid = self._expired_prop(gid)
        db.set_support_sync(pid, 501, "OLD", "for")  # renamed alliance
        for i in range(2, 6):
            db.set_support_sync(pid, 500 + i, f"K{i}", "for")
        for i in range(6, 9):
            db.set_support_sync(pid, 500 + i, f"K{i}", "against")
        db.revoke_grant_sync(gids[(508, "K8")], 1, "revoked")

        asyncio.run(c._tick_kind(guild, "senate"))
        c.queue.assert_awaited_once()
        rows = {r["user_id"]: r for r in db.support_sync(pid)}
        self.assertEqual(len(rows), 8)           # nothing deleted!
        self.assertEqual(rows[501]["tag"], "NEW")
        self.assertEqual(rows[501]["valid"], 1)
        self.assertEqual(rows[508]["valid"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
