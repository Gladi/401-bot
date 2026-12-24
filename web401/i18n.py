"""
401.gladi.de - Sprachen der Website (wie der Bot: en, de, fr, es, it, ru).

Englisch und Deutsch stehen hier, Französisch, Spanisch, Italienisch und Russisch sind maschinell übersetzt
(web401/i18n_mt.py, erzeugt mit web401/translate.py). Die Anleitung liegt je Sprache in web401/guide_html/<lang>.html.

Sprache einer Anfrage: ?lang=xx (wird als Cookie gemerkt) > Cookie > Discord-Sprache aus der Anmeldung >
Accept-Language des Browsers > Englisch. Rollen-, Knopf- und Kanalnamen bleiben englisch - so heißen sie auf Discord.
Texte mit "_html" im Schlüssel enthalten HTML und Platzhalter, die vor dem Einsetzen maskiert werden.
"""
from typing import Optional

LANGS = ("en", "de", "fr", "es", "it", "ru")
LANG_NAMES = {"en": "English", "de": "Deutsch", "fr": "Français", "es": "Español", "it": "Italiano",
              "ru": "Русский"}
MACHINE = ("fr", "es", "it", "ru")          # maschinell übersetzt -> Hinweis im Fuß der Seite

EN = {
    "site_roles": "401 Alliance Roles", "brand_roles": "401 · Alliance Roles",
    "site_guide": "401-Bot Guide", "brand_guide": "401 · Bot Guide",
    "nav_overview": "Overview", "nav_logout": "Log out", "nav_guide": "Guide", "nav_language": "Language",
    "nav_changelog": "Changelog", "changelog_title": "Changelog",
    "theme_system": "System", "theme_light": "Light", "theme_dark": "Dark", "theme_title": "Theme",
    "footer": "Community tool of the STFC server 401 · only Discord name and ID are used for the login",
    "mt_note": "This page was translated by machine - if in doubt, the English version applies.",
    "source": "Source code",
    "stfc_found": "✓ stfc.pro", "stfc_missing": "not found on stfc.pro", "stfc_unknown": "not checked",
    "msg_added": "Role given.", "msg_removed": "Role removed.",
    "msg_not_in_alliance": "This person is not in your alliance (no [TAG] in the nickname).",
    "msg_not_granted": "This person does not have the role (any more).",
    "msg_role_not_configured": "This role is not set up on the server yet - please contact an admin.",
    "msg_not_your_alliance": "You can only manage your own alliance.",
    "msg_bad_form": "The form expired - please try again.",
    "msg_deputy_set": "Vice Admiral set.", "msg_deputy_removed": "Vice Admiral removed.",
    "msg_only_admiral": "Only the Admiral chooses the Vice Admiral.",
    "msg_is_admiral": "The Admiral cannot be the Vice Admiral at the same time.",
    "msg_not_verified": "Only verified members of the alliance can become Vice Admiral.",
    "login_title": "Log in", "login_h1": "Alliance roles",
    "login_lead": "Admirals and Vice Admirals of the alliances on server 401 give their members the roles Commodore, "
                  "Diplomat, Territory and Senate here; the Admiral also picks the Vice Admiral. Log in with Discord - "
                  "the site only learns your Discord name and ID.",
    "login_failed": "The login did not work - please try again.", "login_button": "Log in with Discord",
    "none_title": "No alliance",
    "none_lead": "You are not registered as Admiral or Vice Admiral of an alliance. The admins of the 401 server keep "
                 "this list - please ask them to add you.",
    "home_title": "Alliances", "home_h1": "Your alliances", "home_lead": "Pick an alliance to manage its roles.",
    "as_admiral": "Admiral", "as_deputy": "Vice Admiral", "as_admin": "Admin",
    "toggle_give": "Give", "toggle_remove": "Remove", "toggle_full": "Limit reached", "toggle_give_role": "Give {role}",
    "deputy_admiral": "Admiral", "deputy_on": "✓ Vice Admiral", "deputy_remove": "Remove as Vice Admiral",
    "deputy_only_verified": "Only verified members of the alliance",
    "deputy_make": "Make Vice Admiral (replaces the current one)", "deputy_choose": "Choose",
    "al_left": "no longer in the alliance - remove the roles", "al_empty": "Nobody with [{tag}] in the nickname yet.",
    "al_stfc_down": "stfc.pro is not reachable - members are not checked.", "al_back": "← All alliances",
    "al_lead": "Members with [{tag}] in their Discord nickname. Changes take effect on Discord immediately and are "
               "logged.",
    "al_member": "Member", "al_check": "Check", "al_deputy": "Vice Admiral",
    "al_legend": "Vice Admiral: chosen by the Admiral, one per alliance, only verified members; same rights as the "
                 "Admiral, but no vote in Admiral votes. Senate: at most 2 per alliance. Players not found on "
                 "stfc.pro need a confirmation.",
    "confirm_title": "Confirm", "confirm_h1": "Please confirm",
    "confirm_text_html": "<strong>{name}</strong> was not found in [{tag}] on stfc.pro. Maybe the name in the nickname "
                         "differs from the game, or the player just joined (stfc.pro can be up to 48 hours behind).",
    "confirm_give": "Give {role} anyway", "confirm_cancel": "Cancel",
    "error_title": "Error", "error_h1": "Something went wrong", "error_back": "Back",
    "err_bot": "The bot is not reachable - please try again in a minute.", "err_not_allowed": "Not allowed.",
    "err_login_setup": "The login is not set up yet (client secret missing).",
    "guide_title": "Bot guide", "guide_toc": "Contents",
}

DE = {
    "site_roles": "401 Allianzrollen", "brand_roles": "401 · Allianzrollen",
    "site_guide": "401-Bot Anleitung", "brand_guide": "401 · Bot-Anleitung",
    "nav_overview": "Übersicht", "nav_logout": "Abmelden", "nav_guide": "Anleitung", "nav_language": "Sprache",
    "nav_changelog": "Changelog", "changelog_title": "Changelog",
    "theme_system": "System", "theme_light": "Hell", "theme_dark": "Dunkel", "theme_title": "Darstellung",
    "footer": "Community-Werkzeug des STFC-Servers 401 · für die Anmeldung werden nur Discord-Name und ID verwendet",
    "mt_note": "",
    "source": "Quellcode",
    "stfc_found": "✓ stfc.pro", "stfc_missing": "nicht auf stfc.pro gefunden", "stfc_unknown": "nicht geprüft",
    "msg_added": "Rolle vergeben.", "msg_removed": "Rolle entfernt.",
    "msg_not_in_alliance": "Diese Person ist nicht in deiner Allianz (kein [TAG] im Nickname).",
    "msg_not_granted": "Diese Person hat die Rolle nicht (mehr).",
    "msg_role_not_configured": "Diese Rolle ist auf dem Server noch nicht eingerichtet - bitte wende dich an einen "
                               "Admin.",
    "msg_not_your_alliance": "Du kannst nur deine eigene Allianz verwalten.",
    "msg_bad_form": "Das Formular ist abgelaufen - bitte versuche es noch einmal.",
    "msg_deputy_set": "Vice Admiral gesetzt.", "msg_deputy_removed": "Vice Admiral entfernt.",
    "msg_only_admiral": "Nur der Admiral wählt den Vice Admiral.",
    "msg_is_admiral": "Der Admiral kann nicht gleichzeitig Vice Admiral sein.",
    "msg_not_verified": "Nur verifizierte Mitglieder der Allianz können Vice Admiral werden.",
    "login_title": "Anmelden", "login_h1": "Allianzrollen",
    "login_lead": "Admirale und Vice Admirals der Allianzen auf Server 401 vergeben hier ihren Mitgliedern die Rollen "
                  "Commodore, Diplomat, Territory und Senate; der Admiral wählt außerdem den Vice Admiral. Melde dich "
                  "mit Discord an - die Seite erfährt nur deinen Discord-Namen und deine ID.",
    "login_failed": "Die Anmeldung hat nicht geklappt - bitte versuche es noch einmal.",
    "login_button": "Mit Discord anmelden",
    "none_title": "Keine Allianz",
    "none_lead": "Du bist bei keiner Allianz als Admiral oder Vice Admiral eingetragen. Die Admins des 401-Servers "
                 "führen diese Liste - bitte sie, dich einzutragen.",
    "home_title": "Allianzen", "home_h1": "Deine Allianzen",
    "home_lead": "Wähle eine Allianz, um ihre Rollen zu verwalten.",
    "as_admiral": "Admiral", "as_deputy": "Vice Admiral", "as_admin": "Admin",
    "toggle_give": "Geben", "toggle_remove": "Entfernen", "toggle_full": "Grenze erreicht",
    "toggle_give_role": "{role} geben",
    "deputy_admiral": "Admiral", "deputy_on": "✓ Vice Admiral", "deputy_remove": "Als Vice Admiral entfernen",
    "deputy_only_verified": "Nur verifizierte Mitglieder der Allianz",
    "deputy_make": "Zum Vice Admiral machen (ersetzt den bisherigen)", "deputy_choose": "Wählen",
    "al_left": "nicht mehr in der Allianz - bitte die Rollen entfernen",
    "al_empty": "Noch niemand mit [{tag}] im Nickname.",
    "al_stfc_down": "stfc.pro ist nicht erreichbar - die Mitglieder werden nicht geprüft.",
    "al_back": "← Alle Allianzen",
    "al_lead": "Mitglieder mit [{tag}] im Discord-Nickname. Änderungen gelten sofort auf Discord und werden "
               "protokolliert.",
    "al_member": "Mitglied", "al_check": "Prüfung", "al_deputy": "Vice Admiral",
    "al_legend": "Vice Admiral: vom Admiral gewählt, einer pro Allianz, nur verifizierte Mitglieder; gleiche Rechte "
                 "wie der Admiral, aber keine Stimme bei Admiral-Abstimmungen. Senate: höchstens 2 pro Allianz. "
                 "Spieler, die auf stfc.pro nicht gefunden wurden, brauchen eine Bestätigung.",
    "confirm_title": "Bestätigen", "confirm_h1": "Bitte bestätigen",
    "confirm_text_html": "<strong>{name}</strong> wurde auf stfc.pro nicht in [{tag}] gefunden. Vielleicht weicht der "
                         "Name im Nickname vom Spiel ab, oder der Spieler ist gerade erst beigetreten (stfc.pro kann "
                         "bis zu 48 Stunden hinterherhinken).",
    "confirm_give": "{role} trotzdem geben", "confirm_cancel": "Abbrechen",
    "error_title": "Fehler", "error_h1": "Etwas ist schiefgelaufen", "error_back": "Zurück",
    "err_bot": "Der Bot ist nicht erreichbar - bitte versuche es in einer Minute noch einmal.",
    "err_not_allowed": "Nicht erlaubt.",
    "err_login_setup": "Die Anmeldung ist noch nicht eingerichtet (Client-Secret fehlt).",
    "guide_title": "Bot-Anleitung", "guide_toc": "Inhalt",
}

try:
    from web401.i18n_mt import TEXTS_MT
except ImportError:                                   # noch nicht übersetzt -> Englisch
    TEXTS_MT = {}

TEXTS = {"en": EN, "de": DE, **{code: TEXTS_MT.get(code, {}) for code in MACHINE}}


def tx(lang: str, key: str, **kw) -> str:
    """Text in der Sprache; fehlt er, Englisch."""
    text = TEXTS.get(lang, {}).get(key) or EN[key]
    return text.format(**kw) if kw else text


def norm(code: Optional[str]) -> Optional[str]:
    """"de", "de-DE", "es-419", "en_GB" -> Sprachkürzel der Website; sonst None."""
    short = str(code or "").strip().lower().replace("_", "-").split("-")[0]
    return short if short in LANGS else None


def from_accept_language(header: Optional[str]) -> Optional[str]:
    """Erste unterstützte Sprache aus Accept-Language (nach q-Wert sortiert)."""
    choices = []
    for i, part in enumerate((header or "").split(",")[:20]):
        code, _, params = part.strip().partition(";")
        q = 1.0
        if params.strip().startswith("q="):
            try:
                q = float(params.strip()[2:])
            except ValueError:
                q = 0.0
        if norm(code) and q > 0:
            choices.append((-q, i, norm(code)))
    return min(choices)[2] if choices else None
