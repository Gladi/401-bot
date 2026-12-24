"""
401.gladi.de - Rollenvergabe durch Admirale und Stellvertreter (Paket 3). Eigener Container, gleiches Image wie der Bot.

* Kein Zugriff auf Bot-Token, Datenbank oder Sheet: alles über die interne API des Bots (bot401/api.py), die selbst
  prüft, wer was darf.
* Anmeldung mit Discord OAuth2, nur "identify". Der Discord-Token wird sofort nach dem Abruf von ID und Namen
  widerrufen und nie gespeichert.
* Sitzung: ein Cookie (HttpOnly, SameSite=Lax, Secure außer in der lokalen Vorschau, 7 Tage), serverseitig nur als
  Hash. Jedes Formular trägt ein CSRF-Token; zusätzlich muss der Origin-Header passen.
* Sechs Sprachen (web401/i18n.py): ?lang=xx setzt ein Cookie; sonst Discord-Sprache aus der Anmeldung, dann
  Accept-Language, sonst Englisch.
* Sicherheits-Header setzt die App selbst (in der Vorschau gibt es kein Caddy davor). Seiten nach der Anmeldung
  landen nicht im Browser-Cache (Cache-Control: no-store); live heißen die Cookies "__Host-..." (nur https, Pfad /,
  keine Domain - keine Subdomain kann sie setzen oder überschreiben).

Start: python -u -m web401.app   (Einstellungen siehe load_config)
"""
import hmac
import logging
import os
import secrets
from typing import NamedTuple, Optional, Tuple
from urllib.parse import quote, urlencode, urlparse

import aiohttp
from aiohttp import web

from web401 import guide, render
from web401.i18n import LANGS, from_accept_language, norm, tx
from web401.sessions import SESSION_DAYS, Session, SessionStore

log = logging.getLogger("web401")

COOKIE = "b401_session"
STATE_COOKIE = "b401_oauth_state"
LANG_COOKIE = "b401_lang"
LANG_DAYS = 365
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                               "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY",
    "X-Robots-Tag": "noindex, nofollow",
}


class Config(NamedTuple):
    base_url: str          # https://401.gladi.de bzw. http://localhost:8090 (Vorschau)
    prefix: str            # "" (eigene Subdomain)
    bot_api: str           # http://bot401:8091
    token: str             # gemeinsames Geheimnis mit dem Bot
    client_id: str         # Discord-Anwendung (öffentlich)
    client_secret: str     # leer = Anmeldung nicht möglich (Vorschau ohne Secret)
    db_path: str
    discord_api: str       # https://discord.com/api/v10 (in Tests: Schein-Server)

    @property
    def secure(self) -> bool:
        return self.base_url.startswith("https://")

    @property
    def host_cookies(self) -> bool:
        """__Host- verlangt Secure und Path=/ - also nur live (https, eigene Subdomain ohne Präfix)."""
        return self.secure and not self.prefix

    def cookie(self, name: str) -> str:
        return f"__Host-{name}" if self.host_cookies else name

    def set_cookie(self, resp: web.StreamResponse, name: str, value: str, max_age: int):
        resp.set_cookie(self.cookie(name), value, max_age=max_age, path=self.prefix or "/", secure=self.secure,
                        httponly=True, samesite="Lax")

    def del_cookie(self, resp: web.StreamResponse, name: str):
        resp.del_cookie(self.cookie(name), path=self.prefix or "/", secure=self.secure, httponly=True,
                        samesite="Lax")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def load_config() -> Config:
    return Config(
        base_url=os.getenv("BOT401_WEB_BASE_URL", "https://401.gladi.de").rstrip("/"),
        prefix=os.getenv("BOT401_WEB_PREFIX", "").rstrip("/"),
        bot_api=os.getenv("BOT401_BOT_API", "http://bot401:8091").rstrip("/"),
        token=_read(os.getenv("BOT401_INTERNAL_TOKEN_FILE", "/run/secrets/bot401_internal_token")),
        client_id=os.environ["BOT401_CLIENT_ID"],
        client_secret=_read(os.getenv("BOT401_CLIENT_SECRET_FILE", "/run/secrets/bot401_client_secret")),
        db_path=os.getenv("BOT401_WEB_DB", "/app/web-data/sessions.db"),
        discord_api=os.getenv("BOT401_DISCORD_API", "https://discord.com/api/v10").rstrip("/"),
    )


CONFIG = web.AppKey("config", Config)
STORE = web.AppKey("store", SessionStore)
HTTP = web.AppKey("http", aiohttp.ClientSession)


class BotUnavailable(Exception):
    pass


async def bot_call(app: web.Application, method: str, path: str, body: Optional[dict] = None) -> Tuple[int, dict]:
    cfg = app[CONFIG]
    try:
        async with app[HTTP].request(method, cfg.bot_api + path, json=body, timeout=aiohttp.ClientTimeout(total=20),
                                     headers={"Authorization": f"Bearer {cfg.token}"}) as resp:
            return resp.status, await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("Bot-API %s %s nicht erreichbar: %s", method, path, type(exc).__name__)
        raise BotUnavailable() from exc


# ----------------- Hilfen -----------------
def _session(request: web.Request) -> Tuple[Optional[str], Optional[Session]]:
    token = request.cookies.get(request.app[CONFIG].cookie(COOKIE))
    return token, request.app[STORE].get(token)


def _lang(request: web.Request, session: Optional[Session] = None) -> str:
    """?lang=xx > Cookie > Discord-Sprache der Sitzung > Accept-Language > Englisch."""
    asked = request.query.get("lang", "")
    if asked in LANGS:
        return asked
    stored = request.cookies.get(request.app[CONFIG].cookie(LANG_COOKIE), "")
    if stored in LANGS:
        return stored
    return norm(session.lang if session else None) or from_accept_language(request.headers.get("Accept-Language")) \
        or "en"


def _bot_down(request: web.Request, session: Session) -> web.Response:
    lang = _lang(request, session)
    return _page(render.error_page(request.app[CONFIG].prefix, tx(lang, "err_bot"), session.name, session.csrf, lang,
                                   request.path), 503)


def _page(text: str, status: int = 200) -> web.Response:
    return web.Response(text=text, status=status, content_type="text/html", charset="utf-8")


def _redirect(location: str) -> web.Response:
    return web.Response(status=303, headers={"Location": location})


def _alliance_url(cfg: "Config", tag: str, msg: Optional[str] = None) -> str:
    """Seite einer Allianz; Kürzel und Meldung kodiert (KØRN darf nicht roh in den Location-Header)."""
    return f"{cfg.prefix}/a/{quote(tag, safe='')}" + (f"?msg={quote(str(msg), safe='')}" if msg else "")


def _tag(request: web.Request) -> str:
    tag = request.match_info["tag"]
    if not 1 <= len(tag) <= 6 or not all(c.isalnum() for c in tag):
        raise web.HTTPNotFound()
    return tag.upper()


async def _check_form(request: web.Request, session: Optional[Session]) -> Optional[dict]:
    """POST-Formular mit gültigem CSRF-Token und passender Herkunft, sonst None."""
    if session is None:
        return None
    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.app[CONFIG].base_url:
        return None
    form = await request.post()
    if not hmac.compare_digest(str(form.get("csrf", "")), session.csrf):
        return None
    return dict(form)


# ----------------- Seiten -----------------
async def healthz(request: web.Request):
    return web.Response(text="ok")


async def guide_page(request: web.Request):
    """Öffentliche Anleitung zu allen Bot-Funktionen (ohne Anmeldung)."""
    return _page(guide.guide_page(request.app[CONFIG].prefix, _lang(request, _session(request)[1]), request.path))


async def changelog_page(request: web.Request):
    """Öffentlicher Changelog (ohne Anmeldung, vorerst nur Englisch)."""
    return _page(guide.changelog_page(request.app[CONFIG].prefix, _lang(request, _session(request)[1]), request.path))


async def index(request: web.Request):
    cfg, (_token, session) = request.app[CONFIG], _session(request)
    lang = _lang(request, session)
    if session is None:
        return _page(render.login_page(cfg.prefix, lang, request.path, failed=request.query.get("login") == "failed"))
    try:
        status, me = await bot_call(request.app, "GET", f"/v1/me?actor_id={session.user_id}")
    except BotUnavailable:
        return _bot_down(request, session)
    alliances = me.get("alliances", []) if status == 200 else []
    if len(alliances) == 1 and request.query.get("all") != "1":
        return _redirect(_alliance_url(cfg, alliances[0]["tag"]))
    return _page(render.home_page(cfg.prefix, session.name, session.csrf, alliances, lang, request.path))


async def alliance(request: web.Request):
    cfg, (_token, session) = request.app[CONFIG], _session(request)
    if session is None:
        return _redirect(f"{cfg.prefix}/")
    tag, lang = _tag(request), _lang(request, session)
    try:
        status, data = await bot_call(request.app, "GET", f"/v1/alliances/{quote(tag, safe='')}?actor_id={session.user_id}")
    except BotUnavailable:
        return _bot_down(request, session)
    if status != 200:
        code = data.get("error")
        text = tx(lang, f"msg_{code}") if code in render.MESSAGES else tx(lang, "err_not_allowed")
        return _page(render.error_page(cfg.prefix, text, session.name, session.csrf, lang, request.path), 403)
    return _page(render.alliance_page(cfg.prefix, session.name, session.csrf, data, request.query.get("msg"),
                                      lang=lang, path=request.path))


async def set_role(request: web.Request):
    cfg, (_token, session) = request.app[CONFIG], _session(request)
    tag = _tag(request)
    form = await _check_form(request, session)
    if form is None:
        return _redirect(_alliance_url(cfg, tag, "bad_form") if session else f"{cfg.prefix}/")
    try:
        user_id, role, on = int(form.get("user_id", "")), str(form.get("role", "")), form.get("on") == "1"
    except ValueError:
        return _redirect(_alliance_url(cfg, tag, "bad_form"))
    try:
        if on and form.get("confirm") != "1":           # nicht auf stfc.pro gefunden -> erst bestätigen lassen
            status, data = await bot_call(request.app, "GET", f"/v1/alliances/{quote(tag, safe='')}?actor_id={session.user_id}")
            member = next((m for m in data.get("members", []) if m["user_id"] == str(user_id)), None)
            info = next((r for r in data.get("roles", []) if r["key"] == role), None)
            if status == 200 and member and info and member["stfc"] == "missing":
                lang = _lang(request, session)
                return _page(render.confirm_page(cfg.prefix, session.name, session.csrf, tag, member, info, lang,
                                                 f"{cfg.prefix}/a/{tag}"))
        status, result = await bot_call(request.app, "POST", f"/v1/alliances/{quote(tag, safe='')}/roles?actor_id={session.user_id}",
                                        {"user_id": user_id, "role": role, "on": on})
        if status == 200:
            return _redirect(_alliance_url(cfg, tag, "added" if on else "removed"))
        if result.get("message"):                       # Text vom Bot (z. B. Senate-Grenze)
            status2, data = await bot_call(request.app, "GET",
                                           f"/v1/alliances/{quote(tag, safe='')}?actor_id={session.user_id}")
            if status2 == 200:
                return _page(render.alliance_page(cfg.prefix, session.name, session.csrf, data,
                                                  error=result["message"], lang=_lang(request, session),
                                                  path=f"{cfg.prefix}/a/{tag}"), 409)
    except BotUnavailable:
        return _bot_down(request, session)
    return _redirect(_alliance_url(cfg, tag, result.get("error", "bad_form")))


async def set_deputy(request: web.Request):
    """Vize wählen oder entfernen (user_id leer) - was erlaubt ist, entscheidet der Bot."""
    cfg, (_token, session) = request.app[CONFIG], _session(request)
    tag = _tag(request)
    form = await _check_form(request, session)
    if form is None:
        return _redirect(_alliance_url(cfg, tag, "bad_form") if session else f"{cfg.prefix}/")
    raw = str(form.get("user_id", "")).strip()
    if raw and not raw.isdigit():
        return _redirect(_alliance_url(cfg, tag, "bad_form"))
    try:
        status, result = await bot_call(request.app, "POST", f"/v1/alliances/{quote(tag, safe='')}/deputy?actor_id={session.user_id}",
                                        {"user_id": int(raw) if raw else None})
    except BotUnavailable:
        return _bot_down(request, session)
    if status == 200:
        return _redirect(_alliance_url(cfg, tag, "deputy_set" if raw else "deputy_removed"))
    return _redirect(_alliance_url(cfg, tag, result.get("error", "bad_form")))


async def login(request: web.Request):
    cfg = request.app[CONFIG]
    if not cfg.client_secret:
        lang = _lang(request)
        return _page(render.error_page(cfg.prefix, tx(lang, "err_login_setup"), lang=lang, path=request.path), 503)
    state = secrets.token_urlsafe(24)
    query = urlencode({"response_type": "code", "client_id": cfg.client_id, "scope": "identify", "state": state,
                       "redirect_uri": f"{cfg.base_url}{cfg.prefix}/callback", "prompt": "none"})
    resp = _redirect(f"{AUTHORIZE_URL}?{query}")
    cfg.set_cookie(resp, STATE_COOKIE, state, max_age=600)
    return resp


async def callback(request: web.Request):
    cfg = request.app[CONFIG]
    failed = _redirect(f"{cfg.prefix}/?login=failed")
    cfg.del_cookie(failed, STATE_COOKIE)
    state, expected = request.query.get("state", ""), request.cookies.get(cfg.cookie(STATE_COOKIE), "")
    code = request.query.get("code")
    if not code or not expected or not hmac.compare_digest(state, expected):
        return failed
    # Client-Daten als Header (der auth=-Parameter fällt in aiohttp 4 weg)
    auth = {"Authorization": aiohttp.BasicAuth(cfg.client_id, cfg.client_secret).encode()}
    http = request.app[HTTP]
    try:
        async with http.post(f"{cfg.discord_api}/oauth2/token", headers=auth, data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": f"{cfg.base_url}{cfg.prefix}/callback",
        }, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            access = (await resp.json(content_type=None)).get("access_token") if resp.status == 200 else None
        if not access:
            log.warning("OAuth: Code-Tausch fehlgeschlagen.")
            return failed
        async with http.get(f"{cfg.discord_api}/users/@me", headers={"Authorization": f"Bearer {access}"},
                            timeout=aiohttp.ClientTimeout(total=15)) as resp:
            me = await resp.json(content_type=None) if resp.status == 200 else {}
        # Token sofort widerrufen - wir brauchen ihn nicht mehr und speichern ihn nie
        async with http.post(f"{cfg.discord_api}/oauth2/token/revoke", headers=auth,
                             data={"token": access, "token_type_hint": "access_token"},
                             timeout=aiohttp.ClientTimeout(total=15)):
            pass
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("OAuth: Discord nicht erreichbar (%s).", type(exc).__name__)
        return failed
    if not str(me.get("id", "")).isdigit():
        return failed
    token = request.app[STORE].create(int(me["id"]), me.get("global_name") or me.get("username") or "?",
                                      norm(me.get("locale")))
    resp = _redirect(f"{cfg.prefix}/")
    cfg.set_cookie(resp, COOKIE, token, max_age=SESSION_DAYS * 86400)
    cfg.del_cookie(resp, STATE_COOKIE)
    log.info("Anmeldung von %s.", me["id"])
    return resp


async def logout(request: web.Request):
    cfg, (token, session) = request.app[CONFIG], _session(request)
    resp = _redirect(f"{cfg.prefix}/")
    if await _check_form(request, session) is not None:    # ohne gültiges CSRF-Token bleibt die Sitzung samt Cookie
        request.app[STORE].delete(token)
        cfg.del_cookie(resp, COOKIE)
    return resp


@web.middleware
async def security_headers(request: web.Request, handler):
    cfg = request.app[CONFIG]
    extra = dict(HEADERS) | ({"Strict-Transport-Security": "max-age=31536000"} if cfg.secure else {})
    if not request.path.startswith(f"{cfg.prefix}/static/"):
        extra["Vary"] = "Cookie, Accept-Language"  # Sprache hängt am Cookie bzw. am Browser
        if not request.path.startswith((f"{cfg.prefix}/guide", f"{cfg.prefix}/changelog")):
            extra["Cache-Control"] = "no-store"   # Seiten mit Namen und CSRF-Token nie im Browser-Cache
    try:
        resp = await handler(request)
    except web.HTTPException as exc:
        exc.headers.update(extra)
        raise
    resp.headers.update(extra)
    if request.query.get("lang", "") in LANGS:     # Sprachwahl merken
        cfg.set_cookie(resp, LANG_COOKIE, request.query["lang"], max_age=LANG_DAYS * 86400)
    return resp


def create_app(cfg: Config) -> web.Application:
    app = web.Application(middlewares=[security_headers], client_max_size=64 * 1024)
    app[CONFIG] = cfg
    app[STORE] = SessionStore(cfg.db_path)

    async def http_ctx(app_: web.Application):
        app_[HTTP] = aiohttp.ClientSession()
        yield
        await app_[HTTP].close()

    app.cleanup_ctx.append(http_ctx)
    p = cfg.prefix
    app.router.add_get(f"{p}/healthz", healthz)
    app.router.add_get(f"{p}/", index)
    app.router.add_get(f"{p}/guide", guide_page)
    app.router.add_get(f"{p}/changelog", changelog_page)
    app.router.add_get(f"{p}/login", login)
    app.router.add_get(f"{p}/callback", callback)
    app.router.add_post(f"{p}/logout", logout)
    app.router.add_get(f"{p}/a/{{tag}}", alliance)
    app.router.add_post(f"{p}/a/{{tag}}/role", set_role)
    app.router.add_post(f"{p}/a/{{tag}}/deputy", set_deputy)
    app.router.add_static(f"{p}/static/", STATIC)
    return app


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    if urlparse(cfg.base_url).scheme != "https" and not cfg.base_url.startswith("http://localhost"):
        raise SystemExit("BOT401_WEB_BASE_URL muss https sein (außer http://localhost für die Vorschau)")
    if not cfg.token:
        raise SystemExit("Internes Token fehlt (BOT401_INTERNAL_TOKEN_FILE)")
    log.info("401-Webseite startet: %s%s (Bot-API %s)", cfg.base_url, cfg.prefix, cfg.bot_api)
    web.run_app(create_app(cfg), host="0.0.0.0", port=int(os.getenv("BOT401_WEB_PORT", "8090")), access_log=None,
                print=None)


if __name__ == "__main__":
    main()
