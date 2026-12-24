"""Entscheidungen aus den Durchgängen mit dem Nutzer (2026-12-24): F10, F9, F14, F15, Z50, Y14, Notausgang, X14, F2,
Z42, U9, F12, Y7b/X19, G2."""
import asyncio
import datetime as dt
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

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


if __name__ == "__main__":
    unittest.main()
