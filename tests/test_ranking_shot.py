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
                   {"rank": 3, "server_rank": None, "tag": "FZ", "name": "Fennic Expanse", "power": 9_990_000_000},
                   {"rank": 5, "server_rank": 7, "tag": "VLT", "name": "x" * 30, "power": None}]
        lines = snapshot.table(entries, BANDS, alliance="Allianz", power_head="Macht").splitlines()
        self.assertEqual(lines[0].split(), ["#", "Srv", "Tag", "Allianz", "Macht", "TT"])
        self.assertEqual(lines[1].split(), ["1", "1", "VYRE", "Vyre", "Pact", "41.23B", "4"])
        self.assertEqual(lines[3], "")                                     # Leerzeile zwischen den Bändern
        self.assertEqual(lines[4].split()[:3], ["3", "–", "FZ"])         # Serverplatz unbekannt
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
        c.post = AsyncMock(return_value=MagicMock(id=1))
        c.reset_channels = AsyncMock(return_value=[])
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


class StartLinkTests(Base):
    """Nutzer 2026-12-24: die Rangliste vom Einfrieren bleibt stehen - der Start-Post verlinkt sie statt das Bild neu
    zu posten."""

    def run_start(self, gid, message_id):
        c = make_cog(remind_hours=lambda: 2, draft_values=AsyncMock(return_value={"bands": BANDS, "hours": 4}),
                     image=AsyncMock(return_value=MagicMock(name="map")), post=AsyncMock())
        rid = db.create_ranking_sync(gid, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
        if message_id:
            db.update_ranking_sync(rid, public_message_id=message_id)
        draft = {"id": 1, "season": "15", "qoda_a": "A0", "qoda_b": "A1", "ranking_id": rid}
        slots = [{"rank": 1, "tag": "A0"}, {"rank": 3, "tag": "A2"}]
        with patch.object(draft_mod.db, "draft_slots", AsyncMock(return_value=slots)), \
                patch.object(draft_mod.db, "pending_roe_tags", AsyncMock(return_value=[])), \
                patch.object(draft_mod, "_channel", return_value=MagicMock(id=555)):
            asyncio.run(c.post_ranking(MagicMock(id=gid), {"x": 1}, draft))
        return c

    def test_link_to_the_ranking_post(self):
        c = self.run_start(28311, 4242)
        self.assertNotIsInstance(c.post.await_args.kwargs["image"], list)     # nur die Karte, kein zweites Bild
        _content, embed = c.post.await_args.args[1]("en")
        self.assertEqual(embed.image.url, "attachment://map.png")
        field = next(f for f in embed.fields if f.name == "📋 Ranking")
        self.assertIn("https://discord.com/channels/28311/555/4242", field.value)
        self.assertIn("Rangliste", next(f for f in c.post.await_args.args[1]("de")[1].fields
                                        if f.name == "📋 Ranking").value)

    def test_without_ranking_post_no_link(self):
        c = self.run_start(28312, None)
        _content, embed = c.post.await_args.args[1]("en")
        self.assertFalse([f for f in embed.fields if f.name == "📋 Ranking"])


class ClearAtFreezeTests(Base):
    """Nutzer 2026-12-24: „Das Clearing passiert zum Rank Freeze“."""

    def run_freeze(self, gid, force=False, running=False):
        c = cog(live())
        c.post_qoda_card = AsyncMock()
        c.post = AsyncMock(return_value=MagicMock(id=7777))
        c.reset_channels = AsyncMock(return_value=["#territory (12)", "#qoda (2)"])
        rid = db.create_ranking_sync(gid, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
        if running:
            did = db.create_draft_sync(gid, "14", "202610012000", [(1, "A0", 5)])
            db.update_draft_sync(did, status="running")
        with patch.object(draft_ranking, "forum_map", return_value={f"A{i}": 1 for i in range(10)}), \
                patch.object(draft_ranking.snapshot, "take", AsyncMock(return_value=(None, "x"))):
            asyncio.run(c.freeze_season(MagicMock(id=gid), db.get_ranking_sync(rid), "auto", force=force))
        return c, rid

    def test_freeze_clears_then_posts_and_keeps_the_id(self):
        c, rid = self.run_freeze(28321)
        c.reset_channels.assert_awaited_once()
        c.post.assert_awaited_once()
        self.assertEqual(db.get_ranking_sync(rid)["public_message_id"], 7777)
        log_text = c._admin.await_args_list[0].args[1]
        self.assertIn("Channels cleared for the new season: #territory (12), #qoda (2).", log_text)

    def test_forced_freeze_clears_nothing(self):
        c, rid = self.run_freeze(28322, force=True)
        c.reset_channels.assert_not_awaited()
        self.assertIsNone(db.get_ranking_sync(rid)["public_message_id"])

    def test_running_draft_is_not_cleared(self):
        c, _rid = self.run_freeze(28323, running=True)
        c.reset_channels.assert_not_awaited()
        c.post.assert_awaited_once()

    def test_start_keeps_the_channel_when_the_ranking_was_posted(self):
        c = make_cog(reset_channels=AsyncMock(return_value=["#t (3)"]))
        rid = db.create_ranking_sync(28324, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
        db.update_ranking_sync(rid, public_message_id=1)
        self.assertEqual(asyncio.run(c.clear_for_start(MagicMock(id=28324), rid)), [])
        c.reset_channels.assert_not_awaited()
        db.update_ranking_sync(rid, public_message_id=None)            # Post gescheitert -> wie bisher räumen
        with patch.object(draft_mod.db, "get_config", AsyncMock(return_value={})):
            self.assertEqual(asyncio.run(c.clear_for_start(MagicMock(id=28324), rid)), ["#t (3)"])
            self.assertEqual(asyncio.run(c.clear_for_start(MagicMock(id=28324), None)), ["#t (3)"])

    def test_reset_keeps_the_given_territory_message(self):
        c = make_cog(clear_channel=AsyncMock(return_value=0))
        chans = {"territory": MagicMock(mention="#t"), "qoda": MagicMock(mention="#q")}
        with patch.object(draft_mod, "_channel", side_effect=lambda g, cfg, key: chans[key]):
            asyncio.run(c.reset_channels(MagicMock(id=1), {}, keep_territory=(4242, None)))
        self.assertEqual(c.clear_channel.await_args_list[0].args, (chans["territory"], (4242,)))


class RankingPostOfTests(Base):
    def test_tuple_or_empty(self):
        rid = db.create_ranking_sync(28331, "15", time.time() + 10 * DAY, time.time() - DAY, time.time() + 4 * DAY, 9)
        self.assertEqual(asyncio.run(draft_mod.DraftCog.ranking_post_of(rid)), ())
        self.assertEqual(asyncio.run(draft_mod.DraftCog.ranking_post_of(None)), ())
        db.update_ranking_sync(rid, public_message_id=99)
        self.assertEqual(asyncio.run(draft_mod.DraftCog.ranking_post_of(rid)), (99,))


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
