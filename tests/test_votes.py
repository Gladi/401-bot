"""Senat- und Admiral-Abstimmungen: Regeln, Zeitplan, Auswertung, Verschlüsselung, Speicher (offline)."""
import base64
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import _testenv  # noqa: F401

from bot401 import db, texts, votes as vt  # noqa: E402
from bot401.cogs import votes as cog  # noqa: E402

DAY = vt.DAY


class ProposalTests(unittest.TestCase):
    def test_options(self):
        self.assertEqual(vt.parse_options(""), ["Yes", "No"])
        self.assertEqual(vt.parse_options("  A \n\n B  b \n"), ["A", "B b"])
        for text, reason in (("only one", "too_few"), ("1\n2\n3\n4\n5\n6", "too_many"), ("A\na", "twice"),
                             ("A\n" + "x" * 81, "too_long")):
            with self.assertRaises(ValueError) as ctx:
                vt.parse_options(text)
            self.assertEqual(str(ctx.exception), reason)
        self.assertTrue(vt.is_yes_no(["yes", "No"]))
        self.assertFalse(vt.is_yes_no(["A", "B"]))

    def test_support(self):
        self.assertTrue(vt.support_ok(5, 2))       # 5 dafür, 3 mehr als dagegen
        self.assertFalse(vt.support_ok(5, 3))      # nur 2 mehr 👍 als 👎
        self.assertFalse(vt.support_ok(4, 0))      # mindestens 5
        self.assertTrue(vt.support_ok(8, 5))
        self.assertTrue(vt.support_ok(2, 0, 2, 1))   # Werte aus dem Blatt Config
        self.assertFalse(vt.support_ok(6, 4, 5, 3))

    def test_similar_declined(self):
        old = [{"title": "Ban scouting in home systems", "text": "No scouting allowed.", "at": 1},
               {"title": "Something else", "text": "Totally different.", "at": 2}]
        hit = vt.similar_declined("Ban scouting in home systems!", "No scouting allowed", old)
        self.assertEqual(hit["at"], 1)
        self.assertIsNone(vt.similar_declined("New territory map", "Split zone 4", old))


class SeatTests(unittest.TestCase):
    def test_eligible(self):
        # Mitglieder im Spiel (stfc.pro) und bestätigte RoE; ohne bekannte Zahl wird niemand ausgeschlossen
        self.assertEqual(vt.eligible_alliances(["A", "B", "C"], {"A": 10, "B": 12, "C": 3}, ["A", "C"], 10), ["A"])
        self.assertEqual(vt.eligible_alliances(["A", "D"], {"A": 9}, ["A", "D"], 10), ["D"])

    def test_senate_seats_max_two_oldest(self):
        grants = [{"tag": "A", "user_id": 1, "granted_at": 3}, {"tag": "A", "user_id": 2, "granted_at": 1},
                  {"tag": "A", "user_id": 3, "granted_at": 2}, {"tag": "B", "user_id": 4, "granted_at": 1},
                  {"tag": "A", "user_id": 5, "granted_at": 0}]
        links = {1: "A", 2: "A", 3: "A", 4: "B", 5: "C"}       # 5 hat die Allianz gewechselt
        self.assertEqual(vt.senate_seats(grants, links, ["A"]), {2: "A", 3: "A"})
        self.assertEqual(vt.eligible_at_end("senate", {"2": "A", "3": "A", "9": "B"}), 3)

    def test_admiral_seats_and_changes(self):
        self.assertEqual(vt.admiral_seats({"A": 1, "B": None, "C": 3}, ["A", "B"]), {"A": 1})
        lost, gained = vt.seat_changes({"1": "A", "2": "A"}, {"1": "A", "3": "A"})
        self.assertEqual((lost, gained), ([("2", "A")], [("3", "A")]))
        lost, gained = vt.seat_changes({"A": "1"}, {"A": "7"})          # neuer Admiral: Allianz bleibt
        self.assertEqual((lost, gained), ([("A", "1")], [("A", "7")]))


class ScheduleTests(unittest.TestCase):
    def v(self, **kw):
        return {"kind": "senate", "status": "done", "start_at": 0, "end_at": 0, "roe": 0, "runoff_of": None} | kw

    def test_one_at_a_time(self):
        now = 100 * DAY
        self.assertEqual(vt.earliest_start("senate", False, [], now), now)
        self.assertIsNone(vt.earliest_start("senate", False, [self.v(status="running")], now))
        self.assertIsNone(vt.earliest_start("senate", False, [self.v(status="blocked")], now))
        self.assertEqual(vt.earliest_start("admiral", False, [self.v(status="running")], now), now)   # andere Art

    def test_gap_and_roe(self):
        now = 100 * DAY
        done = self.v(start_at=now - 5 * DAY, end_at=now - 2 * DAY, roe=1, result='{"tag": "Passed"}')
        self.assertEqual(vt.earliest_start("senate", False, [done], now), now + 5 * DAY)
        self.assertEqual(vt.earliest_start("senate", True, [done], now), now + 25 * DAY)
        # Abstand aus dem Blatt Config (Ende vor 2 Tagen): 2 Tage -> sofort, 3 -> 1 Tag, 10 -> 8 Tage; RoE-Sperre bleibt
        self.assertEqual(vt.earliest_start("senate", False, [done], now, gap_days=2), now)
        self.assertEqual(vt.earliest_start("senate", False, [done], now, gap_days=3), now + 1 * DAY)
        self.assertEqual(vt.earliest_start("senate", False, [done], now, gap_days=10), now + 8 * DAY)
        self.assertEqual(vt.earliest_start("senate", True, [done], now, gap_days=0), now + 25 * DAY)
        # die 30-Tage-Sperre gilt nur für erfolgreiche RoE-Änderungen
        for result, blocks in (('{"tag": "Declined"}', False), ('{"tag": "51% Rule Fail"}', False),
                               ('{"tag": "Finished", "winner": 1}', True), ('{"tag": "Finished", "winner": null}', False)):
            v = self.v(start_at=now - 5 * DAY, end_at=now - 2 * DAY, roe=1, result=result)
            self.assertEqual(vt.earliest_start("senate", True, [v], now), now + (25 if blocks else 5) * DAY, result)
        runoff = self.v(start_at=now - 2 * DAY, end_at=now + 1, runoff_of=1)      # zählt nicht gegen den Abstand
        self.assertEqual(vt.earliest_start("senate", False, [runoff], now), now)
        cancelled = self.v(status="cancelled", end_at=now - DAY, roe=1)
        self.assertEqual(vt.earliest_start("senate", True, [cancelled], now), now)

    def test_roe_lock_across_chambers(self):
        """RoE 1× pro Monat gilt für Senat und Admirale zusammen (Einstellung "changed by" = 3)."""
        now = 100 * DAY
        admiral_roe = self.v(kind="admiral", start_at=now - 5 * DAY, end_at=now - 2 * DAY, roe=1,
                             result='{"tag": "Passed"}')
        self.assertEqual(vt.earliest_start("senate", True, [admiral_roe], now), now + 25 * DAY)
        self.assertEqual(vt.earliest_start("senate", False, [admiral_roe], now), now)    # andere Themen: frei
        declined = admiral_roe | {"result": '{"tag": "Declined"}'}
        self.assertEqual(vt.earliest_start("senate", True, [declined], now), now)        # nichts geändert: frei
        running = self.v(kind="admiral", status="running", roe=1)
        self.assertIsNone(vt.earliest_start("senate", True, [running], now))              # erst Ergebnis abwarten
        self.assertEqual(vt.earliest_start("senate", False, [running], now), now)
        other = self.v(kind="admiral", status="running", roe=0)
        self.assertEqual(vt.earliest_start("senate", True, [other], now), now)            # keine RoE-Abstimmung
        senate_roe = admiral_roe | {"kind": "senate"}
        self.assertEqual(vt.earliest_start("admiral", True, [senate_roe], now), now + 25 * DAY)
        self.assertEqual(vt.earliest_start("admin", False, [senate_roe], now), now)      # Admin-Abstimmungen frei


class OutcomeTests(unittest.TestCase):
    YN = ["Yes", "No"]

    def test_quorum(self):
        r = vt.outcome([3, 1], self.YN, 10, False)
        self.assertEqual(r["tag"], vt.TAG_QUORUM)
        self.assertEqual(vt.outcome([0, 0], self.YN, 0, False)["tag"], vt.TAG_QUORUM)
        self.assertEqual(vt.outcome([5, 1], self.YN, 11, False)["tag"], vt.TAG_PASSED)    # 6/11 = 54,5 %

    def test_yes_no(self):
        self.assertEqual(vt.outcome([4, 2], self.YN, 6, False)["tag"], vt.TAG_PASSED)
        self.assertEqual(vt.outcome([2, 4], self.YN, 6, False)["tag"], vt.TAG_DECLINED)
        tie = vt.outcome([3, 3], self.YN, 6, False)
        self.assertEqual((tie["tag"], tie["runoff"]), (vt.TAG_DECLINED, []))

    def test_options_and_runoff(self):
        opts = ["A", "B", "C"]
        r = vt.outcome([3, 1, 1], opts, 5, False)
        self.assertEqual((r["tag"], r["winner"]), (vt.TAG_FINISHED, 0))
        r = vt.outcome([2, 2, 1], opts, 5, False)
        self.assertEqual(r["runoff"], [0, 1])
        r = vt.outcome([2, 2], ["A", "B"], 4, True)
        self.assertEqual((r["tag"], r["tie"], r["runoff"]), (vt.TAG_FINISHED, [0, 1], []))
        self.assertEqual(vt.result_key(vt.outcome([3, 1, 1], opts, 5, False), opts), ("winner", {"option": "A"}))
        self.assertEqual(vt.result_key(vt.outcome([2, 2, 1], opts, 5, False), opts), ("runoff", {}))
        self.assertEqual(vt.bar(1, 4, 8), "██░░░░░░")
        self.assertEqual(vt.bar(0, 0, 4), "░░░░")


class AdminVoteTests(unittest.TestCase):
    def test_without_51_rule_most_votes_win(self):
        r = vt.outcome([1, 0], ["Yes", "No"], 10, False, quorum=False)        # 10 % Beteiligung reicht
        self.assertEqual((r["tag"], r["winner"]), (vt.TAG_PASSED, 0))
        r = vt.outcome([2, 2, 1], ["A", "B", "C"], 20, False, quorum=False)
        self.assertEqual((r["tag"], r["tie"], r["runoff"]), (vt.TAG_FINISHED, [0, 1], []))   # Gleichstand, keine Stichwahl
        r = vt.outcome([0, 0], ["Yes", "No"], 5, False, quorum=False)
        self.assertEqual((r["tag"], r["winner"]), (vt.TAG_DECLINED, None))
        r = vt.outcome([2, 2, 1], ["A", "B", "C"], 5, False, quorum=True)    # mit Regel: wie der Senat
        self.assertEqual(r["runoff"], [0, 1])

    def test_role_seats_count_per_person(self):
        self.assertEqual(vt.eligible_at_end("role", {"1": "A", "2": "A", "3": "A", "4": "–"}), 4)
        self.assertEqual(vt.eligible_at_end("senate", {"1": "A", "2": "A", "3": "A"}), 2)
        self.assertEqual(cog.VotesCog.seat_of("role", {"7": "–"}, 7), ("7", "–"))
        self.assertIsNone(cog.VotesCog.seat_of("role", {"7": "–"}, 8))

    def test_settings_and_open_ballots(self):
        self.assertEqual(cog.VotesCog.opts({"kind": "senate", "settings": None}),
                         {"voters": "senate", "mode": "secret", "quorum": True})
        o = {"mode": "open", "voters": "role", "role": 5, "channel": 6, "duration": 3600, "quorum": False}
        self.assertEqual(cog.VotesCog.opts({"kind": "admin", "settings": json.dumps(o)}), o)
        self.assertEqual(cog.VotesCog.choice_of(None, {"id": 1}, "7", "open:2"), 2)
        key = os.urandom(32)
        self.assertEqual(cog.VotesCog.choice_of(key, {"id": 1}, "7", vt.seal(key, 1, "7", 3)), 3)

    def test_durations(self):
        self.assertEqual((cog.DURATIONS[0], cog.DURATIONS[-1]), (3600, cog.ADMIN_MAX_DAYS * DAY))
        self.assertIn(cog.DEFAULT_DURATION, cog.DURATIONS)
        self.assertEqual(cog.duration_text(6 * 3600), "6 hours")
        self.assertEqual(cog.duration_text(3 * DAY), "3 days")

    def test_admin_votes_do_not_block_senate(self):
        history = [{"kind": "admin", "status": "running", "start_at": 0, "end_at": 1, "roe": False}]
        self.assertEqual(vt.earliest_start("senate", False, history, 100), 100)

    def test_panel(self):
        from bot401.panels import PANELS, PanelButton
        self.assertEqual(PANELS["admin"][0], "admin_votes")
        self.assertRegex("b401:panel:admin", PanelButton.__discord_ui_compiled_template__)


class SecrecyTests(unittest.TestCase):
    def setUp(self):
        self.key = os.urandom(32)

    def test_seal_roundtrip_and_binding(self):
        sealed = vt.seal(self.key, 7, "123", 2)
        self.assertEqual(vt.unseal(self.key, 7, "123", sealed), 2)
        self.assertNotEqual(vt.seal(self.key, 7, "123", 2), sealed)          # neue Nonce je Stimme
        for args in ((os.urandom(32), 7, "123"), (self.key, 8, "123"), (self.key, 7, "124")):
            with self.assertRaises(ValueError):
                vt.unseal(args[0], args[1], args[2], sealed)                # falscher Schlüssel / kopierte Stimme

    def test_load_key(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "key")
        with mock.patch.dict(os.environ, {vt.KEY_ENV: path}, clear=False):
            self.assertIsNone(vt.load_key())                                # fehlt: nie neu erzeugen
            self.assertFalse(os.path.exists(path))
            with open(path, "w") as fh:
                fh.write(base64.b64encode(b"short").decode())
            self.assertIsNone(vt.load_key())
            with open(path, "w") as fh:
                fh.write(base64.b64encode(self.key).decode() + "\n")
            self.assertEqual(vt.load_key(), self.key)
        self.assertEqual(vt.key_check(self.key), vt.key_check(self.key))
        self.assertNotEqual(vt.key_check(self.key), vt.key_check(os.urandom(32)))

    def test_live_ignores_dev_key(self):
        with mock.patch.dict(os.environ, {"BOT401_GUILD": "1", "BOT401_DEV_GUILD": "2"}), \
                mock.patch("builtins.open", side_effect=OSError) as opened:
            os.environ.pop(vt.KEY_ENV, None)
            self.assertIsNone(vt.load_key())
        self.assertNotIn(vt.DEV_KEY_PATH, [c.args[0] for c in opened.call_args_list])


class TextTests(unittest.TestCase):
    def test_notes_in_every_language(self):
        for lang in vt.LANGUAGES:
            for event in ("proposal", "start", "result"):
                text = vt.note(event, lang, kind="senate", title="T", channel="#c", end="E",
                               result=vt.result_word("winner", lang, option="A"), link="L")
                self.assertNotIn("{", text, (event, lang))
            for key in vt.RESULT_WORDS:
                self.assertTrue(vt.result_word(key, lang, option="A"))

    def test_cog_text_keys_exist(self):
        src = Path(cog.__file__).read_text(encoding="utf-8")
        keys = set(re.findall(r'\b(?:t|tl|self\.tx)\((?:[\w.]+, )?"([a-z_0-9]+)"', src))
        for pattern in re.findall(r'\b(?:t|tl|self\.tx)\((?:[\w.]+, )?f"([a-z_0-9]+)\{', src):
            keys |= {k for k in texts.T if k.startswith(pattern)} or {pattern + "?"}
        expanded = {f"vote_{a}_{k}" for a in ("no_seat", "no_ballot", "cast", "mine", "who", "modal") for k in vt.KINDS}
        expanded |= {f"vote_options_{r}" for r in ("too_few", "too_many", "twice", "too_long")}
        expanded |= {f"vote_status_{s}" for s in ("done", "withdrawn", "expired", "cancelled")}
        expanded |= {f"arch_closed_{s}" for s in ("withdrawn", "expired", "cancelled")}
        expanded |= {f"panel_{k}_{x}" for k in vt.KINDS + ("admin",) for x in ("title", "text", "button")}
        expanded |= {f"vote_{a}_role" for a in ("no_ballot", "who")} | {f"vote_mode_{m}" for m in ("open", "secret")}
        expanded |= {f"vote_seat_{a}_{k}" for a in ("lost", "gained") for k in ("senate", "role")}
        expanded |= {f"vote_voters_{k}{d}" for k in ("senate", "admiral", "role") for d in ("", "_desc")}
        missing = sorted(k for k in keys | expanded if k not in texts.T)
        self.assertEqual(missing, [])

    def test_no_duplicate_text_keys(self):
        import ast
        import collections
        tree = ast.parse(Path(texts.__file__).read_text(encoding="utf-8"))
        big = max((n for n in ast.walk(tree) if isinstance(n, ast.Dict)), key=lambda n: len(n.keys))
        counts = collections.Counter(k.value for k in big.keys if isinstance(k, ast.Constant))
        self.assertEqual([k for k, n in counts.items() if n > 1], [])

    def test_chunks(self):
        parts = cog.chunks(["a" * 1000, "b" * 1000, "c" * 4000], 1900)
        self.assertTrue(all(len(p) <= 1900 for p in parts))
        self.assertEqual("".join(parts).replace("\n", ""), "a" * 1000 + "b" * 1000 + "c" * 4000)


class StoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()

    def test_proposal_support_and_vote(self):
        pid = db.create_proposal_sync(1, "senate", 10, "A", "Title", "Text", json.dumps(["Yes", "No"]), False)
        db.set_support_sync(pid, 11, "A", "for")
        db.set_support_sync(pid, 12, "B", "against")
        db.set_support_sync(pid, 12, "B", None)
        self.assertEqual([(s["user_id"], s["side"]) for s in db.support_sync(pid)], [(11, "for")])
        db.clear_support_sync(pid)
        self.assertEqual(db.support_sync(pid), [])
        now = time.time()
        vid = db.create_vote_sync(1, "senate", pid, "Title", json.dumps(["Yes", "No"]), False, now, now + 3 * DAY,
                                  json.dumps(["A"]), "check", json.dumps({"11": "A"}))
        self.assertTrue(db.put_ballot_sync(vid, "11", 11, "A", "sealed1"))
        self.assertTrue(db.put_ballot_sync(vid, "11", 11, "A", "sealed2"))      # Stimme geändert
        self.assertEqual([b["sealed"] for b in db.ballots_sync(vid)], ["sealed2"])
        self.assertTrue(db.finish_vote_sync(vid, "done", json.dumps({"tag": "Passed"})))
        self.assertEqual(db.ballots_sync(vid), [])                              # Zuordnung gelöscht
        self.assertFalse(db.put_ballot_sync(vid, "11", 11, "A", "late"))        # nach dem Ende keine Stimme
        self.assertFalse(db.finish_vote_sync(vid, "done", "{}"))                # nie doppelt auswerten

    def test_vote_settings_column(self):
        pid = db.create_proposal_sync(1, "admin", 10, "Admin", "T", "X", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(1, "admin", pid, "T", json.dumps(["Yes", "No"]), False, 0, 3600, "[]", "",
                                  json.dumps({"7": "–"}))
        db.update_vote_sync(vid, settings=json.dumps({"mode": "open"}))
        self.assertEqual(json.loads(db.get_vote_sync(vid)["settings"]), {"mode": "open"})

    def test_update_whitelist(self):
        pid = db.create_proposal_sync(1, "admiral", 10, "A", "T", "X", "[]", False)
        with self.assertRaises(ValueError):
            db.update_proposal_sync(pid, guild_id=2)


class CleanupTests(unittest.IsolatedAsyncioTestCase):
    """Vorschlags-/Abstimmungskanäle nur für Aktuelles: abgeschlossene Karten 72 h nach dem Abschluss löschen."""

    @classmethod
    def setUpClass(cls):
        db.init()

    def setUp(self):
        self.cog = cog.VotesCog(mock.Mock())
        self.cog.refresh_card = mock.AsyncMock()
        self.channel = mock.Mock()
        self.deleted = []
        self.channel.get_partial_message = lambda mid: mock.Mock(
            delete=mock.AsyncMock(side_effect=lambda: self.deleted.append(mid)))
        self.guild = mock.Mock(id=int(time.time() * 1000) % 10 ** 9)          # eigener Server je Test
        patcher = mock.patch.object(cog, "_channel", lambda g, c, k: self.channel)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cog.vote_channel = lambda g, v, c: self.channel

    def proposal(self, status, closed_at, message_id, kind="senate"):
        pid = db.create_proposal_sync(self.guild.id, kind, 1, "A", "T", "X", '["Yes", "No"]', False)
        db.update_proposal_sync(pid, status=status, closed_at=closed_at, message_id=message_id)
        return pid

    async def test_proposal_cards(self):
        now = time.time()
        old = self.proposal("withdrawn", now - vt.CARD_KEEP - 1, 101)
        fresh = self.proposal("expired", now - 3600, 102)
        running = self.proposal("discussion", None, 103)
        legacy = self.proposal("done", None, 104)
        admin = self.proposal("done", now - vt.CARD_KEEP - 1, 105, kind="admin")
        await self.cog.remove_closed_cards(self.guild, {}, now)
        self.assertEqual(self.deleted, [101])
        self.assertIsNone(db.get_proposal_sync(old)["message_id"])
        self.assertEqual(db.get_proposal_sync(fresh)["message_id"], 102)
        self.assertIsNone(db.get_proposal_sync(running)["closed_at"])
        self.assertEqual(db.get_proposal_sync(legacy)["closed_at"], now)          # Frist ab jetzt
        self.assertEqual(db.get_proposal_sync(admin)["message_id"], 105)          # keine Karte, nicht anfassen
        await self.cog.remove_closed_cards(self.guild, {}, now + vt.CARD_KEEP)
        self.assertEqual(sorted(self.deleted), [101, 102, 104])

    def vote(self, pid, message_id, reminder_id=None, runoff_of=None, done=True):
        now = time.time()
        vid = db.create_vote_sync(self.guild.id, "senate", pid, "T", '["A", "B", "C"]', False, now - 3 * DAY, now,
                                  '["A"]', "check", "{}", runoff_of)
        db.update_vote_sync(vid, message_id=message_id, reminder_id=reminder_id)
        if done:
            self.assertTrue(db.finish_vote_sync(vid, "done", "{}"))
        return vid

    async def test_vote_messages_and_reminder(self):
        now = time.time()
        pid = self.proposal("done", now, None)
        vid = self.vote(pid, 201, 202)
        self.assertAlmostEqual(db.get_vote_sync(vid)["closed_at"], now, delta=5)
        await self.cog.remove_closed_cards(self.guild, {}, now + vt.CARD_KEEP - 1)
        self.assertEqual(self.deleted, [202])               # Paket 6.2: Erinnerung schon beim Ende weg
        await self.cog.remove_closed_cards(self.guild, {}, now + vt.CARD_KEEP)
        self.assertEqual(self.deleted, [202, 201])
        row = db.get_vote_sync(vid)
        self.assertEqual((row["message_id"], row["reminder_id"]), (None, None))

    async def test_runoff_rounds_go_together(self):
        now = time.time()
        pid = self.proposal("voting", None, None)
        first = self.vote(pid, 301, 302)
        second = self.vote(pid, 303, None, runoff_of=first, done=False)      # Stichwahl läuft noch
        await self.cog.remove_closed_cards(self.guild, {}, now + 10 * vt.CARD_KEEP)
        self.assertEqual(self.deleted, [302])          # erste Runde bleibt stehen, nur ihre Erinnerung geht (6.2)
        self.assertTrue(db.finish_vote_sync(second, "done", "{}"))
        db.update_proposal_sync(pid, status="done", closed_at=now + 5 * DAY)  # letzte Runde vorbei
        await self.cog.remove_closed_cards(self.guild, {}, now + 5 * DAY + vt.CARD_KEEP - 1)
        self.assertEqual(self.deleted, [302])
        await self.cog.remove_closed_cards(self.guild, {}, now + 5 * DAY + vt.CARD_KEEP)
        self.assertEqual(sorted(self.deleted), [301, 302, 303])               # alle Runden gemeinsam

    async def test_status_says_when_the_card_goes(self):
        p = {"status": "withdrawn", "archive_id": None, "note": "", "closed_at": 1000.0}
        text = await self.cog._status(self.guild, p)
        self.assertIn(f"<t:{1000 + vt.CARD_KEEP}:R>", text)
        self.assertIn("archive", texts.T["arch_proposal"] + text)
        self.assertNotIn("{link}", texts.T["arch_proposal"])                       # kein Link auf die gelöschte Karte


if __name__ == "__main__":
    unittest.main()
