"""Stufe 1, Paket 1: Listen auf 2000 Zeichen (1.1), Prüfmeldungen in der Sprache des Mitglieds (1.2),
Guide-Sprachzeile auf den Mitglieder-Panels (1.3)."""
import unittest

import _testenv  # noqa: F401

from bot401 import panels, territory as tt, util  # noqa: E402
from bot401.texts import T  # noqa: E402
from bot401.texts_i18n import TR, TR_TERRITORY  # noqa: E402
from test_territory import I, M  # noqa: E402


class FitTests(unittest.TestCase):
    def test_fit_lines_keeps_whole_lines_and_counts_rest(self):
        lines = [f"line {i:03d} " + "x" * 40 for i in range(100)]
        out = util.fit_lines(lines)
        self.assertLessEqual(len(out), 2000)
        self.assertTrue(out.endswith("more"))
        kept = out.split("\n")[:-1]
        self.assertEqual(kept, lines[:len(kept)])
        self.assertIn(f"… and {100 - len(kept)} more", out)

    def test_short_lists_unchanged_and_single_huge_line_cut(self):
        self.assertEqual(util.fit_lines(["a", "b"]), "a\nb")
        self.assertEqual(len(util.fit_lines(["y" * 5000])), 2000)


class LocalisedChecksTests(unittest.TestCase):
    def test_every_territory_key_in_all_languages_with_same_placeholders(self):
        import string
        keys = [k for k in T if k.startswith("terr_")]
        self.assertGreaterEqual(len(keys), 11)
        for lang in ("de", "fr", "es", "it", "ru"):
            for k in keys:
                self.assertIn(k, TR_TERRITORY[lang], (lang, k))
                want = {f for _, f, _, _ in string.Formatter().parse(T[k]) if f}
                have = {f for _, f, _, _ in string.Formatter().parse(TR[lang][k]) if f}
                self.assertEqual(want, have, (lang, k))

    def test_validate_messages_stay_english_strings_but_translate(self):
        errors, _ = M.validate([I["A"]], 3, set(), None, [])
        self.assertTrue(errors)
        first = errors[0]
        self.assertIsInstance(first, str)
        self.assertTrue(str(first).startswith("You need exactly 3"))
        self.assertTrue(tt.tr_msg(first, "de").startswith("Du brauchst genau 3"))
        self.assertEqual(tt.tr_msg("plain", "de"), "plain")
        self.assertEqual(tt.tr_msg(first, "xx"), str(first))     # unbekannte Sprache -> Englisch


class GuideLineTests(unittest.TestCase):
    def test_member_panels_carry_guide_line_admin_panel_not(self):
        for kind in panels.GUIDE_ANCHOR:
            embed, _view = panels.panel_message(kind)
            self.assertIn("🌐 Guide:", embed.description, kind)
            self.assertIn(f"?lang=ru#{panels.GUIDE_ANCHOR[kind]}", embed.description)
            self.assertLessEqual(len(embed.description), 4096)
        embed, _view = panels.panel_message("admin")
        self.assertNotIn("🌐 Guide:", embed.description)


if __name__ == "__main__":
    unittest.main()
