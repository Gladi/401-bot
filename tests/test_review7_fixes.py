"""Korrekturen aus Review R7: Msg kopier-/pickle-bar, lokalisierter Namensvorschlag, Flush-Prüfung einer Fusion mit
denselben Kriterien wie „wieder da“."""
import asyncio
import copy
import json
import pickle
import unittest
from types import SimpleNamespace
import unittest.mock
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import territory as tt  # noqa: E402
from bot401.texts import T  # noqa: E402
from _draftcog import make_cog  # noqa: E402


class MsgTests(unittest.TestCase):
    def test_msg_survives_copy_and_pickle(self):
        m = tt.Msg("terr_count_range", count=5, n=6)
        for x in (pickle.loads(pickle.dumps(m)), copy.copy(m), copy.deepcopy({"e": [m]})["e"][0]):
            self.assertIsInstance(x, tt.Msg)
            self.assertEqual((x, x.key, x.kw), (m, m.key, m.kw))

    def test_did_you_mean_is_localised(self):
        m = tt.Msg("terr_did_you_mean", part="Framtd", name="Framtid")
        self.assertEqual(str(m), "Framtd (did you mean Framtid?)")
        self.assertIn("meintest du", m.tr("de"))
        self.assertIn("draft_log_fewer", T)


class StillLostTests(unittest.TestCase):
    def cog(self, players, roster):
        c = make_cog()
        pro = MagicMock()
        pro.alliances = AsyncMock(return_value={"B": SimpleNamespace(alliance_id=2, players=players, tag="B")})
        c.bot = MagicMock()
        c.bot.get_cog = MagicMock(return_value=SimpleNamespace(pro=pro))
        c._fetch_rosters = AsyncMock(return_value={1: roster} if roster is not None else {})
        return c

    def run_check(self, c):
        entry = {"stfc_id": 2, "merge_alerted_tag": "A", "members": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
                 "merge_event_json": json.dumps({"kind": "into_draft", "dst_rank": 1})}
        return asyncio.run(c._still_lost(entry, {1: {"stfc_id": 1}}))

    def test_merge_back_needs_more_than_5_and_less_than_60_percent(self):
        self.assertTrue(self.run_check(self.cog(4, {1, 2})))                  # geschrumpft
        self.assertTrue(self.run_check(self.cog(12, set(range(1, 8)))))        # gewachsen, aber 70 % bei A
        self.assertFalse(self.run_check(self.cog(12, {1, 2})))                 # wieder da
        self.assertIsNone(self.run_check(self.cog(12, None)))                  # Ziel nicht abrufbar


if __name__ == "__main__":
    unittest.main()


class RenameReportOnlyTests(unittest.TestCase):
    """H1 (Review R7): Schalter 2 aus + Umbenennung auf stfc.pro -> die Allianz bleibt unter ihrem alten Kürzel im
    Ranking und beim Start, statt als „dissolved“ wegzufallen."""

    def setUp(self):
        from bot401 import db
        self.db = db
        db.init()

    def live(self):
        return {"NEWX": SimpleNamespace(alliance_id=9100, tag="NEWX", name="New", players=40, power=300),
                "BBBX": SimpleNamespace(alliance_id=9200, tag="BBBX", name="B", players=40, power=200)}

    def cog(self, live):
        pro = MagicMock()
        pro.alliances = AsyncMock(return_value=live)
        c = make_cog()
        c.bot = MagicMock()
        c.bot.get_cog = MagicMock(side_effect=lambda n: SimpleNamespace(pro=pro) if n == "RenameCog" else None)
        return c

    @patch("bot401.cogs.rename.AUTO_ALLIANCE_ACTIONS", False)     # seit Paket 5 an - hier die Aus-Variante
    def test_start_keeps_the_old_tag_while_renames_are_report_only(self):
        from bot401.cogs import rename
        asyncio.run(self.db.upsert_alliance_identities([(9100, "OLDX", "Old"), (9200, "BBBX", "B")]))
        live = self.live()
        asyncio.run(self.db.upsert_alliance_identities([(i.alliance_id, i.tag, i.name) for i in live.values()]))
        slots, dropped, renamed, initial = asyncio.run(self.cog(live).check_ranking_live([("OLDX", None),
                                                                                          ("BBBX", None)]))
        self.assertEqual(([s[1] for s in slots], dropped, renamed), (["OLDX", "BBBX"], [], []))
        self.assertEqual(initial[0]["stfc_id"], 9100)
        import time
        from bot401.cogs import draft_ranking
        season = time.time() + 20 * 86400
        rid = self.db.create_ranking_sync(8711, "15", season, season - 14 * 86400, None, 5)
        c = self.cog(live)
        c._admin = AsyncMock()
        c._fetch_rosters = AsyncMock(return_value={})
        with unittest.mock.patch.object(draft_ranking, "forum_map", return_value={"OLDX": 1, "BBBX": 2}):
            r = asyncio.run(c.freeze_season(MagicMock(id=8711), self.db.get_ranking_sync(rid), "auto"))
        self.assertEqual([e["tag"] for e in c.frozen(r)[0]], ["OLDX", "BBBX"])      # Forum heißt noch [OLDX]


class StuckReminderTests(unittest.TestCase):
    def test_undeletable_reminder_is_retried_hourly_then_given_up(self):
        import time
        from bot401 import db
        from test_stage1_package6 import _admin_vote
        from test_votes_hardening import FakeVoteChannel, make_votes_cog
        db.init()
        gid, ch = 8701, FakeVoteChannel(8701)
        c = make_votes_cog(MagicMock(id=gid))
        c.vote_channel = MagicMock(return_value=ch)
        c._admin = AsyncMock()
        c._remove_admin_card = AsyncMock()
        now = time.time()
        vid = _admin_vote(gid, ch, now - 3600)
        ch.messages[21] = {"alive": True}
        db.update_vote_sync(vid, reminder_ids="[21]", reminder_id=21)
        ch.fail_delete = True
        guild = MagicMock(id=gid)
        asyncio.run(c.remove_closed_cards(guild, {}, now))
        first = c._reminder_retry[vid]
        asyncio.run(c.remove_closed_cards(guild, {}, now + 60))          # innerhalb der Stunde: kein neuer Versuch
        self.assertEqual(c._reminder_retry[vid], first)
        asyncio.run(c.remove_closed_cards(guild, {}, now + 25 * 3600))   # nach einem Tag: aufgeben + Admin-Log
        self.assertIsNone(db.get_vote_sync(vid)["reminder_ids"])
        c._admin.assert_awaited_once()
