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
        errors, _ = M.validate([I["A"], I["B"]], 1, set(), None, [])
        self.assertTrue(errors)
        first = errors[0]
        self.assertIsInstance(first, str)
        self.assertTrue(str(first).startswith("You need exactly 1"))
        self.assertTrue(tt.tr_msg(first, "de").startswith("Du brauchst genau 1"))
        errors, _ = M.validate([I["A"], I["B"], I["C"]], 2, set(), None, [])
        self.assertTrue(tt.tr_msg(errors[0], "fr").startswith("Choisis de 1 à 2"))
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



class FewerConfirmTests(unittest.TestCase):
    """Paket 8.1: weniger Gebiete nur mit doppelter Bestätigung; mit Fehlbestand drei Schritte."""

    def _view(self, **kw):
        import asyncio
        from unittest.mock import AsyncMock, MagicMock
        from bot401.cogs import draft
        cog = MagicMock()
        cog.confirm = AsyncMock()

        async def build():
            return draft.ConfirmView(cog, 1, 5, 3, ["a"], **kw)
        return asyncio.run(build()), cog

    def _click(self, view):
        import asyncio
        from unittest.mock import AsyncMock, MagicMock
        inter = MagicMock(locale="de")
        inter.response.edit_message = AsyncMock()
        asyncio.run(view.confirm.callback(inter))
        return inter

    def test_fewer_needs_two_clicks_before_confirm(self):
        view, cog = self._view(fewer=(1, 3))
        self.assertEqual(view.confirm.label, "Confirm anyway")
        i1 = self._click(view)
        self.assertIn("Bist du sicher", i1.response.edit_message.await_args.kwargs["content"])
        i2 = self._click(view)
        self.assertIn("Wirklich", i2.response.edit_message.await_args.kwargs["content"])
        cog.confirm.assert_not_awaited()
        self._click(view)
        cog.confirm.assert_awaited_once()

    def test_fewer_and_shortfall_ask_three_times(self):
        view, cog = self._view(short=True, fewer=(1, 3))
        for _ in range(3):
            self._click(view)
        cog.confirm.assert_not_awaited()
        self._click(view)
        cog.confirm.assert_awaited_once()

    def test_full_pick_confirms_at_once(self):
        view, cog = self._view()
        self.assertEqual(view.confirm.label, "Confirm")
        self._click(view)
        cog.confirm.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
