"""Korrekturen aus Review R7: Msg kopier-/pickle-bar, lokalisierter Namensvorschlag, Flush-Prüfung einer Fusion mit
denselben Kriterien wie „wieder da“."""
import asyncio
import copy
import json
import pickle
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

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
