"""Runde 50 Stufe c2_v5 (Paketserie c): Automatischer Führungswechsel bei gleichem Kürzel (RoE bleibt gültig):
- 48-h-Stabilitätsübergang: <48 h keine Änderung; Rückwechsel vor 48 h (Urlaubsvertretung) setzt pending zurück; >=48 h automatisch angewendet
- Verknüpfter neuer Admiral: alter Admiral verliert Admiral + alle allianzgebundenen Rollen und erhält In-Game-Rang (Commodore oder Member); neuer Admiral erhält Admiral, Sheet aktualisiert, last_leader_change_at gesetzt, RoE bleibt gültig
- Unverknüpfter neuer Admiral: Policy sauber gekapselt (STRIP_OLD_ADMIRAL_IF_UNLINKED = True/False als Einzeiler); 24-h-Ping-Drossel; sofortige Auflösung beim Verknüpfen auch über VerifyCog & LinkingCog (R50 2d.3)
Rein offline, nur erfundene Kürzel (ALP, BRV, CRN) und Namen."""
import asyncio
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import _testenv  # noqa: F401

from bot401 import db, reminders, sheets, stfc  # noqa: E402
from bot401.cogs import linking as linking_mod, rename, roles as roles_mod, verify as verify_mod  # noqa: E402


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


class LeadershipChangeC2Tests(unittest.TestCase):
    def setUp(self):
        db.init()
        with db._conn() as conn:
            for tbl in ("alliance_identities", "pending_admiral_links", "alliances", "members",
                        "roe_confirmations", "role_grants", "sheet_outbox", "sheet_state", "verifications",
                        "reminders", "admin_cards"):
                try:
                    conn.execute(f"DELETE FROM {tbl}")
                except Exception:
                    pass

    def test_48h_stability_vacation_standin_and_linked_handover_with_role_cleanup(self):
        gid = 831
        t0 = 1_700_000_000.0
        db.upsert_alliance_identities_sync([(2001, "ALP", "Alpha Prime")])
        db.update_alliance_identity_sync(2001, admiral_player_id=1001, admiral_name="OldAdm")
        db.save_alliances_sync([("ALP", "Alpha Prime", "OldAdm", 101, "OldDep", 102)])
        db.save_member_sync(gid, 101, 401, "ALP", "OldAdm", 1001)
        db.save_member_sync(gid, 201, 401, "ALP", "NewAdm", 2002)
        db.add_confirmation_sync(gid, "ALP", 101, "OldAdm", "ok")
        db.add_grant_sync(gid, "ALP", 101, "territory", 101)
        db.add_grant_sync(gid, "ALP", 101, "senate", 101)

        role_adm = MagicMock(id=901, name="Admiral", mention="<@&901>")
        role_comm = MagicMock(id=902, name="Commodore", mention="<@&902>")
        role_mem = MagicMock(id=903, name="Member", mention="<@&903>")
        role_ver = MagicMock(id=904, name="Verified", mention="<@&904>")
        role_terr = MagicMock(id=905, name="Territory", mention="<@&905>")
        role_sen = MagicMock(id=906, name="Senate", mention="<@&906>")
        role_admin = MagicMock(id=907, name="Admin", mention="<@&907>")
        db.set_config_sync(gid, {
            "role_admiral": "901", "role_commodore": "902", "role_member": "903",
            "role_verified": "904", "role_territory": "905", "role_senate": "906",
            "role_admin": "907",
        })

        old_m = _make_member(101, "[ALP] OldAdm", [role_ver, role_adm, role_terr, role_sen])
        new_m = _make_member(201, "[ALP] NewAdm", [role_ver, role_mem])
        members_map = {101: old_m, 201: new_m}
        roles_map = {r.id: r for r in (role_adm, role_comm, role_mem, role_ver, role_terr, role_sen, role_admin)}
        admin_ch = MagicMock(send=AsyncMock())

        guild = MagicMock(id=gid)
        guild.me = MagicMock(id=999, mention="<@999>")
        guild.get_member = MagicMock(side_effect=lambda uid: members_map.get(uid))
        guild.fetch_member = AsyncMock(side_effect=lambda uid: members_map[uid])
        guild.get_role = MagicMock(side_effect=lambda rid: roles_map.get(rid))

        bot = MagicMock()
        bot.user = guild.me
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"ALP": sheets.Alliance("Alpha Prime", "ALP", "OldAdm", 101, "OldDep", 102)}
        fake_sheet.replace_alliance = AsyncMock(side_effect=lambda a: fake_sheet.alliances.__setitem__(a.tag, a))
        fake_sheet.queue_alliance_cells = AsyncMock()
        roles_cog = roles_mod.RolesCog(bot)
        bot.get_cog = MagicMock(side_effect=lambda n: fake_sheet if n == "SheetCog" else (roles_cog if n == "RolesCog" else None))

        p_old_adm = stfc.Player(player_id=1001, name="OldAdm", tag="ALP", rank="Admiral", level=50, joined="2026-01-01", server=401)
        p_old_comm = stfc.Player(player_id=1001, name="OldAdm", tag="ALP", rank="Commodore", level=50, joined="2026-01-01", server=401)
        p_new_adm = stfc.Player(player_id=2002, name="NewAdm", tag="ALP", rank="Admiral", level=50, joined="2026-01-01", server=401)
        p_temp_adm = stfc.Player(player_id=3003, name="TempAdm", tag="ALP", rank="Admiral", level=50, joined="2026-01-01", server=401)

        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch.object(rename, "PAUSE_SECONDS", 0):
            cog.pro.alliances = AsyncMock(return_value={"ALP": stfc.AllianceInfo(2001, "ALP", "Alpha Prime", 401)})
            cog.pro.players = AsyncMock(return_value={3003: p_temp_adm, 1001: p_old_comm})
            self.assertEqual(asyncio.run(cog.check_leadership_changes(guild, now=t0)), 0)
            self.assertEqual(fake_sheet.alliances["ALP"].admiral_id, 101)
            self.assertEqual(db.get_alliance_identity_sync(2001)["pending_admiral_id"], 3003)

            cog.pro.players = AsyncMock(return_value={1001: p_old_adm})
            self.assertEqual(asyncio.run(cog.check_leadership_changes(guild, now=t0 + 24 * 3600)), 0)
            self.assertIsNone(db.get_alliance_identity_sync(2001)["pending_admiral_id"])

            t1 = t0 + 48 * 3600
            cog.pro.players = AsyncMock(return_value={2002: p_new_adm, 1001: p_old_comm})
            self.assertEqual(asyncio.run(cog.check_leadership_changes(guild, now=t1)), 0)
            self.assertEqual(asyncio.run(cog.check_leadership_changes(guild, now=t1 + 36 * 3600)), 0)
            self.assertEqual(fake_sheet.alliances["ALP"].admiral_id, 101)

            changed = asyncio.run(cog.check_leadership_changes(guild, now=t1 + 48 * 3600 + 60))
            self.assertEqual(changed, 1)

        self.assertEqual(fake_sheet.alliances["ALP"].admiral_id, 201)
        self.assertIn(role_adm, new_m.roles)
        self.assertNotIn(role_mem, new_m.roles)
        self.assertNotIn(role_adm, old_m.roles)
        self.assertIn(role_comm, old_m.roles)
        # Paket 5.2: der alte Admiral verliert nur die Admiral-Rolle, Rang laut stfc.pro, sonst nichts
        self.assertEqual({g["role"] for g in db.active_grants_sync(gid, user_id=101)},
                         {"commodore", "territory", "senate"})
        self.assertIn(role_terr, old_m.roles)
        self.assertIn(role_sen, old_m.roles)
        ident = db.get_alliance_identity_sync(2001)
        self.assertEqual(ident["admiral_player_id"], 2002)
        self.assertIsNone(ident["pending_admiral_id"])
        self.assertIsNotNone(ident["last_leader_change_at"])
        self.assertIsNotNone(db.get_confirmation_sync(gid, "ALP"))

    def test_unlinked_new_admiral_strips_old_pings_24h_and_auto_resolves_when_linked(self):
        gid = 832
        t0 = 1_700_100_000.0
        db.upsert_alliance_identities_sync([(2002, "BRV", "Bravo Fleet")])
        db.update_alliance_identity_sync(2002, admiral_player_id=1010, admiral_name="OldAdm",
                                         pending_admiral_id=2020, pending_admiral_name="UnlinkedAdm",
                                         pending_admiral_since=t0 - 49 * 3600)
        db.save_alliances_sync([("BRV", "Bravo Fleet", "OldAdm", 110, "", None)])
        db.save_member_sync(gid, 110, 401, "BRV", "OldAdm", 1010)
        db.add_grant_sync(gid, "BRV", 115, "commodore", 110)

        role_adm = MagicMock(id=911, name="Admiral", mention="<@&911>")
        role_mem = MagicMock(id=913, name="Member", mention="<@&913>")
        role_ver = MagicMock(id=914, name="Verified", mention="<@&914>")
        role_admin = MagicMock(id=917, name="Admin", mention="<@&917>")
        db.set_config_sync(gid, {
            "role_admiral": "911", "role_member": "913", "role_verified": "914", "role_admin": "917",
            "channel_staff_reach_out": "8101",
        })
        reach_ch = MagicMock(id=8101, send=AsyncMock())

        old_m = _make_member(110, "[BRV] OldAdm", [role_ver, role_adm])
        comm_m = _make_member(115, "[BRV] CommOne", [role_ver])
        new_m = _make_member(220, "[BRV] UnlinkedAdm", [role_ver, role_mem])
        members_map = {110: old_m, 115: comm_m, 220: new_m}
        roles_map = {r.id: r for r in (role_adm, role_mem, role_ver, role_admin)}
        admin_ch = MagicMock(send=AsyncMock())

        guild = MagicMock(id=gid)
        guild.me = MagicMock(id=999, mention="<@999>")
        guild.get_member = MagicMock(side_effect=lambda uid: members_map.get(uid))
        guild.fetch_member = AsyncMock(side_effect=lambda uid: members_map[uid])
        guild.get_role = MagicMock(side_effect=lambda rid: roles_map.get(rid))
        guild.get_channel = MagicMock(side_effect=lambda cid: reach_ch if cid == 8101 else None)
        guild.get_channel_or_thread = guild.get_channel

        bot = MagicMock()
        bot.user = guild.me
        bot.get_guild = MagicMock(side_effect=lambda g: guild if g == gid else None)
        cog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"BRV": sheets.Alliance("Bravo Fleet", "BRV", "OldAdm", 110, "", None)}
        fake_sheet.replace_alliance = AsyncMock(side_effect=lambda a: fake_sheet.alliances.__setitem__(a.tag, a))
        fake_sheet.queue_alliance_cells = AsyncMock()
        roles_cog = roles_mod.RolesCog(bot)
        cogs = {"SheetCog": fake_sheet, "RolesCog": roles_cog, "RenameCog": cog}
        bot.get_cog = MagicMock(side_effect=cogs.get)

        p_new = stfc.Player(player_id=2020, name="UnlinkedAdm", tag="BRV", rank="Admiral", level=50, joined="2026-01-01", server=401)
        p_old = stfc.Player(player_id=1010, name="OldAdm", tag="BRV", rank="Member", level=50, joined="2026-01-01", server=401)
        cog.pro.alliances = AsyncMock(return_value={"BRV": stfc.AllianceInfo(2002, "BRV", "Bravo Fleet", 401)})
        cog.pro.players = AsyncMock(return_value={2020: p_new, 1010: p_old})

        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch.object(rename, "PAUSE_SECONDS", 0):
            changed = asyncio.run(cog.check_leadership_changes(guild, now=t0))
            self.assertEqual(changed, 1)

            self.assertNotIn(role_adm, old_m.roles)
            self.assertIn(role_mem, old_m.roles)
            self.assertIsNone(fake_sheet.alliances["BRV"].admiral_id)
            pend = db.pending_admiral_links_sync(gid)
            self.assertEqual(len(pend), 1)
            self.assertEqual(pend[0]["player_id"], 2020)
            # Paket 5.2: Ping an die Commodores in staff-reach-out (keine Admins), täglich über den Erinnerungshelfer
            self.assertEqual(reach_ch.send.await_count, 1)
            content = reach_ch.send.await_args.kwargs.get("content") or ""
            self.assertIn("<@115>", content)
            self.assertNotIn("<@&917>", content)
            self.assertEqual(asyncio.run(cog.resolve_pending_admiral_links(guild, now=t0 + 6 * 3600)), 0)
            for day in range(1, 7):
                asyncio.run(reminders.run_due(bot, now=t0 + day * 86400 + 5, kinds=["admiral_link"]))
            self.assertEqual(reach_ch.send.await_count, 7)
            admin_before = admin_ch.send.await_count
            asyncio.run(reminders.run_due(bot, now=t0 + 7 * 86400 + 5, kinds=["admiral_link"]))   # nach 7 Pings
            self.assertEqual(reach_ch.send.await_count, 8)
            self.assertEqual(admin_ch.send.await_count, admin_before + 1)
            self.assertIn("<@&917>", admin_ch.send.await_args.kwargs.get("content") or "")
            asyncio.run(reminders.run_due(bot, now=t0 + 10 * 86400, kinds=["admiral_link"]))      # danach wöchentlich
            self.assertEqual(reach_ch.send.await_count, 8)
            asyncio.run(reminders.run_due(bot, now=t0 + 14 * 86400 + 5, kinds=["admiral_link"]))
            self.assertEqual(reach_ch.send.await_count, 9)

            db.save_member_sync(gid, 220, 401, "BRV", "UnlinkedAdm", 2020)
            resolved = asyncio.run(cog.resolve_pending_admiral_links(guild, now=t0 + 15 * 86400))
            self.assertEqual(resolved, 1)
            self.assertIn("<@220>", reach_ch.send.await_args.kwargs.get("content") or "")       # „check your roles“
            self.assertIn("401.gladi.de", reach_ch.send.await_args.kwargs["embed"].description)
            asyncio.run(reminders.run_due(bot, now=t0 + 21 * 86400 + 5, kinds=["admiral_link"]))
            self.assertEqual(reach_ch.send.await_count, 10)                                       # keine Pings mehr

        self.assertEqual(db.pending_admiral_links_sync(gid), [])
        self.assertEqual(fake_sheet.alliances["BRV"].admiral_id, 220)
        self.assertIn(role_adm, new_m.roles)
        self.assertNotIn(role_mem, new_m.roles)

    def test_unlinked_policy_toggle_and_immediate_resolution_via_verify_and_linking(self):
        """R50: STRIP_OLD_ADMIRAL_IF_UNLINKED=False lässt alten Admiral vorerst im Amt und zieht beim Verknüpfen
        via LinkingCog.link() und VerifyCog.approve() sofort um (2d.3 + Kapselung Abschnitt 4)."""
        gid = 833
        t0 = 1_700_150_000.0
        db.upsert_alliance_identities_sync([(2003, "CRN", "Crown Fleet")])
        db.update_alliance_identity_sync(2003, admiral_player_id=1030, admiral_name="OldAdm")
        db.save_alliances_sync([("CRN", "Crown Fleet", "OldAdm", 130, "", None)])
        db.save_member_sync(gid, 130, 401, "CRN", "OldAdm", 1030)

        role_adm = MagicMock(id=931, name="Admiral", mention="<@&931>")
        role_mem = MagicMock(id=933, name="Member", mention="<@&933>")
        role_ver = MagicMock(id=934, name="Verified", mention="<@&934>")
        role_admin = MagicMock(id=937, name="Admin", mention="<@&937>")
        db.set_config_sync(gid, {
            "role_admiral": "931", "role_member": "933", "role_verified": "934", "role_admin": "937",
        })

        old_m = _make_member(130, "[CRN] OldAdm", [role_ver, role_adm])
        new_m = _make_member(230, "NewAdm", [role_ver, role_mem])
        members_map = {130: old_m, 230: new_m}
        roles_map = {r.id: r for r in (role_adm, role_mem, role_ver, role_admin)}
        admin_ch = MagicMock(send=AsyncMock())

        guild = MagicMock(id=gid)
        guild.me = MagicMock(id=999, mention="<@999>")
        guild.get_member = MagicMock(side_effect=lambda uid: members_map.get(uid))
        guild.fetch_member = AsyncMock(side_effect=lambda uid: members_map[uid])
        guild.get_role = MagicMock(side_effect=lambda rid: roles_map.get(rid))
        guild.get_channel = MagicMock(return_value=None)
        guild.get_channel_or_thread = guild.get_channel

        bot = MagicMock()
        bot.user = guild.me
        rcog = rename.RenameCog(bot)
        fake_sheet = MagicMock()
        fake_sheet.alliances = {"CRN": sheets.Alliance("Crown Fleet", "CRN", "OldAdm", 130, "", None)}
        fake_sheet.replace_alliance = AsyncMock(side_effect=lambda a: fake_sheet.alliances.__setitem__(a.tag, a))
        fake_sheet.queue_alliance_cells = AsyncMock()
        roles_cog = roles_mod.RolesCog(bot)
        cogs = {"SheetCog": fake_sheet, "RolesCog": roles_cog, "RenameCog": rcog}
        bot.get_cog = MagicMock(side_effect=cogs.get)

        p_new = stfc.Player(player_id=2030, name="NewAdm", tag="CRN", rank="Admiral", level=50, joined="2026-01-01", server=401)
        p_old = stfc.Player(player_id=1030, name="OldAdm", tag="CRN", rank="Member", level=50, joined="2026-01-01", server=401)

        # 1) Variante STRIP_OLD_ADMIRAL_IF_UNLINKED = False: alter Admiral bleibt vorerst bis zur Verknüpfung
        with patch.object(rename, "admin_channel", return_value=admin_ch), \
                patch.object(rcog, "STRIP_OLD_ADMIRAL_IF_UNLINKED", False):
            asyncio.run(rcog.apply_leadership_change(guild, 2003, "CRN", p_new, {2030: p_new, 1030: p_old}, now=t0))
            self.assertIn(role_adm, old_m.roles)
            self.assertEqual(fake_sheet.alliances["CRN"].admiral_id, 130)
            self.assertEqual(len(db.pending_admiral_links_sync(gid)), 1)

            # 2) Admin verlinkt NewAdm über LinkingCog.link() -> sofortige Übergabe OHNE Warten auf daily()!
            lcog = linking_mod.LinkingCog(bot)
            inter = MagicMock(guild=guild, user=MagicMock(id=999, mention="<@999>"))
            asyncio.run(lcog.link(inter, 230, p_new, None))

        self.assertEqual(db.pending_admiral_links_sync(gid), [])
        self.assertEqual(fake_sheet.alliances["CRN"].admiral_id, 230)
        self.assertIn(role_adm, new_m.roles)
        self.assertNotIn(role_adm, old_m.roles)
        self.assertIn(role_mem, old_m.roles)

        # 3) Auch VerifyCog.approve() löst ein offenes pending_admiral_links sofort auf!
        db.upsert_pending_admiral_link_sync(gid, "CRN", 2003, 2031, "ThirdAdm", created_at=t0, last_ping_at=t0)
        m3 = _make_member(231, "ThirdAdm", [])
        members_map[231] = m3
        vid = db.create_verification_sync(
            gid, 231, guest=0, server=401, tag="CRN", name="ThirdAdm", alliance_name="Crown Fleet",
            player_id=2031, rank="Admiral", level=50, joined="2026-01-01", stfc="found", new_admiral=0,
        )
        vrow = db.get_verification_sync(vid)
        vcog = verify_mod.VerifyCog(bot)
        vcog._close = AsyncMock()
        v_inter = MagicMock(guild=guild, user=MagicMock(id=999, mention="<@999>"),
                            followup=MagicMock(send=AsyncMock()))
        with patch.object(rename, "admin_channel", return_value=admin_ch):
            asyncio.run(vcog.approve(v_inter, vrow, register=False))
        self.assertEqual(db.pending_admiral_links_sync(gid), [])
        self.assertEqual(fake_sheet.alliances["CRN"].admiral_id, 231)
        self.assertIn(role_adm, m3.roles)


if __name__ == "__main__":
    unittest.main()
