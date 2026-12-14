"""Hauptrolle: Member nur ohne Commodore/Admiral (Admins 2026-12-12) - Abgleich nach Rollenänderungen (offline)."""
import unittest
from unittest import mock

import _testenv  # noqa: F401

from bot401 import db, settings as st, texts  # noqa: E402
from bot401.cogs import roles as roles_cog  # noqa: E402

IDS = {"member": 1, "commodore": 2, "admiral": 3, "vice_admiral": 4, "verified": 5, "guest": 6, "diplomat": 7}


class FakeMember:
    def __init__(self, uid, keys):
        self.id = uid
        self.roles = [ROLES[k] for k in keys]
        self.add_roles = mock.AsyncMock(side_effect=lambda *rs, reason=None: self.roles.extend(rs))
        self.remove_roles = mock.AsyncMock(side_effect=lambda *rs, reason=None: [self.roles.remove(r) for r in rs])


ROLES = {k: mock.Mock(id=v, name=k) for k, v in IDS.items()}


class MemberRoleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = roles_cog.RolesCog(mock.Mock())
        self.cog._record = mock.AsyncMock()
        self.guild = mock.Mock()
        self.guild.get_role = lambda rid: next((r for r in ROLES.values() if r.id == rid), None)
        config = {st.role_key(k): str(v) for k, v in IDS.items()}
        patcher = mock.patch.object(db, "get_config", mock.AsyncMock(return_value=config))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def sync(self, keys):
        m = FakeMember(10, keys)
        self.guild.fetch_member = mock.AsyncMock(return_value=m)
        action = await self.cog.sync_member_role(self.guild, 10, "ABC")
        return action, {k for k, r in ROLES.items() if r in m.roles}

    async def test_main_rank_replaces_member(self):
        for rank in ("commodore", "admiral"):
            action, keys = await self.sync(["verified", "member", rank])
            self.assertEqual((action, keys), ("removed", {"verified", rank}))
        self.cog._record.assert_awaited()
        self.assertEqual(self.cog._record.await_args.args[4:6], ("member", "removed"))

    async def test_member_back_without_main_rank(self):
        action, keys = await self.sync(["verified", "diplomat"])
        self.assertEqual((action, keys), ("added", {"verified", "diplomat", "member"}))

    async def test_extra_roles_do_not_replace_member(self):
        for extra in ("vice_admiral", "diplomat"):
            action, keys = await self.sync(["verified", "member", extra])
            self.assertIsNone(action)
            self.assertIn("member", keys)
        action, _keys = await self.sync(["verified", "commodore", "vice_admiral"])   # Commodore + Vice ist richtig
        self.assertIsNone(action)

    async def test_no_member_for_guests_or_unverified(self):
        for keys in (["verified", "guest"], [], ["commodore"]):
            action, _ = await self.sync(keys)
            self.assertIsNone(action)

    async def test_member_left_the_server(self):
        self.guild.fetch_member = mock.AsyncMock(side_effect=roles_cog.discord.NotFound(mock.Mock(status=404), ""))
        self.assertIsNone(await self.cog.sync_member_role(self.guild, 10, "ABC"))

    def test_texts(self):
        self.assertEqual(st.RANK_ROLES, ["commodore", "admiral"])
        for key in ("rolelog_member_ranked", "rolelog_member_unranked"):
            self.assertIn(key, texts.T)


if __name__ == "__main__":
    unittest.main()
