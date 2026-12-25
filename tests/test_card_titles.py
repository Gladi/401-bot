"""Card titles say what the card is: proposal (open support) vs. vote (secret count)."""
import unittest

from bot401.texts import T, t


class CardTitleTests(unittest.TestCase):
    def test_proposal_and_vote_titles(self):
        self.assertEqual(t("prop_card_title", title="Protect miners"), "📝 Proposal: Protect miners")
        self.assertEqual(t("vote_card_title", title="Protect miners"), "🗳️ Vote: Protect miners")

    def test_runoff_suffix_stays_behind_the_title(self):
        self.assertEqual(t("vote_card_title", title="X") + T["vote_runoff_suffix"], "🗳️ Vote: X (run-off)")


if __name__ == "__main__":
    unittest.main()
