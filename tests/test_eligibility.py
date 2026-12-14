"""Berechtigung für Senat und Admirale (Nutzer 2026-12-12): mindestens 10 Mitglieder in der Allianz im Spiel
(stfc.pro), nicht auf Discord - dazu wie bisher eine bestätigte RoE."""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, sheets  # noqa: E402
from bot401.cogs import votes  # noqa: E402
from bot401.stfc import AllianceInfo  # noqa: E402


class SizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def cog(self, found, players):
        c = votes.VotesCog.__new__(votes.VotesCog)
        c._sizes_at, c._sizes_notice = 0.0, 0.0
        c._admin = AsyncMock()
        c.pro = MagicMock()
        c.pro.alliances = AsyncMock(return_value=found)
        c.pro.players = AsyncMock(side_effect=lambda aid, stale_ok=False: players.get(aid))
        sheet = MagicMock(alliances={"BIG": None, "TINY": None, "GONE": None})
        c.bot = MagicMock(get_cog=MagicMock(return_value=sheet))         # VotesCog.sheet = SheetCog
        return c

    def test_refresh_saves_counts_only(self):
        found = {"BIG": AllianceInfo(1, "BIG", "Big", 401), "TINY": AllianceInfo(2, "TINY", "Tiny", 401)}
        c = self.cog(found, {1: {i: object() for i in range(77)}, 2: {1: object(), 2: object()}})
        with patch.object(votes.asyncio, "sleep", AsyncMock()):          # kein Warten im Test
            asyncio.run(c.refresh_sizes(MagicMock()))
            sizes = db.alliance_sizes_sync()
            self.assertEqual((sizes["BIG"], sizes["TINY"]), (77, 2))
            self.assertNotIn("GONE", sizes)                              # nicht auf stfc.pro: keine Zahl
            c._admin.assert_not_awaited()
            # stfc.pro nicht erreichbar: alte Zahlen bleiben, ein Hinweis (höchstens einmal am Tag)
            c.pro.alliances = AsyncMock(return_value=None)
            asyncio.run(c.refresh_sizes(MagicMock()))
            asyncio.run(c.refresh_sizes(MagicMock()))
        self.assertEqual(db.alliance_sizes_sync()["BIG"], 77)
        self.assertEqual(c._admin.await_count, 1)


class SettingRenameTests(unittest.TestCase):
    def test_old_name_still_read(self):
        head = sheets.CONFIG_TYPES_HEADER + [""] + sheets.CONFIG_SETTINGS_HEADER
        _types, settings, errors = sheets.parse_config([head, ["UPC", "yes", "1", "", "Votes: minimum verified members", "7"]])
        self.assertEqual((settings["vote_min_members"], errors), (7, []))

    def test_old_row_is_renamed_in_place(self):
        rows = [sheets.CONFIG_TYPES_HEADER + [""] + sheets.CONFIG_SETTINGS_HEADER]
        rows += [["", "", "", "", name, str(v[1])] for name, v in sheets.SETTINGS.items()
                 if v[0] != "vote_min_members"]
        rows += [["", "", "", "", "Votes: minimum verified members", "12"]]
        ws = MagicMock(row_count=100)
        ws.get_all_values = MagicMock(return_value=rows)
        sheets.SheetClient("x", "y")._add_missing_settings(ws)
        self.assertEqual(ws.update_cells.call_count, 1)                  # nur umbenannt, nichts neu angelegt
        cell = ws.update_cells.call_args.args[0][0]
        self.assertEqual((cell.row, cell.col, cell.value), (len(rows), 5, "Votes: minimum alliance members (in game)"))


if __name__ == "__main__":
    unittest.main()
