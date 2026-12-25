"""Korrekturen nach Prüfrunde 16 (Opus): Neustart mit Fusion in neue Allianz (H1), Ergebnis-Post nachholen (M2),
wartender Neustart nach Season-Start bzw. per Status/Abbruch (M3), kein zweiter Draft einer fertigen Season (M4),
N1, N3-N5, N7-N9."""
import asyncio
import json
import re
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, day_in, inter, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from test_review10_fixes import running_draft  # noqa: E402
from test_walkthrough_1224 import (ApplyRenameTests, Base, DuplicateTagTests, RestartStfcWaitTests,  # noqa: E402
                                   dup_live, merge_setup)
from bot401 import db, ranking as rk, sheets  # noqa: E402
from bot401.cogs import draft as draft_mod  # noqa: E402
from bot401.texts import T  # noqa: E402

DAY = 86400


def logs(c):
    return [x.args[1] for x in c._admin.await_args_list]


class RestartMergeNewTests(Base):
    """H1: X + Y -> Z vor einem Senats-Neustart - Z bekommt gleich den höheren Platz, laut gemeldet, nicht gespeichert."""

    def test_restart_gives_z_the_higher_place_loudly(self):
        from bot401 import votes as vt
        c = cog(live())
        rid = merge_setup(27101, c, new=True)
        did = running_draft(27101)
        db.update_draft_sync(did, ranking_id=rid, restart_vote_id=78)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        vote = {"id": 78, "draft_restart_id": did, "status": "done", "result": json.dumps({"tag": vt.TAG_PASSED})}
        with patch.object(draft_mod, "_channel", return_value=None):
            self.assertTrue(asyncio.run(c.handle_restart_vote(MagicMock(id=27101), vote)))
        new = db.current_draft_sync(27101)
        tags = [s["tag"] for s in db.draft_slots_sync(new["id"])]
        self.assertEqual(tags[:4], ["A0", "A1", "ZN", "A3"])                 # ZN auf dem Platz von A2
        self.assertNotIn("A5", tags)
        call = next(x for x in c._admin.await_args_list if "merged into a new alliance since the ranking" in x.args[1])
        self.assertIn("[A2] + [A5] → [ZN]", call.args[1])
        self.assertIn("`/draft cancel`, then `/draft start`", call.args[1])
        self.assertTrue(call.kwargs.get("ping"))
        self.assertTrue(any("Ranking check before the restart" in x and "[A2]→[ZN]" in x for x in logs(c)))
        self.assertFalse(any("dissolved alliances" in x for x in logs(c)))
        self.assertIn(db.get_ranking_sync(rid)["merge_new_choice"] or "{}", ("{}",))   # ein Start von Hand fragt


@patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)   # Y7b/X19: Umbenennungen nur gemeldet
class PreviewConflictStartTests(Base):
    """M5 (Opus): Start aus der Vorschau trotz Kürzel-Konflikt - Knopf „Start anyway“ (rot) und lautes Admin-Log wie
    auf der Konfliktkarte."""

    def plan(self, gid, page):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=page)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        plan = asyncio.run(c.start_plan_from(MagicMock(id=gid), db.get_ranking_sync(rid)))
        plan.update(begin_at=None, early=False, season="15", when="202701212000", ranking_id=rid,
                    rule_day=time.time())

        async def build():
            return draft_mod.StartView(c, 9, plan)
        return c, plan, asyncio.run(build())

    def test_conflict_needs_start_anyway_and_is_logged_loudly(self):
        import discord
        c, plan, view = self.plan(27151, dup_live())
        self.assertEqual((view.go.label, view.go.style), ("Start anyway", discord.ButtonStyle.danger))
        asyncio.run(c.begin(inter(27151), plan))
        c.kickoff.assert_awaited_once()
        call = next(x for x in c._admin.await_args_list if "despite the tag conflict" in x.args[1])
        self.assertTrue(call.kwargs.get("ping"))

    def test_without_conflict_it_stays_a_plain_start(self):
        c, plan, view = self.plan(27152, live())
        self.assertEqual(view.go.label, "Start")
        asyncio.run(c.begin(inter(27152), plan))
        self.assertFalse(any("despite the tag conflict" in x for x in logs(c)))


class FinalPostTests(Base):
    """M2: Ergebnis-Post scheitert - Qoda-Zeile und Blatt trotzdem, lauter Hinweis, Nachholen über die Warteschlange."""

    n = 0

    def setUp(self):
        super().setUp()
        FinalPostTests.n += 1
        self.gid = 27200 + FinalPostTests.n                                 # je Test eigene Warteschlange
        self.did = db.create_draft_sync(self.gid, "15", "202701212000", [(1, "ALP", 5), (2, "BRV", 5)], "ALP", "BRV")
        db.update_draft_sync(self.did, status="running", a_choice="keep", b_choice="keep")
        for rank in (1, 2):
            db.update_slot_sync(self.did, rank, status="done", picks=json.dumps([str(10 + rank)]), picked_at=1.0)

    def test_failed_post_still_writes_qoda_and_sheet_and_is_posted_later(self):
        from _draftcog import make_cog
        c = make_cog(post_final=AsyncMock(side_effect=RuntimeError("Forbidden")), refresh_qoda_history=AsyncMock(),
                     write_sheet=AsyncMock(), _admin=AsyncMock(), map=MagicMock())
        sheet = MagicMock(queue=AsyncMock())
        with patch.object(draft_mod.DraftCog, "sheet", new_callable=PropertyMock, return_value=sheet):
            asyncio.run(c.finish(MagicMock(id=self.gid), self.did))
        self.assertEqual(sheet.queue.await_args.args[0], sheets.QODA)
        c.write_sheet.assert_awaited_once()
        call = next(x for x in c._admin.await_args_list if "final allocations could not be posted" in x.args[1])
        self.assertTrue(call.kwargs.get("ping"))
        self.assertIn("not posted yet", logs(c)[-1])
        later = time.time() + 10 * 3600
        self.assertEqual([r["kind"] for r in db.due_announcements_sync(self.gid, later)], ["final"])
        c.post_final = AsyncMock(return_value=MagicMock(id=5))
        asyncio.run(c.retry_announcements(MagicMock(id=self.gid), now=later))
        self.assertTrue(c.post_final.await_args.kwargs.get("late"))
        self.assertEqual(db.due_announcements_sync(self.gid, later), [])
        self.assertIn("the final allocations of season 15 was posted late", logs(c)[-1])

    def test_missing_channel_counts_as_failed(self):
        from _draftcog import make_cog
        c = make_cog(post_final=AsyncMock(return_value=None), refresh_qoda_history=AsyncMock(),
                     write_sheet=AsyncMock(), _admin=AsyncMock(), map=MagicMock())
        with patch.object(draft_mod.DraftCog, "sheet", new_callable=PropertyMock,
                          return_value=MagicMock(queue=AsyncMock())):
            asyncio.run(c.finish(MagicMock(id=self.gid), self.did))
        self.assertTrue(any("final allocations could not be posted" in x for x in logs(c)))
        self.assertEqual(len(db.due_announcements_sync(self.gid, time.time() + 10 * 3600)), 1)

    def test_reopened_or_already_posted_result_is_not_posted_again(self):
        from _draftcog import make_cog
        db.update_draft_sync(self.did, status="done")
        db.queue_announcement_sync(self.gid, self.did, "final", {}, time.time() - 1)
        db.update_draft_sync(self.did, final_message_id=55)
        c = make_cog(post_final=AsyncMock(), _admin=AsyncMock(), map=MagicMock())
        asyncio.run(c.retry_announcements(MagicMock(id=self.gid), now=time.time()))
        c.post_final.assert_not_awaited()
        self.assertEqual(db.due_announcements_sync(self.gid, time.time() + 99999), [])

    def test_late_post_carries_the_note(self):
        from _draftcog import make_cog
        db.update_draft_sync(self.did, status="done")
        sent = MagicMock(id=9, jump_url="https://discord/x")
        channel = MagicMock(send=AsyncMock(return_value=sent))
        c = make_cog(map=MagicMock(names=MagicMock(return_value="X"), selectable=set()), image=AsyncMock(),
                     link=MagicMock(return_value="https://territory.lol/x"), notify_discussion=AsyncMock())
        with patch.object(draft_mod, "_channel", return_value=channel):
            asyncio.run(c.post_final(MagicMock(id=self.gid), db.get_draft_sync(self.did),
                                     db.draft_slots_sync(self.did), late=True))
        self.assertTrue(channel.send.await_args.kwargs["embed"].description.startswith(T["draft_posted_late"]))
        self.assertEqual(db.get_draft_sync(self.did)["final_message_id"], 9)


class WaitingRestartTests(Base):
    """M3: ein wartender Senats-Neustart startet nach dem Season-Start nicht mehr von selbst; /draft status zeigt ihn,
    /draft cancel stoppt ihn."""

    def setup(self, gid):
        c, did, vid, _rename = RestartStfcWaitTests.setup_restart(self, gid, None)     # stfc.pro antwortet nicht
        return c, did, vid

    def handle(self, c, gid, vid):
        return RestartStfcWaitTests.handle(self, c, gid, vid)

    def test_no_automatic_restart_after_the_season_start(self):
        c, did, vid = self.setup(27301)
        now = time.time()
        rid = db.create_ranking_sync(27301, "15", now + 3600, now - 13 * DAY, now - 3 * DAY, 9)
        db.update_draft_sync(did, ranking_id=rid)
        self.assertFalse(self.handle(c, 27301, vid))                        # wartet auf stfc.pro
        self.assertEqual(db.get_draft_sync(did)["restart_handled"], 2)
        db.update_ranking_sync(rid, season_start=time.time() - 60)          # inzwischen hat die Season begonnen
        db.update_draft_sync(did, restart_stfc_next=time.time() - 1)
        self.assertFalse(self.handle(c, 27301, vid))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["restart_handled"], d["restart_stfc_next"]), ("cancelled", 1, None))
        self.assertIsNone(db.current_draft_sync(27301))
        call = c._admin.await_args
        self.assertIn("did not finish before the season start", call.args[1])
        self.assertTrue(call.kwargs.get("ping"))
        c.kickoff.assert_not_awaited()

    def test_status_shows_and_cancel_stops_a_waiting_restart(self):
        c, did, vid = self.setup(27302)
        self.assertFalse(self.handle(c, 27302, vid))
        i = inter(27302)
        i.response.send_message = AsyncMock()
        asyncio.run(c.status.callback(c, i))
        text = i.response.send_message.await_args.args[0]
        self.assertIn("has not finished yet - it waits for stfc.pro", text)
        self.assertIn(f"VOTE-{vid:04d}", text)
        i2 = inter(27302)
        i2.response.send_message = AsyncMock()
        asyncio.run(c.cancel.callback(c, i2))
        self.assertEqual(i2.response.send_message.await_args.args[0], "✅")
        self.assertEqual(db.get_draft_sync(did)["restart_handled"], 1)
        self.assertIn("stopped the waiting restart of season", logs(c)[-1])
        db.update_draft_sync(did, restart_stfc_next=time.time() - 1)
        self.assertFalse(self.handle(c, 27302, vid))
        self.assertIsNone(db.current_draft_sync(27302))
        c.kickoff.assert_not_awaited()

    def test_without_a_waiting_restart_status_stays_as_before(self):
        c, _did, _vid = self.setup(27303)
        i = inter(27303)
        i.response.send_message = AsyncMock()
        asyncio.run(c.status.callback(c, i))                                # Draft läuft noch: normaler Status
        self.assertNotIn("has not finished yet", i.response.send_message.await_args.args[0]
                         if i.response.send_message.await_args.args else "")


class LateStartDoneTests(Base):
    """M4: nach dem Season-Start kein zweiter vollständiger Draft für eine schon fertige Season."""

    def season(self, gid, status, slots=True):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        start = rk.plan_dates(draft_mod.parse_day(day_in(-2)), 10)["season_at"]
        db.update_ranking_sync(rid, season_start=start)
        db.close_past_rankings_sync(gid, time.time())
        did = db.create_draft_sync(gid, "15", rk.when_of(start), [(1, "A0", 5)] if slots else [], ranking_id=rid)
        db.update_draft_sync(did, status=status, finished_at=time.time())
        return c, rid, did

    def test_a_finished_season_gets_no_second_draft(self):
        c, rid, did = self.season(27401, "done")
        i = inter(27401)
        asyncio.run(c.start.callback(c, i, day_in(-2)))
        self.assertIn("already has a finished territory selection", i.followup.send.await_args.args[0])
        self.assertIsNone(i.followup.send.await_args.kwargs.get("view"))
        i2 = inter(27401)
        asyncio.run(c.plan_late_start(i2, rid))                             # auch nach der Rückfrage
        self.assertIn("already has a finished territory selection", i2.followup.send.await_args.args[0])
        self.assertEqual(db.latest_draft_sync(27401)["id"], did)

    def test_after_a_cancelled_draft_the_late_start_is_offered(self):
        c, _rid, _did = self.season(27402, "cancelled")
        i = inter(27402)
        asyncio.run(c.start.callback(c, i, day_in(-2)))
        self.assertIsInstance(i.followup.send.await_args.kwargs.get("view"), draft_mod.LateStartConfirmView)


class UnknownAdmiralTests(Base):
    """N1: X19 bei unbekanntem Admiral - übernommen, aber mit Hinweis im Ergebnis und im Admin-Log."""

    def setUp(self):
        super().setUp()                                                     # wie ApplyRenameTests.setUp
        with db._conn() as conn:
            for tbl in ("alliances", "members", "roe_pending", "pending_admiral_links"):
                conn.execute(f"DELETE FROM {tbl}")
            conn.execute("DELETE FROM sheet_state WHERE key LIKE 'rename_seen:%'")

    def click(self, gid, players):
        from bot401.cogs import rename
        c, guild = ApplyRenameTests.rename_cog(self, gid, players)
        i = MagicMock(guild_id=gid, guild=guild, user=MagicMock(mention="<@9>"), message=None)
        i.response.defer, i.followup.send = AsyncMock(), AsyncMock()
        admin_ch = MagicMock(send=AsyncMock())
        with patch.object(rename, "is_admin", return_value=True), patch.object(rename, "admin_channel",
                                                                               return_value=admin_ch):
            asyncio.run(c.apply_rename_click(i, 1010))
        return i.followup.send.await_args.args[0], admin_ch.send.await_args.kwargs["embed"].description

    def test_unknown_admiral_is_named(self):
        reply, log_text = self.click(27501, {})
        self.assertIn("Renamed [ALP] → [ALP2]", reply)
        self.assertIn("The Admiral could not be compared", reply)
        self.assertIn("The Admiral could not be compared", log_text)

    def test_same_admiral_has_no_note(self):
        with db._conn() as conn:
            conn.execute("DELETE FROM alliance_identities")
        db.upsert_alliance_identities_sync([(1010, "ALP", "Alpha Prime")])
        from bot401.cogs import rename
        c, guild = ApplyRenameTests.rename_cog(self, 27502, {5: SimpleNamespace(rank="Admiral", player_id=5)})
        with db._conn() as conn:
            conn.execute("UPDATE alliance_identities SET admiral_player_id = 5 WHERE stfc_id = 1010")
        i = MagicMock(guild_id=27502, guild=guild, user=MagicMock(mention="<@9>"), message=None)
        i.response.defer, i.followup.send = AsyncMock(), AsyncMock()
        with patch.object(rename, "is_admin", return_value=True), patch.object(rename, "admin_channel",
                                                                               return_value=None):
            asyncio.run(c.apply_rename_click(i, 1010))
        self.assertNotIn("could not be compared", i.followup.send.await_args.args[0])


class PreviewMergeCardTests(Base):
    """N3: Fusionskarte aus der Vorschau (ohne Draft) - nach dem Start abgewiesen; ein Sofortstart schließt sie."""

    EV = {"kind": "into_new", "target_id": 699, "target_tag": "ZN", "sources": [(3, "A2", 1.0), (6, "A5", 1.0)]}

    def test_click_after_the_start_is_refused(self):
        c = cog(live())
        rid = merge_setup(27601, c, new=True)
        c.post_registered_card = AsyncMock(return_value=True)
        asyncio.run(c.offer_merge_new_cards(MagicMock(id=27601), db.get_ranking_sync(rid), [self.EV]))
        card = db.open_cards_sync(27601, None, "merge_new")[0]
        self.assertIsNone(card["draft_id"])
        did = db.create_draft_sync(27601, "15", "202701212000", [(1, "A0", 5)], ranking_id=rid)
        db.update_draft_sync(did, status="running")
        i = inter(27601)
        i.response.send_message = AsyncMock()
        with patch.object(draft_mod, "is_admin", return_value=True):
            asyncio.run(c.merge_new_click(i, card["id"], "drop"))
        self.assertEqual(i.response.send_message.await_args.args[0], T["card_closed"])
        self.assertEqual(db.get_card_sync(card["id"])["closed_reason"], "started")
        self.assertIn(db.get_ranking_sync(rid)["merge_new_choice"] or "{}", ("{}",))

    def test_immediate_start_closes_open_preview_cards(self):
        c = cog(live())
        rid = frozen_ranking(27602, c)
        cid = db.open_card_sync(27602, None, "merge_new", ref="699",
                                data={"season": "15", "ranking_id": rid, "target_id": 699, "target": "ZN",
                                      "sources": ["A2", "A5"], "until": time.time() + 3600})
        other = db.open_card_sync(27602, None, "merge_new", ref="698",
                                  data={"season": "16", "ranking_id": rid + 1000, "target_id": 698, "target": "ZM",
                                        "sources": ["A1"], "until": time.time() + 3600})
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        plan = asyncio.run(c.start_plan_from(MagicMock(id=27602), db.get_ranking_sync(rid)))
        plan.update(begin_at=None, early=False, season="15", when="202701212000", ranking_id=rid, rule_day=time.time())
        asyncio.run(c.begin(inter(27602), plan))
        c.kickoff.assert_awaited_once()
        self.assertEqual(db.get_card_sync(cid)["closed_reason"], "started")
        self.assertEqual(db.get_card_sync(other)["status"], "open")             # anderer Datensatz bleibt


class MergeChoiceAtomicTests(Base):
    """N4: Wahl je Ziel atomar - Karte und Frist überschreiben sich nicht."""

    def test_set_per_target(self):
        rid = db.create_ranking_sync(27701, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + DAY, 9)
        self.assertTrue(db.set_merge_new_choice_sync(rid, 699, "drop"))
        self.assertTrue(db.set_merge_new_choice_sync(rid, 698, "z"))
        self.assertFalse(db.set_merge_new_choice_sync(rid, 699, "z", only_unset=True))
        self.assertEqual(json.loads(db.get_ranking_sync(rid)["merge_new_choice"]), {"699": "drop", "698": "z"})
        self.assertFalse(db.set_merge_new_choice_sync(rid + 10 ** 6, 1, "z"))

    def test_deadline_keeps_a_choice_made_meanwhile(self):
        c = cog(live())
        rid = merge_setup(27702, c, new=True)
        stale = db.get_ranking_sync(rid)                                    # vor dem Klick gelesen
        did = db.create_draft_sync(27702, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        db.update_draft_sync(did, status="launching")
        cid = db.open_card_sync(27702, did, "merge_new", ref="698",
                                data={"season": "15", "ranking_id": rid, "target_id": 698, "target": "ZM",
                                      "sources": ["A1", "A4"], "until": time.time() - 1})
        self.assertIsNotNone(cid)
        db.set_merge_new_choice_sync(rid, 699, "drop")                       # Klick auf der anderen Karte
        ev = {"kind": "into_new", "target_id": 698, "target_tag": "ZM", "sources": [(2, "A1", 1.0), (5, "A4", 1.0)]}
        self.assertFalse(asyncio.run(c.hold_for_merge_new(MagicMock(id=27702), db.get_draft_sync(did), stale,
                                                          {"merge_new": [ev]})))
        self.assertEqual(json.loads(db.get_ranking_sync(rid)["merge_new_choice"]), {"699": "drop", "698": "z"})


class QodaCardMissingTests(Base):
    """N5: X14 - ist die Karte „Change Qoda“ nicht gepostet, wartet der Start trotzdem und postet sie neu."""

    def test_start_waits_and_posts_the_card_again(self):
        c = cog(live())
        rid = frozen_ranking(27801, c)
        until = time.time() + 3600
        db.update_ranking_sync(rid, qoda_wait_until=until, card_message_id=None)
        did = db.create_draft_sync(27801, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.post_qoda_card = AsyncMock()
        g = MagicMock(id=27801)
        self.assertTrue(asyncio.run(c.wait_for_qoda_card(g, db.get_draft_sync(did), db.get_ranking_sync(rid))))
        self.assertIn("the start waits for this card", c.post_qoda_card.await_args.kwargs["hint"])
        self.assertAlmostEqual(db.get_draft_sync(did)["begin_at"], until, delta=1)
        self.assertFalse(asyncio.run(c.wait_for_qoda_card(g, db.get_draft_sync(did), db.get_ranking_sync(rid),
                                                          now=until + 1)))
        self.assertIn("could not be posted before its deadline", logs(c)[-1])
        self.assertIsNone(db.get_ranking_sync(rid)["qoda_wait_until"])

    def test_posted_card_keeps_the_old_text(self):
        c = cog(live())
        rid = frozen_ranking(27802, c)
        until = time.time() + 3600
        db.update_ranking_sync(rid, qoda_wait_until=until, card_message_id=4711)
        did = db.create_draft_sync(27802, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.post_qoda_card = AsyncMock()
        g = MagicMock(id=27802)
        self.assertTrue(asyncio.run(c.wait_for_qoda_card(g, db.get_draft_sync(did), db.get_ranking_sync(rid))))
        c.post_qoda_card.assert_not_awaited()
        asyncio.run(c.wait_for_qoda_card(g, db.get_draft_sync(did), db.get_ranking_sync(rid), now=until + 1))
        self.assertIn("no answer on the card **Change Qoda**", logs(c)[-1])


class RuleReferenceTests(unittest.TestCase):
    """N7: Regelnummern in Bot-Texten nur, wenn sie im Regeltext des Servers so stehen."""

    def test_no_spec_numbers_as_rules(self):
        for key, text in T.items():
            if not isinstance(text, str):
                continue
            self.assertIsNone(re.search(r"rule 8|package \d", text), key)
            if "merge" in key:
                self.assertNotIn("rule 4.3", text, key)
        self.assertIn("rule 3.4.1", T["draft_log_qoda_solo_hint"])
        self.assertNotIn("18:00", T["rank_monitor_merge_new"])
        for key in ("rank_log_start_recheck", "rank_monitor_footer", "draft_log_restart_after_season"):
            self.assertNotIn("(rule 3.", T[key], key)
        self.assertIn("(rule 3.4)", T["draft_qoda_question"])                 # richtige Verweise bleiben
        self.assertIn("rule 4.3", T["draft_log_remind_too_late"])


class DelayShiftRaceTests(Base):
    """N8: W4-Verschiebung nur, solange das Ranking noch geplant ist."""

    def test_no_shift_when_the_ranking_was_frozen_meanwhile(self):
        c = cog(None)
        now = time.time()
        rid = db.create_ranking_sync(27901, "15", now + 14 * DAY, now - 60, now + 4 * DAY, 9)
        did = db.create_draft_sync(27901, "15", "202701212000", [], begin_at=now + 4 * DAY, ranking_id=rid)
        c.freeze_season = AsyncMock(return_value=None)

        async def frozen_meanwhile(*_a, **_k):
            db.update_ranking_sync(rid, status="frozen")
            return False
        c.cache_fallback = AsyncMock(side_effect=frozen_meanwhile)
        asyncio.run(c.due_rankings(MagicMock(id=27901), now=now))
        self.assertAlmostEqual(db.get_ranking_sync(rid)["ranking_at"], now - 60, delta=1)
        self.assertAlmostEqual(db.get_draft_sync(did)["begin_at"], now + 4 * DAY, delta=1)

    def test_planned_ranking_still_moves(self):
        c = cog(None)
        now = time.time()
        rid = db.create_ranking_sync(27902, "15", now + 14 * DAY, now - 60, now + 4 * DAY, 9)
        did = db.create_draft_sync(27902, "15", "202701212000", [], begin_at=now + 4 * DAY, ranking_id=rid)
        c.freeze_season = AsyncMock(return_value=None)
        c.cache_fallback = AsyncMock(return_value=False)
        asyncio.run(c.due_rankings(MagicMock(id=27902), now=now))
        shift = db.get_ranking_sync(rid)["ranking_at"] - (now - 60)
        self.assertGreater(shift, 0)
        self.assertAlmostEqual(db.get_draft_sync(did)["begin_at"], now + 4 * DAY + shift, delta=1)


@patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)   # Y7b/X19: Umbenennungen nur gemeldet
class AcceptedConflictTests(Base):
    """N9: „Start anyway“ gilt nur für die Konflikte auf der bestätigten Karte."""

    def test_a_new_conflict_stops_the_start_again(self):
        c, rid, did = DuplicateTagTests.held(self, 28001)
        card = db.open_cards_sync(28001, did, "tag_conflict")[0]
        db.close_card_sync(card["id"], "start")                             # Admins: trotzdem starten
        g = MagicMock(id=28001)
        page = dup_live()
        page.pop("A4")
        page["A4X"] = SimpleNamespace(alliance_id=604, tag="A4X", name="Alliance 4", power=800, players=30)
        page["A4"] = SimpleNamespace(alliance_id=698, tag="A4", name="Other", power=5, players=30)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=page)
        self.assertTrue(asyncio.run(c.tag_conflict_held(g, db.get_draft_sync(did), db.get_ranking_sync(rid))))
        new = db.open_cards_sync(28001, did, "tag_conflict")
        self.assertEqual([x["stfc_id"] for x in json.loads(new[0]["data"])["conflicts"]], [604])
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=dup_live())   # nur der bestätigte
        self.assertTrue(asyncio.run(c.recheck_tag_conflicts(g)))
        self.assertEqual(db.get_card_sync(new[0]["id"])["closed_reason"], "resolved")
        self.assertFalse(asyncio.run(c.tag_conflict_held(g, db.get_draft_sync(did), db.get_ranking_sync(rid))))

    def test_the_confirmed_conflict_does_not_stop_again(self):
        c, rid, did = DuplicateTagTests.held(self, 28002)
        card = db.open_cards_sync(28002, did, "tag_conflict")[0]
        db.close_card_sync(card["id"], "start")
        self.assertFalse(asyncio.run(c.tag_conflict_held(MagicMock(id=28002), db.get_draft_sync(did),
                                                         db.get_ranking_sync(rid))))
        self.assertEqual(db.open_cards_sync(28002, did, "tag_conflict"), [])


if __name__ == "__main__":
    unittest.main()
