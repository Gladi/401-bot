"""Webseite 401.gladi.de und interne API: Anmeldung, Rechte, Formulare, Mitgliederliste (offline, Schein-Server)."""
import asyncio
import os
import tempfile
import unittest
import unittest.mock
from types import SimpleNamespace

import _testenv  # noqa: F401

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from bot401 import api, db, sheets, stfc  # noqa: E402
from web401 import app as webapp, render  # noqa: E402

TOKEN = "t" * 40


def fake_member(uid, nick, bot=False):
    return SimpleNamespace(id=uid, display_name=nick, bot=bot)


class MemberListTests(unittest.TestCase):
    def test_alliance_members(self):
        guild = SimpleNamespace(members=[
            fake_member(1, "[ABC] Zed"), fake_member(2, "[abc] alpha"), fake_member(3, "[XYZ] Other"),
            fake_member(4, "[78] [ABC] Guest"), fake_member(5, "Linked"), fake_member(6, "[XYZ] Old"),
            fake_member(7, "[ABC] Bot", bot=True)])
        linked = [{"user_id": 5, "tag": "ABC"}, {"user_id": 3, "tag": "XYZ"}]
        grants = [{"user_id": 6, "tag": "ABC"}]
        got = [m.id for m in api.alliance_members(guild, "ABC", linked, grants)]
        self.assertEqual(got, [2, 5, 6, 1])            # nach Name sortiert; Gast von Server 78 und Bot nicht

    def test_stfc_status(self):
        players = {9: stfc.Player(9, "Zed", "ABC", "Agent", 1, "")}
        self.assertEqual(api.stfc_status(fake_member(1, "[ABC] zed"), None, players), "found")
        self.assertEqual(api.stfc_status(fake_member(1, "[ABC] Renamed"), {"player_id": 9}, players), "found")
        self.assertEqual(api.stfc_status(fake_member(1, "[ABC] Nobody"), None, players), "missing")
        self.assertEqual(api.stfc_status(fake_member(1, "[ABC] Zed"), None, None), "unknown")


class RenderTests(unittest.TestCase):
    def test_escape_and_toggles(self):
        data = {"tag": "ABC", "name": "<b>Alpha</b>", "as": "admiral", "stfc_ok": True,
                "roles": [{"key": "senate", "label": "Senate", "limit": 2, "count": 2},
                          {"key": "diplomat", "label": "Diplomat", "limit": None, "count": 0}],
                "members": [{"user_id": "5", "display": "[ABC] <script>", "name": "<script>", "in_alliance": True,
                             "stfc": "missing", "roles": {"senate": False, "diplomat": True}}]}
        page = render.alliance_page("", "Me", "csrf1", data)
        self.assertNotIn("<script>", page.replace('<script src="/static/theme.js"></script>', ""))
        self.assertIn("&lt;b&gt;Alpha", page)
        self.assertIn("Senate (2/2)", page)
        self.assertIn('title="Limit reached" disabled', page)         # Senate voll -> nicht vergebbar
        self.assertIn("✓ Diplomat", page)
        self.assertIn('href="/?all=1">← All alliances</a>', page)              # zurück zur Übersicht
        self.assertIn('href="/?all=1">Overview</a>', page)

    def test_deputy_column(self):
        members = [{"user_id": "1", "display": "[ABC] Ad", "name": "Ad", "in_alliance": True, "stfc": "found",
                    "roles": {}, "verified": True, "leader": "admiral"},
                   {"user_id": "2", "display": "[ABC] Vi", "name": "Vi", "in_alliance": True, "stfc": "found",
                    "roles": {}, "verified": True, "leader": "vice_admiral"},
                   {"user_id": "3", "display": "[ABC] Ne", "name": "Ne", "in_alliance": True, "stfc": "found",
                    "roles": {}, "verified": False, "leader": None}]
        data = {"tag": "ABC", "name": "Alpha", "as": "admiral", "stfc_ok": True, "roles": [], "members": members,
                "choose_deputy": True}
        page = render.alliance_page("", "Me", "c", data)
        self.assertIn('action="/a/ABC/deputy"', page)
        self.assertIn('name="user_id" value="">', page)                      # Vize entfernen
        self.assertIn('title="Only verified members of the alliance" disabled>Choose', page)
        self.assertIn("Admiral</span>", page)
        page = render.alliance_page("", "Me", "c", {**data, "as": "deputy", "choose_deputy": False})
        self.assertNotIn("/deputy", page)                                   # Vize sieht nur den Stand
        self.assertIn('<span class="pill ok">✓ Vice Admiral</span>', page)


class FakeBot:
    """Schein-Bot-API: merkt sich Aufrufe."""
    def __init__(self):
        self.calls = []
        self.member_stfc = "found"

    def app(self):
        async def me(request):
            self.calls.append(("me", request.query["actor_id"]))
            return web.json_response({"alliances": [{"tag": "ABC", "name": "Alpha", "as": "admiral"}]})

        async def alliance(request):
            return web.json_response({"tag": "ABC", "name": "Alpha", "as": "admiral", "stfc_ok": True,
                                      "roles": [{"key": "diplomat", "label": "Diplomat", "limit": None, "count": 0}],
                                      "members": [{"user_id": "5", "display": "[ABC] Zed", "name": "Zed",
                                                   "in_alliance": True, "stfc": self.member_stfc,
                                                   "roles": {"diplomat": False}}]})

        async def roles(request):
            assert request.headers["Authorization"] == f"Bearer {TOKEN}"
            self.calls.append(("roles", request.query["actor_id"], await request.json()))
            return web.json_response({"ok": True})

        a = web.Application()
        a.router.add_get("/v1/me", me)
        a.router.add_get("/v1/alliances/{tag}", alliance)
        a.router.add_post("/v1/alliances/{tag}/roles", roles)

        async def deputy(request):
            self.calls.append(("deputy", request.query["actor_id"], await request.json()))
            return web.json_response({"ok": True})
        a.router.add_post("/v1/alliances/{tag}/deputy", deputy)
        return a


class WebTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fake = FakeBot()
        self.bot_server = TestServer(self.fake.app())
        await self.bot_server.start_server()
        cfg = webapp.Config("http://localhost:8090", "", str(self.bot_server.make_url("")).rstrip("/"), TOKEN, "123",
                            "secret", os.path.join(tempfile.mkdtemp(), "s.db"), "http://unused")
        self.web = webapp.create_app(cfg)
        self.client = TestClient(TestServer(self.web))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await self.bot_server.close()

    def login(self, user_id=42):
        token = self.web[webapp.STORE].create(user_id, "Admiral")
        self.client.session.cookie_jar.update_cookies({webapp.COOKIE: token})
        return self.web[webapp.STORE].get(token)

    async def test_login_page_and_headers(self):
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        self.assertIn("Log in with Discord", await resp.text())
        self.assertIn("frame-ancestors 'none'", resp.headers["Content-Security-Policy"])
        resp = await self.client.get("/login", allow_redirects=False)
        self.assertEqual(resp.status, 303)
        self.assertIn("scope=identify", resp.headers["Location"])
        self.assertIn("redirect_uri=http%3A%2F%2Flocalhost%3A8090%2Fcallback", resp.headers["Location"])
        resp = await self.client.get("/callback?code=x&state=forged", allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/?login=failed")

    async def test_guide_is_public(self):
        import re
        from web401 import guide
        resp = await self.client.get("/guide")
        self.assertEqual(resp.status, 200)
        text = await resp.text()
        for key in guide.SECTIONS:
            self.assertIn(f'id="{key}"', text)
            self.assertIn(f'href="#{key}"', text)
        self.assertNotIn("Log in with Discord", text)
        self.assertIn("frame-ancestors 'none'", resp.headers["Content-Security-Policy"])
        self.assertNotIn("style=", text)                       # CSP: keine Inline-Styles
        links = re.findall(r'discord.com/channels/(\d+)/(\d+)', text)
        known = {str(cid) for cid, _name in guide.CHANNELS.values()}
        self.assertTrue(links and all(g == str(guide.GUILD) and c in known for g, c in links))
        self.assertNotIn("〢", re.sub(r'<a [^>]*>#[^<]*</a>|<code>[^<]*</code>|<title>[^<]*</title>', "", text))
        gifs = re.findall(r'src="/static/([\w-]+\.gif)"', text)
        self.assertEqual(len(gifs), 3)
        for name in gifs:
            gif = await self.client.get(f"/static/{name}")
            self.assertEqual(gif.status, 200)
            self.assertEqual(gif.headers["Content-Type"], "image/gif")
        self.assertIn('href="/guide"', await (await self.client.get("/")).text())

    async def test_changelog_is_public_and_english(self):
        import re
        from web401 import guide
        resp = await self.client.get("/changelog?lang=de")
        self.assertEqual(resp.status, 200)
        text = await resp.text()
        self.assertIn('<div lang="en"><h1>401-Bot changelog</h1>', text)
        self.assertNotIn("{", text.split("<body>", 1)[1])                 # kein Platzhalter übrig
        self.assertNotIn("style=", text)
        self.assertIsNone(resp.headers.get("Cache-Control"))
        links = re.findall(r'discord.com/channels/(\d+)/(\d+)', text)
        known = {str(cid) for cid, _name in guide.CHANNELS.values()}
        self.assertTrue(links and all(g == str(guide.GUILD) and c in known for g, c in links))
        dates = re.findall(r'<section id="(\d{4}-\d{2}-\d{2})" class="guide">', text)
        self.assertEqual(dates, sorted(dates, reverse=True))               # neueste zuerst
        self.assertIn('href="/guide#territory-guidelines"', text)
        for lang in ("en", "de", "fr", "es", "it", "ru"):                 # der Anker aus dem Changelog gibt es überall
            self.assertIn('id="territory-guidelines"', guide.guide_page("", lang))
        for page in ("/guide", "/"):
            self.assertIn('href="/changelog"', await (await self.client.get(page)).text())

    async def test_single_alliance_redirect_and_page(self):
        self.login()
        resp = await self.client.get("/", allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/ABC")
        resp = await self.client.get("/a/abc")
        self.assertIn("[ABC] Alpha", await resp.text())
        self.assertEqual((await self.client.get("/a/ab-c")).status, 404)

    async def test_role_form_csrf_confirm(self):
        session = self.login()
        resp = await self.client.post("/a/ABC/role", data={"csrf": "wrong", "user_id": "5", "role": "diplomat",
                                                          "on": "1"}, allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/ABC?msg=bad_form")
        resp = await self.client.post("/a/ABC/role", data={"csrf": session.csrf, "user_id": "5", "role": "diplomat",
                                                          "on": "1"}, headers={"Origin": "https://evil.example"},
                                      allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/ABC?msg=bad_form")
        self.fake.member_stfc = "missing"
        resp = await self.client.post("/a/ABC/role", data={"csrf": session.csrf, "user_id": "5", "role": "diplomat",
                                                          "on": "1"}, allow_redirects=False)
        self.assertIn("Please confirm", await resp.text())
        self.assertFalse([c for c in self.fake.calls if c[0] == "roles"])
        resp = await self.client.post("/a/ABC/role", data={"csrf": session.csrf, "user_id": "5", "role": "diplomat",
                                                          "on": "1", "confirm": "1"}, allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/ABC?msg=added")
        self.assertEqual(self.fake.calls[-1], ("roles", "42", {"user_id": 5, "role": "diplomat", "on": True}))

    async def test_deputy_form(self):
        session = self.login()
        resp = await self.client.post("/a/ABC/deputy", data={"csrf": "wrong", "user_id": "5"}, allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/ABC?msg=bad_form")
        resp = await self.client.post("/a/ABC/deputy", data={"csrf": session.csrf, "user_id": "5"},
                                      allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/ABC?msg=deputy_set")
        self.assertEqual(self.fake.calls[-1], ("deputy", "42", {"user_id": 5}))
        resp = await self.client.post("/a/ABC/deputy", data={"csrf": session.csrf, "user_id": ""},
                                      allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/ABC?msg=deputy_removed")
        self.assertEqual(self.fake.calls[-1], ("deputy", "42", {"user_id": None}))

    async def test_logout_needs_csrf(self):
        session = self.login()
        resp = await self.client.post("/logout", data={"csrf": "wrong"}, allow_redirects=False)
        self.assertNotIn(webapp.COOKIE, resp.cookies)                  # Cookie bleibt ohne gültiges Token
        self.assertIsNotNone(self.web[webapp.STORE].get(self.client.session.cookie_jar.filter_cookies(
            self.client.make_url("/"))[webapp.COOKIE].value))
        resp = await self.client.post("/logout", data={"csrf": session.csrf}, allow_redirects=False)
        self.assertIn(webapp.COOKIE, resp.cookies)                     # gelöscht (leerer Wert, abgelaufen)


class HardeningTests(unittest.IsolatedAsyncioTestCase):
    """Gemini R25 A4 (Nutzer 2026-12-13): no-store, kodierte Location, __Host--Cookies live, Lösch-Cookies mit Flags,
    Bot weg zwischen zwei Aufrufen -> 503 statt 500."""

    async def asyncSetUp(self):
        self.fake = FakeBot()
        self.bot_server = TestServer(self.fake.app())
        await self.bot_server.start_server()
        self.cfg = webapp.Config("http://localhost:8090", "", str(self.bot_server.make_url("")).rstrip("/"), TOKEN,
                                 "123", "secret", os.path.join(tempfile.mkdtemp(), "s.db"), "http://unused")
        self.web = webapp.create_app(self.cfg)
        self.client = TestClient(TestServer(self.web))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await self.bot_server.close()

    def login(self):
        token = self.web[webapp.STORE].create(42, "Admiral")
        self.client.session.cookie_jar.update_cookies({webapp.COOKIE: token})
        return self.web[webapp.STORE].get(token)

    async def test_no_store_except_guide_and_static(self):
        self.login()
        self.assertEqual((await self.client.get("/a/ABC")).headers.get("Cache-Control"), "no-store")
        self.assertEqual((await self.client.get("/", allow_redirects=False)).headers.get("Cache-Control"), "no-store")
        self.assertIsNone((await self.client.get("/guide")).headers.get("Cache-Control"))
        self.assertIsNone((await self.client.get("/static/territory-selection-flow.gif")).headers.get("Cache-Control"))

    async def test_location_is_encoded(self):
        session = self.login()
        resp = await self.client.post("/a/KØRN/role", data={"csrf": "wrong"}, allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/a/K%C3%98RN?msg=bad_form")
        self.assertTrue(session)

    def test_host_cookies_only_live(self):
        live = self.cfg._replace(base_url="https://401.gladi.de")
        self.assertEqual(live.cookie(webapp.COOKIE), "__Host-b401_session")
        self.assertEqual(self.cfg.cookie(webapp.COOKIE), "b401_session")          # Vorschau: http, kein Secure
        self.assertEqual(live._replace(prefix="/x").cookie(webapp.COOKIE), "b401_session")   # Pfad nicht /
        resp = web.Response()
        live.del_cookie(resp, webapp.COOKIE)
        morsel = resp.cookies["__Host-b401_session"]
        self.assertTrue(morsel["secure"] and morsel["httponly"])
        self.assertEqual((morsel["samesite"], morsel["path"], morsel["max-age"]), ("Lax", "/", "0"))

    async def test_bot_gone_between_calls_gives_503(self):
        session = self.login()
        calls = []

        async def flaky(app, method, path, body=None):
            calls.append(method)
            if method == "POST":
                return 409, {"error": "limit", "message": "Senate is full"}
            raise webapp.BotUnavailable()
        with unittest.mock.patch.object(webapp, "bot_call", flaky):
            resp = await self.client.post("/a/ABC/role", data={"csrf": session.csrf, "user_id": "5",
                                                              "role": "diplomat", "on": "1", "confirm": "1"},
                                          allow_redirects=False)
        self.assertEqual((resp.status, calls), (503, ["POST", "GET"]))


class ApiGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_token_required(self):
        client = TestClient(TestServer(api.Api(SimpleNamespace(guilds=[], get_guild=lambda gid: None, get_cog=lambda n: None)).app(TOKEN)))
        await client.start_server()
        try:
            self.assertEqual((await client.get("/v1/me?actor_id=1")).status, 401)
            resp = await client.get("/v1/me?actor_id=1", headers={"Authorization": f"Bearer {TOKEN}"})
            self.assertEqual(resp.status, 503)                       # kein Server bekannt -> not_ready
        finally:
            await client.close()


class DeputyApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_admiral_picks_verified_members(self):
        db.init()
        gid = 7401
        guild = SimpleNamespace(id=gid)

        def person(uid, admin=False):
            return SimpleNamespace(id=uid, display_name=f"[ABC] P{uid}", bot=False, guild=guild, roles=[],
                                   guild_permissions=SimpleNamespace(administrator=admin))
        people = {uid: person(uid) for uid in (1, 2, 3, 4)} | {9: person(9, admin=True)}
        guild.get_member, guild.members = people.get, list(people.values())
        for uid in (1, 2, 3):
            db.save_member_sync(gid, uid, None, "ABC", f"P{uid}", 100 + uid)
        db.save_member_sync(gid, 4, None, "XYZ", "P4", 104)                  # andere Allianz
        calls = []

        class Rename:
            async def set_deputy(self, g, tag, uid, actor):
                calls.append((tag, uid, actor.id))
                return ""
        cogs = {"SheetCog": SimpleNamespace(alliances={"ABC": sheets.Alliance("Alpha", "ABC", "P1", 1, "P2", 2)}),
                "RenameCog": Rename()}
        bot = SimpleNamespace(guilds=[guild], get_guild=lambda x: guild, get_cog=cogs.get)
        client = TestClient(TestServer(api.Api(bot).app(TOKEN)))
        await client.start_server()

        async def post(actor, user_id):
            resp = await client.post(f"/v1/alliances/ABC/deputy?actor_id={actor}", json={"user_id": user_id},
                                     headers={"Authorization": f"Bearer {TOKEN}"})
            return resp.status, (await resp.json()).get("error")
        try:
            self.assertEqual(await post(2, 3), (403, "only_admiral"))         # der Vize wählt nicht
            self.assertEqual(await post(3, 3), (403, "not_your_alliance"))
            self.assertEqual(await post(1, 1), (409, "is_admiral"))
            self.assertEqual(await post(1, 4), (409, "not_verified"))
            self.assertEqual(await post(1, 2), (200, None))                   # ist schon Vize: nichts zu tun
            self.assertEqual(calls, [])
            self.assertEqual(await post(1, 3), (200, None))
            self.assertEqual(await post(9, None), (200, None))                # Admin entfernt den Vize
            self.assertEqual(calls, [("ABC", 3, 1), ("ABC", None, 9)])
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()


class LanguageTests(unittest.IsolatedAsyncioTestCase):
    """Sechs Sprachen: Wahl per ?lang (Cookie), Discord-Sprache aus der Anmeldung, Accept-Language, Englisch."""

    async def asyncSetUp(self):
        self.fake = FakeBot()
        self.bot_server = TestServer(self.fake.app())
        await self.bot_server.start_server()
        discord_app = web.Application()

        async def token(request):
            return web.json_response({"access_token": "a"})

        async def me(request):
            return web.json_response({"id": "42", "username": "adm", "locale": "es-ES"})

        discord_app.router.add_post("/oauth2/token", token)
        discord_app.router.add_post("/oauth2/token/revoke", token)
        discord_app.router.add_get("/users/@me", me)
        self.discord = TestServer(discord_app)
        await self.discord.start_server()
        cfg = webapp.Config("http://localhost:8090", "", str(self.bot_server.make_url("")).rstrip("/"), TOKEN, "123",
                            "secret", os.path.join(tempfile.mkdtemp(), "s.db"),
                            str(self.discord.make_url("")).rstrip("/"))
        self.web = webapp.create_app(cfg)
        self.client = TestClient(TestServer(self.web))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        await self.bot_server.close()
        await self.discord.close()

    async def test_lang_parameter_sets_cookie_and_sticks(self):
        resp = await self.client.get("/?lang=de")
        text = await resp.text()
        self.assertIn('<html lang="de"', text)
        self.assertIn("Mit Discord anmelden", text)
        self.assertIn(webapp.LANG_COOKIE, resp.cookies)
        self.assertIn("Cookie", resp.headers["Vary"])
        text = await (await self.client.get("/guide")).text()      # Cookie gilt auch für die Anleitung
        self.assertIn('<html lang="de"', text)
        self.assertIn("Wer darf was", text)

    async def test_unknown_lang_is_ignored_and_accept_language_used(self):
        resp = await self.client.get("/?lang=xx", headers={"Accept-Language": "it-IT,it;q=0.9,en;q=0.5"})
        self.assertIn('<html lang="it"', await resp.text())
        self.assertNotIn(webapp.LANG_COOKIE, resp.cookies)
        resp = await self.client.get("/", headers={"Accept-Language": "pt-BR, ja;q=0.8"})
        self.assertIn('<html lang="en"', await resp.text())

    async def test_login_remembers_discord_language(self):
        resp = await self.client.get("/login", allow_redirects=False)
        state = resp.headers["Location"].split("state=")[1].split("&")[0]
        resp = await self.client.get(f"/callback?code=c&state={state}", allow_redirects=False)
        self.assertEqual(resp.headers["Location"], "/")
        token = resp.cookies[webapp.COOKIE].value
        self.assertEqual(self.web[webapp.STORE].get(token).lang, "es")
        text = await (await self.client.get("/?all=1")).text()
        self.assertIn('<html lang="es"', text)
        text = await (await self.client.get("/?all=1&lang=ru")).text()   # eigene Wahl schlägt Discord-Sprache
        self.assertIn('<html lang="ru"', text)

    async def test_language_switch_links_keep_the_page(self):
        text = await (await self.client.get("/guide?lang=fr")).text()
        for code in ("en", "de", "fr", "es", "it", "ru"):
            self.assertIn(f'href="/guide?lang={code}"', text)
        self.assertIn('aria-current="true">FR', text)


class TranslationTests(unittest.TestCase):
    def test_every_language_renders_all_pages(self):
        from web401 import guide
        from web401.i18n import LANGS
        data = {"tag": "KØRN", "name": "Kørn", "as": "admiral", "stfc_ok": False, "choose_deputy": True,
                "roles": [{"key": "senate", "label": "Senate", "count": 2, "limit": 2}],
                "members": [{"user_id": "1", "name": "<b>x</b>", "stfc": "missing", "in_alliance": False,
                             "verified": False, "leader": None, "roles": {"senate": False}}]}
        for lang in LANGS:
            with self.subTest(lang=lang):
                page = guide.guide_page("", lang)
                self.assertIn(f'<html lang="{lang}"', page)
                for key in guide.SECTIONS:
                    self.assertIn(f'id="{key}"', page)
                    self.assertIn(f'href="#{key}"', page)
                self.assertNotIn("{", page.split("<body>", 1)[1])       # kein Platzhalter übrig
                page = render.alliance_page("", "Me", "c", data, "added", lang=lang, path="/a/K%C3%98RN")
                self.assertNotIn("<b>x</b>", page)                      # Namen bleiben maskiert
                page = render.confirm_page("", "Me", "c", "KØRN", data["members"][0], data["roles"][0], lang)
                self.assertIn("<strong>&lt;b&gt;x&lt;/b&gt;</strong>", page)

    def test_translations_match_english(self):
        """Tags, Links, Platzhalter, <code>, Knopf-/Rollennamen und Du-Form wie im Original (gleiche Prüfung wie
        beim Übersetzen) - für die Anleitung je Abschnitt und für alle Website-Texte."""
        from web401 import guide, translate
        from web401.i18n import DE, EN, TEXTS
        en_blocks = translate.blocks(guide.template("en"))
        for lang in ("de", "fr", "es", "it", "ru"):
            raw = guide.template(lang).split("-->\n", 1)[-1]
            blocks = translate.blocks(raw)
            with self.subTest(lang=lang, part="guide"):
                self.assertEqual(len(blocks), len(en_blocks))
                for src, out in zip(en_blocks, blocks):
                    self.assertEqual(translate.problems(src, out, lang), [], out[:80])
            for key, text in TEXTS[lang].items():
                with self.subTest(lang=lang, key=key):
                    self.assertIn(key, EN)
                    if text:
                        self.assertEqual(translate.problems(EN[key], text, lang), [])
        self.assertEqual(set(DE), set(EN))

    def test_guide_matches_code(self):
        """Zahlen, Fristen und Knopfnamen der englischen Anleitung wie im Code (Drift-Schutz)."""
        import re
        from bot401 import counting, games, rule_values, settings as st, sheets, territory as tt, votes as vt
        from bot401.cogs import reports, verify
        from bot401.texts import T
        from web401 import guide
        text = " ".join(guide.body("", "en").split())
        s = {v[0]: v[1] for v in sheets.SETTINGS.values()}
        words = {2: "two", 3: "three", 4: "four", 5: "five"}
        for low, high, cnt in tt.RANK_COUNTS:
            self.assertIn(f"{low}-{high}: {words[cnt]}", text)
        for snippet in ("snapshot 14 days before the season", f"starts {s['draft_lead_days']} days before",
                        f"{verify.REJECT_HOURS} hours", f"up to {reports.MAX_FILES} screenshots",
                        f"after {s['unrepresented_days']} days", f"within {s['answer_days']} days",
                        f"reminder {reports.NOTICE_DAYS} days before", f"{s['inactive_days']} days without activity",
                        f"after {s['closed_delete_days']} days", f"{rule_values.DEFAULTS['hours']} hours",
                        f"After {s['draft_remind_hours']} hours", f"{s['vote_min_members']} members",
                        f"{vt.DISCUSSION_DAYS} days", f"at least {vt.MIN_SUPPORT} supporters",
                        f"at least {vt.MIN_MARGIN} more", f"{vt.VOTE_DAYS} days", f"{int(vt.QUORUM * 100)} % turnout",
                        f"at most {vt.MAX_SEATS} per alliance", f"{vt.ROE_GAP_DAYS} days",
                        f"over {counting.MAX_COUNT_MSG_LEN} characters", f"at most {games.MAX_WORD} characters"):
            self.assertIn(snippet, text)
        for key in ("panel_name_button", "panel_roe_button", "panel_report_button", "btn_progress", "btn_resolve",
                    "btn_agree", "btn_decline", "draft_btn_submit", "draft_btn_community", "draft_btn_isogenite",
                    "panel_senate_button", "vote_b_second", "vote_b_against"):
            self.assertIn(T[key], text, key)
        daily = text.split("Automatic every day", 1)[1].split("</ul>", 1)[0]
        for role in st.GRANTABLE:
            self.assertIn(role.title(), daily)
        self.assertNotIn("51 % absolute majority", text)
        self.assertFalse(re.search(r"\{\w+\}", text))
