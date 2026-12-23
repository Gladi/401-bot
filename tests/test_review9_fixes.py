"""Review-Runde 9: Hand-Qoda (leer / einseitig), eingefrorene Zugstunden, Warten auf stfc.pro beim Start, Abschluss alter
Ranking-Datensätze, Abbruch nur bei unverändertem Status, Qoda-Formular nur für die geklickte Karte, frühes
/draft ranking nur mit Rückfrage, Season-Name im Formular gekürzt."""
import asyncio
import datetime as dt
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import DAY, cog, forums, inter, live  # noqa: E402
from bot401 import db, ranking as rk  # noqa: E402
from bot401.cogs import draft  # noqa: E402
from bot401.texts import T  # noqa: E402


def frozen_ranking(gid, c, season_in=10 * DAY):
    season = time.time() + season_in
    rid = db.create_ranking_sync(gid, "15", season, time.time() - DAY, time.time() - 60, 9)
    with forums():
        asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), "auto"))
    c._admin.reset_mock()
    return rid


class HandQodaTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_empty_hand_choice_means_no_qoda_phase(self):
        c = cog(live())
        rid = frozen_ranking(9101, c)
        db.update_ranking_sync(rid, qoda_a_id=None, qoda_b_id=None, qoda_hand=1)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=9101), db.get_ranking_sync(rid)))
        self.assertEqual((plan["a"], plan["b"]), (None, None))

    def test_one_sided_hand_choice_keeps_one_holder(self):
        c = cog(live())
        rid = frozen_ranking(9102, c)
        db.update_ranking_sync(rid, qoda_a_id=602, qoda_b_id=None, qoda_hand=1)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=9102), db.get_ranking_sync(rid)))
        self.assertEqual((plan["a"], plan["b"]), ("A2", None))

    def test_full_hand_pair_keeps_the_entered_order(self):
        c = cog(live())
        rid = frozen_ranking(9103, c)
        db.update_ranking_sync(rid, qoda_a_id=603, qoda_b_id=601, qoda_hand=1)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=9103), db.get_ranking_sync(rid)))
        self.assertEqual((plan["a"], plan["b"]), ("A3", "A1"))

    def test_refreeze_keeps_an_empty_hand_choice(self):
        c = cog(live())
        rid = frozen_ranking(9104, c)
        db.update_ranking_sync(rid, qoda_a_id=None, qoda_b_id=None, qoda_hand=1)
        with forums():
            fresh = asyncio.run(c.freeze_season(MagicMock(id=9104), db.get_ranking_sync(rid), "manual"))
        self.assertEqual((fresh["qoda_a_id"], fresh["qoda_b_id"], fresh["qoda_hand"]), (None, None, 1))


class FrozenHoursTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_turn_hours_come_from_the_frozen_ranking(self):
        c = cog(live())
        rid = frozen_ranking(9201, c)
        values = json.loads(db.get_ranking_sync(rid)["rule_values"])
        values["hours"] = 7
        db.update_ranking_sync(rid, rule_values=json.dumps(values))
        did = db.create_draft_sync(9201, "15", "202701212000", [], begin_at=time.time() + 600, ranking_id=rid)
        self.assertEqual(asyncio.run(c.turn_hours(db.get_draft_sync(did))), 7)

    def test_turn_hours_without_ranking_use_the_rule_value(self):
        c = cog(live())
        did = db.create_draft_sync(9202, "15", "202701212000", [], begin_at=time.time() + 600)
        self.assertEqual(asyncio.run(c.turn_hours(db.get_draft_sync(did))), c.hours())


class StfcWaitTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def at_utc(self, hour, minute=0):
        day = dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=1)
        return dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.timezone.utc).timestamp()

    def test_unreachable_start_waits_30_minutes_and_pings_only_once(self):
        c = cog(None)                                   # stfc.pro antwortet nicht
        start = self.at_utc(12)
        did = db.create_draft_sync(9301, "15", "202701212000", [], begin_at=start)
        self.assertTrue(asyncio.run(c.wait_for_stfc(MagicMock(id=9301), db.get_draft_sync(did), now=start)))
        d = db.get_draft_sync(did)
        self.assertAlmostEqual(d["begin_at"], start + draft.STFC_RETRY, delta=1)
        self.assertEqual(d["wait_until"], self.at_utc(18))                   # Grenze fest gespeichert (Z25)
        self.assertTrue(c._admin.await_args.kwargs["ping"])
        c._admin.reset_mock()
        asyncio.run(c.wait_for_stfc(MagicMock(id=9301), d, now=start + draft.STFC_RETRY))
        c._admin.assert_not_awaited()                                          # weitere Versuche still
        self.assertEqual(db.get_draft_sync(did)["status"], "scheduled")

    def test_after_the_cutoff_the_admins_get_a_card(self):
        c = cog(None)
        c.post_registered_card = AsyncMock()
        start = self.at_utc(12)
        did = db.create_draft_sync(9302, "15", "202701212000", [], begin_at=start)
        asyncio.run(c.wait_for_stfc(MagicMock(id=9302), db.get_draft_sync(did), now=start))
        late = self.at_utc(17, 45)
        self.assertTrue(asyncio.run(c.wait_for_stfc(MagicMock(id=9302), db.get_draft_sync(did), now=late)))
        self.assertIsNone(db.get_draft_sync(did)["begin_at"])
        self.assertEqual(len(db.open_cards_sync(9302, did, "start_unchecked")), 1)
        c.post_registered_card.assert_awaited_once()

    def test_a_late_start_still_gets_six_hours_of_tries(self):
        c = cog(None)
        start = self.at_utc(19)                         # Start durch Ranking-Verzug nach 18:00 (Review R10 N1)
        did = db.create_draft_sync(9304, "15", "202701212000", [], begin_at=start)
        asyncio.run(c.wait_for_stfc(MagicMock(id=9304), db.get_draft_sync(did), now=start))
        d = db.get_draft_sync(did)
        self.assertEqual(d["wait_until"], start + draft.WAIT_MIN_WINDOW)
        self.assertEqual(db.open_cards_sync(9304, did, "start_unchecked"), [])

    def test_wait_keeps_checking_silently_until_the_next_cutoff(self):
        c = cog(None)
        c.post_registered_card = AsyncMock()
        start = self.at_utc(12)
        did = db.create_draft_sync(9305, "15", "202701212000", [], begin_at=start)
        asyncio.run(c.wait_for_stfc(MagicMock(id=9305), db.get_draft_sync(did), now=start))
        asyncio.run(c.wait_for_stfc(MagicMock(id=9305), db.get_draft_sync(did), now=self.at_utc(18)))
        card = db.open_cards_sync(9305, did, "start_unchecked")[0]
        i = MagicMock(guild_id=9305, guild=MagicMock(id=9305), user=MagicMock(id=9, mention="<@9>"))
        i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
        with patch.object(draft, "is_admin", return_value=True):
            asyncio.run(c.unchecked_click(i, card["id"], "wait"))
        d = db.get_draft_sync(did)
        self.assertGreater(d["wait_until"], time.time() + draft.STFC_RETRY)   # nächste 18:00-Grenze
        self.assertEqual(db.open_cards_sync(9305, did, "start_unchecked"), [])
        c.post_registered_card.reset_mock()
        asyncio.run(c.wait_for_stfc(MagicMock(id=9305), d, now=time.time() + draft.STFC_RETRY))
        c.post_registered_card.assert_not_awaited()                            # keine neue Karte alle 30 Min

    def test_status_and_start_work_while_the_card_is_open(self):
        c = cog(None)
        did = db.create_draft_sync(9306, "15", "202701212000", [], begin_at=time.time() + 60)
        db.update_draft_sync(did, begin_at=None)
        text = draft.DraftCog.busy_text(db.get_draft_sync(did))
        self.assertEqual(text, T["draft_is_waiting"].format(season="15"))

    def test_reachable_stfc_starts_normally(self):
        c = cog(live())
        did = db.create_draft_sync(9303, "15", "202701212000", [], begin_at=time.time())
        self.assertFalse(asyncio.run(c.wait_for_stfc(MagicMock(id=9303), db.get_draft_sync(did))))


class PastRankingTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_rankings_close_a_day_after_the_season_start(self):
        now = time.time()
        old_frozen = db.create_ranking_sync(9401, "13", now - 3 * DAY, now - 17 * DAY, None, 9)
        db.freeze_ranking_sync(old_frozen, None, source="auto", entries="[]")
        old_planned = db.create_ranking_sync(9401, "14", now - 2 * DAY, now - 16 * DAY, None, 9)
        fresh = db.create_ranking_sync(9401, "15", now - 3600, now - 14 * DAY, None, 9)   # Start erst vor 1 h
        self.assertEqual(db.close_past_rankings_sync(9401, now), 2)
        self.assertEqual(db.get_ranking_sync(old_frozen)["status"], "used")
        self.assertEqual(db.get_ranking_sync(old_planned)["status"], "expired")
        self.assertEqual(db.get_ranking_sync(fresh)["status"], "planned")
        self.assertEqual([r["id"] for r in db.open_rankings_sync(9401)], [fresh])


class CancelRaceTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_cancel_does_nothing_when_the_state_changed_meanwhile(self):
        c = cog(live())
        c.lock = asyncio.Lock()
        c.launching = set()
        did = db.create_draft_sync(9501, "15", "202701212000", [], begin_at=time.time() + 600)
        i = inter(9501)
        i.response.send_message = AsyncMock()
        stale = db.get_draft_sync(did)
        db.update_draft_sync(did, status="launching")         # Takt startet gerade
        c._current = AsyncMock(return_value=stale)
        c.close_all_cards = AsyncMock()
        asyncio.run(draft.DraftCog.cancel.callback(c, i))
        self.assertEqual(db.get_draft_sync(did)["status"], "launching")
        self.assertEqual(i.response.send_message.await_args.args[0], T["draft_cancel_raced"])
        c.close_all_cards.assert_not_awaited()


class QodaFormCardTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_form_from_a_replaced_card_does_not_write(self):
        c = cog(live())
        rid = frozen_ranking(9601, c)
        db.update_ranking_sync(rid, card_message_id=5002)              # neue Karte nach Neu-Einfrieren
        i = MagicMock(guild_id=9601, guild=MagicMock(id=9601), user=MagicMock(id=9, mention="<@9>"),
                      message=SimpleNamespace(id=5001))               # Formular von der alten Karte
        i.response.send_message = AsyncMock()
        before = db.get_ranking_sync(rid)
        with patch.object(draft_ranking_mod(), "is_admin", return_value=True):
            asyncio.run(c.rank_qoda_submit(i, rid, "A3", "A1"))
        self.assertEqual(i.response.send_message.await_args.args[0], T["rank_card_closed"])
        after = db.get_ranking_sync(rid)
        self.assertEqual((after["qoda_a_id"], after["qoda_b_id"]), (before["qoda_a_id"], before["qoda_b_id"]))


def draft_ranking_mod():
    from bot401.cogs import draft_ranking
    return draft_ranking


class EarlyRankingTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_ranking_before_its_date_asks_first(self):
        c = cog(live())
        season = time.time() + 20 * DAY
        rid = db.create_ranking_sync(9701, "15", season, season - 14 * DAY, season - 10 * DAY, 9)
        c._season_target = AsyncMock(return_value=(db.get_ranking_sync(rid), None))
        i = inter(9701)
        asyncio.run(draft.DraftCog.ranking.callback(c, i, "", ""))
        self.assertIsInstance(i.followup.send.await_args.kwargs["view"], draft.EarlyRankingView)
        self.assertEqual(db.get_ranking_sync(rid)["status"], "planned")           # noch nichts eingefroren
        with forums():
            asyncio.run(c.freeze_now(inter(9701), db.get_ranking_sync(rid), early=True))
        self.assertEqual(db.get_ranking_sync(rid)["status"], "frozen")
        self.assertIn("took the ranking of season 15 early",
                      " ".join(call.args[1] for call in c._admin.await_args_list))


class SeasonNameModalTests(unittest.TestCase):
    def test_long_season_names_are_cut_to_the_field_length(self):
        async def build():
            return draft.SeasonNameModal(SimpleNamespace(plan={"season": "S" * 30}))
        modal = asyncio.run(build())
        self.assertEqual(modal.season.default, "S" * 20)


class StartQodaFormTests(unittest.TestCase):
    def test_start_form_only_accepts_the_top_n_like_the_card(self):
        plan = {"a": "A0", "b": "A1", "qoda_top": 3,
                "slots": [(r + 1, f"A{r}", 5) for r in range(8)]}
        view = SimpleNamespace(plan=plan)

        async def submit(a, b):
            modal = draft.QodaModal(view)
            modal.a._value, modal.b._value = a, b
            i = MagicMock()
            i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
            await modal.on_submit(i)
            return i
        i = asyncio.run(submit("A5", "A1"))
        self.assertEqual(i.response.send_message.await_args.args[0], T["rank_qoda_not_top"].format(tag="A5", top=3))
        self.assertEqual(plan["a"], "A0")


if __name__ == "__main__":
    unittest.main()
