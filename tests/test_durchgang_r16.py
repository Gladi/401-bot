"""Nutzer-Entscheidungen aus dem Durchgang nach Runde 16: Rangliste beim Einfrieren öffentlich (P1), Start wartet bei
nicht lesbarer Qoda History auf die Hand-Bestätigung (P2), ohne Zweitprüfung erst ab 90 % streichen (P3), Vorschau-Start
trotz Kürzel-Konflikt mit zweitem Klick (A7)."""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from test_draft_ranking_schedule import cog, inter, live  # noqa: E402
from test_review9_fixes import frozen_ranking  # noqa: E402
from test_walkthrough_1224 import Base, dup_live  # noqa: E402
from bot401 import db  # noqa: E402
from bot401.cogs import draft as draft_mod, draft_ranking  # noqa: E402

DAY = 86400


def logs(c):
    return [x.args[1] for x in c._admin.await_args_list]


def freeze(c, gid, force=False):
    c.post_qoda_card = AsyncMock()
    c.post = AsyncMock(return_value=MagicMock(id=1))
    c.reset_channels = AsyncMock(return_value=[])
    c._shot = patch.object(draft_ranking.snapshot, "take", AsyncMock(return_value=(None, "test")))
    c._shot.start()
    rid = db.create_ranking_sync(gid, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
    with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}):
        asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), "auto", force=force))
    c._shot.stop()
    return rid


class PublicRankingTests(Base):
    """P1: beim Einfrieren die Rangliste auch im Territory-Kanal (Sheet „Territory Draft“ wie bisher)."""

    def test_freeze_posts_the_ranking(self):
        c = cog(live())
        freeze(c, 28201)
        c.post.assert_awaited_once()
        build = c.post.await_args.args[1]
        _content, embed = build("en")
        self.assertEqual(embed.title, "📋 Ranking - Season 15")
        self.assertIn(" 1    –  A0   Alliance 0", embed.description)
        self.assertIn("Proposal: Alliance A", embed.fields[0].value)
        self.assertIn("The territory selection starts <t:", embed.fields[1].value)
        self.assertEqual(build("de")[1].title, "📋 Ranking – Saison 15")
        c.bot.get_cog("SheetCog").client.replace.assert_awaited()            # Sheet bekommt sie weiter

    def test_no_post_on_a_forced_freeze(self):
        c = cog(live())
        freeze(c, 28203, force=True)
        c.post.assert_not_awaited()
        c.post_qoda_card.assert_not_awaited()

    def test_post_error_does_not_stop_the_freeze(self):
        c = cog(live())
        c.post_qoda_card = AsyncMock()
        c.post = AsyncMock(side_effect=RuntimeError("Forbidden"))
        rid = db.create_ranking_sync(28202, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}):
            fresh = asyncio.run(c.freeze_season(MagicMock(id=28202), db.get_ranking_sync(rid), "auto"))
        self.assertEqual(fresh["status"], "frozen")


class UnreadableHistoryStartTests(Base):
    """P2: Vorschlag ohne lesbare Qoda History - der Start wartet auf die Karte „Change Qoda“ (Frist), ist die History
    beim Start wieder lesbar, gilt ein neuer Vorschlag."""

    def setup(self, gid):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        db.update_ranking_sync(rid, qoda_unchecked=1, qoda_hand=0)
        did = db.create_draft_sync(gid, "15", "202701212000", [], begin_at=time.time() - 60, ranking_id=rid)
        c.kickoff, c.reset_channels = AsyncMock(), AsyncMock(return_value=[])
        c.load_map = AsyncMock(return_value=MagicMock())
        c.post_registered_card = AsyncMock(return_value=True)

        async def posted(guild, ranking, hint="", reason=""):
            db.update_ranking_sync(ranking["id"], card_message_id=4242)
        c.post_qoda_card = AsyncMock(side_effect=posted)
        return c, rid, did

    def test_freeze_marks_the_proposal(self):
        c = cog(live())
        c.bot.get_cog("SheetCog").client.values = AsyncMock(side_effect=RuntimeError("sheets down"))
        rid = freeze(c, 28301)
        self.assertEqual(db.get_ranking_sync(rid)["qoda_unchecked"], 1)
        c2 = cog(live())
        rid2 = freeze(c2, 28302)
        self.assertEqual(db.get_ranking_sync(rid2)["qoda_unchecked"], 0)

    def test_start_waits_for_the_card_then_the_proposal_applies(self):
        c, rid, did = self.setup(28303)
        c.bot.get_cog("SheetCog").client.values = AsyncMock(side_effect=RuntimeError("sheets down"))
        g = MagicMock(id=28303)
        asyncio.run(c.launch(g, db.get_draft_sync(did)))
        c.kickoff.assert_not_awaited()
        r, d = db.get_ranking_sync(rid), db.get_draft_sync(did)
        self.assertEqual(r["qoda_unchecked"], 0)
        self.assertIsNotNone(r["qoda_wait_until"])
        self.assertEqual((d["status"], d["begin_at"]), ("scheduled", r["qoda_wait_until"]))
        self.assertIn("the start waits for this card", c.post_qoda_card.await_args.kwargs["hint"])
        self.assertTrue(any("still cannot be read" in x for x in logs(c)))
        self.assertTrue(any("the start waits for the card **Change Qoda**" in x.args[1] and x.kwargs.get("ping")
                            for x in c._admin.await_args_list))
        db.update_ranking_sync(rid, qoda_wait_until=time.time() - 1)         # Frist vorbei, keine Antwort
        asyncio.run(c.launch(g, db.get_draft_sync(did)))
        c.kickoff.assert_awaited_once()
        self.assertTrue(any("no answer on the card **Change Qoda**" in x for x in logs(c)))

    def test_readable_again_at_the_start_gives_a_new_proposal(self):
        c, rid, did = self.setup(28304)
        db.update_ranking_sync(rid, card_message_id=99)
        asyncio.run(c.launch(MagicMock(id=28304), db.get_draft_sync(did)))
        c.kickoff.assert_awaited_once()
        self.assertEqual(db.get_ranking_sync(rid)["qoda_unchecked"], 0)
        self.assertTrue(any("can be read again" in x for x in logs(c)))
        self.assertEqual(c.post_qoda_card.await_args.kwargs.get("reason"), "rank_card_superseded")

    def test_choice_on_the_card_clears_the_mark(self):
        c, rid, _did = self.setup(28306)
        db.update_ranking_sync(rid, card_message_id=777)
        i = inter(28306)
        i.message = SimpleNamespace(id=777)
        i.response.send_message, i.response.edit_message = AsyncMock(), AsyncMock()
        with patch.object(draft_ranking, "is_admin", return_value=True):
            asyncio.run(c.rank_qoda_submit(i, rid, "A3", "A2"))
        r = db.get_ranking_sync(rid)
        self.assertEqual((r["qoda_hand"], r["qoda_unchecked"]), (1, 0))

    def test_hand_choice_needs_no_wait(self):
        c, rid, did = self.setup(28305)
        db.update_ranking_sync(rid, qoda_hand=1)
        c.bot.get_cog("SheetCog").client.values = AsyncMock(side_effect=RuntimeError("sheets down"))
        asyncio.run(c.launch(MagicMock(id=28305), db.get_draft_sync(did)))
        c.kickoff.assert_awaited_once()
        self.assertFalse(any("still cannot be read" in x for x in logs(c)))


def page(n_seen, total=10):
    return {f"A{i}": SimpleNamespace(alliance_id=600 + i, tag=f"A{i}", name=f"A{i}", power=1000 - i, players=30)
            for i in range(total) if i < n_seen}


class StrictPageTests(Base):
    """P3: ohne zweite Beobachtung (ungeprüfter Start, gespeicherter Stand) erst ab 90 % gefundenen IDs streichen."""

    ENTRIES = [(f"A{i}", 600 + i) for i in range(10)]

    def check(self, n_seen, strict):
        c = cog(page(n_seen))
        report = {}
        slots, dropped, _ren, _init = asyncio.run(c.check_ranking_live(self.ENTRIES, found=page(n_seen),
                                                                       strict=strict, report=report))
        return [tag for _r, tag, _n in slots], dropped, report

    def test_under_90_percent_nobody_is_left_out(self):
        tags, dropped, report = self.check(8, strict=True)
        self.assertEqual(dropped, [])
        self.assertIn("A9", tags)
        self.assertEqual(report["partial"], (8, 10, ["A8", "A9"]))

    def test_90_percent_or_more_strikes_as_before(self):
        tags, dropped, report = self.check(9, strict=True)
        self.assertEqual(dropped, ["A9"])
        self.assertNotIn("partial", report)

    def test_checked_start_keeps_the_old_rule(self):
        _tags, dropped, report = self.check(8, strict=False)
        self.assertEqual(dropped, ["A8", "A9"])
        self.assertNotIn("partial", report)

    def test_text(self):
        text = draft_mod.DraftCog.partial_text("15", (8, 10, ["A8", "A9"]))
        self.assertIn("showed only 8 of 10 alliances", text)
        self.assertIn("Not found: [A8], [A9]", text)


@patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)   # Y7b/X19: Umbenennungen nur gemeldet
class PreviewSecondClickTests(Base):
    """A7: Start aus der Vorschau trotz Kürzel-Konflikt - erst „Start anyway“, dann „Yes, start anyway“."""

    def view(self, gid, alliances):
        c = cog(live())
        rid = frozen_ranking(gid, c)
        c.bot.get_cog("RenameCog").pro.alliances = AsyncMock(return_value=alliances)
        plan = asyncio.run(c.start_plan_from(MagicMock(id=gid), db.get_ranking_sync(rid)))
        plan.update(begin_at=None, early=False, season="15", when="202701212000", ranking_id=rid,
                    rule_day=time.time())
        c.begin = AsyncMock()

        async def build():
            return draft_mod.StartView(c, 9, plan)
        return c, asyncio.run(build())

    def click(self, view):
        i = inter(1)
        i.response.edit_message = AsyncMock()
        asyncio.run(view.go.callback(i))
        return i

    def test_conflict_needs_two_clicks(self):
        c, view = self.view(28401, dup_live())
        self.assertTrue(view.plan.get("conflicts"))
        first = self.click(view)
        c.begin.assert_not_awaited()
        self.assertEqual(view.go.label, "Yes, start anyway")
        self.assertIs(first.response.edit_message.await_args.kwargs["view"], view)
        self.assertIn("Really start despite the tag conflict", first.followup.send.await_args.args[0])
        second = self.click(view)
        c.begin.assert_awaited_once()
        self.assertIsNone(second.response.edit_message.await_args.kwargs["view"])

    def test_without_conflict_one_click(self):
        c, view = self.view(28402, live())
        self.click(view)
        c.begin.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
