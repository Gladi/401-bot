"""Entscheidungen aus den Durchgängen mit dem Nutzer (2026-12-24): F10, F9, F14, F15, Z50, Y14, Notausgang, X14, F2,
Z42, U9, F12, Y7b/X19, G2."""
import asyncio
import datetime as dt
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, day_in, inter, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from test_review10_fixes import running_draft  # noqa: E402
from bot401 import db, ranking as rk  # noqa: E402
from bot401.cogs import draft as draft_mod  # noqa: E402

DAY = 86400


class Base(unittest.TestCase):
    """Die Allianz-Identitäten gelten serverübergreifend - ältere Module hinterlassen dort umbenannte Test-Kürzel."""

    def setUp(self):
        db.init()
        with db._conn() as conn:
            conn.execute("DELETE FROM alliance_identities")          # z. B. A0-A7 unter IDs 500-507
            conn.execute("DELETE FROM alliance_tag_history")


class LateStartTests(Base):
    """F10: /draft start nach dem Season-Start mit doppelter Rückfrage über den eingefrorenen Datensatz."""


    def test_without_frozen_ranking_it_stays_an_error(self):
        c = cog(live())
        i = inter(24101)
        asyncio.run(c.start.callback(c, i, day_in(-2)))
        self.assertIn("already over", i.followup.send.await_args.args[0])
        self.assertIsNone(i.followup.send.await_args.kwargs.get("view"))

    def test_double_confirmation_then_the_late_card(self):
        c = cog(live())
        rid = frozen_ranking(24102, c)
        start = rk.plan_dates(draft_mod.parse_day(day_in(-2)), 10)["season_at"]
        db.update_ranking_sync(rid, season_start=start)
        db.close_past_rankings_sync(24102, time.time())               # Datensatz schon „used“
        self.assertEqual(db.get_ranking_sync(rid)["status"], "used")
        i = inter(24102)
        asyncio.run(c.start.callback(c, i, day_in(-2)))
        view = i.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(view, draft_mod.LateStartConfirmView)
        self.assertIn("Step 1 of 2", i.followup.send.await_args.args[0])
        click = MagicMock(user=i.user, guild=i.guild, guild_id=24102)
        click.response.edit_message, click.followup.send = AsyncMock(), AsyncMock()
        asyncio.run(view.go.callback(click))
        second = click.response.edit_message.await_args.kwargs["view"]
        self.assertEqual(second.step, 2)
        self.assertIsNone(db.current_draft_sync(24102))               # erst nach dem zweiten Klick
        c.post_registered_card = AsyncMock(return_value=True)
        c.kickoff = AsyncMock()
        click2 = MagicMock(user=i.user, guild=i.guild, guild_id=24102)
        click2.response.edit_message, click2.followup.send = AsyncMock(), AsyncMock()
        asyncio.run(second.go.callback(click2))
        d = db.current_draft_sync(24102)
        self.assertEqual((d["status"], d["begin_at"], d["ranking_id"]), ("scheduled", None, rid))
        self.assertEqual(len(db.open_cards_sync(24102, d["id"], "start_late")), 1)   # Start nur über die Karte
        c.kickoff.assert_not_awaited()
        self.assertIn("prepared a late territory selection", c._admin.await_args_list[0].args[1])


class QodaTextTests(Base):
    """F9: Claim = Qoda nehmen; F14: Hinweis auf die fehlende Rolle „solo“ beim erzwungenen Pass."""


    def test_question_says_claim_means_taking_qoda(self):
        from bot401.texts import t
        self.assertIn("Claim = you take Qoda", t("draft_qoda_question", season="15", a="A0", b="A1", ping=""))
        self.assertIn("takes Qoda", t("draft_btn_keep", tag="A0"))

    def test_forced_pass_with_one_kept_claim_hints_at_solo(self):
        c = cog(live())
        c.lock = asyncio.Lock()
        did = running_draft(24201, status="qoda")
        db.update_draft_sync(did, qoda_a="A0", qoda_b="A1", a_choice="keep", b_choice="pending",
                             qoda_force_at=time.time() - 60)
        i = inter(24201)
        i.response.edit_message = AsyncMock()
        c.refresh_qoda_history, c.after_resume, c.say = AsyncMock(), AsyncMock(), AsyncMock()
        asyncio.run(c.qoda_force_pass(i, did))
        text = c._admin.await_args.args[1]
        self.assertIn("treated the open Qoda answers as pass (side B)", text)
        self.assertIn("**[A0]** kept its claim and now holds Qoda alone", text)

    def test_no_hint_when_both_were_open(self):
        c = cog(live())
        c.lock = asyncio.Lock()
        did = running_draft(24202, status="qoda")
        db.update_draft_sync(did, qoda_a="A0", qoda_b="A1", a_choice="pending", b_choice="pending",
                             qoda_force_at=time.time() - 60)
        i = inter(24202)
        i.response.edit_message = AsyncMock()
        c.refresh_qoda_history, c.after_resume, c.say = AsyncMock(), AsyncMock(), AsyncMock()
        asyncio.run(c.qoda_force_pass(i, did))
        self.assertNotIn("solo", c._admin.await_args.args[1])


class UncheckedStartTests(Base):
    """F15: „Start unchecked“ gleicht weiter ab, wenn stfc.pro antwortet, mit Admin-Info."""


    def run_unchecked(self, gid, reachable):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        if not reachable:
            c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=None)
        did = db.create_draft_sync(gid, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        asyncio.run(c.launch(MagicMock(id=gid), db.get_draft_sync(did), unchecked=True))
        self.assertEqual(db.get_draft_sync(did)["status"], "launching")      # gestartet (kickoff ist gemockt)
        c.kickoff.assert_awaited_once()
        return [call.args[1] for call in c._admin.await_args_list]

    def test_info_when_stfc_answers(self):
        logs = self.run_unchecked(24301, True)
        self.assertTrue(any("stfc.pro answers (again) at the unchecked start" in x for x in logs))

    def test_no_info_while_stfc_is_down(self):
        logs = self.run_unchecked(24302, False)
        self.assertFalse(any("at the unchecked start" in x for x in logs))


class AnnouncementRetryTests(Base):
    """Z50: eine gescheiterte öffentliche Ankündigung wird später erneut gepostet (übersteht einen Neustart)."""


    def make(self, gid):
        c = cog(live())
        c.map = MagicMock()
        did = running_draft(gid)
        db.update_slot_sync(did, 1, status="done", picks='["10", "20"]')
        return c, did

    def test_pick_is_posted_again_and_logged(self):
        c, did = self.make(24401)
        c.post_pick = AsyncMock()
        guild = MagicMock(id=24401)
        asyncio.run(c.queue_announcement(guild, did, "pick", rank=1, user="<@9>", isolates=[], short=False))
        asyncio.run(c.retry_announcements(guild))                     # noch nicht fällig
        c.post_pick.assert_not_awaited()
        asyncio.run(c.retry_announcements(guild, now=time.time() + 301))
        self.assertTrue(c.post_pick.await_args.kwargs["late"])
        self.assertEqual(c.post_pick.await_args.args[4], ["10", "20"])
        self.assertEqual(db.due_announcements_sync(24401, time.time() + 10 ** 6), [])
        self.assertIn("posted late", c._admin.await_args.args[1])

    def test_gives_up_after_the_last_attempt(self):
        c, did = self.make(24402)
        c.post_pick = AsyncMock(side_effect=RuntimeError("discord down"))
        guild = MagicMock(id=24402)
        asyncio.run(c.queue_announcement(guild, did, "pick", rank=1, user="<@9>"))
        now = time.time()
        for _ in range(len(draft_mod.OUTBOX_RETRY)):
            now += 3601
            asyncio.run(c.retry_announcements(guild, now=now))
        self.assertEqual(db.due_announcements_sync(24402, now + 10 ** 6), [])
        self.assertIn("could not be posted after 6 attempts", c._admin.await_args.args[1])

    def test_an_undone_pick_is_not_posted(self):
        c, did = self.make(24403)
        c.post_pick = AsyncMock()
        guild = MagicMock(id=24403)
        asyncio.run(c.queue_announcement(guild, did, "pick", rank=1, user="<@9>"))
        db.update_slot_sync(did, 1, status="waiting", picks="[]")        # /draft undo dazwischen
        asyncio.run(c.retry_announcements(guild, now=time.time() + 301))
        c.post_pick.assert_not_awaited()
        self.assertEqual(db.due_announcements_sync(24403, time.time() + 10 ** 6), [])

    def test_qoda_answer_is_posted_again(self):
        c, did = self.make(24404)
        channel = MagicMock(id=555)
        channel.send = AsyncMock()
        guild = MagicMock(id=24404)
        guild.get_channel.return_value = channel
        asyncio.run(c.queue_announcement(guild, did, "qoda", key="draft_qoda_answer_pass", tag="A1", user="<@9>",
                                         channel_id=555))
        asyncio.run(c.retry_announcements(guild, now=time.time() + 301))
        text = channel.send.await_args.args[0]
        self.assertIn("**[A1]** passes on Qoda", text)
        self.assertIn("Posted late", text)

    def test_failed_qoda_post_is_queued(self):
        c, did = self.make(24405)
        c.lock = asyncio.Lock()
        db.update_draft_sync(did, status="qoda", qoda_a="A0", qoda_b="A1", a_choice="pending", b_choice="keep")
        c.may_act = AsyncMock(return_value=True)
        c.refresh_qoda_history, c.flush_pending_health_actions, c.next_turn = AsyncMock(), AsyncMock(), AsyncMock()
        i = inter(24405)
        i.response.defer = AsyncMock()
        i.channel.id = 777
        i.channel.send = AsyncMock(side_effect=draft_mod.discord.HTTPException(MagicMock(status=500), "boom"))
        i.message.edit = AsyncMock()
        asyncio.run(c.qoda_answer(i, did, "a", "pass"))
        self.assertEqual(db.get_draft_sync(did)["status"], "running")        # der Draft läuft trotzdem weiter
        c.next_turn.assert_awaited_once()
        rows = db.due_announcements_sync(24405, time.time() + 10 ** 6)
        self.assertEqual([r["kind"] for r in rows], ["qoda"])
        self.assertTrue(any("Qoda answer is saved" in x.args[1] for x in c._admin.await_args_list))


class PreviewSplitTests(Base):
    """Y14: lange Start-Vorschau auf mehrere Nachrichten verteilen, Knöpfe an der letzten."""

    def plan(self, n_dropped):
        from _draftcog import make_cog
        c = make_cog(map=MagicMock(season="13.1"))
        return c, {"slots": [(r, f"T{r:02d}", 2) for r in range(1, 19)], "begin_at": None, "early": False,
                   "season": "15", "season_at": time.time(), "a": "T01", "b": "T02", "rule_day": time.time(),
                   "dropped": [f"GONE{i:03d}LONGNAME" for i in range(n_dropped)], "hours": 16}

    def test_short_preview_stays_one_message(self):
        c, plan = self.plan(1)
        self.assertEqual(c.preview_messages(plan), [c.preview_text(plan)])

    def test_long_preview_is_split_without_losing_lines(self):
        c, plan = self.plan(30)
        plan["renamed"] = [(f"OLD{i:03d}XXXXXXXXXXXXXXXXXXXX", f"NEW{i:03d}YYYYYYYYYYYYYYYYYYYYYYYYYYYY")
                           for i in range(60)]
        msgs = c.preview_messages(plan)
        self.assertGreater(len(msgs), 1)
        self.assertTrue(all(len(m) <= 2000 for m in msgs))
        self.assertIn("**Qoda:**", msgs[-1])
        self.assertIn("Click **Start**", msgs[-1])
        self.assertIn(f"part {len(msgs)} of {len(msgs)}", msgs[-1])
        joined = "\n".join(msgs)
        for needle in ("T18", "GONE029LONGNAME", "[OLD059XXXXXXXXXXXXXXXXXXXX]→[NEW059YYYYYYYYYYYYYYYYYYYYYYYYYYYY]"):
            self.assertIn(needle, joined)
        self.assertNotIn("more", joined)
        self.assertLess(joined.index("GONE000LONGNAME"), joined.index("T01"))   # Hinweise vor der Rangliste

class ForceRankingTests(Base):
    """Notausgang `/draft ranking force`: doppelte Rückfrage, friert nach dem Start neu ein, lautes Admin-Log."""

    def test_force_after_the_start(self):
        c = cog(live())
        rid = frozen_ranking(24501, c)
        did = db.create_draft_sync(24501, "15", rk.when_of(db.get_ranking_sync(rid)["season_start"]), [(1, "A0", 5)],
                                   ranking_id=rid)
        db.update_draft_sync(did, status="running")
        before = db.get_ranking_sync(rid)["taken_at"]
        i = inter(24501)
        asyncio.run(c.ranking.callback(c, i, "", "15"))                       # ohne force: gesperrt
        self.assertIn("emergency exit for a restart", i.followup.send.await_args.args[0])
        asyncio.run(c.ranking.callback(c, i, "", "15", True))
        view = i.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(view, draft_mod.ForceRankingView)
        click = MagicMock(user=i.user, guild=i.guild, guild_id=24501)
        click.response.edit_message, click.followup.send = AsyncMock(), AsyncMock()
        asyncio.run(view.go.callback(click))
        second = click.response.edit_message.await_args.kwargs["view"]
        self.assertEqual(db.get_ranking_sync(rid)["taken_at"], before)       # erst nach dem zweiten Klick
        c.post_qoda_card = AsyncMock()
        time.sleep(0.01)
        from test_draft_ranking_schedule import forums
        with forums():
            asyncio.run(second.go.callback(click))
        row = db.get_ranking_sync(rid)
        self.assertGreater(row["taken_at"], before)
        self.assertEqual((row["status"], row["source"]), ("frozen", "forced"))
        c.post_qoda_card.assert_not_awaited()                                  # keine „Change Qoda“-Karte nach dem Start
        self.assertEqual(c._admin.await_args.kwargs.get("ping"), True)
        self.assertIn("emergency exit", c._admin.await_args.args[1])
        self.assertEqual(db.get_draft_sync(did)["status"], "running")          # laufender Draft unverändert


class PartlyHandQodaTests(Base):
    """X14: Neu-Einfrieren verliert eine Hand-Qoda-Allianz - die andere bleibt, Vorschlag + Karte mit Frist, der
    Start wartet auf die Karte."""

    def test_card_deadline_rounds_up_to_6_or_18(self):
        at = lambda h, d=10: dt.datetime(2027, 1, d, h, tzinfo=dt.timezone.utc).timestamp()   # noqa: E731
        self.assertEqual(rk.card_deadline(at(1)), at(18))           # 09:00 -> 18:00
        self.assertEqual(rk.card_deadline(at(11)), at(6, 11))       # 19:00 -> 06:00 am nächsten Tag
        self.assertEqual(rk.card_deadline(at(22)), at(6, 11))       # genau 06:00 bleibt
        self.assertEqual(rk.card_deadline(at(10)), at(18))          # genau 18:00 bleibt

    def refreeze(self, gid):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        db.update_ranking_sync(rid, qoda_a_id=600, qoda_b_id=601, qoda_hand=1, qoda_by=7)
        moved = live()
        moved["A1"].power = 1                                        # A1 fällt aus den Top 6
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=moved)
        from test_draft_ranking_schedule import forums
        with forums():
            asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), "manual", by=9))
        return c, rid

    def test_the_other_hand_alliance_stays_with_a_proposal(self):
        c, rid = self.refreeze(24601)
        row = db.get_ranking_sync(rid)
        self.assertEqual(row["qoda_hand"], 1)
        self.assertIn(600, (row["qoda_a_id"], row["qoda_b_id"]))
        self.assertNotIn(601, (row["qoda_a_id"], row["qoda_b_id"]))
        self.assertIsNotNone(row["qoda_b_id"])
        self.assertAlmostEqual(row["qoda_wait_until"], rk.card_deadline(row["taken_at"]), delta=5)
        self.assertIn("only partly fits", c._admin.await_args.args[1])

    def test_start_waits_for_the_card_then_the_proposal_applies(self):
        c, rid = self.refreeze(24602)
        db.update_ranking_sync(rid, card_message_id=4242)
        until = db.get_ranking_sync(rid)["qoda_wait_until"]
        did = db.create_draft_sync(24602, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        c.close_qoda_card = AsyncMock(side_effect=lambda _g, r, _why: r)
        asyncio.run(c.launch(MagicMock(id=24602), db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["begin_at"]), ("scheduled", until))
        self.assertTrue(c._admin.await_args.kwargs.get("ping"))
        c.kickoff.assert_not_awaited()
        db.update_ranking_sync(rid, qoda_wait_until=time.time() - 1)  # Frist vorbei, keine Antwort
        asyncio.run(c.launch(MagicMock(id=24602), db.get_draft_sync(did)))
        c.kickoff.assert_awaited_once()
        self.assertIsNone(db.get_ranking_sync(rid)["qoda_wait_until"])
        self.assertTrue(any("the proposal applies" in x.args[1] for x in c._admin.await_args_list))

    def test_an_answer_wakes_a_waiting_start(self):
        c, rid = self.refreeze(24603)
        db.update_ranking_sync(rid, draft_at=time.time() - 3600)
        did = db.create_draft_sync(24603, "15", "202701212000", [], begin_at=time.time() + 5000, ranking_id=rid)
        self.assertTrue(db.wake_waiting_start_sync(rid, time.time()))
        self.assertLessEqual(db.get_draft_sync(did)["begin_at"], time.time())


def save_snapshot(taken_at, n=8):
    """Gespeicherte stfc.pro-Serverseite (X12) mit A0..A(n-1), IDs 600+i, wie live()."""
    import json
    db.save_stfc_snapshot_sync(401, taken_at, json.dumps(
        [{"alliance_id": 600 + i, "tag": f"A{i}", "name": f"Alliance {i}", "server": 401, "power": 900 - i,
          "rank": i + 1, "players": 30} for i in range(n)]))


class CacheFallbackTests(Base):
    """F2: ohne Admin-Antwort auf die Cache-Karte friert der Bot zum geplanten Draftstart mit dem gespeicherten Stand
    ein und startet; „Keep waiting“ verschiebt das (neue Karte nach 24 h, ohne Antwort 24 h später)."""

    def delayed(self, gid, planned_in, ch, waited=None, card=True):
        """Ranking seit dem Ranking-Tag verzögert (stfc.pro weg), geplanter Draftstart in planned_in Sekunden."""
        from test_draft_ranking_schedule import FakeChannel  # noqa: F401
        now = time.time()
        planned = now + planned_in
        r0 = planned - 4 * DAY + 3600                                     # Ranking 13:00, Draft 4 Tage später 12:00
        season = planned + 10 * DAY
        rid = db.create_ranking_sync(gid, "15", season, r0, planned, 9)
        shift = now - 30 - r0
        fields = dict(ranking_at=now - 30, delayed_since=r0, draft_at=planned + shift, delay_pinged_at=now - 600,
                      cache_offered_at=r0 + DAY, cache_waited_at=waited)
        if card:
            fields["cache_offer_id"] = asyncio.run(ch.send(content="card")).id
        db.update_ranking_sync(rid, **fields)
        did = db.create_draft_sync(gid, "15", rk.when_of(season), [], begin_at=planned + shift, ranking_id=rid)
        return rid, did, now

    def run_due(self, c, gid, ch, now):
        from unittest.mock import patch
        from test_draft_ranking_schedule import forums
        from bot401.cogs import draft_ranking
        with forums(), patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.due_rankings(MagicMock(id=gid), now=now))

    def test_unanswered_card_freezes_at_the_planned_start_and_starts_unchecked(self):
        from test_draft_ranking_schedule import FakeChannel
        c, ch = cog(None), FakeChannel()                                 # stfc.pro antwortet nicht
        rid, did, now = self.delayed(24701, -60, ch)
        save_snapshot(now - 4 * DAY)
        card = db.get_ranking_sync(rid)["cache_offer_id"]
        self.run_due(c, 24701, ch, now)
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["status"], r["source"], r["cache_offer_id"]), ("frozen", "cache_auto", None))
        self.assertEqual([e["tag"] for e in c.frozen(r)[0]][:3], ["A0", "A1", "A2"])
        self.assertLessEqual(db.get_draft_sync(did)["begin_at"], now)   # Start gleich fällig
        self.assertIn("took the saved stfc.pro data", ch.msgs[card].edits[-1]["content"])
        auto = [x for x in c._admin.await_args_list if "No admin answered" in x.args[1]]
        self.assertEqual(len(auto), 1)
        self.assertIn("(96 h old)", auto[0].args[1])
        self.assertTrue(auto[0].kwargs.get("ping"))
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        c.wait_for_stfc = AsyncMock(return_value=True)                   # würde ohne F2 auf stfc.pro warten
        asyncio.run(c.launch(MagicMock(id=24701), db.get_draft_sync(did)))
        c.wait_for_stfc.assert_not_awaited()
        c.kickoff.assert_awaited_once()

    def test_not_before_the_planned_start_but_on_time(self):
        from test_draft_ranking_schedule import FakeChannel
        c, ch = cog(None), FakeChannel()
        rid, _did, now = self.delayed(24702, 1800, ch)
        save_snapshot(now - 4 * DAY)
        self.run_due(c, 24702, ch, now)
        r = db.get_ranking_sync(rid)
        self.assertEqual(r["status"], "planned")
        self.assertAlmostEqual(r["ranking_at"], now + 1800, delta=1)    # nächster Versuch genau zum Draftstart
        self.run_due(c, 24702, ch, now + 1800)
        self.assertEqual(db.get_ranking_sync(rid)["source"], "cache_auto")

    def test_keep_waiting_postpones_the_fallback_by_48_hours(self):
        from test_draft_ranking_schedule import FakeChannel
        c, ch = cog(None), FakeChannel()
        rid, _did, now = self.delayed(24703, -60, ch, waited=time.time() - 3600, card=False)
        save_snapshot(now - 4 * DAY)
        n = len(ch.sent)
        self.run_due(c, 24703, ch, now)
        r = db.get_ranking_sync(rid)
        self.assertEqual(r["status"], "planned")
        self.assertEqual(len(ch.sent), n)                                # neue Karte erst 24 h nach dem Klick
        db.update_ranking_sync(rid, ranking_at=now - 30, cache_waited_at=now - 48 * 3600 - 60)
        self.run_due(c, 24703, ch, now)
        self.assertEqual(db.get_ranking_sync(rid)["source"], "cache_auto")

    def test_without_saved_data_it_keeps_waiting(self):
        from test_draft_ranking_schedule import FakeChannel
        c, ch = cog(None), FakeChannel()
        rid, _did, now = self.delayed(24704, -60, ch)
        with db._conn() as conn:
            conn.execute("DELETE FROM stfc_snapshots")
        self.run_due(c, 24704, ch, now)
        self.assertEqual(db.get_ranking_sync(rid)["status"], "planned")

    def test_card_and_wait_click_name_the_automatic_time(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from test_draft_ranking_schedule import FakeChannel
        from bot401.cogs import draft_ranking
        c, ch = cog(None), FakeChannel()
        rid, _did, now = self.delayed(24705, 2 * DAY, ch, card=False)
        save_snapshot(now - DAY)
        row = db.get_ranking_sync(rid)
        planned = row["draft_planned_at"]
        with patch.object(draft_ranking, "admin_channel", return_value=ch):
            self.assertTrue(asyncio.run(c.offer_cache(MagicMock(id=24705), row, now)))
        self.assertIn(f"takes the saved data itself at <t:{int(planned)}:F>", ch.sent[-1].kw["embed"].description)
        i = inter(24705)
        i.message = SimpleNamespace(id=db.get_ranking_sync(rid)["cache_offer_id"])
        i.response.edit_message = AsyncMock()
        with patch.object(draft_ranking, "is_admin", return_value=True):
            asyncio.run(c.rank_cache(i, rid, "wait"))
        r = db.get_ranking_sync(rid)
        self.assertIsNotNone(r["cache_waited_at"])
        self.assertIn(f"itself at <t:{int(r['cache_waited_at'] + 48 * 3600)}:F>",
                      i.response.edit_message.await_args.kwargs["content"])

    def test_older_records_derive_the_planned_start_from_the_delay(self):
        from bot401.cogs.draft_ranking import RankingMixin
        row = {"draft_planned_at": None, "draft_at": 5000.0 + 700, "ranking_at": 1000.0 + 700,
               "delayed_since": 1000.0}
        self.assertEqual(RankingMixin.cache_auto_at(row), 5000.0)
        self.assertIsNone(RankingMixin.cache_auto_at({"draft_at": None}))


class RestartStfcWaitTests(Base):
    """Z42: Senats-Neustart bei stfc.pro-Ausfall höchstens 2 h verschieben (alle 30 Min), dann gespeicherter Stand."""

    def setup_restart(self, gid, live_page):
        import json
        from unittest.mock import patch  # noqa: F401
        from test_draft_amend_hardening import make_cog, setup_running_draft
        from test_draft_r47_a3 import _create_restart_vote
        from bot401 import votes as vt
        db.upsert_alliance_identities_sync([(1001, "ALP", "Alpha"), (1002, "BRV", "Bravo"), (1003, "CRN", "Carina"),
                                            (1004, "DLT", "Delta")])
        did = setup_running_draft(gid, [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5), (4, "DLT", 4)])
        vid = _create_restart_vote(gid, did, "done", {"tag": vt.TAG_PASSED, "winner": 0})
        rename = MagicMock()
        rename.pro.alliances = AsyncMock(return_value=live_page)
        c = make_cog()
        c.bot.get_cog = MagicMock(side_effect=lambda name: rename if name == "RenameCog" else None)
        c.reset_channels, c.kickoff = AsyncMock(return_value=[]), AsyncMock()
        db.save_stfc_snapshot_sync(401, time.time() - 5 * 3600, json.dumps(
            [{"alliance_id": aid, "tag": tag, "name": tag, "server": 401, "power": 1000, "rank": 1, "players": 20}
             for aid, tag in ((1001, "ALP"), (1002, "BRV"), (1003, "CRN"))]))       # DLT aufgelöst
        return c, did, vid, rename

    def handle(self, c, gid, vid):
        from unittest.mock import patch
        with patch.object(draft_mod, "_channel", return_value=None):
            return asyncio.run(c.handle_restart_vote(MagicMock(id=gid), db.get_vote_sync(vid)))

    def logs(self, c):
        return [x.args[1] for x in c._admin.await_args_list]

    def test_waits_up_to_two_hours_then_uses_the_saved_data(self):
        c, did, vid, _rename = self.setup_restart(24801, None)            # stfc.pro antwortet nicht
        self.assertFalse(self.handle(c, 24801, vid))
        old = db.get_draft_sync(did)
        self.assertEqual((old["status"], old["restart_handled"]), ("cancelled", 2))
        self.assertAlmostEqual(old["restart_stfc_next"], time.time() + 1800, delta=5)
        self.assertIsNone(db.current_draft_sync(24801))
        self.assertEqual(sum("waits for stfc.pro" in x for x in self.logs(c)), 1)
        self.assertFalse(self.handle(c, 24801, vid))                      # vor dem nächsten Versuch: nichts
        db.update_draft_sync(did, restart_stfc_next=time.time() - 1)      # 30 Min später, immer noch weg
        self.assertFalse(self.handle(c, 24801, vid))
        self.assertEqual(sum("waits for stfc.pro" in x for x in self.logs(c)), 1)   # nur einmal gemeldet
        db.update_draft_sync(did, restart_stfc_since=time.time() - 2 * 3600 - 1, restart_stfc_next=time.time() - 1)
        self.assertTrue(self.handle(c, 24801, vid))                       # nach 2 h: gespeicherter Stand
        new = db.current_draft_sync(24801)
        # P3 [N]: gespeicherter Stand mit nur 3 von 4 (< 90 %) - niemand gestrichen, laut gemeldet
        self.assertEqual([s["tag"] for s in db.draft_slots_sync(new["id"])], ["ALP", "BRV", "CRN", "DLT"])
        cache = [x for x in c._admin.await_args_list if "against the saved stfc.pro data from" in x.args[1]]
        self.assertEqual(len(cache), 1)
        self.assertIn("(5 h old)", cache[0].args[1])
        self.assertTrue(cache[0].kwargs.get("ping"))
        partial = [x for x in c._admin.await_args_list if "showed only 3 of 4 alliances" in x.args[1]]
        self.assertEqual(len(partial), 1)
        self.assertIn("Not found: [DLT]", partial[0].args[1])
        self.assertTrue(partial[0].kwargs.get("ping"))
        self.assertFalse(any("removed dissolved alliances" in x for x in self.logs(c)))

    def test_stfc_back_on_a_retry_goes_on_with_fresh_data(self):
        from bot401 import stfc
        c, did, vid, rename = self.setup_restart(24802, None)
        self.assertFalse(self.handle(c, 24802, vid))
        rename.pro.alliances = AsyncMock(return_value={
            tag: stfc.AllianceInfo(alliance_id=aid, tag=tag, name=tag, server=401, power=1000, rank=1, players=20)
            for aid, tag in ((1001, "ALP"), (1002, "BRV"), (1004, "DLT"))})     # live: CRN weg, DLT da
        db.update_draft_sync(did, restart_stfc_next=time.time() - 1)
        self.assertTrue(self.handle(c, 24802, vid))
        new = db.current_draft_sync(24802)
        self.assertEqual([s["tag"] for s in db.draft_slots_sync(new["id"])], ["ALP", "BRV", "DLT"])
        self.assertTrue(any("answers again" in x for x in self.logs(c)))
        self.assertFalse(any("against the saved stfc.pro data from" in x for x in self.logs(c)))

    def test_without_saved_data_it_goes_on_unchecked_after_two_hours(self):
        c, did, vid, _rename = self.setup_restart(24803, None)
        with db._conn() as conn:
            conn.execute("DELETE FROM stfc_snapshots")
        self.assertFalse(self.handle(c, 24803, vid))
        db.update_draft_sync(did, restart_stfc_since=time.time() - 2 * 3600 - 1, restart_stfc_next=time.time() - 1)
        self.assertTrue(self.handle(c, 24803, vid))
        new = db.current_draft_sync(24803)
        self.assertEqual([s["tag"] for s in db.draft_slots_sync(new["id"])], ["ALP", "BRV", "CRN", "DLT"])
        self.assertTrue(any("no saved stfc.pro data" in x for x in self.logs(c)))


def merge_setup(gid, c, into="A3", new=False):
    """Eingefrorenes Ranking A0..A7 (IDs 600+i); A5 schrumpft (2 Spieler) und seine Mitglieder sind jetzt bei `into`
    bzw. (new=True) A2 + A5 -> neue Allianz ZN (699)."""
    import json
    from types import SimpleNamespace
    rid = frozen_ranking(gid, c)
    old = {str(600 + i): [(600 + i) * 10] for i in range(8)}
    old.update({"602": [6020, 6021], "605": [6050, 6051]})
    db.update_ranking_sync(rid, rosters=json.dumps(old))
    now_live = live()
    now_live["A5"] = SimpleNamespace(alliance_id=605, tag="A5", name="x", power=1, players=2)
    if new:
        now_live["A2"] = SimpleNamespace(alliance_id=602, tag="A2", name="x", power=1, players=2)
        now_live["ZN"] = SimpleNamespace(alliance_id=699, tag="ZN", name="new", power=1, players=6)
        members = {699: {6020, 6021, 6050, 6051, 1}, 602: {9}, 605: {8}}
    else:
        members = {600 + int(into[1:]): {6050, 6051, 1}, 605: {8}}
    c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
    c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: members.get(i, {i * 10}) for i in ids})
    return rid


class MergeKeepTests(Base):
    """U9: Fusion X + Y vor dem Start gilt automatisch - Admins können Y per Knopf trotzdem im Ranking lassen."""

    def click(self, c, gid, rid, sid):
        from unittest.mock import patch
        from bot401.cogs import draft_ranking
        i = inter(gid)
        i.guild_id = gid
        i.response.send_message = AsyncMock()
        with patch.object(draft_ranking, "is_admin", return_value=True):
            asyncio.run(c.rank_keep(i, rid, sid))
        return i.response.send_message.await_args.args[0]

    def test_check_report_offers_the_button_and_the_start_keeps_y(self):
        c = cog(live())
        rid = merge_setup(24901, c)
        did = db.create_draft_sync(24901, "15", "202701212000", [], begin_at=time.time() + 1800, ranking_id=rid)
        self.assertIsNotNone(did)
        asyncio.run(c.monitor_rankings(MagicMock(id=24901)))
        call = c._admin.await_args
        self.assertIn("[A5] seems to have merged into [A3]", call.args[1])
        view = call.kwargs.get("view")
        self.assertIsNotNone(view)
        self.assertEqual([b.custom_id for b in view.children], [f"b401:rank:keep:{rid}:605"])
        plan = asyncio.run(c.start_plan_from(MagicMock(id=24901), db.get_ranking_sync(rid)))
        self.assertNotIn("A5", [tag for _r, tag, _n in plan["slots"]])     # ohne Klick: Fusion gilt (U9)
        self.assertIn("stays in the ranking", self.click(c, 24901, rid, 605))
        self.assertEqual(db.get_ranking_sync(rid)["merge_keep"], "[605]")
        plan = asyncio.run(c.start_plan_from(MagicMock(id=24901), db.get_ranking_sync(rid)))
        self.assertIn("A5", [tag for _r, tag, _n in plan["slots"]])
        self.assertEqual(plan["merge_kept"], [("A5", "A3")])
        self.assertIn("applies again", self.click(c, 24901, rid, 605))        # zweiter Klick: zurück
        plan = asyncio.run(c.start_plan_from(MagicMock(id=24901), db.get_ranking_sync(rid)))
        self.assertNotIn("A5", [tag for _r, tag, _n in plan["slots"]])

    def test_no_button_when_y_is_gone_and_none_after_the_start(self):
        from bot401.cogs.draft_ranking import keep_view
        self.assertIsNone(keep_view(1, [{"kind": "into_draft", "src_id": 605, "src_tag": "A5", "src_listed": False}]))
        c = cog(live())
        rid = merge_setup(24902, c)
        running = db.create_draft_sync(24902, "15", rk.when_of(db.get_ranking_sync(rid)["season_start"]),
                                       [(1, "A0", 5)], ranking_id=rid)
        db.update_draft_sync(running, status="running")
        self.assertIn("closed", self.click(c, 24902, rid, 605))
        self.assertEqual(db.get_ranking_sync(rid)["merge_keep"], "[]")


class MergeNewCardTests(Base):
    """F12: Fusion X + Y -> neue Allianz Z vor dem Start - Start hält, Admin-Karte; ohne Antwort Z oben."""

    def held(self, gid):
        c = cog(live())
        rid = merge_setup(gid, c, new=True)
        did = db.create_draft_sync(gid, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        c.post_registered_card = AsyncMock(return_value=True)
        c.post_qoda_card = AsyncMock()
        asyncio.run(c.launch(MagicMock(id=gid), db.get_draft_sync(did)))
        return c, rid, did

    def tags(self, did):
        return [s["tag"] for s in db.draft_slots_sync(did)]

    def test_start_waits_with_a_card_and_without_an_answer_z_gets_the_higher_place(self):
        c, rid, did = self.held(25001)
        d = db.get_draft_sync(did)
        self.assertEqual(d["status"], "scheduled")
        self.assertAlmostEqual(d["begin_at"], draft_mod.merge_card_deadline(time.time()), delta=5)
        cards = db.open_cards_sync(25001, did, "merge_new")
        self.assertEqual([x["ref"] for x in cards], ["699"])
        c.kickoff.assert_not_awaited()
        c.post_qoda_card.assert_awaited()                                  # Qoda-Karte wieder offen
        self.assertTrue(any("waits for the decision" in x.args[1] for x in c._admin.await_args_list))
        import json
        data = json.loads(cards[0]["data"])
        data["until"] = time.time() - 1                                    # Frist vorbei, keine Antwort
        with db._conn() as conn:
            conn.execute("UPDATE admin_cards SET data = ? WHERE id = ?", (json.dumps(data), cards[0]["id"]))
        asyncio.run(c.launch(MagicMock(id=25001), db.get_draft_sync(did)))
        c.kickoff.assert_awaited_once()
        self.assertEqual(self.tags(did)[:4], ["A0", "A1", "ZN", "A3"])     # ZN auf dem Platz von A2
        self.assertNotIn("A5", self.tags(did))
        self.assertEqual(db.get_card_sync(cards[0]["id"])["closed_reason"], "timeout")
        self.assertEqual(db.get_ranking_sync(rid)["merge_new_choice"], '{"699": "z"}')
        self.assertTrue(any("No answer on the merge" in x.args[1] for x in c._admin.await_args_list))

    def test_drop_both_on_the_card_starts_without_the_sources(self):
        from unittest.mock import patch
        c, rid, did = self.held(25002)
        card = db.open_cards_sync(25002, did, "merge_new")[0]
        i = inter(25002)
        i.guild_id = 25002
        i.response.edit_message = AsyncMock()
        with patch.object(draft_mod, "is_admin", return_value=True):
            asyncio.run(c.merge_new_click(i, card["id"], "drop"))
        c.kickoff.assert_awaited_once()
        self.assertFalse({"A2", "A5", "ZN"} & set(self.tags(did)))
        self.assertEqual(db.get_card_sync(card["id"])["closed_reason"], "drop")
        logs = [x.args[1] for x in c._admin.await_args_list]
        self.assertTrue(any("[A2], [A5] leave the ranking" in x for x in logs))
        self.assertTrue(any("left out after a merge into a new alliance" in x for x in logs))

    def test_card_text_and_deadline(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        sent = []

        class Ch:
            async def send(self, **kw):
                sent.append(kw)
                return SimpleNamespace(id=1, channel=SimpleNamespace(id=2))
        c = cog(live())
        card = {"id": 7, "data": '{"season": "15", "target": "ZN", "sources": ["A2", "A5"], "until": 1800000000}'}
        with patch.object(draft_mod, "admin_channel", return_value=Ch()):
            asyncio.run(c._post_merge_new_card(MagicMock(id=1), card))
        text = sent[0]["embed"].description
        self.assertIn("[A2], [A5] seem to have merged into the new alliance **[ZN]**", text)
        self.assertIn("Without an answer by <t:1800000000:F>, [ZN] gets the higher place", text)
        self.assertEqual([b.item.label for b in sent[0]["view"].children], ["[ZN] gets the higher place", "Drop both"])
        noon = dt.datetime(2027, 1, 11, 12, 0, tzinfo=dt.timezone.utc).timestamp()
        self.assertEqual(draft_mod.merge_card_deadline(noon), noon + 6 * 3600)          # 18:00 UTC
        late = noon + 7 * 3600                                                           # 19:00: mindestens 6 h
        self.assertEqual(draft_mod.merge_card_deadline(late), late + 6 * 3600)

    def test_manual_start_offers_the_card_once(self):
        c = cog(live())
        rid = merge_setup(25003, c, new=True)
        c.post_registered_card = AsyncMock(return_value=True)
        ev = {"kind": "into_new", "target_id": 699, "target_tag": "ZN", "sources": [(3, "A2", 1.0), (6, "A5", 1.0)]}
        row = db.get_ranking_sync(rid)
        asyncio.run(c.offer_merge_new_cards(MagicMock(id=25003), row, [ev]))
        asyncio.run(c.offer_merge_new_cards(MagicMock(id=25003), row, [ev]))
        self.assertEqual(len(db.open_cards_sync(25003, None, "merge_new")), 1)


@patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)   # Y7b/X19: Umbenennungen nur gemeldet
class ApplyRenameTests(Base):
    """X19: Knopf „Apply rename now“ in der Umbenennungs-Meldung (Schalter 2 aus), nur bei gleicher Führung."""

    def setUp(self):
        super().setUp()
        with db._conn() as conn:
            for tbl in ("alliances", "members", "roe_pending", "pending_admiral_links"):
                conn.execute(f"DELETE FROM {tbl}")
            conn.execute("DELETE FROM sheet_state WHERE key LIKE 'rename_seen:%'")

    def rename_cog(self, gid, players):
        from bot401 import sheets, stfc
        from bot401.cogs import rename
        bot = MagicMock()
        c = rename.RenameCog(bot)
        sheet = MagicMock()
        sheet.alliances = {"ALP": sheets.Alliance("Alpha Prime", "ALP", "AdmOne", 101)}
        bot.get_cog = MagicMock(side_effect=lambda n: sheet if n == "SheetCog" else None)
        c.pro.alliances = AsyncMock(return_value={"ALP2": stfc.AllianceInfo(1010, "ALP2", "Alpha Two", 401)})
        c.pro.players = AsyncMock(return_value=players)
        guild = MagicMock(id=gid, forums=[])
        guild.get_member = MagicMock(return_value=None)
        guild.get_channel = MagicMock(return_value=None)
        db.upsert_alliance_identities_sync([(1010, "ALP", "Alpha Prime")])
        db.save_alliances_sync([("ALP", "Alpha Prime", "AdmOne", 101, "", None)])
        db.save_member_sync(gid, 101, 401, "ALP", "AdmOne", 1101)
        return c, guild

    def test_report_has_the_button_and_the_rename_applies(self):
        from unittest.mock import patch
        from bot401.cogs import rename
        c, guild = self.rename_cog(25101, {})
        admin_ch = MagicMock(send=AsyncMock())
        with patch.object(rename, "admin_channel", return_value=admin_ch), patch.object(rename, "PAUSE_SECONDS", 0):
            asyncio.run(c.check_alliance_changes(guild))
            view = admin_ch.send.await_args.kwargs["view"]
            self.assertEqual([b.custom_id for b in view.children], ["b401:rename:apply:1010"])
            self.assertIn("Apply rename now", admin_ch.send.await_args.kwargs["embed"].description)
            res = asyncio.run(c.apply_rename_now(guild, 1010))
        self.assertEqual(res["key"], "rename_now_done")
        self.assertEqual(db.get_alliance_identity_sync(1010)["applied_tag"], "ALP2")
        self.assertEqual(db.get_member_sync(25101, 101)["tag"], "ALP2")

    def test_a_new_admiral_is_not_applied(self):
        from types import SimpleNamespace
        c, guild = self.rename_cog(25102, {6: SimpleNamespace(rank="Admiral", player_id=6)})
        with db._conn() as conn:
            conn.execute("UPDATE alliance_identities SET admiral_player_id = 5 WHERE stfc_id = 1010")
        self.assertEqual(asyncio.run(c.apply_rename_now(guild, 1010))["key"], "rename_now_leader")
        self.assertEqual(db.get_alliance_identity_sync(1010)["applied_tag"], "ALP")


def dup_live():
    """A3 (603) heißt auf stfc.pro jetzt A3X, eine neue Allianz (699) trägt das alte Kürzel A3."""
    from types import SimpleNamespace
    page = live()
    page.pop("A3")
    page["A3X"] = SimpleNamespace(alliance_id=603, tag="A3X", name="Alliance 3", power=897, players=30)
    page["A3"] = SimpleNamespace(alliance_id=699, tag="A3", name="Newcomer", power=10, players=30)
    return page


@patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)   # Y7b/X19: Umbenennungen nur gemeldet
class DuplicateTagTests(Base):
    """Y7b: ein Kürzel des Rankings trägt auf stfc.pro jetzt eine andere Allianz - Start hält an, Admin-Karte."""

    def held(self, gid):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=dup_live())
        did = db.create_draft_sync(gid, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        c.post_registered_card = AsyncMock(return_value=True)
        asyncio.run(c.launch(MagicMock(id=gid), db.get_draft_sync(did)))
        return c, rid, did

    def test_start_stops_and_goes_on_once_the_rename_is_applied(self):
        c, _rid, did = self.held(25201)
        d = db.get_draft_sync(did)
        self.assertEqual((d["status"], d["begin_at"]), ("scheduled", None))
        cards = db.open_cards_sync(25201, did, "tag_conflict")
        self.assertEqual(len(cards), 1)
        import json
        self.assertEqual(json.loads(cards[0]["data"])["conflicts"],
                         [{"tag": "A3", "stfc_id": 603, "now_tag": "A3X", "other_id": 699}])
        c.kickoff.assert_not_awaited()
        self.assertTrue(any("is now used by another alliance" in x.args[1] for x in c._admin.await_args_list))
        asyncio.run(c.launch(MagicMock(id=25201), db.get_draft_sync(did)))    # weiter angehalten
        self.assertEqual(len(db.open_cards_sync(25201, did, "tag_conflict")), 1)
        with db._conn() as conn:                                            # „Apply rename now“ (X19)
            conn.execute("UPDATE alliance_identities SET applied_tag = 'A3X' WHERE stfc_id = 603")
        self.assertTrue(asyncio.run(c.recheck_tag_conflicts(MagicMock(id=25201))))
        self.assertEqual(db.get_card_sync(cards[0]["id"])["closed_reason"], "resolved")
        self.assertIsNotNone(db.get_draft_sync(did)["begin_at"])
        asyncio.run(c.launch(MagicMock(id=25201), db.get_draft_sync(did)))
        c.kickoff.assert_awaited_once()
        self.assertIn("A3X", [s["tag"] for s in db.draft_slots_sync(did)])

    def test_start_anyway(self):
        from unittest.mock import patch
        c, _rid, did = self.held(25202)
        card = db.open_cards_sync(25202, did, "tag_conflict")[0]
        i = inter(25202)
        i.guild_id = 25202
        i.response.edit_message = AsyncMock()
        with patch.object(draft_mod, "is_admin", return_value=True):
            asyncio.run(c.tag_conflict_click(i, card["id"]))
        c.kickoff.assert_awaited_once()
        self.assertTrue(any("despite the tag conflict" in x.args[1] and x.kwargs.get("ping")
                            for x in c._admin.await_args_list))

    def test_check_report_names_it_with_the_apply_button(self):
        c = cog(live())
        rid = frozen_ranking(25203, c)
        db.create_draft_sync(25203, "15", "202701212000", [], begin_at=time.time() + 1800, ranking_id=rid)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=dup_live())
        asyncio.run(c.monitor_rankings(MagicMock(id=25203)))
        call = c._admin.await_args
        self.assertIn("our alliance (stfc.pro ID 603) is now called [A3X]", call.args[1])
        self.assertTrue(call.kwargs.get("ping"))
        self.assertIn("b401:rename:apply:603", [b.custom_id for b in call.kwargs["view"].children])


class QodaAfterPassTests(Base):
    """G2: haben beide Halter gepasst und nimmt einer Qoda im normalen Zug, zählt das als Qoda-Besitz (3.1.1);
    nimmt eine andere Allianz Qoda, zählt das nicht."""

    def both_passed(self, gid, picks):
        import json
        did = db.create_draft_sync(gid, "15", "202701212000", [(1, "ALP", 5), (2, "BRV", 5), (3, "CRN", 5)],
                                   "BRV", "CRN")
        db.update_draft_sync(did, status="running", a_choice="pass", b_choice="pass")
        for rank, ids in picks.items():
            db.update_slot_sync(did, rank, status="done", picks=json.dumps(ids), picked_at=1.0)
        return did

    def test_holder_taking_qoda_counts_as_held(self):
        from bot401 import territory as tt
        did = self.both_passed(25301, {1: ["10"], 2: [tt.QODA_ID, "11"], 3: ["12"]})
        d, slots = db.get_draft_sync(did), db.draft_slots_sync(did)
        self.assertEqual(draft_mod.qoda_passed(d, slots), ["CRN"])
        self.assertEqual(draft_mod.qoda_passed(d), ["BRV", "CRN"])                # ohne Wahlen: nur die Antworten
        self.assertEqual(draft_mod.qoda_rows([], d, slots)[0][3], ["CRN"])
        self.assertIn("[CRN] (passed)", draft_mod.qoda_history_lines([], d, slots)[0])
        self.assertNotIn("[BRV] (passed)", draft_mod.qoda_history_lines([], d, slots)[0])

    def test_other_alliance_taking_qoda_does_not_count(self):
        from bot401 import territory as tt
        did = self.both_passed(25302, {1: [tt.QODA_ID], 2: ["11"], 3: ["12"]})
        d, slots = db.get_draft_sync(did), db.draft_slots_sync(did)
        self.assertEqual(draft_mod.qoda_passed(d, slots), ["BRV", "CRN"])

    def test_only_after_both_passed(self):
        from bot401 import territory as tt
        did = self.both_passed(25303, {1: ["10"], 2: ["11"], 3: [tt.QODA_ID]})
        db.update_draft_sync(did, b_choice="keep")                               # CRN hält Qoda ohnehin
        d, slots = db.get_draft_sync(did), db.draft_slots_sync(did)
        self.assertEqual(draft_mod.qoda_passed(d, slots), ["BRV"])

    def test_finish_writes_the_row_and_tells_the_admins(self):
        from unittest.mock import PropertyMock, patch
        from _draftcog import make_cog
        from bot401 import sheets, territory as tt
        did = self.both_passed(25304, {1: ["10"], 2: ["11"], 3: [tt.QODA_ID, "12"]})
        c = make_cog(post_final=AsyncMock(), refresh_qoda_history=AsyncMock(), write_sheet=AsyncMock(),
                     _admin=AsyncMock())
        sheet = MagicMock(queue=AsyncMock())
        with patch.object(draft_mod.DraftCog, "sheet", new_callable=PropertyMock, return_value=sheet):
            asyncio.run(c.finish(MagicMock(id=25304), did))
        tab, row = sheet.queue.await_args.args
        self.assertEqual(tab, sheets.QODA)
        self.assertEqual(row[:4], ["15", "BRV", "CRN", "BRV"])
        self.assertIn("[CRN] took Qoda in its regular turn", row[4])
        self.assertTrue(any("[CRN] passed on Qoda, but took Qoda in its regular turn" in x.args[1]
                            for x in c._admin.await_args_list))

    def test_rules_card_explains_it(self):
        from bot401.texts import T
        self.assertIn("that counts as holding Qoda (3.1.1)", T["qoda_rules_text"])


if __name__ == "__main__":
    unittest.main()
