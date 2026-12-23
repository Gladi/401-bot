"""Tests: Übersetzungen der Nutzer-Texte (texts_i18n) und Sprachwahl - ohne Netz."""
import string
import unittest

import _testenv  # noqa: F401

from bot401.cogs.verify import both
from bot401.panels import MULTILINGUAL, PANELS, panel_message
from bot401.texts import LANGS, TR, T, lang_of, multi, tl, tu

# Grenzen von Discord: Formular-Titel und Feldname 45, Feldbeschreibung 100, Knopf 80, Auswahl-Platzhalter 150
LIMITS = {"rename_title": 45, "verify_title": 45, "rename_manual_title": 45, "verify_tag": 45, "verify_name": 45,
          "verify_server": 45, "verify_shot": 45, "verify_tag_hint": 100, "verify_name_hint": 100,
          "verify_server_hint": 100, "verify_shot_hint": 100, "rename_manual_shot_hint": 100,
          "btn_manual_check": 80, "btn_resubmit": 80, "verify_pick": 150,
          # Senat, Admirale, Regeländerung (rc_modal_title mit dem längsten Regelsatznamen "Territory")
          "vote_modal_senate": 45, "vote_modal_admiral": 45, "vote_modal_edit": 45, "rc_wording_title": 45,
          "vote_f_title": 45, "vote_f_text": 45, "vote_f_options": 45, "rules_f_wording": 45, "rc_f_describe": 45,
          "vote_f_text_hint": 100, "vote_f_text_hint_ai": 100, "vote_f_options_desc": 100,
          "vote_f_options_hint": 100, "vote_f_duration": 45, "vote_f_duration_desc": 100, "vote_f_quorum": 45,
          "vote_f_quorum_desc": 100, "vote_modal_admin": 45,
          "rc_f_describe_hint": 100, "rc_f_wording_hint": 100, "rc_pick_section": 150, "rc_pick_action": 150,
          "rc_action_change": 100, "rc_action_add": 100, "rc_action_remove": 100,
          **{f"prop_b_{b}": 80 for b in ("propose", "save", "edit", "ai", "original", "cancel", "rule")},
          **{f"rc_b_{b}": 80 for b in ("propose", "wording", "ai", "cancel")},
          # Gebietswahl, RoE-Meldung, RoE-Bestätigung (Titel mit Kürzel werden mit [:45] gekürzt)
          "draft_modal_hint": 100, "decline_title": 45, "decline_reason": 45, "report_target": 45,
          "report_target_hint": 100, "report_player": 45, "report_player_hint": 100, "report_rule": 45,
          "report_description": 45, "report_shots": 45, "report_shots_hint": 100, "roe_check": 45,
          "roe_check_hint": 100, "roe_comment": 45, "report_pick": 150, "roe_pick": 150}


def fields(text: str):
    return sorted(f for _, f, _, _ in string.Formatter().parse(text) if f)


class TranslationTest(unittest.TestCase):
    def test_all_languages_have_the_same_keys(self):
        self.assertEqual(set(TR), set(LANGS) - {"en"})
        from bot401.texts_i18n import TR_MIRROR
        mirror_only = set(TR_MIRROR["de"]) - set(TR["fr"])          # deutscher Spiegel der Gebietswahl: nur de
        keys = set(TR["de"]) - mirror_only
        for lang, texts in TR.items():
            self.assertEqual(set(texts) - (mirror_only if lang == "de" else set()), keys, lang)
        self.assertTrue(set(TR["de"]) <= set(T), set(TR["de"]) - set(T))
        self.assertEqual(set(TR_MIRROR), {"de"})

    def test_placeholders_markdown_and_lines_match_english(self):
        for lang, texts in TR.items():
            for key, text in texts.items():
                with self.subTest(lang=lang, key=key):
                    self.assertEqual(fields(text), fields(T[key]))
                    self.assertEqual(text.count("**"), T[key].count("**"))
                    self.assertEqual(text.count("\n"), T[key].count("\n"))

    def test_discord_limits(self):
        for lang in LANGS:
            for key, limit in LIMITS.items():
                self.assertLessEqual(len(tl(lang, key)), limit, f"{lang} {key}")

    def test_button_names_in_texts_match_the_buttons(self):
        for lang in LANGS:
            self.assertIn(f"**{tl(lang, 'btn_manual_check')}**", tl(lang, "rename_manual_hint"), lang)
            self.assertIn(f"**{tl(lang, 'btn_manual_check')}**", tl(lang, "verify_manual_hint"), lang)
            self.assertIn(f"**{tl(lang, 'btn_resubmit')}**", tl(lang, "reject_first"), lang)
            # Senat/Admirale/Regeländerung: Knopfnamen in den Hinweisen wie auf dem Knopf
            self.assertIn(f"**{tl(lang, 'rc_b_wording')}**", tl(lang, "rc_need_wording", section="1A"), lang)
            self.assertIn(f'"{tl(lang, "rc_action_add")}"', tl(lang, "rules_err_label_changed"), lang)
            self.assertIn(f"**{tl(lang, 'prop_b_ai')}**", tl(lang, "prop_ai_bad_answer"), lang)
            self.assertIn(f"**{tl(lang, 'prop_b_edit')}**", tl(lang, "prop_ai_bad_answer"), lang)
            self.assertIn(f"**{tl(lang, 'prop_b_rule')}**", tl(lang, "prop_rule_switch", rules="RoE"), lang)
            for topic in ("RoE", "Territory", "Other"):                 # Themen-Knöpfe bleiben englisch
                self.assertIn(f"**{topic}**", tl(lang, "prop_pick_topic_ai"), lang)
                self.assertIn(f"**{topic}**", tl(lang, "prop_pick_topic"), lang)
            self.assertLessEqual(len(tl(lang, "rc_modal_title", ruleset="Territory")), 45, lang)
            # Gebietswahl: der Knopf "Confirm anyway" bleibt englisch
            self.assertIn("**Confirm anyway**", tl(lang, "draft_isolates_warning", names="X"), lang)
            self.assertIn("**Confirm anyway**", tl(lang, "draft_stranded_warning", names="X"), lang)
            self.assertLessEqual(len(tl(lang, "draft_modal_label", count=12)), 45, lang)
            # die öffentlichen Panel-Knöpfe bleiben englisch
            self.assertIn("**Update name**", tl(lang, "panel_name_text"), lang)
            self.assertIn("**Verify**", tl(lang, "panel_verify_text"), lang)


class LanguageTest(unittest.TestCase):
    def test_lang_of_discord_locales(self):
        self.assertEqual(lang_of("de"), "de")
        self.assertEqual(lang_of("es-ES"), "es")
        self.assertEqual(lang_of("es-419"), "es")
        self.assertEqual(lang_of("en-US"), "en")
        self.assertEqual(lang_of("pt-BR"), "en")          # nicht übersetzt -> Englisch
        self.assertEqual(lang_of(None), "en")

    def test_tl_falls_back_to_english(self):
        self.assertEqual(tl("en", "rename_done", nick="X"), T["rename_done"].format(nick="X"))
        self.assertEqual(tl("xx", "rename_done", nick="X"), T["rename_done"].format(nick="X"))
        self.assertEqual(tl("de", "admin_only"), T["admin_only"])      # Admin-Text: nur Englisch
        self.assertIn("**X**", tl("de", "rename_done", nick="X"))

    def test_tu_uses_the_clicking_persons_language(self):
        class Click:
            def __init__(self, locale):
                self.locale = locale
        self.assertEqual(tu(Click("de"), "draft_not_active"), TR["de"]["draft_not_active"])
        self.assertEqual(tu(Click("ru"), "report_own"), TR["ru"]["report_own"])
        self.assertEqual(tu(Click("pt-BR"), "roe_unchecked"), T["roe_unchecked"])
        self.assertEqual(tu(object(), "error"), T["error"])              # ohne locale: Englisch

    def test_multilingual_panels(self):
        for kind in MULTILINGUAL:
            embed, _view = panel_message(kind)
            self.assertLessEqual(len(embed.description), 4096)
            for lang in LANGS[1:]:
                self.assertIn(tl(lang, PANELS[kind][2]), embed.description)
        embed, _view = panel_message("report")                          # andere Panels bleiben englisch
        self.assertTrue(embed.description.startswith(T[PANELS["report"][2]]))   # + Guide-Zeile (Paket 1.3)
        self.assertTrue(multi("panel_name_text").startswith(T["panel_name_text"]))

    def test_ticket_text_in_both_languages(self):
        text = both("de", "ticket_intro", user="<@1>", approvers=("approvers_alliance", {"tag": "ABC"}))
        self.assertTrue(text.startswith(tl("de", "ticket_intro", user="<@1>",
                                           approvers=tl("de", "approvers_alliance", tag="ABC"))))
        self.assertIn("-# 🇬🇧 " + T["ticket_intro"].format(user="<@1>",
                                                         approvers=T["approvers_alliance"].format(tag="ABC")), text)
        english = both("en", "ticket_intro", user="<@1>", approvers=("approvers_admins", {"tag": None}))
        self.assertNotIn("-#", english)
        two_lines = both("fr", "reject_first", user="<@2>", reason="r", player="<@1>")
        self.assertTrue(all(line.startswith("-# ") for line in two_lines.split("\n")[2:]))  # jede englische Zeile klein
        self.assertEqual(both(None, "verify_already"), T["verify_already"])


if __name__ == "__main__":
    unittest.main()


class FlowLanguageTest(unittest.TestCase):
    """Formulare der Gebietswahl, RoE-Meldung und RoE-Bestätigung erscheinen in der Sprache der Person."""

    def test_forms_in_german(self):
        from bot401.cogs.draft import SubmitModal
        from bot401.cogs.reports import DeclineModal, ReportModal
        from bot401.cogs.roe import RoeModal
        self.assertEqual(SubmitModal(None, 1, 1, "ABC", 3, "de").title, TR["de"]["draft_modal_title"].format(tag="ABC"))
        self.assertEqual(ReportModal(None, "ABC", ["Hit"], "de").title, TR["de"]["report_title"].format(tag="ABC"))
        self.assertEqual(RoeModal(None, "ABC", "de").title, TR["de"]["roe_title"].format(tag="ABC"))
        self.assertEqual(DeclineModal(None, 1, "de").title, TR["de"]["decline_title"])
        self.assertEqual(RoeModal(None, "ABC").title, T["roe_title"].format(tag="ABC"))   # ohne Sprache: Englisch
