"""Spiele im Off-Topic-Bereich: Regeln für Counting, GIF-Battle, One-word story und der Spielstand (offline)."""
import unittest

import _testenv  # noqa: F401

from bot401 import db, games, settings as st  # noqa: E402


class CountingTests(unittest.TestCase):
    def test_number_first_then_comment(self):                    # Feinheiten: test_counting.py
        self.assertEqual(games.parse_count("99"), 99)
        self.assertEqual(games.parse_count(" 100 \n"), 100)
        self.assertEqual(games.parse_count("99 yay"), 99)
        self.assertEqual(games.parse_count("99!"), 99)
        self.assertEqual(games.parse_count("100/2 half way"), 50)
        for text in ("1,000", "ninety-nine", "", None, "9" * 10, "99 https://x.y"):
            self.assertIsNone(games.parse_count(text), text)

    def test_verdicts(self):
        self.assertEqual(games.count_verdict("5", 5, 1, 2, False), ("ok", None))
        self.assertEqual(games.count_verdict("5", 5, 1, 1, False), ("twice", None))  # gleiche Person: löschen, kein Bruch
        self.assertEqual(games.count_verdict("6", 5, 1, 2, False)[0], "break")
        self.assertEqual(games.count_verdict("hello", 5, 1, 2, False)[0], "break")
        self.assertEqual(games.count_verdict("hello", 5, 1, 2, True)[0], "ignore")  # Admin schreibt etwas dazwischen
        self.assertEqual(games.count_verdict("5", 5, 1, 1, True), ("ok", None))     # Admin zählt richtig mit
        self.assertEqual(games.count_verdict("4", 5, 1, 2, False)[0], "repeat")    # zuletzt gezählte Zahl noch mal

    def test_shame_board(self):
        board = games.shame_board([(3, 1), (1, 4), (2, 4), (4, 0)] + [(10 + i, 1) for i in range(20)])
        self.assertEqual(board[:3], [(1, 4), (2, 4), (3, 1)])
        self.assertEqual(len(board), 10)
        self.assertNotIn((4, 0), board)


class GifTests(unittest.TestCase):
    def test_attachments(self):
        self.assertTrue(games.attachment_is_gif("image/gif", "a.gif", False))
        self.assertTrue(games.attachment_is_gif(None, "funny.GIF", False))
        self.assertTrue(games.attachment_is_gif("image/webp", "a.webp", True))
        self.assertFalse(games.attachment_is_gif("image/webp", "a.webp", False))
        self.assertFalse(games.attachment_is_gif("image/png", "a.png", False))
        self.assertFalse(games.attachment_is_gif("video/mp4", "a.mp4", False))

    def test_link_previews(self):
        self.assertTrue(games.embed_is_gif("gifv", "https://klipy.com/gifs/x", "Klipy"))
        self.assertTrue(games.embed_is_gif("gifv", "https://tenor.com/view/x", "Tenor"))
        self.assertTrue(games.embed_is_gif("image", "https://example.com/cat.gif?size=2", None))
        self.assertTrue(games.embed_is_gif("video", "https://media.giphy.com/x.mp4", "GIPHY"))
        self.assertFalse(games.embed_is_gif("article", "https://news.example.com/story", "News"))
        self.assertFalse(games.embed_is_gif("image", "https://example.com/cat.png", None))
        self.assertTrue(games.may_still_get_preview("look https://tenor.com/view/x"))
        self.assertFalse(games.may_still_get_preview("just text"))


class OneWordTests(unittest.TestCase):
    def test_words(self):
        for text in ("Hello", "end.", "„Hallo", "don't", "well-known", "l'armée", "Привет!", "Qoda?!", "(maybe)", "42"):
            self.assertTrue(games.one_word(text), text)

    def test_not_one_word(self):
        for text in ("two words", "", "a" * 31, "https://x.com", "<@123>", "<:smile:123>", "😀", "word😀", "...",
                     "-", "tab\tword"):
            self.assertFalse(games.one_word(text), text)


class TestPlayerTests(unittest.TestCase):
    def test_only_listed_bots_play(self):
        from types import SimpleNamespace
        from bot401.cogs import games as cog
        self.assertTrue(cog.plays(SimpleNamespace(bot=False, id=1)))
        self.assertFalse(cog.plays(SimpleNamespace(bot=True, id=2)))
        cog.TEST_PLAYERS.add(2)
        try:
            self.assertTrue(cog.plays(SimpleNamespace(bot=True, id=2)))
        finally:
            cog.TEST_PLAYERS.discard(2)


class StateTests(unittest.TestCase):
    def setUp(self):
        db.init()

    def test_state_and_scores(self):
        db.set_game_sync(5, "counting", {"next": 7, "last_user": 70})
        self.assertEqual(db.get_game_sync(5, "counting"), {"next": "7", "last_user": "70"})
        db.set_game_sync(5, "counting", {"last_user": None, "record": 12})
        self.assertEqual(db.get_game_sync(5, "counting"), {"next": "7", "record": "12"})
        self.assertEqual(db.get_game_sync(5, "one_word_story"), {})
        self.assertEqual(db.add_game_score_sync(5, "counting", 70), 1)
        self.assertEqual(db.add_game_score_sync(5, "counting", 70), 2)
        self.assertEqual(sorted(db.game_scores_sync(5, "counting")), [(70, 2)])

    def test_game_keys(self):
        self.assertEqual(set(st.GAME_CHANNELS), {"counting", "gif_battle", "one_word_story"})
        self.assertEqual(st.game_key("counting"), "game_counting")


if __name__ == "__main__":
    unittest.main()
