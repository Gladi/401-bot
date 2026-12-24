"""Stufe 2 (2.3): /draft start nimmt nur den Season-Start - Ranking-Datensatz und geplanter Draft ohne Plätze,
fälliges Ranking im Minutentakt (W4: stündlich erneut, Verschiebung, Ping nach 12 h), Start aus dem eingefrorenen
Ranking, Übergang vom alten Ablauf (W6), Rückfall aufs Sheet, Sperre für /draft ranking nach dem Start."""
import asyncio
import datetime as dt
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from bot401 import db, ranking as rk  # noqa: E402
from bot401.cogs import draft, draft_ranking  # noqa: E402

DAY = 86400
QODA_HEADER = [["Season", "Alliance A", "Alliance B", "Passed", "Note"]]


def live(n=8, skip=()):
    return {f"A{i}": SimpleNamespace(alliance_id=600 + i, tag=f"A{i}", name=f"Alliance {i}", power=900 - i,
                                     players=30) for i in range(n) if i not in skip}


def cog(alliances=None):
    c = make_cog(bot=MagicMock(), _admin=AsyncMock())
    rename, sheet = MagicMock(), MagicMock()
    rename.pro.alliances = AsyncMock(return_value=alliances)
    sheet.settings = {"draft_lead_days": 10}
    sheet.client.replace = AsyncMock()
    sheet.client.values = AsyncMock(return_value=QODA_HEADER)
    c.bot.get_cog.side_effect = lambda name: {"RenameCog": rename, "SheetCog": sheet}.get(name)
    c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: {i * 10} for i in ids})
    return c


def inter(gid):
    i = MagicMock(guild_id=gid, guild=MagicMock(id=gid), user=MagicMock(id=9, mention="<@9>"))
    i.response.defer, i.followup.send = AsyncMock(), AsyncMock()
    return i


def day_in(days: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).strftime("%Y-%m-%d")


def forums():
    return patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)})


class PlanTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_start_far_ahead_shows_plan_and_plan_creates_ranking_and_empty_draft(self):
        c, i = cog(live()), inter(8101)
        asyncio.run(draft.DraftCog.start.callback(c, i, day_in(30), "31"))
        view = i.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(view, draft.PlanView)
        self.assertIsNone(db.current_draft_sync(8101))                    # nichts angelegt vor dem Klick
        self.assertIn("Season name", [b.label for b in view.children])
        asyncio.run(c.schedule_season(inter(8101), view.plan))
        d = db.current_draft_sync(8101)
        r = db.get_ranking_sync(d["ranking_id"])
        self.assertEqual((d["status"], db.draft_slots_sync(d["id"]), r["status"], r["season"]),
                         ("scheduled", [], "planned", "31"))
        self.assertEqual((d["begin_at"], r["ranking_at"]), (view.plan["draft_at"], view.plan["ranking_at"]))
        self.assertEqual(d["start_date"], rk.when_of(r["season_start"]))
        self.assertIn("planned", c._admin.await_args.args[1])

    def test_late_start_freezes_now_then_plans_with_the_frozen_ranking(self):
        c, i = cog(live()), inter(8102)
        with forums():
            asyncio.run(draft.DraftCog.start.callback(c, i, day_in(12), "32"))
        view = i.followup.send.await_args.kwargs["view"]
        r = db.season_ranking_sync(8102, "32")
        self.assertEqual((r["status"], r["source"], view.plan["ranking_id"]), ("frozen", "late", r["id"]))
        self.assertNotIn("Season name", [b.label for b in view.children])   # Name hängt am Datensatz

    def test_late_start_with_stfc_down_offers_the_sheet_only_without_draft_state(self):
        c, i = cog(None), inter(8103)
        rows = [["Rank", "Territories", "Alliance", "Picks", "Status"], ["1", "5", "A0", "", ""],
                ["2", "5", "A1", "", ""]]
        c.sheet.client.values = AsyncMock(return_value=rows)
        asyncio.run(draft.DraftCog.start.callback(c, i, day_in(12), "33"))
        view = i.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(view, draft.SheetFallbackView)
        c.sheet.client.values = AsyncMock(return_value=QODA_HEADER)
        asyncio.run(c.freeze_from_sheet(inter(8103), view.ranking_id, view.ranking))
        r = db.get_ranking_sync(view.ranking_id)
        self.assertEqual((r["status"], r["source"]), ("frozen", "sheet"))
        self.assertEqual([e["tag"] for e in c.frozen(r)[0]], ["A0", "A1"])
        # Sheet mit Wahlen/Status eines Drafts wird abgelehnt
        c2, i2 = cog(None), inter(8104)
        c2.sheet.client.values = AsyncMock(return_value=rows[:1] + [["1", "5", "A0", "101", "done"]])
        asyncio.run(draft.DraftCog.start.callback(c2, i2, day_in(12), "34"))
        self.assertIn("still shows picks", i2.followup.send.await_args.args[0])
        self.assertNotIn("view", i2.followup.send.await_args.kwargs)

    def test_lead_days_must_stay_below_the_ranking_day(self):
        c, i = cog(live()), inter(8105)
        c.sheet.settings = {"draft_lead_days": 14}
        asyncio.run(draft.DraftCog.start.callback(c, i, day_in(30), "35"))
        self.assertIn("draft_lead_days", i.followup.send.await_args.args[0])


class DueTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def plan(self, gid, season_in=20, ranking_in=-60):
        now = time.time()
        season = now + season_in * DAY
        rid = db.create_ranking_sync(gid, "15", season, now + ranking_in, season - 10 * DAY, 9)
        did = db.create_draft_sync(gid, "15", rk.when_of(season), [], begin_at=season - 10 * DAY)
        db.update_draft_sync(did, ranking_id=rid)
        return rid, did

    def test_due_ranking_is_frozen_once(self):
        c = cog(live())
        rid, _did = self.plan(8201)
        with forums():
            asyncio.run(c.due_rankings(MagicMock(id=8201)))
            self.assertEqual(db.get_ranking_sync(rid)["status"], "frozen")
            c._admin.reset_mock()
            asyncio.run(c.due_rankings(MagicMock(id=8201)))
        c._admin.assert_not_awaited()

    def test_not_due_yet_is_left_alone(self):
        c = cog(live())
        rid, _did = self.plan(8202, ranking_in=600)
        asyncio.run(c.due_rankings(MagicMock(id=8202)))
        self.assertEqual(db.get_ranking_sync(rid)["status"], "planned")

    def test_stfc_down_retries_hourly_shifts_the_draft_and_pings_after_12_hours(self):
        c = cog(None)
        rid, did = self.plan(8203)
        r0, d0 = db.get_ranking_sync(rid), db.get_draft_sync(did)
        now = time.time()
        asyncio.run(c.due_rankings(MagicMock(id=8203), now=now))
        r1, d1 = db.get_ranking_sync(rid), db.get_draft_sync(did)
        shift = r1["ranking_at"] - r0["ranking_at"]
        self.assertAlmostEqual(r1["ranking_at"], now + draft.RANKING_DELAY_RETRY, delta=1)
        self.assertAlmostEqual(d1["begin_at"] - d0["begin_at"], shift, delta=1)
        self.assertAlmostEqual(r1["draft_at"] - r0["draft_at"], shift, delta=1)
        c._admin.assert_not_awaited()
        asyncio.run(c.due_rankings(MagicMock(id=8203), now=now + 1800))    # noch nicht wieder fällig
        self.assertEqual(db.get_ranking_sync(rid)["ranking_at"], r1["ranking_at"])
        late = r0["ranking_at"] + draft.RANKING_DELAY_PING + 1
        asyncio.run(c.due_rankings(MagicMock(id=8203), now=late))
        self.assertIn("12 h", c._admin.await_args.args[1])
        self.assertTrue(c._admin.await_args.kwargs.get("ping"))
        c._admin.reset_mock()
        asyncio.run(c.due_rankings(MagicMock(id=8203), now=late + 3700))   # nächste Stunde: kein neuer Ping
        c._admin.assert_not_awaited()
        asyncio.run(c.due_rankings(MagicMock(id=8203), now=late + draft.RANKING_DELAY_PING + 1))
        c._admin.assert_awaited_once()


class LaunchTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def scheduled(self, gid, frozen=True):
        c = cog(live())
        season = time.time() + 10 * DAY
        rid = db.create_ranking_sync(gid, "15", season, time.time() - DAY, time.time() - 60, 9)
        if frozen:
            with forums():
                asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), "auto"))
        did = db.create_draft_sync(gid, "15", rk.when_of(season), [], begin_at=time.time() - 60)
        db.update_draft_sync(did, ranking_id=rid)
        c.load_map = AsyncMock(return_value=MagicMock())
        c.reset_channels = AsyncMock(return_value=[])
        c.kickoff = AsyncMock()
        c._admin.reset_mock()
        return c, rid, did

    def test_launch_fills_slots_from_the_frozen_ranking(self):
        c, rid, did = self.scheduled(8301)
        asyncio.run(c.launch(MagicMock(id=8301), db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        slots = db.draft_slots_sync(did)
        self.assertEqual([(s["rank"], s["tag"], s["count"]) for s in slots][:3],
                         [(1, "A0", 5), (2, "A1", 5), (3, "A2", 5)])
        self.assertEqual(len(slots), 8)
        self.assertEqual((d["status"], d["qoda_a"], d["qoda_b"]), ("launching", "A0", "A1"))
        c.kickoff.assert_awaited_once()

    def test_launch_waits_an_hour_while_the_ranking_is_not_frozen(self):
        c, _rid, did = self.scheduled(8302, frozen=False)
        asyncio.run(c.launch(MagicMock(id=8302), db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        self.assertEqual(d["status"], "scheduled")
        self.assertAlmostEqual(d["begin_at"], time.time() + draft.LAUNCH_WAIT, delta=5)
        self.assertIn("not frozen", c._admin.await_args.args[1])
        c.kickoff.assert_not_awaited()

    def test_missing_qoda_holder_is_replaced_and_pair_ordered_by_rank(self):
        c, rid, did = self.scheduled(8303)
        db.update_ranking_sync(rid, qoda_a_id=602, qoda_b_id=600, qoda_hand=1)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=live(skip={0}))   # A0 aufgelöst
        plan = asyncio.run(c.start_plan_from(MagicMock(id=8303), db.get_ranking_sync(rid)))
        self.assertEqual(plan["dropped"], ["A0"])
        self.assertEqual((plan["a"], plan["b"]), ("A1", "A2"))           # A2 bleibt, A1 rückt nach, nach Rang

    def test_fill_slots_only_once_and_only_while_launching(self):
        did = db.create_draft_sync(8304, "15", "202701212000", [], begin_at=time.time() + 600)
        self.assertFalse(db.fill_draft_slots_sync(did, [(1, "A0", 5)], None, None, []))
        db.update_draft_sync(did, status="launching")
        self.assertTrue(db.fill_draft_slots_sync(did, [(1, "A0", 5)], "A0", None, []))
        self.assertFalse(db.fill_draft_slots_sync(did, [(1, "A1", 5)], None, None, []))
        self.assertEqual([s["tag"] for s in db.draft_slots_sync(did)], ["A0"])
        self.assertEqual(db.get_draft_sync(did)["a_choice"], "pending")


class TransitionAndLockTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_old_scheduled_draft_and_old_ranking_time_are_retired_with_a_note(self):
        c = cog(live())
        did = db.create_draft_sync(8401, "15", "202701212000", [(1, "A0", 5)], begin_at=time.time() + DAY)
        db.set_config_sync(8401, {"ranking_at": str(time.time() + DAY), "ranking_by": "9"})
        asyncio.run(c.retire_old_plans(MagicMock(id=8401)))
        self.assertEqual(db.get_draft_sync(did)["status"], "cancelled")
        self.assertFalse(db.get_config_sync(8401).get("ranking_at"))
        texts = " ".join(call.args[1] for call in c._admin.await_args_list)
        self.assertIn("old way", texts)
        self.assertIn("is kept", texts)                                   # R8/F3: Termin in der Zukunft bleibt
        r = db.open_rankings_sync(8401)[-1]
        self.assertEqual((r["status"], r["season"], r["created_by"]), ("planned", "16", 9))
        self.assertEqual(time.gmtime(r["season_start"]).tm_hour, 20)
        self.assertAlmostEqual(r["ranking_at"], float(db.get_config_sync(8401).get("ranking_at") or r["ranking_at"]))
        # /draft start mit dem passenden Tag findet den Datensatz (Name aus dem Datensatz, nicht +1)
        i = inter(8401)
        day = time.strftime("%Y-%m-%d", time.gmtime(r["season_start"]))
        asyncio.run(draft.DraftCog.start.callback(c, i, day, ""))
        self.assertEqual(i.followup.send.await_args.kwargs["view"].plan["ranking_id"], r["id"])

    def test_past_old_ranking_time_is_dropped(self):
        c = cog(live())
        db.set_config_sync(8404, {"ranking_at": str(time.time() - DAY)})
        asyncio.run(c.retire_old_plans(MagicMock(id=8404)))
        self.assertIn("no longer applies", c._admin.await_args.args[1])
        self.assertEqual(db.open_rankings_sync(8404), [])

    def test_new_style_plan_is_kept(self):
        c = cog(live())
        rid = db.create_ranking_sync(8402, "15", time.time() + 20 * DAY, time.time() + 6 * DAY, None, 9)
        did = db.create_draft_sync(8402, "15", "202701212000", [], begin_at=time.time() + 10 * DAY)
        db.update_draft_sync(did, ranking_id=rid)
        asyncio.run(c.retire_old_plans(MagicMock(id=8402)))
        self.assertEqual(db.get_draft_sync(did)["status"], "scheduled")

    def test_refreeze_is_locked_once_the_selection_has_started(self):
        c, i = cog(live()), inter(8403)
        season = time.time() + 5 * DAY
        rid = db.create_ranking_sync(8403, "15", season, season - 14 * DAY, None, 9)
        with forums():
            asyncio.run(draft.DraftCog.ranking.callback(c, i, "", ""))
            self.assertIn("frozen again", i.followup.send.await_args.args[0])
            db.create_draft_sync(8403, "15", rk.when_of(season), [(1, "A0", 5)])      # läuft
            i2 = inter(8403)
            asyncio.run(draft.DraftCog.ranking.callback(c, i2, "", ""))
        self.assertIn("already started", i2.followup.send.await_args.args[0])
        self.assertEqual(db.get_ranking_sync(rid)["status"], "frozen")


class FakeChannel:
    def __init__(self):
        self.sent, self.msgs, self.next_id = [], {}, 7000

    async def send(self, **kw):
        self.next_id += 1
        msg = SimpleNamespace(id=self.next_id, kw=kw, edits=[])

        async def edit(**ekw):
            msg.edits.append(ekw)
        msg.edit = edit
        self.sent.append(msg)
        self.msgs[msg.id] = msg
        return msg

    async def fetch_message(self, mid):
        return self.msgs[mid]


class QodaCardTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def frozen(self, gid, c, channel):
        season = time.time() + 12 * DAY
        rid = db.create_ranking_sync(gid, "15", season, time.time() - DAY, season - 10 * DAY, 9)
        with forums(), patch.object(draft_ranking, "admin_channel", return_value=channel):
            asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), "auto"))
        return rid

    def admin(self, gid):
        i = inter(gid)
        i.response.send_message, i.response.edit_message, i.response.send_modal = AsyncMock(), AsyncMock(), AsyncMock()
        return i

    def test_card_after_freeze_change_qoda_and_close_at_start(self):
        c, ch = cog(live()), FakeChannel()
        rid = self.frozen(8501, c, ch)
        r = db.get_ranking_sync(rid)
        self.assertEqual(r["card_message_id"], ch.sent[-1].id)
        self.assertIn("A [A0] · B [A1]", ch.sent[-1].kw["embed"].description)
        i = self.admin(8501)
        with patch.object(draft_ranking, "is_admin", return_value=True):
            asyncio.run(c.rank_qoda_submit(i, rid, "A7", "A1"))             # Rang 8, nicht in den Top 6
            self.assertIn("top 6", i.response.send_message.await_args.args[0])
            asyncio.run(c.rank_qoda_submit(i, rid, "A3", "A2"))
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["qoda_a_id"], r["qoda_b_id"], r["qoda_hand"], r["qoda_by"]), (603, 602, 1, 9))
        self.assertIn("Set by hand", i.response.edit_message.await_args.kwargs["embed"].description)
        # Start: Karte zuerst schließen, dann gilt die Hand-Wahl (A/B wie gesetzt)
        did = db.create_draft_sync(8501, "15", rk.when_of(r["season_start"]), [], begin_at=time.time() - 60)
        db.update_draft_sync(did, ranking_id=rid)
        c.load_map, c.reset_channels, c.kickoff = AsyncMock(), AsyncMock(return_value=[]), AsyncMock()
        with patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.launch(MagicMock(id=8501), db.get_draft_sync(did)))
        d = db.get_draft_sync(did)
        self.assertEqual((d["qoda_a"], d["qoda_b"]), ("A3", "A2"))
        self.assertIsNone(db.get_ranking_sync(rid)["card_message_id"])
        self.assertIn("has started", ch.sent[-1].edits[-1]["embed"].description)
        i2 = self.admin(8501)
        with patch.object(draft_ranking, "is_admin", return_value=True):
            asyncio.run(c.rank_qoda_open(i2, rid))                        # alte Karte wirkt nicht mehr
        self.assertIn("closed", i2.response.send_message.await_args.args[0])
        i2.response.send_modal.assert_not_awaited()

    def test_refreeze_closes_the_old_card_and_posts_a_new_one(self):
        c, ch = cog(live()), FakeChannel()
        rid = self.frozen(8502, c, ch)
        first = ch.sent[-1]
        with forums(), patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.freeze_season(MagicMock(id=8502), db.get_ranking_sync(rid), "manual", by=9))
        self.assertIn("taken again", first.edits[-1]["embed"].description)
        self.assertEqual(db.get_ranking_sync(rid)["card_message_id"], ch.sent[-1].id)
        self.assertEqual(len(ch.sent), 2)

    def test_non_admin_cannot_change(self):
        c, ch = cog(live()), FakeChannel()
        rid = self.frozen(8503, c, ch)
        i = self.admin(8503)
        with patch.object(draft_ranking, "is_admin", return_value=False):
            asyncio.run(c.rank_qoda_submit(i, rid, "A3", "A2"))
        self.assertEqual(db.get_ranking_sync(rid)["qoda_hand"], 0)


class MovedSeasonTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_moved_season_start_offers_keep_or_new(self):
        c = cog(live())
        season = rk.plan_dates(dt.date.fromisoformat(day_in(12)), 10)["season_at"]
        rid = db.create_ranking_sync(8601, "15", season, season - 14 * DAY, season - 10 * DAY, 9)
        with forums():
            asyncio.run(c.freeze_season(MagicMock(id=8601), db.get_ranking_sync(rid), "late"))
        i = inter(8601)
        asyncio.run(draft.DraftCog.start.callback(c, i, day_in(30), "15"))  # Season-Start verschoben
        view = i.followup.send.await_args.kwargs["view"]
        self.assertEqual([b.label for b in view.children], ["Keep ranking", "New ranking"])
        self.assertIn("frozen for the season start", i.followup.send.await_args.args[0])
        asyncio.run(c.plan_moved(inter(8601), view.plan, new=True))        # neuer Termin liegt in der Zukunft
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["status"], r["season_start"], r["ranking_at"]),
                         ("planned", view.plan["season_at"], view.plan["ranking_at"]))
        d = db.current_draft_sync(8601)
        self.assertEqual((d["status"], d["ranking_id"], d["start_date"]),
                         ("scheduled", rid, rk.when_of(view.plan["season_at"])))

    def test_keep_ranking_keeps_the_entries(self):
        c = cog(live())
        season = rk.plan_dates(dt.date.fromisoformat(day_in(12)), 10)["season_at"]
        rid = db.create_ranking_sync(8602, "15", season, season - 14 * DAY, season - 10 * DAY, 9)
        with forums():
            asyncio.run(c.freeze_season(MagicMock(id=8602), db.get_ranking_sync(rid), "late"))
        before = db.get_ranking_sync(rid)
        i = inter(8602)
        asyncio.run(draft.DraftCog.start.callback(c, i, day_in(14), "15"))
        plan = i.followup.send.await_args.kwargs["view"].plan
        asyncio.run(c.plan_moved(inter(8602), plan, new=False))
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["status"], r["entries"], r["taken_at"]), ("frozen", before["entries"], before["taken_at"]))
        self.assertEqual(r["season_start"], plan["season_at"])
        self.assertIn("ranking kept", c._admin.await_args_list[-2].args[1])


class MonitorTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def planned(self, gid, c, begin_in=3 * DAY):
        season = time.time() + 12 * DAY
        rid = db.create_ranking_sync(gid, "15", season, time.time() - DAY, season - 10 * DAY, 9)
        with forums():
            asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), "auto"))
        did = db.create_draft_sync(gid, "15", rk.when_of(season), [], begin_at=time.time() + begin_in)
        db.update_draft_sync(did, ranking_id=rid)
        c._admin.reset_mock()
        c.bot.get_cog("RenameCog").pro.alliances.reset_mock()
        return rid, did

    def test_daily_check_reports_once_and_qoda_holder_gets_a_new_card(self):
        c, ch = cog(live()), FakeChannel()
        rid, _did = self.planned(8701, c)
        now = time.time()
        asyncio.run(c.monitor_rankings(MagicMock(id=8701), now=now))      # noch kein Tag seit dem Ranking
        c.bot.get_cog("RenameCog").pro.alliances.assert_not_awaited()
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=live(skip={0, 4}))   # A0 (Qoda A), A4 weg
        with patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.monitor_rankings(MagicMock(id=8701), now=now + DAY + 1))
        text = c._admin.await_args.args[1]
        self.assertIn("[A0] is no longer listed", text)
        self.assertIn("[A4] is no longer listed", text)
        self.assertTrue(c._admin.await_args.kwargs["ping"])
        self.assertIn("start uses A [A1] · B [A2]", ch.sent[-1].kw["embed"].description)
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["qoda_a_id"], r["qoda_b_id"]), (600, 601))     # Datensatz unverändert (V8)
        c._admin.reset_mock()
        asyncio.run(c.monitor_rankings(MagicMock(id=8701), now=now + 2 * DAY + 2))   # gleiche Lage: still
        c._admin.assert_not_awaited()

    def test_one_hour_before_the_start_and_merge_detection(self):
        c = cog(live())
        rid, did = self.planned(8702, c, begin_in=1800)                  # Start in 30 Minuten
        merged = live()
        merged["A5"] = SimpleNamespace(alliance_id=605, tag="A5", name="x", power=1, players=2)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=merged)
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: ({6050} | {i * 10} if i == 603 else {i * 10})
                                                                   for i in ids})
        db.update_ranking_sync(rid, rosters=json.dumps({str(600 + i): [(600 + i) * 10] for i in range(8)}
                                                       | {"605": [6050]}))
        asyncio.run(c.monitor_rankings(MagicMock(id=8702)))
        self.assertIn("[A5] seems to have merged into [A3]", c._admin.await_args.args[1])
        self.assertFalse(c._admin.await_args.kwargs["ping"])
        self.assertEqual(db.get_ranking_sync(rid)["monitor_pre"], 1)
        c._admin.reset_mock()
        asyncio.run(c.monitor_rankings(MagicMock(id=8702), now=time.time() + 700))
        c._admin.assert_not_awaited()

    def test_two_shrunk_alliances_merging_into_a_new_one_are_reported(self):
        # Review R9 M2 (Probe P4): A4 + A5 -> neue Allianz A9, die nicht im Ranking steht
        c = cog(live())
        rid, _did = self.planned(8704, c, begin_in=1800)
        now_live = live()
        now_live["A4"] = SimpleNamespace(alliance_id=604, tag="A4", name="x", power=1, players=2)
        now_live["A5"] = SimpleNamespace(alliance_id=605, tag="A5", name="x", power=1, players=2)
        now_live["A9"] = SimpleNamespace(alliance_id=699, tag="A9", name="new", power=1, players=6)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
        old = {str(600 + i): [(600 + i) * 10] for i in range(8)}
        old.update({"604": [6040, 6041], "605": [6050, 6051]})
        db.update_ranking_sync(rid, rosters=json.dumps(old))
        new_members = {699: {6040, 6041, 6050, 6051, 1, 2}, 604: {9}, 605: {8}}
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {i: new_members.get(i, {i * 10}) for i in ids})
        result = asyncio.run(c.check_frozen(db.get_ranking_sync(rid)))
        self.assertEqual([ev["kind"] for ev in result["merges"]], ["into_new"])
        self.assertEqual(result["lost"], set())                           # bis V2 nur gemeldet (Z36)
        self.assertIn("new:A4", result["keys"])
        asked = [i for call in c._fetch_rosters.await_args_list for i in call.args[1]]
        self.assertIn(699, asked)                                         # Stufe 2 fragt die übrigen Allianzen ab
        asyncio.run(c.monitor_rankings(MagicMock(id=8704)))
        self.assertIn("new alliance [A9]", c._admin.await_args.args[1])

    def test_one_shrunk_alliance_does_not_query_the_rest(self):
        c = cog(live())
        rid, _did = self.planned(8705, c, begin_in=1800)
        now_live = live()
        now_live["A4"] = SimpleNamespace(alliance_id=604, tag="A4", name="x", power=1, players=2)
        now_live["A9"] = SimpleNamespace(alliance_id=699, tag="A9", name="new", power=1, players=6)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=now_live)
        asyncio.run(c.check_frozen(db.get_ranking_sync(rid)))
        asked = [i for call in c._fetch_rosters.await_args_list for i in call.args[1]]
        self.assertNotIn(699, asked)

    def test_stfc_down_retries_later_without_message(self):
        c = cog(live())
        rid, _did = self.planned(8703, c)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=None)
        now = time.time() + DAY + 1
        asyncio.run(c.monitor_rankings(MagicMock(id=8703), now=now))
        c._admin.assert_not_awaited()
        self.assertAlmostEqual(db.get_ranking_sync(rid)["monitor_at"], now - DAY + 3600, delta=1)


class Review8FlowTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_late_path_offers_a_clean_sheet_ranking_first_and_new_ranking_now(self):
        c, i = cog(live()), inter(8901)
        rows = [["Rank", "Territories", "Alliance", "Picks", "Status"], ["1", "5", "A1", "", ""],
                ["2", "5", "A0", "", ""]]
        c.sheet.client.values = AsyncMock(side_effect=lambda tab: rows if tab == "Territory Draft" else QODA_HEADER)
        asyncio.run(draft.DraftCog.start.callback(c, i, day_in(12), "40"))
        view = i.followup.send.await_args.kwargs["view"]
        self.assertIsInstance(view, draft.SheetFallbackView)
        self.assertEqual([b.label for b in view.children], ["Use sheet ranking", "New ranking now"])
        self.assertEqual(db.season_ranking_sync(8901, "40")["status"], "planned")   # noch nichts eingefroren
        i2 = inter(8901)
        asyncio.run(c.freeze_from_sheet(i2, view.ranking_id, view.ranking, view.plan))
        r = db.get_ranking_sync(view.ranking_id)
        self.assertEqual(([e["tag"] for e in c.frozen(r)[0]], r["source"]), (["A1", "A0"], "sheet"))
        self.assertIsInstance(i2.followup.send.await_args.kwargs["view"], draft.PlanView)   # geht direkt weiter
        # „New ranking now“ friert von stfc.pro ein
        c3, i3 = cog(live()), inter(8902)
        c3.sheet.client.values = AsyncMock(side_effect=lambda tab: rows if tab == "Territory Draft" else QODA_HEADER)
        asyncio.run(draft.DraftCog.start.callback(c3, i3, day_in(12), "41"))
        v3 = i3.followup.send.await_args.kwargs["view"]
        with forums():
            asyncio.run(c3.new_ranking_now(inter(8902), v3.ranking_id, v3.plan))
        self.assertEqual(db.get_ranking_sync(v3.ranking_id)["source"], "late")

    def test_merge_between_ranking_and_start_keeps_the_higher_place(self):
        c = cog(live())
        season = time.time() + 10 * DAY
        rid = db.create_ranking_sync(8903, "15", season, time.time() - DAY, None, 9)
        with forums():
            asyncio.run(c.freeze_season(MagicMock(id=8903), db.get_ranking_sync(rid), "auto"))
        db.update_ranking_sync(rid, rosters=json.dumps({str(600 + i): [(600 + i) * 10 + k for k in range(10)]
                                                        for i in range(8)}))
        merged = live()
        merged["A1"] = SimpleNamespace(alliance_id=601, tag="A1", name="shell", power=899, players=2)   # Hülle bleibt
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=merged)
        c._fetch_rosters = AsyncMock(side_effect=lambda _rc, ids: {
            i: ({(i * 10) + k for k in range(10)} | ({6010 + k for k in range(10)} if i == 604 else set()))
            for i in ids})
        plan = asyncio.run(c.start_plan_from(MagicMock(id=8903), db.get_ranking_sync(rid)))
        self.assertEqual(plan["merged"], [("A1", "A4")])
        self.assertEqual([tag for _r, tag, _n in plan["slots"]][:4], ["A0", "A4", "A2", "A3"])  # A4 auf Platz 2

    def test_keep_ranking_takes_the_values_for_the_new_season_start(self):
        c = cog(live())
        season = rk.plan_dates(dt.date.fromisoformat(day_in(12)), 10)["season_at"]
        rid = db.create_ranking_sync(8904, "15", season, season - 14 * DAY, season - 10 * DAY, 9)
        with forums():
            asyncio.run(c.freeze_season(MagicMock(id=8904), db.get_ranking_sync(rid), "late"))
        new_values = dict(draft.rv.DEFAULTS, hours=12)
        c.season_values = AsyncMock(return_value=(new_values, {}, []))
        i = inter(8904)
        asyncio.run(draft.DraftCog.start.callback(c, i, day_in(30), "15"))
        self.assertIn("16 → 12", i.followup.send.await_args.args[0])
        plan = i.followup.send.await_args.kwargs["view"].plan
        asyncio.run(c.plan_moved(inter(8904), plan, new=False))
        self.assertEqual(c.frozen(db.get_ranking_sync(rid))[2]["hours"], 12)


class CacheCardTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_after_24_hours_the_saved_page_is_offered_and_can_be_used(self):
        from bot401 import stfc
        c, ch = cog(None), FakeChannel()                             # stfc.pro antwortet nicht
        page = [stfc.AllianceInfo(alliance_id=600 + i, tag=f"A{i}", name=f"N{i}", server=401, power=900 - i,
                                  players=30) for i in range(6)]
        c._snapshot_at = 0.0
        asyncio.run(c.save_server_page(401, page))
        now = time.time()
        season = now + 20 * DAY
        rid = db.create_ranking_sync(9001, "15", season, now - 25 * 3600, season - 10 * DAY, 9)
        with patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.due_rankings(MagicMock(id=9001), now=now))
        self.assertIn("is 25 h late", ch.sent[-1].kw["embed"].description)
        self.assertEqual(db.get_ranking_sync(rid)["cache_offer_id"], ch.sent[-1].id)
        n = len(ch.sent)
        with patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.due_rankings(MagicMock(id=9001), now=now + 3700))      # nicht jede Stunde neu
        self.assertEqual(len([m for m in ch.sent[n:] if "late" in m.kw["embed"].description]), 0)
        i = inter(9001)
        i.message = SimpleNamespace(id=db.get_ranking_sync(rid)["cache_offer_id"])
        i.response.defer, i.edit_original_response = AsyncMock(), AsyncMock()
        with forums(), patch.object(draft_ranking, "is_admin", return_value=True), \
                patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.rank_cache(i, rid, "use"))
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["status"], r["source"]), ("frozen", "cache"))
        self.assertEqual([e["tag"] for e in c.frozen(r)[0]][:2], ["A0", "A1"])
        self.assertTrue(c._admin.await_args.kwargs["ping"])

    def test_keep_waiting_closes_the_card(self):
        c, ch = cog(None), FakeChannel()
        from bot401 import stfc
        c._snapshot_at = 0.0
        asyncio.run(c.save_server_page(401, [stfc.AllianceInfo(alliance_id=1, tag="A0", name="x", server=401)]))
        now = time.time()
        rid = db.create_ranking_sync(9002, "15", now + 20 * DAY, now - 25 * 3600, None, 9)
        with patch.object(draft_ranking, "admin_channel", return_value=ch):
            asyncio.run(c.due_rankings(MagicMock(id=9002), now=now))
        i = inter(9002)
        i.message = SimpleNamespace(id=db.get_ranking_sync(rid)["cache_offer_id"])
        i.response.edit_message = AsyncMock()
        with patch.object(draft_ranking, "is_admin", return_value=True):
            asyncio.run(c.rank_cache(i, rid, "wait"))
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["status"], r["cache_offer_id"]), ("planned", None))
        self.assertIn("Keep waiting", i.response.edit_message.await_args.kwargs["content"])


if __name__ == "__main__":
    unittest.main()
