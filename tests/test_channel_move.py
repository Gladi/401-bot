"""Paket 7: Kanalwechsel per /setup channels zieht die Karten um - neue Karte posten, speichern, alte in die
Aufräumliste (gelöscht wird erst danach, bei Fehlern später erneut); Draft-Kanäle sind gesperrt, solange ein Draft
läuft."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

import discord  # noqa: E402

from bot401 import db, settings as st  # noqa: E402
from bot401.cogs import setup as setup_mod, votes as votes_mod  # noqa: E402
from bot401.texts import T  # noqa: E402

GID = 9202
OLD, NEW = 11, 22


def channel(cid):
    ch = MagicMock(spec=discord.TextChannel)
    ch.id = cid
    ch.mention = f"<#{cid}>"
    counter = iter(range(1000 + cid * 100, 2000 + cid * 100))
    ch.send = AsyncMock(side_effect=lambda *a, **k: MagicMock(id=next(counter)))
    ch.deleted = []

    def partial(mid):
        pm = MagicMock()

        async def delete():
            ch.deleted.append(mid)
        pm.delete = AsyncMock(side_effect=delete)
        return pm
    ch.get_partial_message = MagicMock(side_effect=partial)
    return ch


class Base(unittest.TestCase):
    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("votes", "vote_proposals", "card_cleanup", "config", "drafts"):
                conn.execute(f"DELETE FROM {tbl}")
        self.old, self.new = channel(OLD), channel(NEW)
        self.guild = MagicMock(id=GID)
        self.guild.get_channel_or_thread = self.guild.get_channel = MagicMock(side_effect=lambda cid: {OLD: self.old, NEW: self.new}.get(cid))
        self.cog = votes_mod.VotesCog(MagicMock())
        self.cog.card = AsyncMock(return_value=(discord.Embed(title="card"), None))
        self.cog.vote_message = AsyncMock(return_value=(discord.Embed(title="vote"), None))
        self.cog.remind = AsyncMock()


class MoveTests(Base):
    def test_proposal_and_vote_cards_move_and_old_ones_are_cleaned(self):
        db.set_config_sync(GID, {st.channel_key("senate_proposals"): str(NEW), st.channel_key("senate_voting"): str(NEW)})
        pid = db.create_proposal_sync(GID, "senate", 1, "ABC", "P", "T", json.dumps(["Yes", "No"]), False)
        db.update_proposal_sync(pid, status="discussion", message_id=100)
        gone = db.create_proposal_sync(GID, "senate", 1, "ABC", "Old", "T", json.dumps(["Yes", "No"]), False)
        db.update_proposal_sync(gone, status="expired", message_id=101, closed_at=time.time() - 10 * 86400)
        vpid = db.create_proposal_sync(GID, "senate", 1, "ABC", "V", "T", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(GID, "senate", vpid, "V", json.dumps(["Yes", "No"]), False, time.time(),
                                  time.time() + 86400, "[]", "", "{}")
        db.update_vote_sync(vid, message_id=200, reminder_ids=json.dumps([[OLD, 300]]), reminder_id=300)

        moved = asyncio.run(self.cog.move_cards(self.guild, "senate_proposals", OLD, NEW))
        self.assertEqual(moved, 1)                                       # die alte Karte (abgelaufen) bleibt liegen
        self.assertNotEqual(db.get_proposal_sync(pid)["message_id"], 100)
        self.assertEqual(db.get_proposal_sync(gone)["message_id"], 101)
        moved = asyncio.run(self.cog.move_cards(self.guild, "senate_voting", OLD, NEW))
        self.assertEqual(moved, 1)
        v = db.get_vote_sync(vid)
        self.assertNotEqual(v["message_id"], 200)
        self.assertIsNone(v["reminder_ids"])
        self.cog.remind.assert_awaited_once()                            # Erinnerung neu (mit Ping) im neuen Kanal
        rows = {(r["channel_id"], r["message_id"], r["what"]) for r in db.cleanups_sync(GID)}
        self.assertEqual(rows, {(OLD, 100, "proposal"), (OLD, 200, "vote"), (OLD, 300, "reminder")})
        self.assertEqual(self.new.send.await_count, 2)

        n = asyncio.run(votes_mod.sweep_cleanup(self.guild))
        self.assertEqual(n, 3)
        self.assertEqual(sorted(self.old.deleted), [100, 200, 300])
        self.assertEqual(db.cleanups_sync(GID), [])

    def test_admin_vote_in_that_channel_moves_too(self):
        pid = db.create_proposal_sync(GID, "admin", 1, "Admin", "A", "T", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(GID, "admin", pid, "A", json.dumps(["Yes", "No"]), False, time.time(),
                                  time.time() + 86400, "[]", "", "{}")
        db.update_vote_sync(vid, message_id=400, settings=json.dumps(
            {"voters": "senate", "mode": "secret", "quorum": True, "channel": OLD}))
        moved = asyncio.run(self.cog.move_cards(self.guild, "senate_voting", OLD, NEW))
        self.assertEqual(moved, 1)
        v = db.get_vote_sync(vid)
        self.assertEqual(json.loads(v["settings"])["channel"], NEW)
        self.assertEqual([(r["channel_id"], r["message_id"]) for r in db.cleanups_sync(GID)], [(OLD, 400)])

    def test_failed_delete_stays_on_the_list(self):
        db.add_cleanup_sync(GID, OLD, 500, "vote")
        db.add_cleanup_sync(GID, OLD, 501, "vote")
        resp = MagicMock(status=403, reason="Forbidden")

        def partial(mid):
            pm = MagicMock()
            pm.delete = AsyncMock(side_effect=discord.Forbidden(resp, "no") if mid == 500 else
                                  discord.NotFound(MagicMock(status=404, reason="nf"), "gone"))
            return pm
        self.old.get_partial_message = MagicMock(side_effect=partial)
        asyncio.run(votes_mod.sweep_cleanup(self.guild))
        rows = db.cleanups_sync(GID)
        self.assertEqual([(r["message_id"], r["tries"]) for r in rows], [(500, 1)])


class GiveUpTests(Base):
    def test_gives_up_after_many_tries(self):
        db.add_cleanup_sync(GID, OLD, 600, "vote")
        with db._conn() as conn:
            conn.execute("UPDATE card_cleanup SET tries = ?", (votes_mod.CLEANUP_GIVE_UP - 1,))
        pm = MagicMock()
        pm.delete = AsyncMock(side_effect=discord.Forbidden(MagicMock(status=403, reason="F"), "no"))
        self.old.get_partial_message = MagicMock(return_value=pm)
        asyncio.run(votes_mod.sweep_cleanup(self.guild))
        self.assertEqual(db.cleanups_sync(GID), [])


class AdminCardTests(Base):
    def test_register_qoda_and_cache_cards_move(self):
        from bot401.cogs import draft as draft_mod
        cog = draft_mod.DraftCog.__new__(draft_mod.DraftCog)
        with db._conn() as conn:
            for tbl in ("admin_cards", "rankings"):
                conn.execute(f"DELETE FROM {tbl}")
        cid = db.open_card_sync(GID, None, "merge_new")
        db.update_card_sync(cid, channel_id=OLD, message_id=700)

        async def poster(guild, card):
            return MagicMock(id=701, channel=MagicMock(id=NEW))
        cog.post_registered_card = draft_mod.DraftCog.post_registered_card.__get__(cog)
        cog._post_merge_new_card = poster
        rid = db.create_ranking_sync(GID, "15", time.time() + 86400, time.time(), None, None)
        db.update_ranking_sync(rid, status="frozen", card_message_id=710, cache_offer_id=711)
        old_msg = MagicMock(content="", embeds=[discord.Embed(title="Qoda")], components=[])
        self.old.fetch_message = AsyncMock(return_value=old_msg)
        moved = asyncio.run(cog.move_admin_cards(self.guild, OLD, NEW))
        self.assertEqual(moved, 3)
        card = db.get_card_sync(cid)
        self.assertEqual((card["channel_id"], card["message_id"]), (NEW, 701))
        row = db.get_ranking_sync(rid)
        self.assertNotIn(row["card_message_id"], (None, 710))
        self.assertNotIn(row["cache_offer_id"], (None, 711))
        self.assertEqual(sorted(r["message_id"] for r in db.cleanups_sync(GID)), [700, 710, 711])

    def test_answered_meanwhile_copy_is_removed(self):
        from bot401.cogs import draft as draft_mod
        cog = draft_mod.DraftCog.__new__(draft_mod.DraftCog)
        with db._conn() as conn:
            for tbl in ("admin_cards", "rankings"):
                conn.execute(f"DELETE FROM {tbl}")
        rid = db.create_ranking_sync(GID, "15", time.time() + 86400, time.time(), None, None)
        db.update_ranking_sync(rid, status="frozen", card_message_id=720)
        copy = MagicMock(id=721)
        copy.delete = AsyncMock()
        self.new.send = AsyncMock(return_value=copy)

        async def fetch(mid):                         # Klick während des Umzugs: Karte geschlossen
            db.update_ranking_sync(rid, card_message_id=None)
            return MagicMock(content="", embeds=[], components=[])
        self.old.fetch_message = AsyncMock(side_effect=fetch)
        self.assertEqual(asyncio.run(cog.move_admin_cards(self.guild, OLD, NEW)), 0)
        copy.delete.assert_awaited_once()
        self.assertEqual(db.cleanups_sync(GID), [])


class SetupLockTests(unittest.TestCase):
    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("config", "drafts", "card_cleanup"):
                conn.execute(f"DELETE FROM {tbl}")
        self.cog = setup_mod.SetupCog(MagicMock())

    def call(self, **channels):
        i = MagicMock()
        i.guild_id, i.guild.id = GID, GID
        i.response.send_message, i.followup.send = AsyncMock(), AsyncMock()
        with patch.object(setup_mod, "admin_channel", return_value=None):
            asyncio.run(setup_mod.SetupCog.channels.callback(self.cog, i, **channels))
        return i

    def new_channel(self, cid=NEW):
        new = MagicMock(spec=discord.TextChannel, id=cid)
        new.name = "new"
        return new

    def test_draft_channels_locked_once_the_draft_has_started(self):
        db.set_config_sync(GID, {st.channel_key("territory"): str(OLD)})
        did = db.create_draft_sync(GID, "15", "202701212000", [(1, "ABC", 5)], begin_at=time.time() + 86400)
        self.cog.move_after_change = AsyncMock(return_value=0)
        self.call(territory=self.new_channel())                          # F8: geplant = noch frei
        self.assertEqual(db.get_config_sync(GID)[st.channel_key("territory")], str(NEW))
        db.update_draft_sync(did, status="running")
        i = self.call(territory=self.new_channel(33))
        self.assertIn("cannot change until it ends", i.response.send_message.call_args.args[0])
        self.assertEqual(db.get_config_sync(GID)[st.channel_key("territory")], str(NEW))
        self.cog.move_after_change.reset_mock()
        self.call(senate_voting=self.new_channel())                      # andere Kanäle gehen weiter
        self.assertEqual(db.get_config_sync(GID)[st.channel_key("senate_voting")], str(NEW))
        self.assertEqual(self.cog.move_after_change.call_args.args[1], {"senate_voting": (None, NEW)})

    def test_admin_channel_locked_only_while_launching(self):
        db.set_config_sync(GID, {st.channel_key("log_admin"): str(OLD)})
        did = db.create_draft_sync(GID, "15", "202701212000", [(1, "ABC", 5)], begin_at=time.time() + 86400)
        db.update_draft_sync(did, status="launching")
        self.cog.move_after_change = AsyncMock(return_value=0)
        i = self.call(log_admin=self.new_channel())
        self.assertIn("cannot change until it ends", i.response.send_message.call_args.args[0])
        db.update_draft_sync(did, status="running")
        self.call(log_admin=self.new_channel())
        self.assertEqual(self.cog.move_after_change.call_args.args[1],
                         {"log_admin": (OLD, NEW), "admin_cards": (OLD, NEW)})

    def test_reports_log_counts_as_admin_channel_without_log_admin(self):
        db.set_config_sync(GID, {st.channel_key("log_reports"): str(OLD)})
        self.cog.move_after_change = AsyncMock(return_value=0)
        self.call(log_reports=self.new_channel())
        self.assertEqual(self.cog.move_after_change.call_args.args[1]["admin_cards"], (OLD, NEW))

    def test_no_draft_no_lock(self):
        db.set_config_sync(GID, {st.channel_key("territory"): str(OLD)})
        self.cog.move_after_change = AsyncMock(return_value=2)
        i = self.call(territory=self.new_channel())
        self.assertEqual(db.get_config_sync(GID)[st.channel_key("territory")], str(NEW))
        self.assertEqual(i.followup.send.call_args.args[0], T["setup_cards_moved"].format(n=2))


if __name__ == "__main__":
    unittest.main()
