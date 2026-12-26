"""Qoda laufend (Nutzer 2026-12-24): Vorschlag nach „am längsten nicht dran“ (Variante 2), Karte „Last 3“, Spalte
„Top 6“ der Qoda History; dazu die Warnung „Not everyone gets their full number“ nur für den, der es kippt, und der
schlanke Start-Post."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from bot401 import db, sheets  # noqa: E402
from bot401.cogs import draft as draft_mod  # noqa: E402

TOP13 = ["VYRE", "KRN", "FZ", "QUAX", "VLT", "ZØRN"]
HIST = [("13", "VYRE", "KRN", ["KRN"]), ("14", "VLT", "FZ", []), ("15", "ZØRN", "QUAX", []),
        ("16", "VYRE", "KRN", ["KRN"]), ("17", "ORB", "VLT", ["VLT"])]


class ProposalTests(unittest.TestCase):
    def test_s14_like_the_real_draft(self):
        self.assertEqual(sheets.qoda_proposal(HIST[:1], ["VYRE", "VLT", "FZ", "ZØRN", "QUAX", "KRN"]), ("VLT", "FZ"))

    def test_tie_goes_to_who_waited_longest_passing_counts(self):
        """Variante 2: S18 - ZØRN/QUAX (S15) vor VLT (gepasst S17); FZ (S14) zuerst."""
        top = ["VYRE", "FZ", "VLT", "ORB", "ZØRN", "QUAX"]
        self.assertEqual(sheets.qoda_proposal(HIST, top), ("FZ", "ZØRN"))

    def test_passing_is_not_holding(self):
        _turn, held, _start = sheets.qoda_rotation(HIST, [])
        self.assertEqual(held, {"VYRE", "ORB"})                 # VLT hat in S17 gepasst, KRN in S16

    def test_pair_is_ordered_by_rank(self):
        hist = HIST + [("18", "FZ", "ZØRN", [])]
        self.assertEqual(sheets.qoda_proposal(hist, ["VYRE", "VLT", "ORB", "FZ", "QUAX", "ZØRN"]), ("VYRE", "QUAX"))

    def test_newcomer_comes_first(self):
        hist = HIST[:4]
        self.assertEqual(sheets.qoda_proposal(hist, ["VYRE", "VLT", "FZ", "ZØRN", "QUAX", "ORB"]), ("VLT", "ORB"))

    def test_window_is_the_last_three_seasons(self):
        turn, _held, start = sheets.qoda_rotation(HIST, [])
        self.assertEqual(start, "15")
        self.assertEqual(turn, ["ZØRN", "QUAX", "VYRE", "KRN", "ORB", "VLT"])


class TopColumnTests(unittest.TestCase):
    def test_header_and_parse(self):
        self.assertEqual(sheets.HEADERS[sheets.QODA][5], "Top 6")
        rows = [sheets.HEADERS[sheets.QODA], ["13", "VYRE", "KRN", "KRN", "", "VYRE, KRN, FZ, HOME, VLT, ZØRN"],
                ["14", "VLT", "FZ", "", "", ""], ["15", "A", "B", ""]]
        self.assertEqual(sheets.parse_qoda_tops(rows), {"13": ["VYRE", "KRN", "FZ", "HOME", "VLT", "ZØRN"]})
        self.assertEqual(len(sheets.parse_qoda_history(rows)), 3)    # die alten Spalten lesen sich wie bisher

    def test_old_sheet_gets_the_column(self):
        ws = MagicMock(col_count=5)
        ws.row_values.return_value = ["Season", "Alliance A", "Alliance B", "Passed", "Note"]
        sheets.SheetClient._add_missing_qoda_columns(ws)
        ws.add_cols.assert_called_once_with(1)
        ws.update.assert_called_once_with([["Top 6"]], "F1", value_input_option="RAW")

    def test_present_column_is_left_alone(self):
        ws = MagicMock(col_count=6)
        ws.row_values.return_value = sheets.HEADERS[sheets.QODA]
        sheets.SheetClient._add_missing_qoda_columns(ws)
        ws.update.assert_not_called()
        ws.add_cols.assert_not_called()

    def test_season_top(self):
        draft = {"initial_ranking": json.dumps([{"rank": 2, "tag": "B"}, {"rank": 1, "tag": "A"},
                                                {"rank": 3, "tag": "C"}])}
        self.assertEqual(draft_mod.season_top(draft, [], 2), ["A", "B"])
        self.assertEqual(draft_mod.season_top({}, [{"rank": 2, "tag": "Y"}, {"rank": 1, "tag": "X"}]), ["X", "Y"])


class CardTests(unittest.TestCase):
    def test_last_three_with_tops(self):
        c = make_cog()
        base = {"id": 1, "season": "18", "initial_ranking": None}
        slots = [{"rank": i + 1, "tag": t} for i, t in enumerate(["VYRE", "FZ", "VLT", "ORB", "ZØRN", "QUAX"])]
        tops = {"15": ["VYRE", "VLT", "ZØRN", "FZ", "QUAX", "KRN"], "17": ["VYRE", "VLT", "FZ", "ZØRN", "QUAX", "ORB"]}
        with patch.object(draft_mod.db, "latest_draft", AsyncMock(return_value=base)), \
                patch.object(draft_mod.db, "draft_slots", AsyncMock(return_value=slots)):
            embed = asyncio.run(c._qoda_rules_card(MagicMock(id=1), HIST, None, None, tops))
        text = embed.fields[0].value
        self.assertIn("Based on the Season 18 ranking - top 6: [VYRE] · [FZ] · [VLT] · [ORB] · [ZØRN] · [QUAX]", text)
        self.assertIn("Last 3:\n  Season 15 - top 6: [VYRE] · [VLT] · [ZØRN] · [FZ] · [QUAX] · [KRN]\n"
                      "  Season 16\n  Season 17 - top 6:", text)            # S16 ohne Eintrag: nur der Name
        self.assertIn("Had their turn (last 3 seasons): [ZØRN] · [QUAX] · [VYRE] · [KRN] · [ORB] · [VLT]", text)
        self.assertIn("Blocked (held in the last 2 seasons, 3.1.1): [VYRE] · [ORB]", text)
        self.assertNotIn("Started in", text)
        self.assertNotIn("New rotation", embed.description)


class FreezeCardTests(unittest.TestCase):
    """Nutzer 2026-12-24: die Qoda-Karte schon beim Einfrieren mit den Top 6 des neuen Rankings."""

    def test_card_from_the_frozen_ranking(self):
        c = make_cog()
        frozen = {"season": "14", "entries": json.dumps(
            [{"rank": i + 1, "tag": t} for i, t in enumerate(["VYRE", "VLT", "FZ", "ZØRN", "QUAX", "KRN", "ORB"])])}
        latest = AsyncMock(return_value={"id": 9, "season": "13"})
        with patch.object(draft_mod.db, "latest_draft", latest):
            embed = asyncio.run(c._qoda_rules_card(MagicMock(id=1), HIST[:1], None, None,
                                                   {"13": TOP13}, frozen))
        latest.assert_not_awaited()
        text = embed.fields[0].value
        self.assertIn("Based on the Season 14 ranking - top 6: [VYRE] · [VLT] · [FZ] · [ZØRN] · [QUAX] · [KRN]\n"
                      "Last 3:\n  Season 13 - top 6: [VYRE] · [KRN] · [FZ] · [QUAX] · [VLT] · [ZØRN]\n"
                      "Had their turn (last 3 seasons): [VYRE] · [KRN]\n"
                      "Blocked (held in the last 2 seasons, 3.1.1): [VYRE]", text)

    def test_freeze_refreshes_the_card(self):
        import time
        from test_draft_ranking_schedule import cog, live
        from test_walkthrough_1224 import Base
        from bot401.cogs import draft_ranking
        Base.setUp(self)
        c = cog(live())
        c.post_qoda_card, c.post = AsyncMock(), AsyncMock(return_value=MagicMock(id=1))
        c.reset_channels = AsyncMock(return_value=[])
        c.refresh_qoda_history = AsyncMock()
        rid = db.create_ranking_sync(28421, "15", time.time() + 9e5, time.time() - 9e4, time.time() + 3e5, 9)
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}), \
                patch.object(draft_ranking.snapshot, "take", AsyncMock(return_value=(None, "x"))):
            asyncio.run(c.freeze_season(MagicMock(id=28421), db.get_ranking_sync(rid), "auto"))
        c.refresh_qoda_history.assert_awaited_once()
        self.assertEqual(c.refresh_qoda_history.await_args.kwargs["ranking"]["id"], rid)


class FinishRowTests(unittest.TestCase):
    def test_qoda_row_has_the_top_six(self):
        from unittest.mock import PropertyMock
        db.init()
        did = db.create_draft_sync(28411, "15", "202701212000",
                                   [(i + 1, t, 2) for i, t in enumerate(["A1", "B2", "C3", "D4", "E5", "F6", "G7"])],
                                   "A1", "B2")
        db.update_draft_sync(did, status="running", a_choice="keep", b_choice="pass")
        for rank in range(1, 8):
            db.update_slot_sync(did, rank, status="done", picks=json.dumps([str(rank)]), picked_at=1.0)
        c = make_cog(post_final=AsyncMock(), refresh_qoda_history=AsyncMock(), write_sheet=AsyncMock(),
                     _admin=AsyncMock())
        sheet = MagicMock(queue=AsyncMock())
        with patch.object(draft_mod.DraftCog, "sheet", new_callable=PropertyMock, return_value=sheet):
            asyncio.run(c.finish(MagicMock(id=28411), did))
        tab, row = sheet.queue.await_args.args
        self.assertEqual(tab, sheets.QODA)
        self.assertEqual(row[:4], ["15", "A1", "B2", "B2"])
        self.assertEqual(row[5], "A1, B2, C3, D4, E5, F6")


class ShortfallTests(unittest.TestCase):
    """2.6: Prüfung mit Regel 4.2 und Reihenfolge (can_fill_ordered); gewarnt wird nur, wer es kippt."""
    def cog(self, before, after):
        c = make_cog(draft_values=AsyncMock(return_value={"bands": [[1, 2, 3], [3, 4, 2]]}))
        c.map = MagicMock()
        c.map.can_fill_ordered = MagicMock(side_effect=[before, after])
        return c

    def slots(self):
        return [{"rank": 1, "tag": "A", "status": "done", "count": 3, "picks": "[]", "qoda": None},
                {"rank": 2, "tag": "B", "status": "active", "count": 3, "picks": None, "qoda": None},
                {"rank": 3, "tag": "C", "status": "waiting", "count": 2, "picks": None, "qoda": None},
                {"rank": 4, "tag": "D", "status": "waiting", "count": 2, "picks": None, "qoda": None}]

    def draft(self):
        return {"id": 7, "qoda_a": None, "qoda_b": None, "a_choice": None, "b_choice": None}

    def test_before_counts_the_own_number(self):
        c = self.cog(True, False)
        self.assertTrue(asyncio.run(c.shortfall(self.draft(), self.slots(), 2, ["x"])))
        first = c.map.can_fill_ordered.call_args_list[0].args
        self.assertEqual(first[0], [(3, None), (2, None), (2, None)])          # eigene 3 + folgende
        self.assertEqual(first[5], [1, 2, 3])                                 # Ausnahmetest: 1 bis volle Zahl

    def test_already_broken_before_no_warning(self):
        c = self.cog(False, False)                                   # eine frühere Wahl hat es gekippt
        self.assertFalse(asyncio.run(c.shortfall(self.draft(), self.slots(), 2, ["x"])))
        self.assertEqual(c.map.can_fill_ordered.call_count, 1)

    def test_unclear_is_none(self):
        self.assertIsNone(asyncio.run(self.cog(True, None).shortfall(self.draft(), self.slots(), 2, ["x"])))


class StartPostTests(unittest.TestCase):
    def run_start(self, message_id, pending=()):
        db.init()
        import time
        c = make_cog(remind_hours=lambda: 2, draft_values=AsyncMock(return_value={"bands": [[1, 3, 5]], "hours": 4}),
                     image=AsyncMock(return_value=MagicMock()), post=AsyncMock())
        rid = db.create_ranking_sync(28401, "15", time.time() + 9e5, time.time() - 9e4, time.time() + 3e5, 9)
        if message_id:
            db.update_ranking_sync(rid, public_message_id=message_id)
        draft = {"id": 1, "season": "15", "qoda_a": "A", "qoda_b": None, "ranking_id": rid}
        slots = [{"rank": 1, "tag": "A"}, {"rank": 2, "tag": "B"}]
        with patch.object(draft_mod.db, "draft_slots", AsyncMock(return_value=slots)), \
                patch.object(draft_mod.db, "pending_roe_tags", AsyncMock(return_value=list(pending))), \
                patch.object(draft_mod, "_channel", return_value=MagicMock(id=5)):
            asyncio.run(c.post_ranking(MagicMock(id=28401), {"x": 1}, draft))
        return c.post.await_args.args[1]("en")[1]

    def test_no_band_list_when_the_ranking_post_exists(self):
        embed = self.run_start(77)
        self.assertFalse(embed.description)
        self.assertTrue(any(f.name == "📋 Ranking" for f in embed.fields))

    def test_pending_roe_still_shown(self):
        embed = self.run_start(77, pending=["B"])
        self.assertEqual(embed.description, "RoE pending: **[B]**")

    def test_without_ranking_post_bands_as_before(self):
        embed = self.run_start(None)
        self.assertIn("1. **[A]**", embed.description)


if __name__ == "__main__":
    unittest.main()
