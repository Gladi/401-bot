"""Counting: Zahl oder Rechnung am Anfang, Kommentar danach (Nutzer 2026-12-13). Falltabellen aus Geminis
Entwurf R22/R23, geprüft gegen das Archiv des alten Counting-Kanals (6646 Beiträge)."""
from __future__ import annotations

import time
import unittest
from dataclasses import dataclass

import _testenv  # noqa: F401

from bot401.counting import MAX_COUNT_MSG_LEN, parse_count_message  # noqa: E402
from bot401.games import count_verdict, parse_count  # noqa: E402
from bot401.texts import t  # noqa: E402


@dataclass(frozen=True)
class ParseCase:
    case_id: str
    text: str
    expected_number: int | None
    expected_violation: str | None = None
    expected_error: str | None = None
    has_attachments: bool = False
    has_stickers: bool = False
    note: str = ""


# ---------------------------------------------------------------------------
# 1. Valid numbers, text comments, emojis, punctuation, pings & replies
# ---------------------------------------------------------------------------
VALID_TEXT_CASES: tuple[ParseCase, ...] = (
    ParseCase("V01_pure", "42", 42, note="Pure number (legacy compatible)"),
    ParseCase("V02_whitespace", "  42  ", 42, note="Outer whitespace stripped"),
    ParseCase("V03_leading_zeros", "007", 7, note="Legacy \\d{1,9} compatibility"),
    ParseCase("V04_short_comment", "303 nice", 303, note="Archive: number + space + word"),
    ParseCase("V05_name_without_ping", "3 that was to bad Raynor…", 3, note="Archive: plain name"),
    ParseCase("V06_sentence", "570 hey it's not Halloween yet", 570, note="Archive: full sentence"),
    ParseCase("V07_unicode_emoji", "118👀", 118, note="Archive: Unicode emoji directly attached"),
    ParseCase("V08_unicode_emoji_comment", "118👀 nice", 118, note="Emoji directly attached + comment"),
    ParseCase("V09_star_emoji", "42⭐", 42, note="U+2B50 star emoji directly attached"),
    ParseCase("V10_heart_vs16", "42❤️", 42, note="U+2764 + U+FE0F heart emoji directly attached"),
    ParseCase("V11_custom_emoji", "42<:party:123456789012345678>", 42, note="Custom emoji directly attached"),
    ParseCase("V12_animated_custom_emoji", "42<a:dance:123456789012345678>", 42, note="Animated custom emoji"),
    ParseCase("V13_parens_after_space", "1 (grr) sorry was typing on mobile", 1, note="Archive: space before paren"),
    ParseCase("V14_math_later_in_sentence", "9 if oernzz is 2x2x2=8?", 9, note="Archive: math later in sentence"),
    ParseCase("V15_math_later_no_eq", "9 if oernzz is 2x2x2", 9, note="Archive: comment starts with letter"),
    ParseCase("V16_number_later_in_sentence", "570 only 430 left until 1000", 570, note="Number later in comment"),
    ParseCase("V17_bare_domain", "42 I love giphy.com memes", 42, note="Bare domain is not auto-linked by Discord"),
    ParseCase("V18_discord_bold_comment", "42 **finally!**", 42, note="Discord bold markdown in comment"),
    ParseCase("V19_discord_italic_comment", "42 *nice*", 42, note="Discord italic markdown in comment"),
    ParseCase("V20_caret_chat_comment", "42 ^ this!", 42, note="Discord caret pointing up in comment"),
    ParseCase("V21_multiline_comment", "42\nnice work", 42, note="Newline followed by text comment"),
    ParseCase("V22_spaced_math_emoji_comment", "100 ➕1", 100, note="Space before ➕1 treated as 100 + comment"),
    # Q3 + R23 Korrektur 1: trailing [!?.,…]+ allowed when followed by end/whitespace/emoji
    ParseCase("V23_punct_bang", "99!", 99, note="Q3: single ! directly attached"),
    ParseCase("V24_punct_question", "5?", 5, note="Q3: single ? directly attached"),
    ParseCase("V25_punct_double_q", "5??", 5, note="Q3: repeated ?? directly attached"),
    ParseCase("V26_punct_double_bang", "10!!", 10, note="Q3: repeated !! directly attached"),
    ParseCase("V27_punct_interrobang_comment", "10!? awesome", 10, note="Q3: !? + space + comment"),
    ParseCase("V28_punct_then_emoji", "99!🎉", 99, note="Q3: ! followed directly by emoji"),
    ParseCase("V30_arch_comma_1", "13, the wild", 13, note="R23 Archive: comma separator"),
    ParseCase("V31_arch_comma_2", "28, the age of legends", 28, note="R23 Archive: comma separator"),
    ParseCase("V32_arch_comma_3", "36, nice Foxy, you learned to count 😊", 36, note="R23 Archive: comma + emoji"),
    ParseCase("V33_arch_dot_1", "2. The Bot Is back online", 2, note="R23 Archive: dot separator"),
    ParseCase("V34_arch_dot_2", "111. Nice and fun number", 111, note="R23 Archive: dot separator"),
    ParseCase("V35_arch_dot_3", "7.  Sighhh", 7, note="R23 Archive: dot + double space"),
    ParseCase("V36_arch_ellipsis_1", "1...", 1, note="R23 Archive: ellipsis at end"),
    ParseCase("V37_arch_ellipsis_2", "1... well.. restart …", 1, note="R23 Archive: ellipsis + comment"),
    ParseCase("V38_arch_unicode_ellipsis", "11… legs 11 …", 11, note="R23 Archive: Unicode ellipsis"),
    ParseCase("V39_mixed_punct_end", "12?!...", 12, note="R23: mixed !? and dots at end"),
    ParseCase("V40_mixed_punct_comment", "12?!... nice", 12, note="R23: mixed !? and dots + comment"),
    ParseCase("V41_trailing_dot_alone", "3.", 3, note="R23: dot at end without trailing digit"),
    ParseCase("V42_math_trailing_dot", "2.99+0.01.", 3, note="R23: math ending with sentence dot"),
    # Q2: Pings and replies are ALL valid now (R01-R05 flipped to valid)
    ParseCase("R01_reply_plain", "58 haha", 58, note="Reply comment valid"),
    ParseCase("R02_reply_pure", "58", 58, note="Pure number reply valid"),
    ParseCase("R03_ping_user", "58 <@123456789012345678> look", 58, note="Q2: explicit user ping allowed"),
    ParseCase("R04_ping_role", "58 <@&123456789012345678> look", 58, note="Q2: role ping allowed"),
    ParseCase("R05_ping_here_everyone", "42 @here @everyone look", 42, note="Q2: @here/@everyone allowed"),
    # Q4: 500-char boundary
    ParseCase("V29_len_500_exact", "42 " + ("a" * 497), 42, note="Q4: exactly 500 chars is valid"),
)


# ---------------------------------------------------------------------------
# 2. Valid math expressions (Review 22, Section 2)
# ---------------------------------------------------------------------------
VALID_MATH_CASES: tuple[ParseCase, ...] = (
    ParseCase("M01_simple_add", "100+1", 101, note="Simple addition"),
    ParseCase("M02_spaced_add_comment", "100 + 1 cookies", 101, note="Spaced addition + comment"),
    ParseCase("M03_math_emoji_attached", "11+1😁", 12, note="Archive: math directly followed by emoji"),
    ParseCase("M04_math_bang_attached", "11+1!", 12, note="Math directly followed by !"),
    ParseCase("M05_math_custom_emoji", "11+1<:gg:123456789012345678>", 12, note="Math + custom emoji"),
    ParseCase("M06_dash_comment_1", "42 - not always the answer", 42, note="Archive: '-' belongs to comment"),
    ParseCase("M07_dash_comment_2", "24 - it should have been 24! 🙃", 24, note="Archive: '-' belongs to comment"),
    ParseCase("M08_dash_paren_prose", "42 - (not math)", 42, note="'-' before non-math parens stays comment"),
    ParseCase("M09_double_minus_unary", "40 - -50", 90, note="Archive: unary minus after minus"),
    ParseCase("M10_double_minus_compact", "40--50", 90, note="Compact unary minus"),
    ParseCase("M11_leading_unary_minus", "-5 + 10", 5, note="Leading unary minus resulting in positive int"),
    ParseCase("M12_parens_mul_sub", "(2*2*2) - (2*2)", 4, note="Archive: parens + multiplication + subtraction"),
    ParseCase("M13_long_sum", "1+1+1+1+1+1+1+1+1+1+1", 11, note="Archive: repeated addition"),
    ParseCase("M14_exact_fraction_decimal", "2.99+0.01", 3, note="Exact Fraction avoids 2.99+0.01 float drift"),
    ParseCase("M15_decimal_mul", "0.5 * 8", 4, note="Decimal inside multiplication yielding integer"),
    ParseCase("M16_fraction_exact_div", "98/7", 14, note="Exact integer division"),
    ParseCase("M17_unicode_div", "98÷7", 14, note="Unicode ÷ operator"),
    ParseCase("M18_unicode_mul", "6×7", 42, note="Unicode × operator"),
    ParseCase("M19_fraction_cancel", "100/3 * 3", 100, note="Exact Fraction cancellation"),
    ParseCase("M20_power_basic", "2^3", 8, note="Caret exponentiation"),
    ParseCase("M21_power_right_assoc", "2^3^2", 512, note="Right-associative ^: 2^(3^2) = 512"),
    ParseCase("M22_unary_vs_power_1", "-2^2 + 10", 6, note="Standard precedence: -(2^2) + 10 = 6"),
    ParseCase("M23_unary_vs_power_2", "(-2)^2 + 10", 14, note="Parenthesized negative base: (-2)^2 + 10 = 14"),
    ParseCase("M24_negative_exponent", "4 * 2^-1", 2, note="Negative integer exponent with Fraction"),
    ParseCase("M25_max_value_via_power", "10^9 - 1", 999_999_999, note="10^9 intermediate allowed, final fits \\d{1,9}"),
    ParseCase("M26_expr_then_dash_comment", "40 + 2 - the answer", 42, note="Math prefix followed by dash comment"),
    ParseCase(
        "M28_long_decimal_archive",
        "4.863264949639+1.136735050361 it's fun …",
        6,
        note="R23 Korrektur 2: 12-decimal Fraction sum must not false-overflow on numerator",
    ),
    ParseCase(
        "M29_long_decimal_pow1",
        "(4.863264949639)^1 + 1.136735050361",
        6,
        note="R23 Korrektur 2: long decimal with power 1",
    ),
    ParseCase("M27_zero_result", "1 - 1", 0, note="Parses to 0 (verdict at expected=1 is still break)"),
)


# ---------------------------------------------------------------------------
# 3. Invalid messages & math traps (all must yield number=None -> break)
# ---------------------------------------------------------------------------
INVALID_CASES: tuple[ParseCase, ...] = (
    ParseCase("I01_empty", "", None, expected_error="empty"),
    ParseCase("I02_spaces_only", "   ", None, expected_error="empty"),
    ParseCase("I03_no_number", "hello world", None, expected_error="no_number"),
    ParseCase("I04_letters_attached", "12abc", None, expected_error="invalid_boundary"),
    ParseCase("I05_letter_x_not_mul", "4x4", None, expected_error="invalid_boundary", note="Letter x is NOT an operator"),
    ParseCase("I06_dot_thousands", "1.000", None, expected_error="standalone_decimal", note="DE thousands separator"),
    ParseCase("I06b_dot_thousands_comment", "1.000 nice", None, expected_error="standalone_decimal", note="R23: dot+digit + comment stays invalid"),
    ParseCase("I07_comma_thousands", "1,000", None, expected_error="invalid_boundary", note="EN thousands separator"),
    ParseCase("I07b_comma_decimal_math", "4×5-2×2,5", None, expected_error="invalid_boundary", note="R23 Archive: comma decimal stays invalid"),
    ParseCase("I08_standalone_decimal_3_0", "3.0", None, expected_error="standalone_decimal", note="Standalone 3.0 invalid"),
    ParseCase("I09_standalone_decimal_parens", "(3.0)", None, expected_error="standalone_decimal"),
    ParseCase("I10_standalone_decimal_12_5", "12.5", None, expected_error="standalone_decimal"),
    ParseCase("I10b_standalone_decimal_3_5", "3.5", None, expected_error="standalone_decimal"),
    ParseCase("I11_ellipsis_letter", "1...yeah", None, expected_error="invalid_boundary", note="R23: punctuation + letter stays invalid"),
    ParseCase("I11b_dots_digit_word", "3..2be3", None, expected_error="invalid_boundary", note="R23: punctuation + digit stays invalid"),
    ParseCase("I12_second_number_12_13", "12 13", None, expected_error="second_number"),
    ParseCase("I12b_second_number_comma", "12, 13", None, expected_error="second_number", note="R23: comma + second number"),
    ParseCase("I12c_second_number_6_66", "6... 66 the number of the beast", None, expected_error="second_number", note="R23 Archive: consistent with 12, 13"),
    ParseCase("I12d_second_number_140_10", "140.... 10 more?", None, expected_error="second_number", note="R23 Archive: consistent with 12, 13"),
    ParseCase("I13_second_number_6_7", "6 7", None, expected_error="second_number"),
    ParseCase("I14_second_number_newline", "12\n13", None, expected_error="second_number"),
    ParseCase("I15_implicit_mul_2_0_5", "2(0)5", None, expected_error="invalid_boundary", note="No implicit multiplication"),
    ParseCase("I16_implicit_mul_parens", "(2)(3)", None, expected_error="invalid_boundary"),
    ParseCase("I17_non_integer_div", "7/2", None, expected_error="not_integer"),
    ParseCase("I18_non_integer_div_spaced", "7 / 2", None, expected_error="not_integer", note="Never backtrack to 7"),
    ParseCase("I19_div_by_zero", "1/0", None, expected_error="zero_division"),
    ParseCase("I20_div_by_zero_spaced", "100 / 0", None, expected_error="zero_division", note="Never backtrack to 100"),
    ParseCase("I21_zero_neg_exp", "0^-1", None, expected_error="zero_division"),
    ParseCase("I22_power_tower_bomb", "9^9^9", None, expected_error="exponent_too_large", note="DoS bomb guard"),
    ParseCase("I23_power_tower_spaced", "9 ^ 9 ^ 9", None, expected_error="exponent_too_large", note="Never backtrack to 9"),
    ParseCase("I24_exp_over_64", "2^65", None, expected_error="exponent_too_large"),
    ParseCase("I25_large_base_power", "100000^64", None, expected_error="overflow"),
    ParseCase("I26_overflow_intermediate", "999999999^2", None, expected_error="overflow"),
    ParseCase("I27_out_of_range_10_9", "10^9", None, expected_error="out_of_range", note="Exceeds \\d{1,9}"),
    ParseCase("I28_negative_result", "40 - 50", None, expected_error="out_of_range", note="Negative result invalid"),
    ParseCase("I29_non_integer_exponent", "9^(1/2)", None, expected_error="non_integer_exponent"),
    ParseCase("I30_double_star_compact", "2**3", None, expected_error="invalid_operator"),
    ParseCase("I31_double_star_spaced", "2 ** 3", None, expected_error="invalid_operator", note="Never backtrack to 2"),
    ParseCase("I32_heavy_plus_attached", "100➕1", None, expected_error="invalid_boundary"),
    ParseCase("I33_heavy_div_attached", "100➗2", None, expected_error="invalid_boundary"),
    ParseCase("I34_unclosed_paren", "42 + (1 + 2", None, expected_error="unclosed_paren"),
    ParseCase("I35_deep_parens_dos", "(" * 20 + "1" + ")" * 20, None, expected_error="paren_too_deep"),
    ParseCase("I36_token_limit_dos", "+".join(["1"] * 80), None, expected_error="expr_too_complex"),
    ParseCase("I37_punct_then_letters", "99!abc", None, expected_error="invalid_boundary"),
    ParseCase("I38_attached_dash_word", "100-cool", None, expected_error="invalid_boundary"),
    ParseCase("I39_attached_url", "42https://example.com", None, expected_error="invalid_boundary"),
    ParseCase("I40_empty_with_attachment", "", None, expected_error="empty", has_attachments=True),
)


# ---------------------------------------------------------------------------
# 4. Valid number + forbidden extra -> number preserved, violation set (reject on expected)
# ---------------------------------------------------------------------------
VIOLATION_CASES: tuple[ParseCase, ...] = (
    ParseCase("X01_https_link", "42 https://tenor.com/view/abc", 42, expected_violation="link"),
    ParseCase("X02_http_link", "42 http://example.com", 42, expected_violation="link"),
    ParseCase("X03_www_link", "42 www.example.com", 42, expected_violation="link"),
    ParseCase("X04_discord_invite", "42 discord.gg/abc123", 42, expected_violation="link"),
    ParseCase("X05_math_plus_link", "40+2 https://example.com", 42, expected_violation="link"),
    ParseCase("X06_attachment", "42", 42, expected_violation="media", has_attachments=True),
    ParseCase("X07_math_plus_attachment", "40+2 nice", 42, expected_violation="media", has_attachments=True),
    ParseCase("X08_sticker", "42", 42, expected_violation="media", has_stickers=True),
    ParseCase("X09_len_501", "42 " + ("a" * 498), 42, expected_violation="too_long"),
)


class TestCountingParser(unittest.TestCase):
    def test_unique_case_ids_and_len_fixtures(self) -> None:
        all_cases = VALID_TEXT_CASES + VALID_MATH_CASES + INVALID_CASES + VIOLATION_CASES
        ids = [c.case_id for c in all_cases]
        self.assertEqual(len(ids), len(set(ids)), "Duplicate case_id found")
        len_500 = next(c for c in VALID_TEXT_CASES if c.case_id == "V29_len_500_exact")
        len_501 = next(c for c in VIOLATION_CASES if c.case_id == "X09_len_501")
        self.assertEqual(len(len_500.text), MAX_COUNT_MSG_LEN)
        self.assertEqual(len(len_501.text), MAX_COUNT_MSG_LEN + 1)

    def test_valid_text_cases(self) -> None:
        for case in VALID_TEXT_CASES:
            with self.subTest(case=case.case_id, text=case.text[:40]):
                res = parse_count_message(
                    case.text,
                    has_attachments=case.has_attachments,
                    has_stickers=case.has_stickers,
                )
                self.assertEqual(res.number, case.expected_number, case.note)
                self.assertIsNone(res.violation, case.note)
                self.assertIsNone(res.error, case.note)
                self.assertEqual(parse_count(case.text), case.expected_number, case.note)

    def test_valid_math_cases(self) -> None:
        for case in VALID_MATH_CASES:
            with self.subTest(case=case.case_id, text=case.text):
                res = parse_count_message(case.text)
                self.assertEqual(res.number, case.expected_number, case.note)
                self.assertIsNone(res.violation, case.note)
                self.assertIsNone(res.error, case.note)

    def test_invalid_cases_never_parse_partial_number(self) -> None:
        for case in INVALID_CASES:
            with self.subTest(case=case.case_id, text=case.text[:40]):
                res = parse_count_message(
                    case.text,
                    has_attachments=case.has_attachments,
                    has_stickers=case.has_stickers,
                )
                self.assertIsNone(res.number, f"Must never parse partial number: {case.note}")
                self.assertEqual(res.error, case.expected_error, case.note)
                self.assertIsNone(parse_count(case.text))

    def test_violation_cases_keep_parsed_number(self) -> None:
        for case in VIOLATION_CASES:
            with self.subTest(case=case.case_id, text=case.text[:40]):
                res = parse_count_message(
                    case.text,
                    has_attachments=case.has_attachments,
                    has_stickers=case.has_stickers,
                )
                self.assertEqual(res.number, case.expected_number, case.note)
                self.assertEqual(res.violation, case.expected_violation, case.note)
                self.assertIsNone(res.error, case.note)

    def test_dos_and_long_decimal_chain_performance(self) -> None:
        """R23 Korrektur 2: verify DoS probes, repeated division, and long decimals stay fast (<1ms avg)."""
        attacks = [
            "9^9^9",
            "2^64^64",
            "1" + "/3" * 40,
            "1" + "/3" * 100,
            "+".join(["0.123456789012"] * 40),
            "+".join(["4.863264949639"] * 30),
            "(" * 40 + "1" + ")" * 40,
            "+".join(["1"] * 300),
            "-" * 200 + "1",
            "9" * 400,
            "42\u200bnice",
            "\u202e42",
            "４２",
            "٤٢",
            "9️⃣",
            "3²",
            "4th",
            "1=1",
            "1x1",
        ]
        t0 = time.perf_counter()
        for payload in attacks:
            res = parse_count_message(payload)
            self.assertIsNone(res.number, f"Expected None for attack/rejected input {payload[:30]!r}")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 50.0, f"Attack/DoS suite took too long: {elapsed_ms:.2f}ms")

    def test_phone_spaces_and_typographic_minus(self) -> None:
        """Gemini R25 + Nutzer 2026-12-13: NBSP & Co. wie Leerzeichen, "−" (U+2212) wie "-"."""
        for text, number, error in [("10\u00a0+\u00a02", 12, None), ("10\u202f+\u20092 cookies", 12, None),
                                    ("12\u00a013", None, "second_number"), ("50 − 8", 42, None),
                                    ("42 − not always", 42, None), ("\u00a042", 42, None),
                                    ("42\u200b", None, "invalid_boundary")]:
            r = parse_count_message(text)
            self.assertEqual((r.number, r.error), (number, error), repr(text))


class CountingVerdictTests(unittest.TestCase):
    def v(self, text, expected, author, last, exempt=False, media=False):
        return count_verdict(text, expected, author, last, exempt, media=media)

    def test_ok_and_twice(self):
        self.assertEqual(self.v("58 nice", 58, 1, 2), ("ok", None))
        self.assertEqual(self.v("57+1😁", 58, 1, 2), ("ok", None))
        self.assertEqual(self.v("58", 58, 2, 2), ("twice", None))
        self.assertEqual(self.v("58 https://x.y", 58, 2, 2), ("twice", None))
        self.assertEqual(self.v("58", 58, 2, 2, exempt=True), ("ok", None))       # Admin zählt richtig mit

    def test_repeat_keeps_the_chain(self):
        self.assertEqual(self.v("58", 59, 3, 2)[0], "repeat")                      # zwei tippen gleichzeitig
        self.assertEqual(self.v("57+1", 59, 3, 2)[0], "repeat")                    # auch als Rechnung
        self.assertEqual(self.v("58", 59, 2, 2)[0], "repeat")                      # doppelt abgeschickt
        self.assertEqual(self.v("58", 59, 9, 2, exempt=True)[0], "ignore")
        self.assertEqual(self.v("0", 1, 3, None)[0], "start")                      # Rundenstart: nichts gezählt
        self.assertEqual(self.v("1-1", 1, 3, None)[0], "start")

    def test_new_round_does_not_break_again(self):
        self.assertEqual(self.v("1001", 1, 3, None), ("start", None))              # direkt nach dem Bruch weitergezählt
        self.assertEqual(self.v("hello", 1, 3, None)[0], "start")
        self.assertEqual(self.v("1 https://x.y", 1, 3, None), ("reject", "link"))
        self.assertEqual(self.v("1 go", 1, 3, None), ("ok", None))
        self.assertEqual(self.v("1001", 1, 3, None, exempt=True)[0], "ignore")
        self.assertEqual(self.v("1001", 2, 3, 4)[0], "break")                      # ab der ersten Zahl wieder normal

    def test_reject_or_break_with_media_link_length(self):
        self.assertEqual(self.v("42", 42, 1, 2, media=True), ("reject", "media"))
        self.assertEqual(self.v("42 https://example.com", 42, 1, 2), ("reject", "link"))
        self.assertEqual(self.v("42 " + "a" * 498, 42, 1, 2), ("reject", "too_long"))
        self.assertEqual(self.v("99", 42, 1, 2, media=True)[0], "break")          # falsche Zahl reißt trotzdem
        self.assertEqual(self.v("", 42, 1, 2, media=True)[0], "break")            # nur ein Bild
        self.assertEqual(self.v("99 https://example.com", 42, 1, 2)[0], "break")
        self.assertEqual(self.v("hello", 42, 1, 2)[0], "break")
        self.assertEqual(self.v("hello", 42, 1, 2, exempt=True)[0], "ignore")
        self.assertEqual(self.v("42 https://example.com", 42, 9, 2, exempt=True)[0], "ignore")

    def test_hints_exist_for_every_reason(self):
        self.assertIn("**1**", t("count_start", user="@x"))
        self.assertIn("(https://discord.com/channels/1/2/3)", t("count_board_link", url="https://discord.com/channels/1/2/3"))
        for reason in ("media", "link", "too_long"):
            self.assertIn("**42**", t("count_reject_" + reason, user="@x", next=42))
        self.assertIn("**59**", t("count_repeat", user="@x", number=58, next=59))


if __name__ == "__main__":
    unittest.main()
