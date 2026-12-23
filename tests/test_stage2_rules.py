"""Stufe 2: Regelwerte lesen (2.1), Stunden je Zug aus Regel 4.3 (2.2), Gültigkeit je Season inkl. Backfill (2.4)."""
import asyncio
import datetime as dt
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, rule_values as rv, rules as rl, sheets  # noqa: E402
from bot401.cogs import rules as rules_cog  # noqa: E402

DAY = 86400
TEXT = """### 1. Governance

**1.2** The vote must begin no later than 21 days before the end of the season and remain open for 72 hours.

### 2. Eligibility

**2.3** Territory Allocation
    **Ranks 1–3:** Five (5) territories each
    **Ranks 4–6:** Four (4) territories each
    **Ranks 7–10:** Three (3) territories each
    **Ranks 11–18:** Two (2) territories each

### 3. Rotation of Qoda

**3.1** Qoda is to be rotated between the top 6 alliances.

### 4. Territory Selection

**4.2** When selecting territory, each alliance must ensure that no unclaimed territory 2* or higher is left isolated and that 3.5 is followed.

**4.3** Each alliance has up to 16 hours to post its selection publicly in territory channel.

**4.4** If an alliance fails to post its selection within the 16-hour time limit, it moves down one place.

### 5. Administrative Guidelines

**5.1** Each alliance has **16 hours** per turn (**4.3**)."""


def blocks(text=TEXT):
    return rl.parse("territory", [text])


def ts(day: str, hour: int = 12) -> float:
    return dt.datetime.strptime(day, "%Y-%m-%d").replace(hour=hour, tzinfo=dt.timezone.utc).timestamp()


class ReaderTests(unittest.TestCase):
    def test_reads_all_values_from_todays_text(self):
        values, unreadable = rv.read_all(blocks())
        self.assertEqual(unreadable, [])
        self.assertEqual(values, rv.DEFAULTS)

    def test_proposal_2_wording_and_variants(self):
        self.assertEqual(rv.read_one("min_tier", "no unclaimed territory 1* or higher is left isolated")[0], 1)
        self.assertEqual(rv.read_one("min_tier", "no unclaimed territory T3 or higher")[0], 3)
        self.assertEqual(rv.read_one("hours", "has up to sixteen hours")[0], 16)
        self.assertEqual(rv.read_one("hours", "has up to Twelve (12) hours")[0], 12)
        self.assertEqual(rv.read_one("vote_days", "no later than 14 days before the end")[0], 14)
        self.assertEqual(rv.read_one("qoda_top", "between the top eight alliances")[0], 8)
        bands = rv.read_one("bands", "**Ranks 1—3:** 5 territories\n**Ranks 4 − 6:** Four (4) territories\n"
                                     "**Rank 7:** Three (3) territories")[0]
        self.assertEqual(bands, [[1, 3, 5], [4, 6, 4], [7, 7, 3]])

    def test_unreadable_patterns(self):
        self.assertIsNone(rv.read_one("bands", "**Ranks 2–3:** Five (5) territories")[0])       # Lücke ab Rang 1
        self.assertIsNone(rv.read_one("bands", "**Ranks 1–3:** 5 territories\n**Ranks 5–6:** 4 territories")[0])
        self.assertIsNone(rv.read_one("min_tier", "no territory may be left isolated")[0])
        self.assertIsNone(rv.read_one("hours", "has up to 900 hours")[0])                       # außerhalb der Grenze
        values, unreadable = rv.read_all(blocks(TEXT.replace("up to 16 hours", "up to a day")),
                                         dict(rv.DEFAULTS, hours=20))
        self.assertEqual((values["hours"], unreadable), (20, ["hours"]))

    def test_residue_sees_other_numbers_in_a_watched_section(self):
        old = rl.find(blocks(), "1.2")["text"]
        only_value = old.replace("21 days", "14 days")
        both = only_value.replace("72 hours", "48 hours")
        self.assertEqual(rv.residue("vote_days", old), rv.residue("vote_days", only_value))
        self.assertNotEqual(rv.residue("vote_days", old), rv.residue("vote_days", both))
        bands = rl.find(blocks(), "2.3")["text"]
        self.assertEqual(rv.residue("bands", bands), rv.residue("bands", bands.replace("Five (5)", "Six (6)")))


class ValidityTests(unittest.TestCase):
    season = ts("2027-01-21", 20)

    def test_calendar_day_in_favour_of_the_vote(self):
        self.assertTrue(rv.in_time(ts("2026-12-31", 23), self.season, 21))      # genau 21 Kalendertage
        self.assertFalse(rv.in_time(ts("2027-01-01", 0), self.season, 21))

    def test_effective_per_value(self):
        base = {"version": 1, "source": "import", "created_at": ts("2026-12-01"), "values": dict(rv.DEFAULTS)}
        late = {"version": 2, "source": "vote", "created_at": ts("2027-01-10"), "vote_start": ts("2027-01-07"),
                "vote_days": 21, "values": dict(rv.DEFAULTS, min_tier=1)}
        fine = {"version": 3, "source": "vote", "created_at": ts("2027-01-11"), "vote_start": ts("2026-12-24"),
                "vote_days": 21, "values": dict(rv.DEFAULTS, min_tier=1, hours=12)}
        values, source = rv.effective([base, late, fine], self.season)
        self.assertEqual((values["min_tier"], values["hours"]), (2, 12))       # min_tier nur aus der späten Fassung
        self.assertEqual(source["hours"], 3)
        undo = {"version": 4, "source": "vote", "created_at": ts("2027-01-12"), "vote_start": ts("2026-12-25"),
                "vote_days": 21, "values": dict(rv.DEFAULTS, min_tier=2, hours=16)}
        self.assertEqual(rv.effective([base, late, fine, undo], self.season)[0]["hours"], 16)
        self.assertEqual(rv.effective([base, dict(late, apply_now_at=1.0)], self.season)[0]["min_tier"], 1)
        self.assertEqual(rv.effective([base, dict(late, verdict="season")], self.season)[0]["min_tier"], 1)
        after = dict(fine, created_at=self.season + 1)
        self.assertEqual(rv.effective([base, after], self.season)[0]["hours"], 16)   # erst nach dem Season-Start

    def test_vote_changing_rule_1_2_uses_the_old_n(self):
        base = {"version": 1, "source": "import", "created_at": 0, "values": dict(rv.DEFAULTS)}
        v2 = {"version": 2, "source": "vote", "created_at": ts("2027-01-09"), "vote_start": ts("2027-01-05"),
              "vote_days": 21, "values": dict(rv.DEFAULTS, vote_days=7)}
        self.assertEqual(rv.effective([base, v2], self.season)[0]["vote_days"], 21)


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, embed=None, allowed_mentions=None, view=None):
        self.sent.append({"content": content, "text": embed.description if embed else "", "view": view})
        return MagicMock(id=len(self.sent))


def make_rules_cog(gid):
    guild = MagicMock(id=gid)
    channel = FakeChannel()
    bot = MagicMock()
    bot.guilds = [guild]
    cog = rules_cog.RulesCog.__new__(rules_cog.RulesCog)
    cog.bot, cog._busy = bot, {}
    cog.publish = AsyncMock(return_value=(True, "ok"))
    role = MagicMock(mention="@admins")
    return cog, guild, channel, role


def run_cog(cog, channel, role, coro):
    with patch.object(rules_cog, "admin_channel", return_value=channel), \
            patch.object(rules_cog, "_role", return_value=role):
        return asyncio.run(coro)


class WatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def _vote(self, gid, start_at, proposal_title="P"):
        pid = db.create_proposal_sync(gid, "senate", 900, "AAA", proposal_title, "Body", '["Yes", "No"]', False)
        db.create_vote_sync(gid, "senate", pid, proposal_title, '["Yes", "No"]', False, start_at, start_at + 3 * DAY,
                            "[]", "", "{}")
        return pid

    def test_first_run_is_silent_then_overview_and_backfill(self):
        gid = 9701
        cog, guild, channel, role = make_rules_cog(gid)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks()), 1, "import from #territory")
        start = time.time() - 2 * DAY
        pid = self._vote(gid, start)
        new = blocks(TEXT.replace("2* or higher", "1* or higher"))
        db.add_rule_version_sync(gid, "territory", rl.dumps(new), None, f"vote #{pid}: P")
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        rows = db.rule_versions_full_sync(gid, "territory")
        self.assertEqual([r["source"] for r in rows], ["import", "vote"])
        self.assertAlmostEqual(rows[1]["vote_start"], start, places=3)
        self.assertEqual(json.loads(rows[1]["rule_values"])["min_tier"], 1)
        self.assertEqual(len(channel.sent), 1)                          # nur die Übersicht, keine Einzelmeldungen
        self.assertIn("minimum tier", channel.sent[0]["text"])
        self.assertIsNone(channel.sent[0]["content"])
        self.assertEqual(run_cog(cog, channel, role, cog.value(gid, "min_tier")), 1)   # kein Season-Start bekannt

    def test_vote_in_time_value_change_logged_without_ping(self):
        gid = 9702
        cog, guild, channel, role = make_rules_cog(gid)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks()), 1, "import from #territory")
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        season = time.time() + 30 * DAY
        db.create_ranking_sync(gid, "15", season, season - 14 * DAY, season - 10 * DAY, None)   # geplante Season
        pid = self._vote(gid, time.time() - 3 * DAY)
        run_cog(cog, channel, role, cog.new_version(guild, "territory",
                                                    blocks(TEXT.replace("2* or higher", "1* or higher")), None,
                                                    f"vote #{pid}: P"))
        last = channel.sent[-1]
        self.assertIn("1*", last["text"])
        self.assertIn("Applies to the season", last["text"])
        self.assertIsNone(last["content"])
        self.assertIsNone(last["view"])
        self.assertEqual(run_cog(cog, channel, role, cog.value(gid, "min_tier")), 1)

    def test_late_vote_applies_next_season_with_button_and_apply_now(self):
        gid = 9703
        cog, guild, channel, role = make_rules_cog(gid)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks()), 1, "import from #territory")
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        season = time.time() + 10 * DAY
        db.create_ranking_sync(gid, "15", season, season - 14 * DAY, season - 10 * DAY, None)   # geplante Season
        pid = self._vote(gid, time.time() - 3 * DAY)
        version, _ok, _t = run_cog(cog, channel, role, cog.new_version(
            guild, "territory", blocks(TEXT.replace("up to 16 hours", "up to 12 hours")), None, f"vote #{pid}: P"))
        last = channel.sent[-1]
        self.assertIn("applies from the next season", last["text"])
        self.assertEqual(last["content"], "@admins")
        self.assertIsNotNone(last["view"])
        self.assertEqual(run_cog(cog, channel, role, cog.value(gid, "hours")), 16)
        # Apply now - gesperrt, sobald die Gebietswahl dieser Season begonnen hat
        when = dt.datetime.fromtimestamp(db.rule_version_sync(gid, "territory", version)["season_start"],
                                         dt.timezone.utc).strftime("%Y%m%d%H%M")
        did = db.create_draft_sync(gid, "15", when, [(1, "AAA", 5)], None, None)
        inter = MagicMock(guild=guild, user=MagicMock(id=5, mention="@admin"), message=None)
        inter.response.send_message = AsyncMock()
        inter.response.edit_message = AsyncMock()
        with patch.object(rules_cog, "is_admin", return_value=True):
            run_cog(cog, channel, role, cog.apply_now(inter, "territory", version))
            self.assertIn("already started", inter.response.send_message.call_args.args[0])
            db.update_draft_sync(did, status="cancelled")      # R9 M1: abgebrochen nach dem Start bleibt gesperrt
            run_cog(cog, channel, role, cog.apply_now(inter, "territory", version))
            self.assertIn("already started", inter.response.send_message.call_args.args[0])
            with db._conn() as conn:                            # abgebrochen, bevor es Plätze gab: frei
                conn.execute("DELETE FROM draft_slots WHERE draft_id = ?", (did,))
            run_cog(cog, channel, role, cog.apply_now(inter, "territory", version))
        inter.response.edit_message.assert_awaited()
        self.assertEqual(run_cog(cog, channel, role, cog.value(gid, "hours")), 12)

    def test_other_changes_ping_after_votes_and_inform_after_edits(self):
        gid = 9704
        cog, guild, channel, role = make_rules_cog(gid)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks()), 1, "import from #territory")
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        pid = self._vote(gid, time.time() - 3 * DAY)
        text = TEXT.replace("72 hours", "48 hours").replace("16-hour", "12-hour")
        run_cog(cog, channel, role, cog.new_version(guild, "territory", blocks(text), None, f"vote #{pid}: P"))
        last = channel.sent[-1]
        self.assertIn("Rule 1.2, 4.4", last["text"])
        self.assertIn("check whether the bot needs an update", last["text"])
        self.assertEqual(last["content"], "@admins")
        text = text.replace("territory channel.", "the territory channel.")
        run_cog(cog, channel, role, cog.new_version(guild, "territory", blocks(text), 5, "edit 4.3: wording"))
        last = channel.sent[-1]
        self.assertIn("info only", last["text"])
        self.assertIsNone(last["content"])
        count = len(channel.sent)
        text = text.replace("**16 hours** per turn", "**12 hours** per turn")          # Admin-Kapitel: nichts
        run_cog(cog, channel, role, cog.new_version(guild, "territory", blocks(text), 5, "edit 5.1: x"))
        self.assertEqual(len(channel.sent), count)

    def test_unreadable_value_keeps_old_and_pings(self):
        gid = 9705
        cog, guild, channel, role = make_rules_cog(gid)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks()), 1, "import from #territory")
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        pid = self._vote(gid, time.time() - 3 * DAY)
        run_cog(cog, channel, role, cog.new_version(guild, "territory",
                                                    blocks(TEXT.replace("up to 16 hours", "up to one day")), None,
                                                    f"vote #{pid}: P"))
        last = channel.sent[-1]
        self.assertIn("could not read", last["text"])
        self.assertEqual(last["content"], "@admins")
        self.assertEqual(run_cog(cog, channel, role, cog.value(gid, "hours")), 16)

    def test_restart_reconciles_versions_of_old_code(self):
        gid = 9706
        cog, guild, channel, role = make_rules_cog(gid)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks()), 1, "import from #territory")
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        pid = self._vote(gid, time.time() - 3 * DAY)
        db.add_rule_version_sync(gid, "territory", rl.dumps(blocks(TEXT.replace("2* or", "1* or"))), None,
                                 f"vote #{pid}: P")                      # alter Code: ohne Auswertung
        run_cog(cog, channel, role, cog.watch(guild, "territory"))
        self.assertIn("1*", channel.sent[-1]["text"])
        self.assertEqual(db.rule_versions_full_sync(gid, "territory")[-1]["checked"], 1)


class HoursTests(unittest.TestCase):
    def test_sheet_row_retired_silently(self):
        rows = sheets.config_template()
        self.assertNotIn("Territory draft: hours per turn", [r[4] for r in rows])
        rows.append(["", "", "", "", "Territory draft: hours per turn", "20"])
        _types, settings, errors = sheets.parse_config(rows)
        self.assertEqual(errors, [])
        self.assertNotIn("draft_hours", settings)

    def test_draft_hours_follow_rule_4_3_and_reminder_warning_once(self):
        from _draftcog import make_cog
        db.init()
        c = make_cog(_admin=AsyncMock())
        sheet = MagicMock(settings={"draft_remind_hours": 12})
        c.bot = MagicMock()
        rc = MagicMock(value=AsyncMock(return_value=10))
        c.bot.get_cog = MagicMock(side_effect=lambda name: {"SheetCog": sheet, "RulesCog": rc}.get(name))
        self.assertEqual(c.hours(), 16)
        guild = MagicMock(id=9710)
        asyncio.run(c.refresh_rule_values(guild))
        self.assertEqual(c.hours(), 10)
        self.assertIsNone(asyncio.run(c.check_remind(guild, 1)))
        self.assertIsNone(asyncio.run(c.check_remind(guild, 1)))
        self.assertEqual(c._admin.await_count, 1)
        sheet.settings["draft_remind_hours"] = 8
        self.assertIsNotNone(asyncio.run(c.check_remind(guild, 2)))


if __name__ == "__main__":
    unittest.main()
