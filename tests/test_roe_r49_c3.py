"""Runde 50 Stufe c3_v5 (Paketserie c): Tag- + Führungswechsel (gleichzeitig oder <30 Tage Schlupfloch R14)
-> RoE-Neubestätigung in staff_reach_out (Fallback log_admin), vorläufige Rechte mit '(RoE pending)' in Draft- & Vote-Karten,
24-h-Erinnerung x3 (nur Admiral + Commodores, AUSDRÜCKLICH NICHT Vice Admiral!) -> Admin-Eskalation,
Auflösung durch RoeCog.confirm() ODER durch Admin-Befehl '/roe pending <tag> confirm|revoke' (R50 2d.2).
Rein offline, nur erfundene Kürzel (ALP, ALP2, BRV, BRV2, CRN, CRN2) und Namen."""
import asyncio
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, reminders, settings as st, sheets, stfc  # noqa: E402
from bot401.cogs import draft as draft_mod, rename, roe as roe_mod, votes as votes_mod  # noqa: E402


def _make_member(uid: int, name: str, roles=None):
    m = MagicMock()
    m.id = uid
    m.display_name = name
    m.mention = f"<@{uid}>"
    m.roles = list(roles or [])
    m.add_roles = AsyncMock(side_effect=lambda *rs, **kw: m.roles.extend(r for r in rs if r not in m.roles))
    m.remove_roles = AsyncMock(side_effect=lambda *rs, **kw: [m.roles.remove(r) for r in rs if r in m.roles])
    m.edit = AsyncMock()
    return m


# Diese v6-Tests prüfen die automatischen Eingriffe - im Code ist der Schalter bis zum jeweiligen Paket aus.
_SWITCH = rename.AUTO_ALLIANCE_ACTIONS


def setUpModule():
    rename.AUTO_ALLIANCE_ACTIONS = True


def tearDownModule():
    rename.AUTO_ALLIANCE_ACTIONS = _SWITCH


class RoePendingC3Tests(unittest.TestCase):
    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("alliance_identities", "alliance_tag_history", "pending_admiral_links",
                        "roe_pending", "alliances", "alliance_sizes", "members",
                        "roe_confirmations", "role_grants", "sheet_outbox", "sheet_state",
                        "drafts", "draft_slots", "votes", "vote_proposals", "reminders", "admin_cards"):
                try:
                    conn.execute(f"DELETE FROM {tbl}")
                except Exception:
                    pass

    def test_simultaneous_rename_and_leader_triggers_roe_pending_no_vice_admiral_ping_and_3x_escalation(self):
        self.assertIn("staff_reach_out", st.CHANNEL_KEYS)
        self.assertIn("staff_reach_out", st.OPTIONAL_CHANNELS)

        gid = 841
        t0 = 1_700_200_000.0
        db.upsert_alliance_identities_sync([(3001, "ALP", "Alpha Prime")])
        db.update_alliance_identity_sync(3001, admiral_player_id=1001, admiral_name="OldAdm")
        db.save_alliances_sync([("ALP", "Alpha Prime", "OldAdm", 101, "ViceAdm", 102)])
        db.save_member_sync(gid, 101, 401, "ALP", "OldAdm", 1001)
        db.save_member_sync(gid, 102, 401, "ALP", "ViceAdm", 1002)
        db.save_member_sync(gid, 103, 401, "ALP", "CommOne", 1003)
        db.save_member_sync(gid, 104, 401, "ALP", "NewAdm", 1004)
        db.add_grant_sync(gid, "ALP", 103, "commodore", 101)
        db.add_confirmation_sync(gid, "ALP", 101, "OldAdm", "ok")

        role_adm = MagicMock(id=921, name="Admiral", mention="<@&921>")
        role_vice = MagicMock(id=922, name="Vice Admiral", mention="<@&922>")
        role_mem = MagicMock(id=923, name="Member", mention="<@&923>")
        role_ver = MagicMock(id=924, name="Verified", mention="<@&924>")
        role_admin = MagicMock(id=927, name="Admin", mention="<@&927>")
        reach_ch = MagicMock(id=8001, send=AsyncMock())
        admin_ch = MagicMock(id=8002, send=AsyncMock())
        db.set_config_sync(gid, {
            "role_admiral": "921", "role_vice_admiral": "922", "role_member": "923",
            "role_verified": "924", "role_admin": "927",
            "channel_staff_reach_out": "8001", "channel_log_admin": "8002",
        })

        m_old = _make_member(101, "[ALP] OldAdm", [role_ver, role_adm])
        m_vice = _make_member(102, "[ALP] ViceAdm", [role_ver, role_vice])
        m_comm = _make_member(103, "[ALP] CommOne", [role_ver])
        m_new = _make_member(104, "[ALP] NewAdm", [role_ver, role_mem])
        members_map = {101: m_old, 102: m_vice, 103: m_comm, 104: m_new}
        roles_map = {r.id: r for r in (role_adm, role_vice, role_mem, role_ver, role_admin)}
        ch_map = {8001: reach_ch, 8002: admin_ch}

        guild = MagicMock(id=gid, forums=[])
        guild.me = MagicMock(id=999, mention="<@999>")
        guild.get_member = MagicMock(side_effect=lambda uid: members_map.get(uid))
        guild.fetch_member = AsyncMock(side_effect=lambda uid: members_map[uid])
        guild.get_role = MagicMock(side_effect=lambda rid: roles_map.get(rid))
        guild.get_channel = MagicMock(side_effect=lambda cid: ch_map.get(cid))
        guild.get_channel_or_thread = guild.get_channel

        bot = MagicMock()
        bot.user = guild.me
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"ALP": sheets.Alliance("Alpha Prime", "ALP", "OldAdm", 101, "ViceAdm", 102)}
        fake_sheet.replace_alliance = AsyncMock(side_effect=lambda a: fake_sheet.alliances.__setitem__(a.tag, a))
        fake_sheet.queue_alliance_cells = AsyncMock()
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        p_new_adm = stfc.Player(player_id=1004, name="NewAdm", tag="ALP2", rank="Admiral", level=50, joined="2026-01-01", server=401)
        p_old = stfc.Player(player_id=1001, name="OldAdm", tag="ALP2", rank="Member", level=50, joined="2026-01-01", server=401)
        cog.pro.alliances = AsyncMock(return_value={"ALP2": stfc.AllianceInfo(3001, "ALP2", "Alpha New", 401)})
        cog.pro.players = AsyncMock(return_value={1004: p_new_adm, 1001: p_old})

        bot.get_guild = MagicMock(side_effect=lambda g: guild if g == gid else None)
        cogs = {"SheetCog": fake_sheet, "RenameCog": cog}
        bot.get_cog = MagicMock(side_effect=cogs.get)
        admin_ch.send = AsyncMock(return_value=MagicMock(id=8501, channel=MagicMock(id=8002)))
        admin_ch.get_partial_message = MagicMock(return_value=MagicMock(edit=AsyncMock()))

        def run(now, kinds):
            return asyncio.run(reminders.run_due(bot, now=now, kinds=kinds))

        with patch.object(rename, "PAUSE_SECONDS", 0):
            # 1) Kürzel + Name ändern sich, die neue Führung ist noch nicht stabil: nur umbenennen (RoE bleibt),
            #    die Namen sind nicht ähnlich -> Karte "Request RoE / No RoE needed" (5.1)
            changed = asyncio.run(cog.check_alliance_changes(guild, now=t0))
            self.assertEqual(changed, 1)
            self.assertIsNotNone(db.get_confirmation_sync(gid, "ALP2"))
            self.assertEqual(db.pending_roe_tags_sync(gid), [])
            self.assertEqual([c["kind"] for c in db.open_cards_sync(gid)], ["roe_rename"])
            self.assertEqual(reach_ch.send.await_count, 0)

            # 2) Führungswechsel nach 2880 Min stabil, Umbenennung < 21 Tage -> 5.3: RoE pending, alter Admiral
            #    verliert alle Allianzrollen, die 5.1-Karte ist überholt
            asyncio.run(cog.check_leadership_changes(guild, now=t0 + 60))
            self.assertEqual(asyncio.run(cog.check_leadership_changes(guild, now=t0 + 2880 * 60 + 120)), 1)
            self.assertIsNone(db.get_confirmation_sync(gid, "ALP"))
            self.assertIsNone(db.get_confirmation_sync(gid, "ALP2"))
            self.assertEqual(db.pending_roe_tags_sync(gid), ["ALP2"])
            self.assertEqual(db.open_cards_sync(gid, kind="roe_rename"), [])
            self.assertNotIn(role_adm, m_old.roles)
            t1 = t0 + 2880 * 60 + 120
            pending_posts = [c for c in reach_ch.send.await_args_list
                             if "Rules of Engagement" in c.kwargs["embed"].description]
            self.assertEqual(len(pending_posts), 1)
            first_ping = pending_posts[0].kwargs.get("content") or ""
            self.assertIn("<@104>", first_ping)
            self.assertIn("<@103>", first_ping)
            self.assertNotIn("<@102>", first_ping)
            self.assertNotIn("<@&927>", first_ping)

            # 3) Erinnerungen nach 2880, dann alle 1440 Min; ab der 3. auch Admins, Admin-Pings nur alle 4320 Min
            pings = []
            for minute in (2880, 4320, 5760, 7200, 8640, 10080):
                before = reach_ch.send.await_count
                run(t1 + minute * 60 + 5, ["roe_pending"])
                self.assertEqual(reach_ch.send.await_count, before + 1, minute)
                content = reach_ch.send.await_args.kwargs.get("content") or ""
                self.assertNotIn("<@102>", content)
                pings.append("<@&927>" in content)
            self.assertEqual(pings, [False, False, True, False, False, True])

            # 4) nach 10080 Min Admin-Karte "Revoke eligibility / Extend"
            run(t1 + 10080 * 60 + 5, ["roe_revoke_card"])
            cards = db.open_cards_sync(gid, kind="roe_revoke")
            self.assertEqual(len(cards), 1)
            self.assertIn("<@&927>", admin_ch.send.await_args.kwargs.get("content") or "")

            # 5) Revoke: Statusverlust (kein laufender Draft) - nicht mehr vorläufig berechtigt, Erinnerungen enden
            inter = MagicMock(guild=guild, guild_id=gid, user=MagicMock(id=5, mention="<@5>", roles=[role_admin]),
                              response=MagicMock(send_message=AsyncMock(), edit_message=AsyncMock()))
            before = reach_ch.send.await_count
            with patch.object(rename, "is_admin", return_value=True):
                asyncio.run(cog.roe_card_click(inter, cards[0]["id"], "revoke"))
            self.assertEqual(db.pending_roe_tags_sync(gid), [])
            self.assertEqual(db.open_cards_sync(gid, kind="roe_revoke"), [])
            self.assertEqual(reach_ch.send.await_count, before + 1)       # Rollen-Hinweis an den Admiral (wie 5.2)
            self.assertIn("<@104>", reach_ch.send.await_args.kwargs.get("content") or "")
            run(t1 + 20 * 86400, ["roe_pending", "roe_revoke_card"])
            self.assertEqual(reach_ch.send.await_count, before + 1)       # keine Erinnerungen mehr

    def test_30_day_loophole_triggers_under_30d_and_allows_over_30d(self):
        gid = 842
        t0 = 1_700_300_000.0
        db.upsert_alliance_identities_sync([(3002, "BRV", "Bravo"), (3003, "CRN", "Crown")])
        db.update_alliance_identity_sync(3002, admiral_player_id=2001, admiral_name="AdmB",
                                         last_leader_change_at=t0 - 10 * 86400)
        db.update_alliance_identity_sync(3003, admiral_player_id=3001, admiral_name="AdmC",
                                         last_leader_change_at=t0 - 35 * 86400)
        db.save_alliances_sync([
            ("BRV", "Bravo", "AdmB", 201, "", None),
            ("CRN", "Crown", "AdmC", 301, "", None),
        ])
        db.add_confirmation_sync(gid, "BRV", 201, "AdmB", "ok")
        db.add_confirmation_sync(gid, "CRN", 301, "AdmC", "ok")

        admin_ch = MagicMock(id=8012, send=AsyncMock())
        db.set_config_sync(gid, {"channel_log_admin": "8012"})
        guild = MagicMock(id=gid, me=MagicMock(id=999), forums=[])
        guild.get_member = MagicMock(return_value=None)
        guild.get_role = MagicMock(return_value=None)
        guild.get_channel = MagicMock(side_effect=lambda cid: admin_ch if cid == 8012 else None)
        guild.get_channel_or_thread = guild.get_channel

        bot = MagicMock()
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {
            "BRV": sheets.Alliance("Bravo", "BRV", "AdmB", 201),
            "CRN": sheets.Alliance("Crown", "CRN", "AdmC", 301),
        }
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        cog.pro.alliances = AsyncMock(return_value={
            "BRV2": stfc.AllianceInfo(3002, "BRV2", "Bravo Two", 401),
            "CRN2": stfc.AllianceInfo(3003, "CRN2", "Crown Two", 401),
        })

        async def _players(aid, **kw):
            if aid == 3002:
                return {2001: stfc.Player(player_id=2001, name="AdmB", tag="BRV2", rank="Admiral", level=50, joined="2026-01-01", server=401)}
            return {3001: stfc.Player(player_id=3001, name="AdmC", tag="CRN2", rank="Admiral", level=50, joined="2026-01-01", server=401)}

        cog.pro.players = AsyncMock(side_effect=_players)
        with patch.object(rename, "PAUSE_SECONDS", 0):
            asyncio.run(cog.check_alliance_changes(guild, now=t0))

        self.assertIsNone(db.get_confirmation_sync(gid, "BRV2"))
        self.assertIn("BRV2", db.pending_roe_tags_sync(gid))
        self.assertIsNotNone(db.get_confirmation_sync(gid, "CRN2"))
        self.assertNotIn("CRN2", db.pending_roe_tags_sync(gid))

    def test_roe_pending_visible_on_votes_and_draft_cards_and_cleared_by_roe_confirm(self):
        gid = 843
        db.save_alliances_sync([
            ("ALP2", "Alpha Two", "NewAdm", 401, "", None),
            ("BRV", "Bravo", "AdmB", 402, "", None),
        ])
        db.save_alliance_size_sync("ALP2", 25)
        db.save_alliance_size_sync("BRV", 25)
        db.add_confirmation_sync(gid, "BRV", 402, "AdmB", "ok")
        db.add_roe_pending_sync(gid, "ALP2", 3001, "rename_and_leader")

        bot = MagicMock()
        fake_sheet = MagicMock()
        fake_sheet.alliances = {
            "ALP2": sheets.Alliance("Alpha Two", "ALP2", "NewAdm", 401),
            "BRV": sheets.Alliance("Bravo", "BRV", "AdmB", 402),
        }
        fake_sheet.queue_alliance_cells = AsyncMock()
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        guild = MagicMock(id=gid)

        vcog = votes_mod.VotesCog(bot)
        elig = asyncio.run(vcog.eligible(guild))
        self.assertIn("ALP2", elig)
        self.assertIn("BRV", elig)

        pid = db.create_proposal_sync(gid, "senate", 401, "ALP2", "Test Vote", "Body", json.dumps(["Yes", "No"]), False)
        vid = db.create_vote_sync(gid, "senate", pid, "Test Vote", json.dumps(["Yes", "No"]), False,
                                  time.time(), time.time() + 3600, json.dumps(["ALP2", "BRV"]), "chk", json.dumps({"401": "ALP2"}))
        v = db.get_vote_sync(vid)
        p = db.get_proposal_sync(pid)
        embed_before, _ = asyncio.run(vcog.vote_message(guild, v, p))
        # die Abstimmungskarte listet die berechtigten Allianzen nicht mehr (Nutzer 2026-12-24)
        self.assertFalse([f for f in embed_before.fields if "Eligible" in f.name])
        self.assertNotIn("ALP2", str(embed_before.to_dict()))

        dcog = draft_mod.DraftCog(bot)
        dcog.map = MagicMock()
        dcog.map.names = MagicMock(return_value="–")
        db.create_draft_sync(gid, "15", "202701212000", [(1, "ALP2", 5), (2, "BRV", 5)])
        inter = MagicMock(guild_id=gid, guild=guild, response=MagicMock(send_message=AsyncMock()))
        asyncio.run(dcog.status.callback(dcog, inter))
        status_msg = inter.response.send_message.await_args.args[0]
        self.assertIn("[ALP2] (RoE pending)", status_msg)
        self.assertNotIn("[BRV] (RoE pending)", status_msg)

        db.save_member_sync(gid, 401, 401, "ALP2", "NewAdm", 4001)
        rcog = roe_mod.RoeCog(bot)
        rcog.ensure_forum = AsyncMock(return_value=(MagicMock(id=777, mention="<#777>"), None))
        rcog._card = AsyncMock(return_value=MagicMock(id=778))
        c_inter = MagicMock(guild=guild, user=MagicMock(id=401, display_name="[ALP2] NewAdm", mention="<@401>"),
                            locale="en", followup=MagicMock(send=AsyncMock()))
        asyncio.run(rcog.confirm(c_inter, "ALP2", "Confirmed again"))

        self.assertEqual(db.pending_roe_tags_sync(gid), [])
        self.assertIsNotNone(db.get_confirmation_sync(gid, "ALP2"))

        embed_after, _ = asyncio.run(vcog.vote_message(guild, v, p))
        self.assertNotIn("(RoE pending)", str(embed_after.to_dict()))

    def test_2d2_admin_roe_pending_command_confirm_and_revoke_with_admin_log(self):
        """R50 2d.2: Admins können (RoE pending) mit zwei Ausgängen beenden: confirm (bestätigt) oder revoke (ohne RoE)."""
        gid = 844
        db.save_alliances_sync([
            ("ALP2", "Alpha Two", "AdmA", 401, "", None),
            ("BRV2", "Bravo Two", "AdmB", 402, "", None),
        ])
        db.save_alliance_size_sync("ALP2", 25)
        db.save_alliance_size_sync("BRV2", 25)
        db.add_roe_pending_sync(gid, "ALP2", 3011, "rename_and_leader")
        db.add_roe_pending_sync(gid, "BRV2", 3012, "loophole_30d")

        admin_ch = MagicMock(id=8044, send=AsyncMock())
        db.set_config_sync(gid, {"channel_log_admin": "8044"})
        guild = MagicMock(id=gid, forums=[])
        guild.get_channel = MagicMock(side_effect=lambda cid: admin_ch if cid == 8044 else None)
        guild.get_channel_or_thread = guild.get_channel

        bot = MagicMock()
        fake_sheet = MagicMock()
        fake_sheet.alliances = {
            "ALP2": sheets.Alliance("Alpha Two", "ALP2", "AdmA", 401),
            "BRV2": sheets.Alliance("Bravo Two", "BRV2", "AdmB", 402),
        }
        fake_sheet.queue_alliance_cells = AsyncMock()
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else None)

        rcog = roe_mod.RoeCog(bot)
        rcog.ensure_forum = AsyncMock(return_value=(MagicMock(id=791, mention="<#791>"), None))
        rcog._card = AsyncMock(return_value=MagicMock(id=792))
        vcog = votes_mod.VotesCog(bot)

        # Vorher: beide unter Vorbehalt wahlberechtigt
        self.assertEqual(sorted(asyncio.run(vcog.eligible(guild))), ["ALP2", "BRV2"])

        admin_user = MagicMock(id=999, display_name="ServerAdmin", mention="<@999>")
        inter1 = MagicMock(guild_id=gid, guild=guild, user=admin_user,
                           response=MagicMock(defer=AsyncMock(), send_message=AsyncMock()),
                           followup=MagicMock(send=AsyncMock()))
        asyncio.run(rcog.pending_decide.callback(rcog, inter1, "ALP2", "confirm"))

        # Ausgang 1 (confirm): ALP2 bestätigt, roe_pending weg, weiter wahlberechtigt, Admin-Log gepostet
        self.assertIsNotNone(db.get_confirmation_sync(gid, "ALP2"))
        self.assertIsNone(db.get_roe_pending_sync(gid, "ALP2"))
        self.assertIn("ALP2", asyncio.run(vcog.eligible(guild)))
        self.assertEqual(admin_ch.send.await_count, 1)

        # Ausgang 2 (revoke): BRV2 ohne RoE, roe_pending weg, NICHT mehr wahlberechtigt, Admin-Log gepostet
        inter2 = MagicMock(guild_id=gid, guild=guild, user=admin_user,
                           response=MagicMock(defer=AsyncMock(), send_message=AsyncMock()),
                           followup=MagicMock(send=AsyncMock()))
        asyncio.run(rcog.pending_decide.callback(rcog, inter2, "BRV2", "revoke"))

        self.assertIsNone(db.get_confirmation_sync(gid, "BRV2"))
        self.assertIsNone(db.get_roe_pending_sync(gid, "BRV2"))
        self.assertNotIn("BRV2", asyncio.run(vcog.eligible(guild)))
        self.assertEqual(admin_ch.send.await_count, 2)


if __name__ == "__main__":
    unittest.main()
