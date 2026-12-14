"""
401-Bot - interne API für die Webseite 401.gladi.de (Paket 3). Nur im Docker-Netz erreichbar, Port nicht veröffentlicht.

* Jede Anfrage braucht das gemeinsame Geheimnis als Bearer-Token (Docker-Secret bot401_internal_token; auf dem
  Test-Server erzeugt der Bot es selbst in data/, wenn es fehlt).
* Die Webseite schickt nur die Discord-ID der angemeldeten Person (actor_id); was sie darf, entscheidet allein der Bot:
  Admiral und Stellvertreter laut Sheet für ihre Allianz, Admins (Server-Admin oder Rolle "admin") für alle.
* Den Vize (Vice Admiral) wählt nur der Admiral (oder ein Admin) - nur verifizierte Mitglieder der eigenen Allianz.
* Vergeben werden nur GRANTABLE-Rollen an Mitglieder der eigenen Allianz ([TAG] im Nickname oder verknüpft); entziehen
  geht auch, wenn jemand nicht mehr dazugehört.
"""
import hmac
import logging
import os
import secrets
from typing import Dict, List, Optional

import discord
from aiohttp import web

from bot401 import access, db, names, settings as st, stfc
from bot401.cogs.setup import _role

log = logging.getLogger("bot401.api")

PORT = int(os.getenv("BOT401_API_PORT", "8091"))
TOKEN_FILE = os.getenv("BOT401_INTERNAL_TOKEN_FILE", "/run/secrets/bot401_internal_token")
DEV_TOKEN_FILE = "/app/data/internal_token"         # nur Test-Server: selbst erzeugt, die Vorschau liest es mit


class ApiError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


def load_token() -> Optional[str]:
    for path in (TOKEN_FILE,):
        try:
            with open(path, encoding="utf-8") as fh:
                value = fh.read().strip()
            if value:
                return value
        except OSError:
            pass
    if not os.getenv("BOT401_DEV_GUILD") or not os.path.isdir(os.path.dirname(DEV_TOKEN_FILE)):
        return None
    if not os.path.exists(DEV_TOKEN_FILE):
        with open(os.open(DEV_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
            fh.write(secrets.token_urlsafe(32))
    try:
        os.chmod(DEV_TOKEN_FILE, 0o600)          # Webseite läuft als derselbe Benutzer (1001) - sonst niemand
    except OSError:
        pass
    with open(DEV_TOKEN_FILE, encoding="utf-8") as fh:
        return fh.read().strip() or None


# ----------------- Daten (ohne HTTP, gut testbar) -----------------
def alliance_members(guild: discord.Guild, tag: str, linked: List[dict], grants: List[dict]) -> List[discord.Member]:
    """Discord-Mitglieder der Allianz: verknüpft mit diesem Kürzel oder [TAG] im Nickname; dazu alle, die noch eine
    Vergabe dieser Allianz haben (damit man sie entziehen kann)."""
    ids = {r["user_id"] for r in linked if r["tag"] == tag} | {g["user_id"] for g in grants}
    out = []
    for member in guild.members:
        if member.bot:
            continue
        server, nick_tag, _name = names.split_nick(member.display_name)
        if member.id in ids or (nick_tag == tag and server in (None, stfc.HOME_SERVER)):
            out.append(member)
    return sorted(out, key=lambda m: names.split_nick(m.display_name)[2].casefold())


def member_of(link: Optional[dict], tag: str) -> bool:
    """Beim Bot als Mitglied dieser Allianz verifiziert (Server 401, kein Gast) - Voraussetzung für den Vize."""
    return bool(link) and link.get("tag") == tag and link.get("server") in (None, stfc.HOME_SERVER)


def stfc_status(member: discord.Member, link: Optional[dict], players: Optional[Dict[int, stfc.Player]]) -> str:
    """found / missing / unknown (stfc.pro nicht erreichbar)."""
    if players is None:
        return "unknown"
    if link and link.get("player_id") in players:
        return "found"
    return "found" if stfc.find(players, names.split_nick(member.display_name)[2]) else "missing"


# ----------------- HTTP -----------------
class Api:
    def __init__(self, bot):
        self.bot = bot

    @property
    def sheet(self):
        return self.bot.get_cog("SheetCog")

    @property
    def pro(self) -> stfc.StfcPro:
        return self.bot.get_cog("RenameCog").pro

    def guild(self) -> discord.Guild:
        gid = (os.getenv("BOT401_GUILD") or os.getenv("BOT401_DEV_GUILD") or "").strip()
        guild = self.bot.get_guild(int(gid)) if gid else (self.bot.guilds[0] if self.bot.guilds else None)
        if guild is None:
            raise ApiError(503, "not_ready")
        return guild

    async def _actor(self, request: web.Request, guild: discord.Guild) -> discord.Member:
        try:
            actor_id = int(request.query.get("actor_id", ""))
        except ValueError:
            raise ApiError(400, "actor_id")
        member = guild.get_member(actor_id)
        if member is None:
            raise ApiError(403, "not_member")
        return member

    async def _scope(self, guild: discord.Guild, actor: discord.Member) -> Dict[str, str]:
        """Kürzel -> Funktion (admiral/deputy/admin), für die die Person Rollen vergeben darf."""
        from bot401.cogs.verify import is_admin
        alliances = self.sheet.alliances if self.sheet else {}
        out = {}
        if is_admin(actor, await db.get_config(guild.id)):
            out = {tag: "admin" for tag in alliances}
        for tag in access.leader_tags(alliances, actor.id, await db.get_member(guild.id, actor.id)):
            out[tag] = "admiral" if alliances[tag].admiral_id == actor.id else "deputy"
        return out

    async def me(self, request: web.Request):
        guild = self.guild()
        actor = await self._actor(request, guild)
        scope = await self._scope(guild, actor)
        alliances = self.sheet.alliances if self.sheet else {}
        return web.json_response({"name": actor.display_name, "alliances": [
            {"tag": tag, "name": alliances[tag].name, "as": role} for tag, role in sorted(scope.items())]})

    async def alliance(self, request: web.Request):
        guild = self.guild()
        actor = await self._actor(request, guild)
        tag = request.match_info["tag"].upper()
        scope = await self._scope(guild, actor)
        if tag not in scope:
            raise ApiError(403, "not_your_alliance")
        return web.json_response(await self._alliance_data(guild, tag, scope[tag]))

    async def _alliance_data(self, guild: discord.Guild, tag: str, as_role: str) -> dict:
        linked = await db.list_members(guild.id)
        grants = await db.active_grants(guild.id, tag=tag)
        info = (await self.pro.alliances() or {}).get(tag)
        players = await self.pro.players(info.alliance_id) if info else None
        by_user = {r["user_id"]: r for r in linked}
        alliance = self.sheet.alliances[tag]
        rows = []
        for member in alliance_members(guild, tag, linked, grants):
            mine = {g["role"] for g in grants if g["user_id"] == member.id}
            server, nick_tag, name = names.split_nick(member.display_name)
            rows.append({"user_id": str(member.id), "display": member.display_name, "name": name,
                         "in_alliance": nick_tag == tag or (by_user.get(member.id) or {}).get("tag") == tag,
                         "stfc": stfc_status(member, by_user.get(member.id), players),
                         "verified": member_of(by_user.get(member.id), tag),
                         "leader": "admiral" if member.id == alliance.admiral_id
                         else "vice_admiral" if member.id == alliance.deputy_id else None,
                         "roles": {role: role in mine for role in st.GRANTABLE}})
        counts = {role: sum(1 for g in grants if g["role"] == role) for role in st.GRANTABLE}
        return {"tag": tag, "name": alliance.name, "as": as_role, "stfc_ok": players is not None,
                "choose_deputy": as_role in ("admiral", "admin"),
                "roles": [{"key": r, "label": st.ROLE_KEYS[r], "limit": st.GRANT_LIMITS.get(r), "count": counts[r]}
                          for r in st.GRANTABLE],
                "members": rows}

    async def set_role(self, request: web.Request):
        guild = self.guild()
        actor = await self._actor(request, guild)
        tag = request.match_info["tag"].upper()
        scope = await self._scope(guild, actor)
        if tag not in scope:
            raise ApiError(403, "not_your_alliance")
        try:
            body = await request.json()
            user_id, role, on = int(body["user_id"]), str(body["role"]), bool(body["on"])
        except (ValueError, KeyError, TypeError):
            raise ApiError(400, "body")
        if role not in st.GRANTABLE:
            raise ApiError(400, "role")
        roles = self.bot.get_cog("RolesCog")
        if not on:
            grant = next(iter(await db.active_grants(guild.id, tag=tag, user_id=user_id, role=role)), None)
            if grant is None:
                raise ApiError(409, "not_granted")
            await roles.revoke(guild, grant, actor, "website")
            return web.json_response({"ok": True})
        target = guild.get_member(user_id)
        linked = await db.list_members(guild.id)
        if target is None or target not in alliance_members(guild, tag, linked, []):
            raise ApiError(403, "not_in_alliance")
        if _role(guild, await db.get_config(guild.id), role) is None:
            raise ApiError(409, "role_not_configured")
        error = await roles.grant(guild, actor, target, tag, role)
        if error:
            return web.json_response({"ok": False, "message": error}, status=409)
        return web.json_response({"ok": True})

    async def set_deputy(self, request: web.Request):
        """Vize wählen (user_id) oder entfernen (user_id leer/0) - nur Admiral und Admins."""
        guild = self.guild()
        actor = await self._actor(request, guild)
        tag = request.match_info["tag"].upper()
        scope = await self._scope(guild, actor)
        if tag not in scope:
            raise ApiError(403, "not_your_alliance")
        if scope[tag] not in ("admiral", "admin"):
            raise ApiError(403, "only_admiral")
        try:
            body = await request.json()
            user_id = int(body.get("user_id") or 0) or None
        except (ValueError, TypeError, AttributeError):
            raise ApiError(400, "body")
        alliance = self.sheet.alliances[tag]
        if user_id is not None:
            if user_id == alliance.admiral_id:
                raise ApiError(409, "is_admiral")
            if guild.get_member(user_id) is None or not member_of(await db.get_member(guild.id, user_id), tag):
                raise ApiError(409, "not_verified")
        if user_id == alliance.deputy_id:
            return web.json_response({"ok": True})
        note = await self.bot.get_cog("RenameCog").set_deputy(guild, tag, user_id, actor)
        return web.json_response({"ok": True, "message": note or None})

    # ---------- Rahmen ----------
    def app(self, token: str) -> web.Application:
        @web.middleware
        async def guard(request: web.Request, handler):
            given = request.headers.get("Authorization", "")
            if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
                return web.json_response({"error": "unauthorized"}, status=401)
            try:
                return await handler(request)
            except ApiError as exc:
                return web.json_response({"error": exc.code}, status=exc.status)
            except web.HTTPException:
                raise                                   # z. B. 404 für unbekannte Pfade - kein Fehler des Bots
            except Exception:
                log.exception("API-Fehler %s %s", request.method, request.path)
                return web.json_response({"error": "internal"}, status=500)

        app = web.Application(middlewares=[guard], client_max_size=64 * 1024)
        app.router.add_get("/v1/me", self.me)
        app.router.add_get("/v1/alliances/{tag}", self.alliance)
        app.router.add_post("/v1/alliances/{tag}/roles", self.set_role)
        app.router.add_post("/v1/alliances/{tag}/deputy", self.set_deputy)
        return app

    async def start(self) -> Optional[web.AppRunner]:
        token = load_token()
        if not token:
            log.info("Interne API aus (kein Token).")
            return None
        runner = web.AppRunner(self.app(token), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", PORT).start()
        log.info("Interne API auf Port %d.", PORT)
        return runner
