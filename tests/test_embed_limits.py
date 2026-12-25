"""Offline tests for R39 Part A (fix_embed_6000_limit_v2.patch):
  - All 3 >6000 reproducers pass (<= 5900, key fields preserved, zero broken mentions, '… (+N)')
  - No-Op / Byte-equality test: under the limit and without a broken mention, fit_embed() leaves
    embed.to_dict() 100% identical (including Senior's counterexample 'Asked by <@123>,\\nplease answer, thanks'
    and all 3 call sites in votes.py).
"""
import asyncio
import copy
import json
import os
import re
import tempfile
import time
import unittest
from unittest.mock import MagicMock

_TMP = tempfile.mkdtemp(prefix="r39_fit_")

import _testenv  # noqa: F401
import discord
from bot401 import db, util, votes as vt
from bot401.cogs import votes as votes_mod
from bot401.texts import LANGS, t, tl

db.DB_FILE = os.path.join(_TMP, "r39_fit.db")

MD_TEXT_3000 = ("**Section 1:** Proposal with *emphasis*, <@123456789012345678> and _notes_ for Server 401. " * 40)[:3000]
PLAIN_TEXT_3000 = ("This is a detailed Senate proposal explaining the rule rationale and examples. " * 45)[:3000]
OPTS_5 = [f"Option {i}: Detailed Server 401 choice text #{i} " + "x" * 35 for i in range(1, 6)]
ALLIANCES_24 = [f"AL{i:02d}" for i in range(1, 25)]
BROKEN_TAG_RE = re.compile(r"<(?:@!?|@&|#|t:)\d*(?!>)[^>\s]*$")


def assert_no_broken_mentions(tc: unittest.TestCase, embed: discord.Embed):
    d = embed.to_dict()
    parts = [("title", d.get("title", "")), ("description", d.get("description", "")),
             ("footer", (d.get("footer") or {}).get("text", ""))]
    for i, f in enumerate(d.get("fields") or []):
        parts.append((f"field[{i}].name", f.get("name", "")))
        parts.append((f"field[{i}].value", f.get("value", "")))
    for label, text in parts:
        last_open = text.rfind("<")
        if last_open != -1:
            tc.assertIn(">", text[last_open:], f"Broken Discord tag in {label}: {text[last_open:]!r}")
        tc.assertIsNone(BROKEN_TAG_RE.search(text), f"Broken mention regex in {label}: {text[-40:]!r}")


class EmbedFitV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def setUp(self):
        with db._conn() as conn:
            for tbl in ("vote_ballots", "votes", "vote_support", "vote_proposals"):
                conn.execute(f"DELETE FROM {tbl}")

    def test_1_proposal_draft_preview_fits_and_preserves_key_fields(self):
        async def run():
            for lang in LANGS:
                pd = votes_mod.ProposalDraft("senate", "ABCDEF", "roe", None, "T" * 100, MD_TEXT_3000, OPTS_5, lang=lang)
                pd.title, pd.text, pd.ai_wording, pd.ai_error = "Revised " + "T" * 92, MD_TEXT_3000, True, "bad_answer"
                pd.rule_change, pd.can_switch, pd.ruleset, pd.sections = True, True, "roe", ["1.1", "2.3"]
                pd.notes = pd.notes_local = ["Note " + "a" * 330] * 3
                e = votes_mod.ProposalDraftView(MagicMock(), 123456789012345678, pd).embed()
                self.assertLessEqual(len(e), 5900, f"ProposalDraftView[{lang}] len={len(e)}")
                assert_no_broken_mentions(self, e)
                self.assertEqual(e.title, tl(lang, "prop_preview_title", title=pd.title)[:256])
                by_name = {f.name: f.value for f in e.fields}
                for opt in OPTS_5:
                    self.assertIn(opt, by_name[tl(lang, "vote_f_options")])
                self.assertEqual(e.footer.text, tl(lang, "prop_preview_footer_ai"))

        asyncio.run(run())

    def test_2_proposal_card_fits_preserves_options_status_footer_and_clean_mentions(self):
        async def run():
            vcog = votes_mod.VotesCog.__new__(votes_mod.VotesCog)
            vcog.bot = MagicMock()
            guild = MagicMock(id=401)
            guild.get_channel = guild.get_channel_or_thread = MagicMock(return_value=None)
            pid = await db.create_proposal(
                401, "senate", 123456789012345678, "ABCDEF", "Proposal Title 401", PLAIN_TEXT_3000,
                json.dumps(OPTS_5), True,
            )
            await db.update_proposal(
                pid,
                review=json.dumps({
                    "topic": "roe", "ai": True, "rule_change": True, "ruleset": "roe", "sections": ["1.1", "2.3"],
                    "notes": ["AI advisory note about RoE implications and consistency. " * 10] * 3,
                }),
            )
            for i in range(48):
                await db.set_support(pid, 100000000000000000 + i, ALLIANCES_24[i % 24], "for")
                await db.set_support(pid, 200000000000000000 + i, ALLIANCES_24[i % 24], "against")
            if hasattr(db, "mark_support"):
                for i in range(48):
                    await db.set_support(pid, 300000000000000000 + i, ALLIANCES_24[i % 24], "for")
                    await db.mark_support(pid, 300000000000000000 + i, False)
            p = await db.get_proposal(pid)
            p["edits"], p["note"] = 2, "Notice: " + "N" * 800
            e, _v = await vcog.card(guild, p)
            self.assertLessEqual(len(e), 5900, f"VotesCog.card len={len(e)}")
            assert_no_broken_mentions(self, e)
            self.assertEqual(e.title, "📝 Proposal: Proposal Title 401")
            by_name = {f.name: f.value for f in e.fields}
            for opt in OPTS_5:
                self.assertIn(opt, by_name[t("vote_f_options")])
            self.assertNotIn("…", by_name[t("vote_card_status")])
            self.assertIn(f"PROP-{pid:04d}", e.footer.text)

        asyncio.run(run())

    def test_3_open_vote_result_fits_preserves_result_outcome_footer_and_clean_mentions(self):
        async def run():
            vcog = votes_mod.VotesCog.__new__(votes_mod.VotesCog)
            vcog.bot = MagicMock()
            guild = MagicMock(id=401)
            guild.get_channel = guild.get_channel_or_thread = MagicMock(return_value=None)
            pid = await db.create_proposal(
                401, "admin", 123456789012345678, "ABCDEF", "Open Admin Poll 401", PLAIN_TEXT_3000,
                json.dumps(OPTS_5), False,
            )
            p = await db.get_proposal(pid)
            seats = {str(100000000000000000 + i): ALLIANCES_24[i % 24] for i in range(48)}
            vid = await db.create_vote(
                401, "admin", pid, "Open Admin Poll 401", json.dumps(OPTS_5), False,
                time.time() - 172800, time.time(), json.dumps(ALLIANCES_24), "check", json.dumps(seats),
            )
            await db.update_vote(vid, settings=json.dumps({"mode": "open", "voters": "senate", "quorum": True}))
            v = await db.get_vote(vid)
            voters = [(100000000000000000 + i, ALLIANCES_24[i % 24], i % 5) for i in range(250)]
            res = {
                "counts": [50, 50, 50, 50, 50], "total": 250, "eligible": 250,
                "participation": 1.0, "winner": 0, "tie": [], "quorum": True, "tag": vt.TAG_PASSED, "voters": voters,
            }
            e, _ = await vcog.vote_message(guild, v, p, result=res)
            self.assertLessEqual(len(e), 5900, f"VotesCog.vote_message(open) len={len(e)}")
            assert_no_broken_mentions(self, e)
            self.assertEqual(e.title, "🗳️ Vote: Open Admin Poll 401")
            by_name = {f.name: f.value for f in e.fields}
            for opt in OPTS_5:
                self.assertIn(opt, by_name[t("vote_f_result")])
            self.assertIn("250", by_name[t("vote_f_participation")])
            self.assertNotIn("…", by_name[t("vote_f_outcome")])
            self.assertIn("VOTE-", e.footer.text)
            open_vals = [f.value for f in e.fields if any(opt[:15] in f.name for opt in OPTS_5)]
            self.assertTrue(any("… (+" in val for val in open_vals), f"Missing '… (+N)' in {open_vals}")

        asyncio.run(run())

    def test_4_noop_byte_identical_under_limit_for_mention_prose_and_all_3_builders(self):
        """Review 39 Section 2: under limit & no broken mention -> embed.to_dict() BEFORE == AFTER."""
        self.assertTrue(hasattr(util, "fit_embed"), "util.fit_embed missing")

        # 4a. Senior's exact counterexample (RED on R38-v1, GREEN on R39-v2!)
        e = discord.Embed(title="Short", description="Normal description.")
        e.add_field(name="Info", value="Asked by <@123>,\nplease answer, thanks", inline=False)
        before = copy.deepcopy(e.to_dict())
        util.fit_embed(e)
        self.assertEqual(e.to_dict(), before, "fit_embed altered a valid field under limit!")

        # 4b. Broken mention under limit STILL gets repaired
        eb = discord.Embed(title="Short", description="Normal.")
        eb.add_field(name="Supporters", value="<@100000000000000001>, <@10000000000", inline=False)
        util.fit_embed(eb)
        assert_no_broken_mentions(self, eb)
        self.assertEqual(eb.fields[0].value, "<@100000000000000001> …")

        # 4c. All 3 call sites in votes.py: idempotent / byte-identical on normal inputs under limit
        async def run():
            # ProposalDraftView.embed
            pd = votes_mod.ProposalDraft("senate", "NOX", "roe", None, "Short title", "Short text.", ["Yes", "No"], lang="de")
            e1 = votes_mod.ProposalDraftView(MagicMock(), 123, pd).embed()
            b1 = copy.deepcopy(e1.to_dict())
            util.fit_embed(e1)
            self.assertEqual(e1.to_dict(), b1)

            # VotesCog.card
            vcog = votes_mod.VotesCog.__new__(votes_mod.VotesCog)
            vcog.bot = MagicMock()
            guild = MagicMock(id=401)
            guild.get_channel = guild.get_channel_or_thread = MagicMock(return_value=None)
            pid = await db.create_proposal(401, "senate", 123, "NOX", "Short title", "Short text.", json.dumps(["Yes", "No"]), True)
            await db.set_support(pid, 456, "KRN", "for")
            p = await db.get_proposal(pid)
            e2, _ = await vcog.card(guild, p)
            b2 = copy.deepcopy(e2.to_dict())
            util.fit_embed(e2)
            self.assertEqual(e2.to_dict(), b2)

            # VotesCog.vote_message (running + open result)
            vid = await db.create_vote(401, "admin", pid, "Short title", json.dumps(["Yes", "No"]), False,
                                       time.time(), time.time() + 3600, json.dumps(["NOX", "KRN"]), "chk", json.dumps({"456": "KRN"}))
            await db.update_vote(vid, settings=json.dumps({"mode": "open", "voters": "senate", "quorum": True}))
            v = await db.get_vote(vid)
            e3, _ = await vcog.vote_message(guild, v, p)
            b3 = copy.deepcopy(e3.to_dict())
            util.fit_embed(e3)
            self.assertEqual(e3.to_dict(), b3)

            res = {"counts": [1, 0], "total": 1, "eligible": 2, "participation": 0.5,
                   "winner": 0, "tie": [], "quorum": True, "tag": vt.TAG_PASSED, "voters": [(456, "KRN", 0)]}
            e4, _ = await vcog.vote_message(guild, v, p, result=res)
            b4 = copy.deepcopy(e4.to_dict())
            util.fit_embed(e4)
            self.assertEqual(e4.to_dict(), b4)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
