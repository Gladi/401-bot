"""stfc.pro-Screenshot zum Ranking (Nutzer 2026-12-24: „das bitte in den bot einbauen“) - Tabelle, Aufnahme, Post beim
Einfrieren und beim Start."""
import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from _draftcog import make_cog  # noqa: E402
from test_draft_ranking_schedule import cog, live  # noqa: E402
from test_walkthrough_1224 import Base  # noqa: E402
from bot401 import db, snapshot  # noqa: E402
from bot401.cogs import draft as draft_mod, draft_ranking  # noqa: E402

DAY = 86400
BANDS = [(1, 2, 4), (3, 4, 3)]


def png(path):
    from PIL import Image
    Image.new("RGB", (1500, 2600), "white").save(path)


class TableTests(unittest.TestCase):
    def test_columns_and_band_gaps(self):
        entries = [{"rank": 1, "server_rank": 1, "tag": "VYRE", "name": "Vyre Pact", "power": 41_234_000_000},
                   {"rank": 2, "server_rank": 3, "tag": "KRN", "name": "Gesellschaft", "power": 30_000_000_000},
                   {"rank": 3, "server_rank": None, "tag": "FA", "name": "Free Agents", "power": 9_990_000_000},
                   {"rank": 5, "server_rank": 7, "tag": "VLT", "name": "x" * 30, "power": None}]
        lines = snapshot.table(entries, BANDS, alliance="Allianz", power_head="Macht").splitlines()
        self.assertEqual(lines[0].split(), ["#", "Srv", "Tag", "Allianz", "Macht", "TT"])
        self.assertEqual(lines[1].split(), ["1", "1", "VYRE", "Vyre", "Pact", "41.23B", "4"])
        self.assertEqual(lines[3], "")                                     # Leerzeile zwischen den Bändern
        self.assertEqual(lines[4].split()[:3], ["3", "–", "FA"])         # Serverplatz unbekannt
        self.assertEqual(lines[4].split()[-1], "3")
        self.assertEqual(lines[5], "")                                     # Rang 5 außerhalb der Bänder
        self.assertIn("x" * 18 + "  ", lines[6])                          # Name gekürzt
        self.assertNotIn("x" * 19, lines[6])
        self.assertEqual(lines[6].split()[-2:], ["–", "–"])               # Power unbekannt, keine Gebiete

    def test_power(self):
        self.assertEqual(snapshot.power(1_500_000_000), "1.50B")
        self.assertEqual(snapshot.power("x"), "–")


class TakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="bot401_test_shot_")
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(snapshot, "data_dir", return_value=self.tmp.name)
        p.start()
        self.addCleanup(p.stop)

    def test_without_browser(self):
        with patch.object(snapshot, "browser", return_value=None):
            self.assertEqual(asyncio.run(snapshot.take(5)), (None, "chromium not installed"))

    def test_override_must_exist(self):
        with patch.dict(os.environ, {"BOT401_CHROMIUM": "/nope/chromium"}):
            self.assertIsNone(snapshot.browser())

    def fake_browser(self, body):
        exe = os.path.join(self.tmp.name, "fake-chromium")
        with open(exe, "w") as fh:
            fh.write("#!/usr/bin/env python3\nimport sys\n" + body)
        os.chmod(exe, 0o755)
        return exe

    def test_crops_and_stores(self):
        exe = self.fake_browser(
            "out = [a.split('=', 1)[1] for a in sys.argv if a.startswith('--screenshot=')][0]\n"
            "from PIL import Image\nImage.new('RGB', (1400, 2600), 'white').save(out)\n")
        with patch.object(snapshot, "browser", return_value=exe):
            path, why = asyncio.run(snapshot.take(7))
        self.assertEqual(why, "")
        self.assertEqual(path, snapshot.path_for(7))
        self.assertEqual(snapshot.stored(7), path)
        from PIL import Image
        with Image.open(path) as im:
            self.assertEqual(im.size, (1400, snapshot.CROP_HEIGHT))

    def test_no_image_gives_reason(self):
        exe = self.fake_browser("sys.exit(3)\n")
        with patch.object(snapshot, "browser", return_value=exe):
            self.assertEqual(asyncio.run(snapshot.take(8)), (None, "no image (exit code 3)"))
        self.assertIsNone(snapshot.stored(8))

    def test_prune_keeps_newest(self):
        for i in range(8):
            png(snapshot.path_for(i))
            os.utime(snapshot.path_for(i), (1000 + i, 1000 + i))
        snapshot.prune(3)
        self.assertEqual(sorted(os.listdir(self.tmp.name)), ["ranking-5.png", "ranking-6.png", "ranking-7.png"])


class FreezeShotTests(Base):
    def run_freeze(self, gid, take, source="auto"):
        c = cog(live())
        c.post_qoda_card = AsyncMock()
        c.post = AsyncMock()
        rid = db.create_ranking_sync(gid, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}), \
                patch.object(draft_ranking.snapshot, "take", take):
            asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), source))
        return c, rid

    def test_shot_is_attached(self):
        with tempfile.TemporaryDirectory(prefix="bot401_test_shot_") as tmp:
            shot = os.path.join(tmp, "s.png")
            png(shot)
            take = AsyncMock(return_value=(shot, ""))
            c, rid = self.run_freeze(28301, take)
            take.assert_awaited_once_with(rid)
            kw = c.post.await_args.kwargs
            self.assertEqual(kw["image"].filename, snapshot.FILENAME)
            _content, embed = c.post.await_args.args[1]("en")
            self.assertEqual(embed.image.url, f"attachment://{snapshot.FILENAME}")
            self.assertIn("stfc.pro", embed.footer.text)
            self.assertIn("```", embed.description)
            self.assertIn("  Srv  Tag", embed.description)
            _content, de = c.post.await_args.args[1]("de")
            self.assertIn("Allianz", de.description)

    def test_failure_is_logged_and_ranking_posted(self):
        c, _rid = self.run_freeze(28302, AsyncMock(return_value=(None, "timeout after 90 s")))
        logs = [x.args[1] for x in c._admin.await_args_list]
        self.assertTrue(any("No stfc.pro screenshot (timeout after 90 s)" in m and "frozen" in m.lower() for m in logs), logs)
        self.assertEqual(len(logs), 1)                                     # eine Meldung, keine zweite
        c.post.assert_awaited_once()
        self.assertIsNone(c.post.await_args.kwargs["image"])
        _content, embed = c.post.await_args.args[1]("en")
        self.assertFalse(embed.image.url)

    def test_saved_page_takes_no_shot(self):
        take = AsyncMock(return_value=(None, "x"))
        c, rid = self.run_freeze(28303, take, source="cache")
        take.assert_not_awaited()
        c.post.assert_awaited_once()
        db.update_ranking_sync(rid, source="cache")
        c.post.reset_mock()
        asyncio.run(c.post_frozen_ranking(MagicMock(id=28303), db.get_ranking_sync(rid)))
        _content, embed = c.post.await_args.args[1]("en")
        self.assertIn("saved", embed.description.splitlines()[0].lower())


class StartShotTests(Base):
    def run_start(self, gid, shot):
        c = make_cog(remind_hours=lambda: 2, draft_values=AsyncMock(return_value={"bands": BANDS, "hours": 4}),
                     image=AsyncMock(return_value=MagicMock(name="map")), post=AsyncMock())
        rid = db.create_ranking_sync(gid, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
        db.update_ranking_sync(rid, taken_at=1_800_000_000)
        draft = {"id": 1, "season": "15", "qoda_a": "A0", "qoda_b": "A1", "ranking_id": rid}
        slots = [{"rank": 1, "tag": "A0"}, {"rank": 3, "tag": "A2"}]
        with patch.object(draft_mod.db, "draft_slots", AsyncMock(return_value=slots)), \
                patch.object(draft_mod.db, "pending_roe_tags", AsyncMock(return_value=[])), \
                patch.object(draft_mod.snapshot, "stored", return_value=shot) as stored:
            asyncio.run(c.post_ranking(MagicMock(id=gid), {}, draft))
        stored.assert_called_once_with(rid)
        return c

    def test_stored_shot_goes_with_the_start_ranking(self):
        with tempfile.TemporaryDirectory(prefix="bot401_test_shot_") as tmp:
            shot = os.path.join(tmp, "s.png")
            png(shot)
            c = self.run_start(28311, shot)
            files = c.post.await_args.kwargs["image"]
            self.assertEqual(len(files), 2)
            self.assertEqual(files[1].filename, snapshot.FILENAME)
            _content, embeds = c.post.await_args.args[1]("en")
            self.assertEqual(len(embeds), 2)
            self.assertEqual(embeds[0].image.url, "attachment://map.png")
            self.assertEqual(embeds[1].image.url, f"attachment://{snapshot.FILENAME}")
            self.assertIn("<t:1800000000:F>", embeds[1].description)

    def test_without_shot_as_before(self):
        c = self.run_start(28312, None)
        self.assertNotIsInstance(c.post.await_args.kwargs["image"], list)
        _content, embed = c.post.await_args.args[1]("en")
        self.assertEqual(embed.image.url, "attachment://map.png")


class PostListTests(unittest.TestCase):
    def send(self, build, image):
        c = make_cog(notify_discussion=AsyncMock())
        channel = MagicMock()
        channel.send = AsyncMock(return_value=MagicMock(jump_url="u"))
        with patch.object(draft_mod.db, "get_config", AsyncMock(return_value={})), \
                patch.object(draft_mod, "_channel", return_value=channel):
            asyncio.run(c.post(MagicMock(id=1), build, image=image))
        return channel.send.await_args.kwargs, c

    def test_lists_become_files_and_embeds(self):
        e1, e2, f1, f2 = MagicMock(), MagicMock(), MagicMock(), MagicMock()
        kw, _c = self.send(lambda lang: (None, [e1, e2]), [f1, f2])
        self.assertEqual(kw["files"], [f1, f2])
        self.assertEqual(kw["embeds"], [e1, e2])
        self.assertNotIn("file", kw)
        self.assertNotIn("embed", kw)

    def test_single_as_before(self):
        e, f = MagicMock(), MagicMock()
        kw, _c = self.send(lambda lang: (None, e), f)
        self.assertIs(kw["file"], f)
        self.assertIs(kw["embed"], e)

    def test_discussion_hint_uses_the_first_embed(self):
        import discord
        c = make_cog()
        target = MagicMock(id=5)
        target.send = AsyncMock()
        first = discord.Embed(title="Ranking", description="line one\nline two")
        build = lambda lang: (None, [first, discord.Embed(title="pic")])  # noqa: E731
        with patch.object(draft_mod, "_channel", return_value=target):
            asyncio.run(c.notify_discussion(MagicMock(id=1), build, "https://x/1", config={}))
        target.send.assert_awaited_once()                                  # ein Ziel, nur einmal
        text = target.send.await_args.args[0]
        self.assertIn("**Ranking**", text)
        self.assertIn("line one", text)
        self.assertNotIn("pic", text)


if __name__ == "__main__":
    unittest.main()
