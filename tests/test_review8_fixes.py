"""Review Runde 8 (Testversion): Sperre nach Season-Tag statt Uhrzeit, doppelte Gebiete im Link, abgebrochene
Abstimmungen und Regel 1.2, Erstlauf mit „ab nächster Season“, Leser-Randfälle, Hinweise vor der Rangliste,
veraltete Season-Schätzung, vote_days = 0."""
import asyncio
import time
import unittest
from unittest.mock import MagicMock

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from bot401 import db, rule_values as rv, rules as rl  # noqa: E402
from test_stage2_rules import DAY, TEXT, blocks, make_rules_cog, run_cog  # noqa: E402


class LockByDayTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_started_draft_is_found_whatever_the_hour_and_nearby_day(self):
        when = time.strftime("%Y%m%d", time.gmtime(time.time() + 10 * DAY)) + "2000"
        db.create_draft_sync(8801, "15", when, [(1, "AAA", 5)])                 # läuft, 20:00 UTC
        est = time.time() + 10 * DAY
        est_13h = est - (est % DAY) + 13 * 3600                               # Schätzung 13:00 UTC am selben Tag
        self.assertTrue(db.draft_started_for_sync(8801, est_13h, ("running",)))
        self.assertTrue(db.draft_started_for_sync(8801, est_13h + 2 * DAY, ("running",)))   # Nachbartag
        self.assertFalse(db.draft_started_for_sync(8801, est_13h + 30 * DAY, ("running",)))
        self.assertFalse(db.draft_started_for_sync(8801, est_13h, ("done",)))


class DuplicateLinkTests(unittest.TestCase):
    def test_same_territory_five_times_counts_once(self):
        from test_territory import I, M
        c = make_cog(map=M)
        url = M.encode_link([("ALP", 0, [I["C"]] * 5)])
        self.assertEqual(M.decode_link(url)["ALP"], [I["C"]])
        picks, problems = c.parse(url, "ALP", set())
        self.assertEqual((picks, problems), ([I["C"]], []))


class CancelledVoteTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_cancelled_run_does_not_count_as_the_vote_start(self):
        gid = 8802
        pid = db.create_proposal_sync(gid, "senate", 900, "AAA", "P", "Body", '["Yes", "No"]', False)
        early = time.time() - 40 * DAY
        v1 = db.create_vote_sync(gid, "senate", pid, "P", '["Yes", "No"]', False, early, early + 3 * DAY, "[]", "", "{}")
        db.finish_vote_sync(v1, "cancelled", "")
        late = time.time() - 10 * DAY
        v2 = db.create_vote_sync(gid, "senate", pid, "P", '["Yes", "No"]', False, late, late + 3 * DAY, "[]", "", "{}")
        self.assertEqual(db.proposal_vote_start_sync(gid, pid), (v2, late))


class FirstRunLateTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_first_run_posts_apply_now_for_a_late_version_without_ping(self):
        gid = 8803
        cog, guild, channel, role = make_rules_cog(gid)
        season = time.time() + 10 * DAY
        db.create_ranking_sync(gid, "15", season, season - 14 * DAY, season - 10 * DAY, None)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks()), 1, "import from #territory")
        pid = db.create_proposal_sync(gid, "senate", 900, "AAA", "P", "Body", '["Yes", "No"]', False)
        start = time.time() - 3 * DAY
        db.create_vote_sync(gid, "senate", pid, "P", '["Yes", "No"]', False, start, start + 3 * DAY, "[]", "", "{}")
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks(TEXT.replace("up to 16 hours", "up to 12 hours"))),
                                 None, f"vote #{pid}: P")
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        self.assertEqual(len(channel.sent), 2)                                 # Übersicht + eine Meldung mit Knopf
        late = channel.sent[1]
        self.assertIn("found on the first check", late["text"])
        self.assertIn("applies from the next season", late["text"])
        self.assertIsNotNone(late["view"])
        self.assertIsNone(late["content"])


class ReaderEdgeTests(unittest.TestCase):
    def test_decimals_compound_words_and_unmarked_tiers_are_unreadable(self):
        for name, text in (("hours", "up to 1.5 hours"), ("hours", "twenty four hours"),
                           ("hours", "twenty-four hours"), ("min_tier", "2* and 3* ... 3.5 or more")):
            self.assertIsNone(rv.read_one(name, text)[0], text)
        self.assertEqual(rv.read_one("min_tier", "Rule 3.5 or higher-ranked alliances ... 2* or higher")[0], 2)
        self.assertEqual(rv.read_one("min_tier", "tier 2 or above")[0], 2)
        self.assertEqual(rv.read_one("hours", "Sixteen (16) hours")[0], 16)

    def test_zero_vote_days_is_kept(self):
        v = {"version": 2, "source": "vote", "created_at": 10.0, "vote_start": 5.0, "vote_days": 0}
        self.assertTrue(rv.is_valid(v, 5.0 + DAY))


class PreviewOrderTests(unittest.TestCase):
    def test_dropped_and_renamed_come_before_the_list(self):
        c = make_cog(map=MagicMock(season="13.1"))
        plan = {"slots": [(r, f"T{r:02d}", 2) for r in range(1, 19)], "begin_at": None, "early": False,
                "season": "15", "season_at": time.time(), "a": "T01", "b": "T02", "rule_day": time.time(),
                "dropped": ["GONE"], "renamed": [("OLD", "NEW")]}
        text = c.preview_text(plan)
        self.assertLess(text.index("GONE"), text.index("T01"))
        self.assertLess(text.index("[OLD]→[NEW]"), text.index("T18"))


class StaleEstimateTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_failed_draft_of_a_past_season_counts_forward(self):
        gid = 8804
        cog, _guild, _channel, _role = make_rules_cog(gid)
        old = time.time() - 30 * DAY
        when = time.strftime("%Y%m%d%H%M", time.gmtime(old))
        did = db.create_draft_sync(gid, "14", when, [(1, "AAA", 5)])
        db.update_draft_sync(did, status="failed")
        est = asyncio.run(cog.season_estimate(gid))
        self.assertGreater(est, time.time())


class OpusR8Tests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_season_verdict_only_for_the_judged_season(self):
        v = {"version": 2, "source": "vote", "created_at": 100.0, "vote_start": 90.0, "vote_days": 21,
             "verdict": "season", "season_start": 400 * DAY}
        self.assertTrue(rv.is_valid(v, 400 * DAY + 3600))
        self.assertFalse(rv.is_valid(v, 10 * DAY))                       # ganz andere Season: neu prüfen

    def test_cancelled_draft_is_no_season_source(self):
        gid = 8810
        db.update_draft_sync(db.create_draft_sync(gid, "14", "203001012000", [(1, "AAA", 5)]), status="cancelled")
        self.assertEqual(db.season_dates_sync(gid), (None, None))

    def test_new_alliance_with_the_old_tag_of_a_renamed_one_is_not_listed_twice(self):
        db.upsert_alliance_identities_sync([(98001, "R8AB", "Old")])
        db.upsert_alliance_identities_sync([(98001, "R8XY", "Old renamed")])
        time.sleep(0.01)
        db.upsert_alliance_identities_sync([(98002, "R8AB", "Newcomer")])
        applied = db.applied_tags_sync()
        self.assertEqual((applied[98001], applied[98002]), ("R8AB", "#98002:R8AB"))
        self.assertEqual(db.alliance_id_map_sync(applied=True)["R8AB"], 98001)

    def test_reader_conflicting_hits_and_short_bands(self):
        self.assertIsNone(rv.read_one("hours", "Within 2 hours of being pinged and up to 16 hours in total")[0])
        self.assertEqual(rv.read_one("hours", "16 hours ... the 16 hours limit")[0], 16)
        text = ("**Ranks 1–3:** Five (5) territories\n**Ranks 4–6:** 4 territories\n**Ranks 7–10:** 3 territories\n"
                "**Ranks 11 and below:** Two (2) territories each")
        values, unreadable = rv.read_all([{"key": "2.3", "text": text}])
        self.assertIn("bands", unreadable)
        self.assertEqual(values["bands"], rv.DEFAULTS["bands"])


class ReminderChannelTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_reminder_is_deleted_in_the_channel_it_was_posted_in(self):
        from bot401.cogs import votes
        from test_stage1_package6 import _admin_vote
        from test_votes_hardening import FakeVoteChannel, make_votes_cog
        gid = 8811
        old, new = FakeVoteChannel(88111), FakeVoteChannel(88112)
        guild = MagicMock(id=gid)
        guild.get_channel_or_thread = MagicMock(side_effect=lambda cid: {old.id: old, new.id: new}.get(cid))
        c = make_votes_cog(guild)
        c.vote_channel = MagicMock(return_value=new)                    # Abstimmungskanal inzwischen gewechselt
        vid = _admin_vote(gid, old, time.time() - 60)
        old.messages[31] = {"alive": True}
        db.update_vote_sync(vid, reminder_ids=f"[[{old.id}, 31]]")
        self.assertEqual(votes.reminder_ids(db.get_vote_sync(vid)), [31])
        self.assertTrue(asyncio.run(c.delete_reminders(guild, db.get_vote_sync(vid), {})))
        self.assertFalse(old.messages[31]["alive"])


class ShortListTests(unittest.TestCase):
    def test_long_lists_are_cut_inside_the_line(self):
        from bot401.cogs import draft
        text = draft.short_list([f"[T{i}]" for i in range(100)])
        self.assertTrue(text.endswith("… and 70 more"))
        self.assertIn("[T29]", text)


if __name__ == "__main__":
    unittest.main()
