"""Korrekturen nach Prüfrunde 16 (Sonnet): Kürzel-Konflikt (M1-M3), Qoda History nicht lesbar (M4), Nachposten der
Zugkarte (M5), Warteschlange (M6), L1-L6."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, inter, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from test_review10_fixes import running_draft  # noqa: E402
from test_walkthrough_1224 import Base, dup_live, merge_setup, save_snapshot  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft as draft_mod, draft_ranking  # noqa: E402

DAY = 86400


def held(gid):
    """Geplanter Start, angehalten wegen [A3] (unsere 603 heißt jetzt A3X, 699 trägt A3)."""
    c = cog(live())
    rid = frozen_ranking(gid, c)
    c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=dup_live())
    did = db.create_draft_sync(gid, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
    c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
    c.load_map = AsyncMock(return_value=MagicMock())
    c.post_registered_card = AsyncMock(return_value=True)
    asyncio.run(c.launch(MagicMock(id=gid), db.get_draft_sync(did)))
    return c, rid, did


class ApplyRenameClickTests(Base):
    """M1: der Klick nimmt nur einer Einzelmeldung den Knopf - Konflikt-Karte und Überwachung behalten ihre Knöpfe."""

    def click(self, rows):
        from bot401.cogs import rename
        c = rename.RenameCog(MagicMock())
        c.apply_rename_now = AsyncMock(return_value={"key": "rename_now_done", "old": "A3", "new": "A3X"})
        i = MagicMock(guild_id=26101, guild=MagicMock(id=26101), user=MagicMock(mention="<@9>"))
        i.response.defer, i.followup.send = AsyncMock(), AsyncMock()
        i.message = MagicMock(components=[MagicMock(children=[MagicMock() for _ in range(n)]) for n in rows],
                              edit=AsyncMock())
        with patch.object(rename, "is_admin", return_value=True), patch.object(rename, "admin_channel",
                                                                               return_value=None):
            asyncio.run(c.apply_rename_click(i, 603))
        return i

    def test_card_with_more_buttons_keeps_them(self):
        self.click([3]).message.edit.assert_not_awaited()
        self.click([2, 1]).message.edit.assert_not_awaited()

    def test_single_report_loses_its_button(self):
        self.click([1]).message.edit.assert_awaited_once_with(view=None)


@patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)   # Y7b/X19: Umbenennungen nur gemeldet
class ConflictRecheckTests(Base):
    """M2: der Konflikt löst sich auch von selbst (alle 30 Min, frische Daten)."""

    def test_periodic_recheck_resolves_and_is_throttled(self):
        c, _rid, did = held(26201)
        g = MagicMock(id=26201)
        pro = c.bot.get_cog("RenameCog").pro
        now = time.time()
        self.assertFalse(asyncio.run(c.recheck_tag_conflicts(g, now=now, periodic=True)))   # Konflikt besteht
        pro.alliances.assert_awaited()
        self.assertFalse(pro.alliances.await_args.kwargs.get("stale_ok", True))
        page = dup_live()
        page.pop("A3")                                                       # die neue Allianz heißt jetzt anders
        pro.alliances = AsyncMock(return_value=page)
        self.assertFalse(asyncio.run(c.recheck_tag_conflicts(g, now=now + 60, periodic=True)))
        pro.alliances.assert_not_awaited()                                   # gedrosselt
        self.assertTrue(asyncio.run(c.recheck_tag_conflicts(g, now=now + draft_mod.STFC_RETRY, periodic=True)))
        self.assertIsNotNone(db.get_draft_sync(did)["begin_at"])
        self.assertEqual(db.open_cards_sync(26201, did, "tag_conflict"), [])


@patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)   # Y7b/X19: Umbenennungen nur gemeldet
class ConflictPreviewRestartTests(Base):
    """M3: Start-Vorschau und Senats-Neustart kennen den Kürzel-Konflikt."""

    def test_plan_preview_and_stale_start(self):
        c = cog(live())
        rid = frozen_ranking(26301, c)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=dup_live())
        plan = asyncio.run(c.start_plan_from(MagicMock(id=26301), db.get_ranking_sync(rid)))
        self.assertEqual(plan["conflicts"], [{"tag": "A3", "stfc_id": 603, "now_tag": "A3X", "other_id": 699}])
        full = dict(plan, begin_at=time.time() + 3600, early=False, season="15", season_at=time.time() + 9 * DAY,
                    rule_day=time.time(), hours=16, when="202701212000", ranking_id=None)
        text = c.preview_text(full)
        self.assertIn("Tag conflict", text)
        self.assertIn("our alliance (stfc.pro ID 603) is now called [A3X]", text)
        with db._conn() as conn:                                             # Apply rename aus der Vorschau
            conn.execute("UPDATE alliance_identities SET applied_tag = 'A3X' WHERE stfc_id = 603")
        c.start_lock = asyncio.Lock()
        i = inter(26301)
        asyncio.run(c.begin(i, full))
        self.assertIn("A rename was applied while this preview was open", i.followup.send.await_args.args[0])
        self.assertIsNone(db.current_draft_sync(26301))

    def test_no_conflict_no_note(self):
        c = cog(live())
        rid = frozen_ranking(26302, c)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=26302), db.get_ranking_sync(rid)))
        self.assertEqual(plan["conflicts"], [])

    def test_restart_reports_the_conflict_with_ping_and_buttons(self):
        from bot401 import votes as vt
        c = cog(live())
        c.lock, c.start_lock = asyncio.Lock(), asyncio.Lock()
        rid = frozen_ranking(26303, c)
        did = running_draft(26303)
        db.update_draft_sync(did, ranking_id=rid, restart_vote_id=77)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=dup_live())
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        vote = {"id": 77, "draft_restart_id": did, "status": "done", "result": json.dumps({"tag": vt.TAG_PASSED})}
        with patch.object(draft_mod, "_channel", return_value=None):
            self.assertTrue(asyncio.run(c.handle_restart_vote(MagicMock(id=26303), vote)))
        call = next(x for x in c._admin.await_args_list if "restarted, but a tag" in x.args[1])
        self.assertTrue(call.kwargs.get("ping"))
        self.assertIn("b401:rename:apply:603", [b.custom_id for b in call.kwargs["view"].children])


class QodaHistoryUnreadableTests(Base):
    """M4: Qoda History nicht lesbar - Vorschlag ohne Rotation, laut im Log und auf der Karte."""

    def test_freeze_warns_with_ping(self):
        c = cog(live())
        c.bot.get_cog("SheetCog").client.values = AsyncMock(side_effect=RuntimeError("sheets down"))
        c.post_qoda_card = AsyncMock()
        rid = db.create_ranking_sync(26401, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() - 60, 9)
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}):
            asyncio.run(c.freeze_season(MagicMock(id=26401), db.get_ranking_sync(rid), "auto"))
        call = c._admin.await_args
        self.assertIn("could not be read - the Qoda proposal above ignores the rotation", call.args[1])
        self.assertTrue(call.kwargs.get("ping"))
        self.assertIn("could not be read", c.post_qoda_card.await_args.kwargs["hint"])

    def test_readable_history_is_quiet(self):
        c = cog(live())
        rid = frozen_ranking(26402, c)
        self.assertIsNotNone(rid)
        c2 = cog(live())
        c2.post_qoda_card = AsyncMock()
        rid2 = db.create_ranking_sync(26403, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() - 60, 9)
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}):
            asyncio.run(c2.freeze_season(MagicMock(id=26403), db.get_ranking_sync(rid2), "auto"))
        self.assertFalse(c2._admin.await_args.kwargs.get("ping"))
        self.assertEqual(c2.post_qoda_card.await_args.kwargs["hint"], "")


class RepostBackoffTests(Base):
    """M5: Zugkarte lässt sich nicht posten - längere Abstände, höchstens stündlich laut, Meldung erst bei Erfolg."""

    def setUp(self):
        super().setUp()
        from _draftcog import make_cog
        self.did = db.create_draft_sync(26501, "15", "202701212000", [(1, "A0", 2), (2, "B0", 2)])
        db.update_draft_sync(self.did, status="running")
        db.update_slot_sync(self.did, 1, status="active", deadline=time.time() + 3600)
        self.c = make_cog(map=MagicMock(), post_turn=AsyncMock(side_effect=RuntimeError("Forbidden")),
                          _admin=AsyncMock(), next_turn=AsyncMock())
        self.g = MagicMock(id=26501)

    def repost(self, at):
        slots = db.draft_slots_sync(self.did)
        with patch.object(draft_mod.time, "time", return_value=at):
            asyncio.run(self.c.repost_turn(self.g, db.get_draft_sync(self.did), slots[0], slots))

    def test_backs_off_and_tells_once_per_hour(self):
        now = time.time()
        self.repost(now)
        self.assertEqual(self.c.post_turn.await_count, 1)
        first = self.c._admin.await_args
        self.assertIn("could not be posted (RuntimeError), attempt 1", first.args[1])
        self.assertTrue(first.kwargs.get("ping"))
        self.repost(now + draft_mod.STALL_AFTER + 1)                       # Abstand nach 1 Fehler: 6 Min
        self.assertEqual(self.c.post_turn.await_count, 1)
        self.repost(now + 2 * draft_mod.STALL_AFTER + 1)
        self.assertEqual(self.c.post_turn.await_count, 2)
        self.assertEqual(self.c._admin.await_count, 1)                      # zweiter Fehlschlag: still
        self.c.post_turn = AsyncMock(side_effect=lambda g, d, s, ss: db.update_slot_sync(d["id"], s["rank"],
                                                                                       turn_message_id=777))
        self.repost(now + 3 * 3600)
        self.assertIn("posted again", self.c._admin.await_args.args[1])
        self.assertEqual(self.c.__dict__["_repost_fail"], {})


class AnnouncementGapsTests(Base):
    """M6: fehlender Territory-Kanal zählt als Postfehler; automatische Zuteilung wird nachgeholt."""

    def test_missing_channel_raises_so_the_pick_is_queued(self):
        c = cog(live())
        c.map = MagicMock(names=MagicMock(return_value="X"))
        c.post = AsyncMock(return_value=None)
        c.image = AsyncMock(return_value=None)
        c.link = MagicMock(return_value="https://x")
        did = running_draft(26601)
        slots = db.draft_slots_sync(did)
        with self.assertRaises(LookupError):
            asyncio.run(c.post_pick(MagicMock(id=26601), db.get_draft_sync(did), slots, slots[0], ["10"], "<@9>"))
        with self.assertRaises(LookupError):
            asyncio.run(c.post_auto(MagicMock(id=26601), db.get_draft_sync(did), slots, slots[0], ["10"]))

    def test_auto_assignment_is_retried_late(self):
        c = cog(live())
        c.map = MagicMock()
        did = running_draft(26602)
        db.update_slot_sync(did, 2, status="done", picks='["30"]')
        c.post_auto = AsyncMock()
        guild = MagicMock(id=26602)
        asyncio.run(c.queue_announcement(guild, did, "auto", rank=2))
        asyncio.run(c.retry_announcements(guild, now=time.time() + 301))
        self.assertTrue(c.post_auto.await_args.kwargs["late"])
        self.assertEqual(c.post_auto.await_args.args[4], ["30"])
        self.assertEqual(db.due_announcements_sync(26602, time.time() + 10 ** 6), [])


class CacheAutoLateTests(Base):
    """L1: der automatische Rückfall (cache_auto) startet nach dem Season-Start nicht von selbst (Z45)."""

    def test_late_card_after_the_season_start(self):
        c = cog(live())
        rid = frozen_ranking(26701, c, season_in=-60)
        db.update_ranking_sync(rid, source="cache_auto")
        did = db.create_draft_sync(26701, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.post_registered_card = AsyncMock(return_value=True)
        asyncio.run(c.launch(MagicMock(id=26701), db.get_draft_sync(did)))
        c.kickoff.assert_not_awaited()
        self.assertEqual(len(db.open_cards_sync(26701, did, "start_late")), 1)

    def test_admin_unchecked_click_still_skips_the_late_card(self):
        c = cog(live())
        rid = frozen_ranking(26702, c, season_in=-60)
        did = db.create_draft_sync(26702, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        asyncio.run(c.launch(MagicMock(id=26702), db.get_draft_sync(did), unchecked=True))
        self.assertEqual(db.open_cards_sync(26702, did, "start_late"), [])


class CacheClickRaceTests(Base):
    """L2: „Use saved data“ nach dem automatischen Rückfall friert nicht ein zweites Mal ein."""

    def test_click_after_auto_freeze_is_refused(self):
        c = cog(None)
        rid = db.create_ranking_sync(26801, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() - 60, 9)
        db.update_ranking_sync(rid, cache_offer_id=555)
        save_snapshot(time.time() - 3600)
        row = db.get_ranking_sync(rid)
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}):
            asyncio.run(c.freeze_season(MagicMock(id=26801), row, "cache_auto",
                                        found=asyncio.run(c.cached_server_page())[0]))
        frozen = db.get_ranking_sync(rid)
        self.assertEqual((frozen["status"], frozen["source"]), ("frozen", "cache_auto"))
        i = inter(26801)
        i.message = MagicMock(id=555)
        i.response.defer = AsyncMock()
        with patch.object(draft_ranking, "is_admin", return_value=True), \
                patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}), \
                patch.object(db, "get_ranking", AsyncMock(side_effect=[dict(row, status="planned",
                                                                             cache_offer_id=555),   # Klick: alt
                                                                        frozen])):
            asyncio.run(c.rank_cache(i, rid, "use"))
        after = db.get_ranking_sync(rid)
        self.assertEqual((after["taken_at"], after["source"]), (frozen["taken_at"], "cache_auto"))
        self.assertEqual(i.followup.send.await_args.args[0].lower(), t_closed())


def t_closed() -> str:
    from bot401.texts import t
    return t("rank_card_closed").lower()


class PreviewMergeCardTests(Base):
    """L3: eine Karte „Z gets the higher place“ aus der Vorschau gilt beim Start weiter und gehört dann zum Draft."""

    def test_preview_card_is_reused_and_adopted(self):
        c = cog(live())
        rid = merge_setup(26901, c, new=True)
        row = db.get_ranking_sync(rid)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=26901), row))
        self.assertTrue(plan["merge_new"])
        c.post_registered_card = AsyncMock(return_value=True)
        asyncio.run(c.offer_merge_new_cards(MagicMock(id=26901), row, plan["merge_new"]))
        preview = db.open_cards_sync(26901, None, "merge_new")
        self.assertEqual([x["draft_id"] for x in preview], [None])
        did = db.create_draft_sync(26901, "15", "202701212000", [], launching=True, ranking_id=rid)
        c.post_qoda_card = AsyncMock()
        self.assertTrue(asyncio.run(c.hold_for_merge_new(MagicMock(id=26901), db.get_draft_sync(did), row, plan)))
        cards = db.open_cards_sync(26901, None, "merge_new")
        self.assertEqual([(x["id"], x["draft_id"]) for x in cards], [(preview[0]["id"], did)])   # keine zweite


class MergeChoicesResetTests(Base):
    """L5: Admin-Entscheidungen zu Fusionen gelten nur für das Ranking, zu dem sie getroffen wurden."""

    def test_new_freeze_clears_them_and_says_so(self):
        c = cog(live())
        rid = frozen_ranking(27001, c)
        db.update_ranking_sync(rid, merge_keep="[603]", merge_new_choice='{"700": "drop"}')
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}):
            asyncio.run(c.freeze_season(MagicMock(id=27001), db.get_ranking_sync(rid), "manual", by=9))
        row = db.get_ranking_sync(rid)
        self.assertEqual((row["merge_keep"], row["merge_new_choice"]), ("[]", "{}"))
        self.assertTrue(any("no longer apply" in x.args[1] for x in c._admin.await_args_list))


class AdminLengthTests(Base):
    """L6: überlange Admin-Meldung wird gekürzt statt von Discord abgelehnt."""

    def test_embed_fits(self):
        from _draftcog import make_cog
        c = make_cog()
        channel = MagicMock(send=AsyncMock())
        with patch.object(draft_mod, "admin_channel", return_value=channel):
            asyncio.run(c._admin(MagicMock(id=27101), "x" * 5000))
        self.assertLessEqual(len(channel.send.await_args.kwargs["embed"].description), 4096)


class CorrectionQodaHistoryTests(Base):
    """G2 + /draft correct: ändert die Korrektur, wer nach beidseitigem Pass Qoda genommen hat, sagen es die Admins."""

    def setup_done(self, gid):
        from bot401 import territory as tt
        did = db.create_draft_sync(gid, "15", "202701212000", [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)],
                                   "BRV", "CRN")
        db.update_draft_sync(did, status="done", a_choice="pass", b_choice="pass", finished_at=time.time())
        for rank, ids in {1: ["10"], 2: [tt.QODA_ID, "11"], 3: ["12"]}.items():
            db.update_slot_sync(did, rank, status="done", picks=json.dumps(ids), picked_at=1.0)
        return did

    def correct(self, gid, did, new):
        from _draftcog import make_cog
        terr = {x: MagicMock(name=x) for x in ("10", "11", "12", "2088113723")}
        for k, v in terr.items():
            v.name = k
        c = make_cog(map=MagicMock(territories=terr, names=lambda ids: ", ".join(ids)), post_final=AsyncMock(
            return_value=None), write_sheet=AsyncMock(), _admin=AsyncMock())
        c.lock = asyncio.Lock()
        i = inter(gid)
        asyncio.run(c.apply_correction(i, did, new))
        return c

    def test_moving_qoda_away_from_a_holder_is_reported(self):
        from bot401 import territory as tt
        did = self.setup_done(27201)
        c = self.correct(27201, did, {"ALP": ["10", tt.QODA_ID], "BRV": ["11"], "CRN": ["12"]})
        call = next(x for x in c._admin.await_args_list if "Qoda History row" in x.args[1])
        self.assertIn('"Passed" column by hand to: [BRV], [CRN]', call.args[1])
        self.assertTrue(call.kwargs.get("ping"))

    def test_other_corrections_stay_quiet(self):
        from bot401 import territory as tt
        did = self.setup_done(27202)
        c = self.correct(27202, did, {"ALP": ["11"], "BRV": [tt.QODA_ID, "10"], "CRN": ["12"]})
        self.assertFalse(any("Qoda History row" in x.args[1] for x in c._admin.await_args_list))


if __name__ == "__main__":
    unittest.main()
