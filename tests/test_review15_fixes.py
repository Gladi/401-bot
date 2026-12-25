"""Review-Runde 15: gescheiterter Start laut (Ping + öffentlicher Hinweis), nie still auf weniger als die höchste
mögliche Zahl kürzen, Vorschlag mit Qoda-Rolle, /draft status mit ganzen Zeilen, release_hold ohne Karte."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_territory import M  # noqa: E402
from bot401 import db, suggest  # noqa: E402
from bot401.cogs import draft  # noqa: E402


class Round15Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_a_failed_start_pings_and_tells_the_members(self):
        c = cog(live())
        did = db.create_draft_sync(15101, "15", "202701212000", [(1, "A0", 5)])
        db.update_draft_sync(did, status="launching")
        c._admin = AsyncMock()
        c.say = AsyncMock()
        asyncio.run(c.start_failed(MagicMock(id=15101), db.get_draft_sync(did), RuntimeError("boom")))
        self.assertEqual(db.get_draft_sync(did)["status"], "failed")
        self.assertTrue(c._admin.await_args.kwargs.get("ping"))
        c.say.assert_awaited_once()
        self.assertEqual(c.say.await_args.args[1], "draft_start_failed_public")

    def test_the_public_note_never_hides_the_admin_message(self):
        c = cog(live())
        did = db.create_draft_sync(15102, "15", "202701212000", [(1, "A0", 5)])
        db.update_draft_sync(did, status="launching")
        c._admin = AsyncMock()
        c.say = AsyncMock(side_effect=RuntimeError("no channel"))
        asyncio.run(c.start_failed(MagicMock(id=15102), db.get_draft_sync(did), RuntimeError("boom")))
        c._admin.assert_awaited_once()

    def test_no_silent_reduce_below_the_highest_possible_number(self):
        from _draftcog import make_cog
        did = db.create_draft_sync(15103, "15", "202701212000", [(7, "VQN", 3), (8, "DZG", 3), (9, "XYZ", 3)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 7, status="done", picks=json.dumps(["10", "11", "12"]), picked_at=1.0)
        c = make_cog(map=MagicMock(), check_remind=AsyncMock(return_value=None), post_turn=AsyncMock(),
                     write_sheet=AsyncMock(), _admin=AsyncMock(), finish=AsyncMock())
        c.map.max_possible = MagicMock(side_effect=lambda count, taken, strict=True, **_k: 1 if strict else 2)
        asyncio.run(c.next_turn(MagicMock(id=15103), did))
        slot = next(x for x in db.draft_slots_sync(did) if x["rank"] == 8)
        self.assertEqual((slot["status"], slot["count"], slot["deadend"]), ("active", 2, 1))
        self.assertEqual(c.post_turn.await_args.kwargs["note"][0], "draft_turn_deadend")

    def test_suggest_passes_the_qoda_role_to_the_strictness(self):
        m = MagicMock(wraps=M)
        seen = {}

        def fake(count, taken, **kw):
            seen.update(kw)
            return 0
        m.max_possible = MagicMock(side_effect=fake)
        try:
            suggest.suggest(m, "community", 2, set(), qoda="A", qoda_taken=["x"])
        except Exception:  # noqa: BLE001 - nur die Argumente zählen
            pass
        self.assertEqual((seen.get("qoda"), seen.get("qoda_taken")), ("A", ["x"]))

    def test_status_keeps_whole_lines(self):
        c = cog(live())
        slots = [(r, f"T{r:02d}" + "X" * 40, 2) for r in range(1, 61)]
        did = db.create_draft_sync(15104, "15", "202701212000", slots)
        db.update_draft_sync(did, status="running")
        c._current = AsyncMock(return_value=db.get_draft_sync(did))
        c.map = MagicMock()
        i = MagicMock(guild_id=15104)
        i.response.send_message = AsyncMock()
        asyncio.run(draft.DraftCog.status.callback(c, i))
        text = i.response.send_message.await_args.args[0]
        self.assertLessEqual(len(text), 2000)
        self.assertIn("more", text.splitlines()[-1])

    def test_release_hold_without_a_card_still_reports_the_start(self):
        did = db.create_draft_sync(15105, "15", "202701212000", [], begin_at=time.time() + 60)
        cid = db.hold_for_card_sync(did, 15105, "start_unchecked", {"season": "15"})
        db.close_card_sync(cid, "test")
        self.assertEqual(db.release_hold_sync(did, "start_unchecked", "auto", time.time(), None), [])
        self.assertIsNotNone(db.get_draft_sync(did)["begin_at"])


class OpusRound15Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def running(self, gid, card=None):
        did = db.create_draft_sync(gid, "15", "202701212000", [(1, "A0", 2), (2, "B0", 2), (3, "C0", 2)])
        db.update_draft_sync(did, status="running")
        db.update_slot_sync(did, 1, status="active", deadline=time.time() + 3600, turn_message_id=card)
        return did

    def heal_cog(self):
        from _draftcog import make_cog
        return make_cog(map=MagicMock(), post_turn=AsyncMock(), _admin=AsyncMock(), next_turn=AsyncMock())

    def test_a_missing_turn_card_is_posted_again_after_two_ticks(self):
        did = self.running(15201)
        c = self.heal_cog()
        c.post_turn = AsyncMock(side_effect=lambda g, d, s, ss: db.update_slot_sync(d["id"], s["rank"],
                                                                                  turn_message_id=777))  # R16 M5
        g = MagicMock(id=15201)
        slot = next(s for s in db.draft_slots_sync(did) if s["rank"] == 1)
        asyncio.run(c.heal_stalled(g, db.get_draft_sync(did), slot))
        c.post_turn.assert_not_awaited()                       # erster Takt: nur merken (Post kann noch laufen)
        c._stalled[did] = (c._stalled[did][0], time.time() - draft.STALL_AFTER - 1)
        asyncio.run(c.heal_stalled(g, db.get_draft_sync(did), slot))
        c.post_turn.assert_awaited_once()
        self.assertIn("posted again", c._admin.await_args.args[1])
        self.assertAlmostEqual(db.draft_slots_sync(did)[0]["deadline"], slot["deadline"], places=3)

    def test_a_turn_with_its_card_is_left_alone(self):
        did = self.running(15202, card=4242)
        c = self.heal_cog()
        slot = next(s for s in db.draft_slots_sync(did) if s["rank"] == 1)
        for _ in range(2):
            asyncio.run(c.heal_stalled(MagicMock(id=15202), db.get_draft_sync(did), slot))
            c._stalled.get(did) and c._stalled.__setitem__(did, (c._stalled[did][0], 0.0))
        c.post_turn.assert_not_awaited()
        c.next_turn.assert_not_awaited()

    def test_a_running_draft_without_a_turn_opens_the_next_one(self):
        did = self.running(15203)
        db.update_slot_sync(did, 1, status="done", deadline=None, picks=json.dumps(["10", "11"]), picked_at=1.0)
        c = self.heal_cog()
        g = MagicMock(id=15203)
        asyncio.run(c.heal_stalled(g, db.get_draft_sync(did), None))
        c.next_turn.assert_not_awaited()
        c._stalled[did] = (c._stalled[did][0], 0.0)
        asyncio.run(c.heal_stalled(g, db.get_draft_sync(did), None))
        c.next_turn.assert_awaited_once()

    def test_progress_between_ticks_resets_the_watch(self):
        did = self.running(15204)
        db.update_slot_sync(did, 1, status="done", deadline=None, picks=json.dumps(["10", "11"]), picked_at=1.0)
        c = self.heal_cog()
        g = MagicMock(id=15204)
        asyncio.run(c.heal_stalled(g, db.get_draft_sync(did), None))
        c._stalled[did] = (c._stalled[did][0], 0.0)
        db.update_slot_sync(did, 2, status="done", picks=json.dumps(["12", "13"]), picked_at=2.0)   # es ging weiter
        asyncio.run(c.heal_stalled(g, db.get_draft_sync(did), None))
        c.next_turn.assert_not_awaited()

    def test_no_healing_while_the_start_runs(self):
        did = self.running(15205)
        db.update_slot_sync(did, 1, status="waiting", deadline=None)
        c = self.heal_cog()
        c.launching.add(did)
        c._stalled[did] = ((None, 0), 0.0)
        asyncio.run(c.heal_stalled(MagicMock(id=15205), db.get_draft_sync(did), None))
        c.next_turn.assert_not_awaited()

    def test_kickoff_flushes_health_actions_before_the_first_turn(self):
        from _draftcog import make_cog
        did = db.create_draft_sync(15206, "15", "202701212000", [(1, "A0", 2)])
        db.update_draft_sync(did, status="launching")
        order = []
        c = make_cog(capture_snapshot=AsyncMock(return_value=1), write_sheet=AsyncMock(), post_ranking=AsyncMock(),
                     _admin=AsyncMock(), refresh_qoda_history=AsyncMock(),
                     flush_pending_health_actions=AsyncMock(side_effect=lambda *a: order.append("flush")),
                     next_turn=AsyncMock(side_effect=lambda *a: order.append("turn")))
        asyncio.run(c.kickoff(MagicMock(id=15206), did, []))
        self.assertEqual(order, ["flush", "turn"])

    def test_the_rule_reader_knows_discord_formatting(self):
        from bot401 import rule_values as rv
        for text in ("1\\* or higher", "**1*** or higher", "1* or higher"):
            self.assertEqual(rv.read_one("min_tier", text)[0], 1, text)
        self.assertIsNone(rv.read_one("min_tier", "2** or higher")[0])
        for text in ("16h", "16 hrs", "16 hours"):
            self.assertEqual(rv.read_one("hours", text)[0], 16, text)


class RestartRepostTests(unittest.TestCase):
    """Review R15 H1 (Opus): aktiver Zug ohne Zugkarte bekommt nach dem Neustart seine Karte, Frist unverändert."""

    def setUp(self):
        db.init()

    def test_restart_posts_the_missing_turn_card(self):
        from test_draft_restart import SLOTS, _fresh_cog, _make_guild   # setzt beim Import eine eigene DB-Datei
        db.init()
        guild, _ch = _make_guild(15301)
        deadline = time.time() + 5 * 3600

        async def scenario():
            await db.set_config(guild.id, {"channel_territory": "9001"})
            did = await db.create_draft(guild.id, "15", "2027-01-21", SLOTS, None, None)
            await db.update_draft(did, status="running")
            await db.update_slot(did, 1, status="active", deadline=deadline)
            cog = _fresh_cog(guild)
            cog.post_turn = AsyncMock()
            cog._admin = AsyncMock()
            await cog.recover_after_restart()
            return cog, did

        cog, did = asyncio.run(scenario())
        cog.post_turn.assert_awaited_once()
        self.assertEqual(cog.post_turn.await_args.args[2]["rank"], 1)
        self.assertAlmostEqual(db.draft_slots_sync(did)[0]["deadline"], deadline, places=3)


if __name__ == "__main__":
    unittest.main()
