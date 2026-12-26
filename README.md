# 401-Bot

Discord bot and website for the shared community server of **Star Trek Fleet Command, server 401** - one server for
all alliances of the game server. It runs at [401.gladi.de](https://401.gladi.de) (guide in six languages:
[401.gladi.de/guide](https://401.gladi.de/guide)).

What it does:

- **Verification & names** - players verify with alliance tag, in-game name and a profile screenshot; the bot checks
  them on [stfc.pro](https://stfc.pro), opens a private ticket for the alliance's Admiral or the admins, sets roles and
  the nickname `[TAG] Name`, and follows renames and alliance changes once a day.
- **Alliance roles** - Admirals and Vice Admirals assign Commodore, Diplomat, Territory and Senate on the website
  (Discord login); the bot sets the roles and logs every change.
- **RoE** - alliances confirm the server's Rules of Engagement and get their own diplomacy forum; Diplomats report
  violations into the other alliance's forum, both sides close a report together, with deadlines and clean-up.
- **Territory selection** - the seasonal territory draft: ranking, Qoda alliances, turn by turn with deadlines, checks
  of every rule, suggestions, map images and a territory.lol link for each pick.
- **Senate** - proposals, support, votes for Senate and Admirals, rule changes by vote with versioned rule sets that
  the bot publishes and translates.
- **Games** - counting (with maths), one-word story, GIF battle.
- **Google Sheet** - alliances and settings are maintained by the admins in a sheet; the bot writes the current state
  (members, roles, reports, territory) back.

Replies that only the clicking person sees follow their Discord language (English, German, French, Spanish, Italian,
Russian); public cards and logs are English.

The bot is written for this one server (channel layout, roles and rules of server 401). It is published so the
community can see how it works - reuse is welcome under the license, but expect to adapt it.

## Running

Python 3.12, `discord.py`; one Docker image for the bot (`python -m bot401.main`) and the website
(`python -m web401.app`). Configuration by environment:

| Variable | Used by | Meaning |
|---|---|---|
| `DISCORD_TOKEN` | bot | bot token |
| `BOT401_GUILD` / `BOT401_DEV_GUILD` | bot | server ID for the slash commands (live / test server) |
| `GOOGLE_SHEET_ID`, `GOOGLE_CREDENTIALS_FILE` | bot | the sheet and a service-account key file |
| `GOOGLE_AI_KEY`, `BOT401_AI_MODEL` | bot | optional: Gemini for proposal wording and rule translations |
| `BOT401_DB_FILE` | bot | SQLite file (default `/app/data/bot401.db`) |
| `BOT401_CLIENT_ID`, `BOT401_CLIENT_SECRET_FILE` | web | Discord OAuth2 app (`identify` only) |
| `BOT401_INTERNAL_TOKEN_FILE`, `BOT401_BOT_API` | both | shared token and address of the bot's internal API |
| `BOT401_WEB_BASE_URL`, `BOT401_WEB_DB` | web | public URL, session database |

The website never sees the bot token, the database or the sheet - it only talks to the bot's internal API.

All variables with their defaults, including the optional and test-server ones: [`.env.example`](.env.example).

Tests (no network): `python -m unittest discover -s tests`

## Data sources and credits

- Player and alliance data: [stfc.pro](https://stfc.pro) (normal pages only, cached).
- Territory map data: [territory.lol](https://territory.lol) ("Gherkin's Territory Helper"), used with the permission
  of its operator; the data is downloaded at runtime and not part of this repository.
- Resource icons in the map images © Scopely, Inc. - Star Trek Fleet Command. Star Trek Fleet Command is a trademark
  of Scopely; this project is not affiliated with Scopely or Paramount.

## License

[GNU Affero General Public License v3.0](LICENSE). Security issues: see [SECURITY.md](SECURITY.md).

---

## Beschreibung (Deutsch, ausführlich)

Paket 1 (Grundgerüst): Container, SQLite, `/setup channels|roles|show`, Google Sheet (Blätter werden angelegt;
Alliances und Config alle 10 Minuten bzw. per `/sync` eingelesen, Fehler verständlich in den Admin-Kanal `📒〢bot-admin`,
letzter gültiger Stand bleibt).

Paket 2a (Verifizierung): Button „Verify“, Formular mit Profil-Screenshot, strenger Abgleich mit stfc.pro (Server 401
bzw. der Server von Gästen), Ticket als privater Thread (Nutzer, Admiral/Vize der Allianz mit Ping; Mitglieder der Admin-Rolle
werden still aufgenommen, damit das Ticket in ihrer Seitenleiste erscheint), Approve/Reject,
einmal neu einreichen, nach 48 Stunden zu; neue Allianzen per „Approve + register as Admiral“ ins Sheet.
Findet stfc.pro Allianz oder Spieler nicht (bis zu 48 Stunden Verzögerung), kann der Spieler „Request manual check“
wählen: Ticket mit „not found on stfc.pro“, freigeben dürfen dann nur Admins. Steht die Person im Sheet als Admiral
ihrer Allianz, bekommt sie bei der Freigabe (auch bei Namensänderungen) die Discord-Rolle Admiral.
Wichtig für die Rechte: Den Ticket-Kanal muss @everyone sehen und darin in Threads schreiben dürfen (nicht posten,
keine Threads anlegen) - sonst kann der Bot niemanden in sein privates Ticket aufnehmen.

Paket 2b (RoE-Bestätigung): Button „Confirm RoE for your alliance“ für Admiral/Vize laut Sheet und eingetragene
Commodores, Formular mit Pflicht-Häkchen; danach Karte in `#roe-verification`, Forum `✅〢<kürzel>` (Rechte, Tags und
Beschreibung vom ersten vorhandenen Allianz-Forum), Spalten „RoE confirmed“/„Confirmed by“ im Blatt Alliances, Log.
Der Bot braucht dafür „Kanäle verwalten“ in der RoE-Kategorie und alle Rechte, die er in den Foren-Overwrites setzt.

Paket 2c (Namensänderung): Button „Update name“ in `✏️〢update-name` (nur Verifizierte), gleicher strenger
stfc.pro-Abgleich wie bei der Verifizierung, ohne Freigabe. stfc.pro hinkt bis zu 48 Stunden nach: Wird der Name (noch) nicht
gefunden, öffnet „Request manual check“ mit Profil-Screenshot ein Ticket wie bei der Verifizierung (freigeben: Admins,
Admiral/Vize der neuen Allianz); bei Freigabe gilt der Wechsel sofort (Rollen der alten Allianz weg). Täglich 04:00 UTC: Umbenennungen und Allianzwechsel
verknüpfter Mitglieder nachziehen (abgerufen werden deren Allianzen und die aus dem Sheet); wer zweimal nicht gefunden
wird, verliert das Kürzel im Nickname. Bei Allianzwechsel/Austritt/Verlassen des Servers werden die von Admiralen
vergebenen Rollen entzogen (Datenbank, `#role-change-log`; das Blatt Role Assignments zeigt danach den neuen Stand). Zeigt stfc.pro einen anderen
Admiral als das Sheet: Hinweis im Admin-Kanal, mit Button „Update sheet“ (nur Admins), wenn der Spieler verknüpft ist.
Ist ein verknüpftes Mitglied Admiral einer Allianz, die noch nicht im Sheet steht: Hinweis mit „Register alliance“.
Beide Buttons (und „Approve + register as Admiral“ im Ticket) geben die Discord-Rolle Admiral; der alte Admiral
verliert sie, wenn er laut Sheet keine Allianz mehr führt.

Verlässt ein Admiral oder Vize laut Sheet seine Allianz (Update name, täglicher Abgleich, Unverify, Server verlassen),
ruhen seine Bot-Rechte für die alte Allianz sofort (Rechte gelten nur, solange die Verknüpfung zur Allianz passt), und
die Admins bekommen im Admin-Kanal einen Hinweis mit „Remove from sheet“ (leert Admiral- bzw. Vize-Zellen, nimmt
die Admiral-Rolle, wenn er keine Allianz mehr führt). Eine Allianz darf im Sheet vorübergehend ohne Admiral stehen.

Unverify (nur Admins): Rechtsklick auf ein Mitglied → Apps → „Unverify“ oder `/unverify member reason`. Entfernt
Verified/Member/Guest, gibt Unverified, entzieht alle Allianz-Rollen, löscht die Verknüpfung und das Kürzel im Nickname;
Log-Embed „Verification Removed“; im Blatt Members verschwindet die Person. Keine Nachricht an die Person. Sichtbar ist der Befehl
standardmäßig für Rollen mit „Rollen verwalten“ (anpassbar unter Servereinstellungen → Integrationen).

Paket 3 (Webseite 401.gladi.de, `web401/`): Anmeldung mit Discord (nur `identify`, Token wird sofort widerrufen),
Admiral und Stellvertreter laut Sheet (Admins: alle Allianzen) sehen die Discord-Mitglieder mit `[TAG]` im Nickname
und schalten Commodore, Diplomat, Territory und Senate (höchstens 2 pro Allianz) - nicht auf stfc.pro gefundene
Spieler nur nach Bestätigung. Der Bot setzt die Rollen und schreibt Datenbank, Blatt Role Assignments (Ist-Zustand) und
`#role-change-log`. Die Webseite hat keinen Zugriff auf Token, Datenbank oder Sheet - nur über die interne API des
Bots (Port 8091 im Docker-Netz, Bearer-Token; auf dem Test-Server erzeugt der Bot es selbst in `data/401-test/`).

Paket 4 (RoE-Meldungen): Button „Report an issue“ in `🚨〢report-an-issue` für eingetragene Diplomaten sowie
Admiral/Vize (mehrere Allianzen: erst Auswahl). Formular: Kürzel und Spielername, Art (Blatt Config), Beschreibung, bis
zu 5 Screenshots; gegen die eigene Allianz nicht möglich, unbekanntes Kürzel/Spieler → Hinweis mit Vorschlägen und
„Report anyway“. Beitrag `[ROE-0001] Art – Spieler – Datum` im Forum der Allianz mit Tag „New Report“ und Ping nur an
deren eingetragene Diplomaten (sonst Admiral/Vize mit aktiven Rechten); ohne Forum - oder wenn niemand zuständig ist (dann
gilt die Allianz als nicht RoE-konform) - ins unrepresented-Forum, ohne Ping, Löschung nach 7 Tagen
(Config „Unrepresented: delete after days“). Jede Meldung steht im Blatt „RoE Reports“ und im RoE-Reports-Log.

Paket 5 (Abschluss durch beide Seiten): unter jeder Meldung im Allianz-Forum „Under investigation“ (nur die gemeldete
Allianz, Tag „Under Investigation“) und „Mark as resolved“ (beide Seiten). Der Bot fragt dann die andere Seite im
Thread (Ping ihrer Diplomaten bzw. Admiral/Vize) mit „Agree“/„Decline“ (Grund optional). Bei Zustimmung: Tag
„Resolved“, Thread archiviert und gesperrt, Blatt „RoE Reports“ Status/Datum, Log. Admins schauen nur zu und
verwalten - melden und abschließen nur über eine eigene Allianz-Funktion.

Paket 6 (Fristen und Aufräumen, stündlich; Werte im Blatt Config, fehlende Zeilen trägt der Bot mit Standardwert ein):
- „Resolve request: agreed after days“ (7): ohne Agree/Decline gilt die Meldung als gelöst („resolved (no answer)“),
  3 Tage vorher Erinnerung mit Ping der anderen Seite.
- „Reports: close after inactive days“ (14): ohne Aktivität (Nachricht eines Menschen oder Button; Bot-Nachrichten
  zählen nicht) wird die Meldung als „unsolved“ geschlossen (Thread, Sheet, Log), 3 Tage vorher Warnung an beide Seiten.
- „Closed reports: delete after days“ (21): gelöste und ungelöste Beiträge werden gelöscht; Sheet und Log bleiben.

Paket 8 (Gebietswahl je Saison, „Territory Draft“, Test-Server): `/draft ranking` schreibt einen Ranglisten-Vorschlag
aus stfc.pro (Power, nur Allianzen mit RoE-Forum) ins Blatt „Territory Draft“; `/draft start` liest die Rangliste,
schlägt Qoda A/B nach Regel 3 vor (Blatt „Qoda History“) und startet nach „Start“. A und B werden in `#qoda` gefragt,
dann wählt Allianz für Allianz im Territory-Kanal: Ping an Territory-Person, Admiral und Vize, 16 Stunden (Config
„Territory draft: hours per turn“), Abgabe per Button als Gebietsnamen oder territory.lol-Link. Der Bot prüft Anzahl,
frei, T1, Zusammenhang, Qoda-Regeln und Regel 4.2, nennt Folgen für spätere Ränge, zeigt eine Vorschau mit „Confirm“ und
postet danach Kartenbild und Link. Frist verpasst: einen Rang nach unten (letzte Allianz bleibt, neue Frist). Admins:
`/draft status | pause | resume | skip | undo | extend | cancel`. Ergebnis in `#final-allocations`, im Blatt und in
„Qoda History“. Live gibt nur die Allianz ab, auf dem Test-Server auch Admins. Isoliert eine Wahl ein T1, muss sie mit
„Confirm anyway“ bestätigt werden (öffentlich vermerkt, Log im Admin-Kanal). Zum Start postet der Bot die Rangliste.
Gebietsdaten: territory.lol - mit Erlaubnis des Betreibers „Gherkin“ (2026-10-27), Quelle wird genannt.

Log-Kanäle (2026-10-26): `📒〢roe-reports-log` nur für Meldungen; `📒〢verification-log` für Verifizierungen und
Namensänderungen; `📒〢role-change-log` für Rollen; `📒〢bot-admin` (nur Admins) für alles, was Admins prüfen oder
anklicken müssen (Sheet-Probleme, Einstellungen, Admiral-Wechsel, neue Allianzen, Leader verlässt Allianz, Probleme beim
Anlegen von Foren/Tickets). RoE-Bestätigungen stehen nur als Karte in `📜〢roe-verification`.

Sheet = Ist-Zustand (2026-10-26): „Role Assignments“ (aktuelle Rollen) und „Members“ (aktuell verifizierte Mitglieder)
schreibt der Bot aus seiner Datenbank neu, sobald sich etwas ändert - nur lesen. „Alliances“ und „Config“ pflegen die
Admins, „RoE Reports“ bleibt ein Register aller Meldungen. Verläufe stehen in den Log-Kanälen.

## Rechte des Bots

Rollen verwalten (Bot-Rolle über Commodore, Diplomat, Territory), Nicknames verwalten; in den Allianz-Foren und im
unrepresented-Forum sehen, Beiträge erstellen, Links einbetten, Dateien anhängen, Threads verwalten; in den Log- und
Panel-Kanälen sehen und schreiben. Intent: Server Members (Message Content nicht nötig).
