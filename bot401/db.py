"""
401-Bot - SQLite-Zugriff.

Eine Datei (Standard /app/data/bot401.db, Umgebungsvariable BOT401_DB_FILE). Jede Funktion öffnet ihre eigene
Verbindung (Commit bei Erfolg, Rollback bei Fehler); die async-Varianten laufen in einem Worker-Thread. Das Sheet ist die
Quelle für Allianzen und Meldungsarten - hier liegt nur der letzte gültige Stand, damit der Bot weiterläuft, wenn Google
nicht erreichbar ist.
"""
import asyncio
import contextlib
import datetime as dt
import functools
import json
import os
import sqlite3
import time
from typing import Dict, Iterable, List, Optional, Tuple

DB_FILE = os.environ.get("BOT401_DB_FILE") or ("/app/data/bot401.db" if os.path.isdir("/app/data") else "bot401.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS config (
    guild_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
    PRIMARY KEY (guild_id, key)
);
CREATE TABLE IF NOT EXISTS alliances (
    tag TEXT PRIMARY KEY, name TEXT NOT NULL, admiral_name TEXT NOT NULL, admiral_id INTEGER NOT NULL,
    deputy_name TEXT NOT NULL DEFAULT '', deputy_id INTEGER
);
CREATE TABLE IF NOT EXISTS report_types (
    position INTEGER PRIMARY KEY, name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sheet_settings (
    key TEXT PRIMARY KEY, value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sheet_state (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sheet_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tab TEXT NOT NULL, row TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
    thread_id INTEGER, card_id INTEGER, guest INTEGER NOT NULL, server INTEGER, tag TEXT, name TEXT NOT NULL,
    alliance_name TEXT, player_id INTEGER, rank TEXT, level INTEGER, joined TEXT, stfc TEXT NOT NULL,
    new_admiral INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, decided_by INTEGER, decided_at REAL, reason TEXT
);
CREATE TABLE IF NOT EXISTS members (
    guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, server INTEGER, tag TEXT, name TEXT NOT NULL,
    player_id INTEGER, verified_at REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS alliance_sizes (
    tag TEXT PRIMARY KEY, members INTEGER NOT NULL, fetched_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS roe_confirmations (
    guild_id INTEGER NOT NULL, tag TEXT NOT NULL, confirmed_at REAL NOT NULL, user_id INTEGER NOT NULL,
    user_name TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', forum_id INTEGER, card_id INTEGER,
    PRIMARY KEY (guild_id, tag)
);
CREATE TABLE IF NOT EXISTS role_grants (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, tag TEXT NOT NULL, user_id INTEGER NOT NULL,
    role TEXT NOT NULL, granted_by INTEGER NOT NULL, granted_at REAL NOT NULL, revoked_by INTEGER, revoked_at REAL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, reporter_id INTEGER NOT NULL,
    reporter_tag TEXT NOT NULL, target_tag TEXT NOT NULL, player TEXT NOT NULL, rule TEXT NOT NULL,
    description TEXT NOT NULL, forum_id INTEGER, thread_id INTEGER, starter_id INTEGER,
    unrepresented INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', created_at REAL NOT NULL,
    resolved_at REAL
);
CREATE TABLE IF NOT EXISTS close_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, report_id INTEGER NOT NULL, side TEXT NOT NULL, requested_by INTEGER NOT NULL,
    created_at REAL NOT NULL, state TEXT NOT NULL DEFAULT 'open', decided_by INTEGER, decided_at REAL, reason TEXT,
    message_id INTEGER
);
CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, season TEXT NOT NULL, status TEXT NOT NULL,
    start_date TEXT NOT NULL DEFAULT '', qoda_a TEXT, qoda_b TEXT, a_choice TEXT NOT NULL DEFAULT 'pending',
    b_choice TEXT NOT NULL DEFAULT 'pending', qoda_message_id INTEGER, paused_left REAL, created_at REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS draft_slots (
    draft_id INTEGER NOT NULL, rank INTEGER NOT NULL, tag TEXT NOT NULL, count INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting', picks TEXT NOT NULL DEFAULT '[]', qoda TEXT, deadline REAL,
    picked_at REAL, picked_by INTEGER, misses INTEGER NOT NULL DEFAULT 0, turn_message_id INTEGER,
    PRIMARY KEY (draft_id, rank)
);
CREATE TABLE IF NOT EXISTS draft_amends (
    id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id INTEGER NOT NULL, new TEXT NOT NULL, affected TEXT NOT NULL,
    diff TEXT NOT NULL DEFAULT '[]', agreed TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'pending', message_id INTEGER,
    created_by INTEGER NOT NULL, created_at REAL NOT NULL, closed_at REAL
);
CREATE INDEX IF NOT EXISTS role_grants_active ON role_grants (guild_id, tag, role) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS game_state (
    guild_id INTEGER NOT NULL, game TEXT NOT NULL, key TEXT NOT NULL, value TEXT,
    PRIMARY KEY (guild_id, game, key));
CREATE TABLE IF NOT EXISTS vote_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, kind TEXT NOT NULL, author_id INTEGER NOT NULL,
    author_tag TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, options TEXT NOT NULL, roe INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'discussion', created_at REAL NOT NULL, edits INTEGER NOT NULL DEFAULT 0,
    history TEXT NOT NULL DEFAULT '[]', message_id INTEGER, requested_at REAL, queued_until REAL, vote_id INTEGER,
    note TEXT NOT NULL DEFAULT '', archive_id INTEGER);
CREATE TABLE IF NOT EXISTS vote_support (
    proposal_id INTEGER NOT NULL, user_id INTEGER NOT NULL, tag TEXT NOT NULL, side TEXT NOT NULL, at REAL NOT NULL,
    valid INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (proposal_id, user_id));
CREATE TABLE IF NOT EXISTS votes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, kind TEXT NOT NULL, proposal_id INTEGER NOT NULL,
    runoff_of INTEGER, title TEXT NOT NULL, options TEXT NOT NULL, roe INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running', start_at REAL NOT NULL, end_at REAL NOT NULL,
    reminded INTEGER NOT NULL DEFAULT 0, message_id INTEGER, alliances TEXT NOT NULL, key_check TEXT NOT NULL,
    seats TEXT NOT NULL DEFAULT '{}', seat_changes TEXT NOT NULL DEFAULT '[]', result TEXT, archive_id INTEGER);
CREATE TABLE IF NOT EXISTS vote_ballots (
    vote_id INTEGER NOT NULL, owner TEXT NOT NULL, voter_id INTEGER NOT NULL, tag TEXT NOT NULL,
    sealed TEXT NOT NULL, at REAL NOT NULL,
    PRIMARY KEY (vote_id, owner));
CREATE TABLE IF NOT EXISTS stfc_snapshots (
    server INTEGER PRIMARY KEY, taken_at REAL NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS rankings (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, season TEXT NOT NULL, season_start REAL NOT NULL,
    ranking_at REAL, draft_at REAL, status TEXT NOT NULL DEFAULT 'planned', taken_at REAL, source TEXT,
    entries TEXT NOT NULL DEFAULT '[]', rosters TEXT NOT NULL DEFAULT '{}', missing_rosters TEXT NOT NULL DEFAULT '[]',
    rule_values TEXT, value_sources TEXT, qoda_a_id INTEGER, qoda_b_id INTEGER, qoda_hand INTEGER NOT NULL DEFAULT 0,
    qoda_by INTEGER, excluded TEXT NOT NULL DEFAULT '[]', delayed_since REAL, delay_pinged_at REAL,
    card_message_id INTEGER, created_at REAL NOT NULL, created_by INTEGER);
CREATE TABLE IF NOT EXISTS rule_versions (
    guild_id INTEGER NOT NULL, ruleset TEXT NOT NULL, version INTEGER NOT NULL, blocks TEXT NOT NULL,
    created_at REAL NOT NULL, created_by INTEGER, reason TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (guild_id, ruleset, version));
CREATE TABLE IF NOT EXISTS rule_posts (
    guild_id INTEGER NOT NULL, ruleset TEXT NOT NULL, lang TEXT NOT NULL, channel_id INTEGER NOT NULL,
    message_ids TEXT NOT NULL DEFAULT '[]', version INTEGER, status TEXT NOT NULL DEFAULT 'ok',
    replace TEXT NOT NULL DEFAULT '[]', tried_at REAL,
    PRIMARY KEY (guild_id, ruleset, lang));
CREATE TABLE IF NOT EXISTS game_scores (
    guild_id INTEGER NOT NULL, game TEXT NOT NULL, user_id INTEGER NOT NULL, score INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, game, user_id));
CREATE TABLE IF NOT EXISTS alliance_identities (
    stfc_id INTEGER PRIMARY KEY, tag TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    admiral_player_id INTEGER, admiral_name TEXT NOT NULL DEFAULT '',
    first_seen_at REAL NOT NULL, last_seen_at REAL NOT NULL,
    missing_since REAL, missing_obs INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS alliance_tag_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stfc_id INTEGER NOT NULL,
    old_tag TEXT NOT NULL, new_tag TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT 'rename', changed_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS pending_admiral_links (
    guild_id INTEGER NOT NULL, tag TEXT NOT NULL, stfc_id INTEGER,
    player_id INTEGER NOT NULL, player_name TEXT NOT NULL,
    created_at REAL NOT NULL, last_ping_at REAL,
    PRIMARY KEY (guild_id, tag));
CREATE TABLE IF NOT EXISTS roe_pending (
    guild_id INTEGER NOT NULL, tag TEXT NOT NULL, stfc_id INTEGER,
    reason TEXT NOT NULL, requested_at REAL NOT NULL,
    reminders INTEGER NOT NULL DEFAULT 0, last_reminded_at REAL,
    escalated_at REAL,
    PRIMARY KEY (guild_id, tag));
CREATE TABLE IF NOT EXISTS roe_revoked (
    guild_id INTEGER NOT NULL, tag TEXT NOT NULL, stfc_id INTEGER, revoked_at REAL NOT NULL,
    PRIMARY KEY (guild_id, tag));
CREATE TABLE IF NOT EXISTS draft_slot_identities (
    draft_id INTEGER NOT NULL, initial_rank INTEGER NOT NULL, tag TEXT NOT NULL,
    stfc_id INTEGER, admiral_player_id INTEGER,
    missing_since REAL, missing_obs INTEGER NOT NULL DEFAULT 0,
    dissolve_alerted_at REAL, merge_alerted_tag TEXT,
    PRIMARY KEY (draft_id, initial_rank));
CREATE TABLE IF NOT EXISTS draft_slot_members (
    draft_id INTEGER NOT NULL, initial_rank INTEGER NOT NULL, player_id INTEGER NOT NULL,
    PRIMARY KEY (draft_id, initial_rank, player_id));
CREATE TABLE IF NOT EXISTS draft_merge_choices (
    id INTEGER PRIMARY KEY AUTOINCREMENT, draft_id INTEGER NOT NULL,
    keep_rank INTEGER NOT NULL, drop_rank INTEGER NOT NULL,
    keep_tag TEXT NOT NULL, drop_tag TEXT NOT NULL,
    message_id INTEGER, deadline REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', decided_by INTEGER, decided_at REAL);
CREATE TABLE IF NOT EXISTS admin_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, draft_id INTEGER, kind TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT '', channel_id INTEGER, message_id INTEGER, status TEXT NOT NULL DEFAULT 'open',
    revision INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL,
    closed_at REAL, closed_reason TEXT);
CREATE INDEX IF NOT EXISTS admin_cards_open ON admin_cards (draft_id) WHERE status = 'open';
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL DEFAULT '',
    draft_id INTEGER, base TEXT NOT NULL, start_at REAL NOT NULL, deadline REAL, steps TEXT NOT NULL DEFAULT '[]',
    every INTEGER, sent INTEGER NOT NULL DEFAULT 0, next_at REAL, paused_at REAL,
    status TEXT NOT NULL DEFAULT 'open', data TEXT NOT NULL DEFAULT '{}', messages TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS reminders_due ON reminders (next_at) WHERE status = 'open';
CREATE TABLE IF NOT EXISTS draft_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, draft_id INTEGER NOT NULL, kind TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}', tries INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS draft_events (
    draft_id INTEGER NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL, slot INTEGER, revision INTEGER NOT NULL,
    feasible INTEGER, created_at REAL NOT NULL,
    PRIMARY KEY (draft_id, seq));
-- Paket 7: alte Karten nach einem Kanalwechsel - bleiben hier, bis das Löschen bestätigt ist
CREATE TABLE IF NOT EXISTS card_cleanup (
    guild_id INTEGER NOT NULL, channel_id INTEGER NOT NULL, message_id INTEGER NOT NULL, what TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, PRIMARY KEY (channel_id, message_id));
"""


@contextlib.contextmanager
def _conn():
    conn = sqlite3.connect(DB_FILE, timeout=10.0)
    try:
        conn.execute("PRAGMA busy_timeout=10000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _async(fn):
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)
    return wrapper


MIGRATIONS = {                                           # neue Spalten in vorhandenen Tabellen
    "rankings": {"monitor_at": "REAL", "monitor_pre": "INTEGER NOT NULL DEFAULT 0",   # W2: Überwachung bis zum Start
                 "monitor_seen": "TEXT NOT NULL DEFAULT '[]'", "cache_offer_id": "INTEGER",   # X12: Karte
                 "cache_offered_at": "REAL",
                 "qoda_wait_until": "REAL",            # X14: Start wartet bis dahin auf die Karte „Change Qoda“
                 "cache_waited_at": "REAL",            # F2: letzter Klick „Keep waiting“ auf der Cache-Karte
                 "draft_planned_at": "REAL",           # F2: geplanter Draftstart ohne Verzug (W4 verschiebt draft_at)
                 "merge_keep": "TEXT NOT NULL DEFAULT '[]'",        # U9: stfc-IDs, die trotz Fusion bleiben
                 "merge_new_choice": "TEXT NOT NULL DEFAULT '{}'",   # F12: Ziel-ID -> z | drop (Admin-Karte)
                 "qoda_unchecked": "INTEGER NOT NULL DEFAULT 0",     # P2: Vorschlag ohne lesbare Qoda History
                 "public_message_id": "INTEGER",       # Rangliste im Territory-Kanal (bleibt bis zum nächsten Einfrieren)
                 "start_keep": "TEXT NOT NULL DEFAULT '[]'",        # R18-9: Kürzel, die beim Start trotz Fehlen bleiben
                 "start_missing": "TEXT NOT NULL DEFAULT '{}'",     # R18-9: Kürzel -> drop | keep (Admin-Karte)
                 "start_unreach_at": "REAL"},          # R18-9: seit wann eine Allianzseite beim Start nicht antwortet
    "members": {"missing_since": "REAL", "verified_by": "INTEGER",
                "pronouns": "TEXT"},                                # she/her, he/him, they/them, any (To-do 4)
    "verifications": {"kind": "TEXT NOT NULL DEFAULT 'verify'",       # verify / name (manuelle Prüfung)
                      "lang": "TEXT"},                                  # Discord-Sprache der Person (en, de, ...)
    "reports": {"last_activity": "REAL", "warned_at": "REAL", "deleted_at": "REAL"},
    "close_requests": {"reminded_at": "REAL",
                       "resolution": "TEXT"},                     # Grund des Abschlusses (vom Antragsteller)
    "drafts": {"final_message_id": "INTEGER", "corrected_at": "REAL",     # Abschluss-Post, letzte Korrektur
               "begin_at": "REAL",                                   # geplanter Start (/draft start draft_start)
               "ranking_id": "INTEGER",                              # Ranking-Datensatz der Season (2.3)
               "paused_remind": "REAL",                     # Pause: Restzeit bis zur Erinnerung des Zugs
               "qoda_start_at": "REAL",                     # 4.2 W1: Start nach einem Pass durch Fristablauf
               "qoda_remind_at": "REAL",                    # Erinnerung zur offenen Qoda-Frage
               "restart_vote_id": "INTEGER",                # laufende/letzte Senats-Abstimmung über Neustart
               "restart_handled": "INTEGER NOT NULL DEFAULT 0",
               "restart_new_draft_id": "INTEGER",           # Ziel-Draft bei restart_handled = 2 -> 1 (2c)
               "initial_ranking": "TEXT",                   # unveränderliche gezogene Rangliste (JSON)
               "pause_reasons": "TEXT NOT NULL DEFAULT '[]'",  # Stufe 2: Pausengründe als Menge (manual, help ...)
               "paused_from": "TEXT",                       # Stufe 2: Status vor der Pause (qoda / running)
               "revision": "INTEGER NOT NULL DEFAULT 0",    # Stufe 2: Brett-Revision des Drafts
               "wait_until": "REAL",
               "frozen_values": "TEXT",                     # Regelwerte des Rankings, beim Start kopiert (fest)
               "qoda_force_at": "REAL",                     # Z39: ab hier dürfen Admins offene Qoda-Antworten als pass werten
               "paused_force": "REAL",                      # Z39: Pause in der Qoda-Phase: Restzeit bis qoda_force_at
               "restart_stfc_since": "REAL",                # Z42: Neustart wartet seit hier auf stfc.pro (max. 2 h)
               "restart_stfc_next": "REAL",                 # Z42: nächster stfc.pro-Versuch für den Neustart
               "qoda_swapped": "INTEGER NOT NULL DEFAULT 0",  # G1: Rollen A/B nach versäumtem A-Zug getauscht
               "season_pinged": "INTEGER NOT NULL DEFAULT 0"},  # X6: Admin-Ping „Draft läuft noch bei Season-Start“
    "draft_slots": {"remind_at": "REAL",                   # Erinnerung des Zugs (Territory, Admiral, Vize)
                    "revision": "INTEGER NOT NULL DEFAULT 0",    # Stufe 2: Revision des Platzes
                    "position": "INTEGER",        # Paket 4: wirksamer Rang (leer = rank); rank bleibt die feste Zeile
                    "contacts": "TEXT",           # 4.3 V2: Ansprechpartner beider Quellen, bis Z verifiziert ist
                    "submitted_at": "REAL",       # 2.6: „Confirm“ geklickt, Prüfung läuft (missed() wartet)
                    "submitted_json": "TEXT",     # R18-8: eingereichte Wahl, damit ein Neustart die Prüfung fortsetzt
                    "rejected_json": "TEXT",      # 2.6 W11: zuletzt abgelehnte Wahl (Picks, wer, Revision)
                    "help_json": "TEXT",          # 2.6/2.7: gespeicherte Hilfe-Anfrage dieses Zugs
                    "full_ok": "INTEGER NOT NULL DEFAULT 0",   # 2.7 W12: Admin hat die Sperre für diesen Zug aufgehoben
                    "deadend": "INTEGER NOT NULL DEFAULT 0",   # 2.7: volle Zahl nur mit 4.2-Verstoß (Zug-Hinweis)
                    "allowed": "INTEGER",         # 4.1: Gebietszahl beim Wählen, bleibt Amend-Grenze (leer = Position)
                    "resume_left": "REAL"},       # R17-2: Restzeit, wenn ein Restore den Zug zurückgenommen hat
    "draft_slot_identities": {"prev_status": "TEXT", "prev_picks": "TEXT",  # Sicherung für /draft restore (b3)
                              "action_applied_at": "REAL",                  # Trennung Erkennung vs. Ausführung (2a)
                              "merge_event_json": "TEXT",                   # gemerktes Fusions-Event bei paused (2a)
                              "present_since": "REAL",                      # „wieder da“: erste Beobachtung
                              "present_obs": "INTEGER NOT NULL DEFAULT 0",  # „wieder da“: Zahl der Beobachtungen
                              "restore_hint_at": "REAL",                    # Hinweis /draft restore schon gegeben
                              "prev_position": "INTEGER",                   # Paket 4: Position vor dem Wegfall (restore)
                              "prev_ahead": "TEXT",         # 4.1: feste Zeilen davor beim Wegfall (JSON, restore)
                              "shrink_alerted_at": "REAL",   # R18-10: Schwund > 30 % ohne Fusion gemeldet (Karte)
                              "shrink_seen_at": "REAL",      # R18-10: erste Beobachtung des Schwunds (2. bestätigt)
                              "held": "INTEGER NOT NULL DEFAULT 0",   # R18-12: beim Start gehalten (Seite/„Keep“)
                              "held_alerted_at": "REAL"},    # R18-12: Admin-Karte „Dissolve/Keep“ gezeigt
    "draft_merge_choices": {"paused_left": "REAL",      # Paket 4.3: Restzeit der 24-h-Karte während einer Pause
                            "qoda": "INTEGER NOT NULL DEFAULT 0"},   # R17-1b: A geht in B auf, beide gewählt
    "alliance_identities": {"applied_tag": "TEXT",                          # zuletzt im Bot/Sheet umgesetztes Kürzel (R50 2a)
                            "applied_name": "TEXT",                         # zuletzt im Bot/Sheet umgesetzter Name (R50 2a/2d)
                            "pending_admiral_id": "INTEGER",
                            "pending_admiral_name": "TEXT NOT NULL DEFAULT ''",
                            "pending_admiral_since": "REAL",
                            "last_rename_at": "REAL",                       # Paket 5.3: letzte Umbenennung (21-Tage-Fenster)
                            "prev_admiral_player_id": "INTEGER",            # Paket 5.3: Admiral vor dem letzten Wechsel
                            "last_leader_change_at": "REAL"},
    "vote_support": {"valid": "INTEGER NOT NULL DEFAULT 1"},            # 0 = am Diskussionsende nicht mehr gewertet
    "vote_proposals": {"rule_change": "TEXT",                          # Regeländerung (Paket 9b), JSON
                       "review": "TEXT",              # KI-Prüfung eines normalen Vorschlags (Thema, Original), JSON
                       "closed_at": "REAL"},          # abgeschlossen (Karte wird CARD_KEEP danach gelöscht)
    "votes": {"settings": "TEXT",              # Admin-Abstimmung: Variante, Wähler, Kanal, Dauer, 51-%-Regel (JSON)
              "closed_at": "REAL",                # ausgewertet/abgebrochen (Nachrichten CARD_KEEP danach gelöscht)
              "reminder_id": "INTEGER",           # Erinnerung im Abstimmungskanal (letzte)
              "reminder_ids": "TEXT",             # alle Erinnerungsnachrichten (JSON-Liste), beim Ende gelöscht (6.2)
              "draft_restart_id": "INTEGER"},     # Verknüpfung zur Gebietswahl (Neustart-Abstimmung)
    # Regelwerte und Gültigkeit je Fassung (2.1/2.4): Herkunft (import/vote/edit/restore), Abstimmungsbezug und -beginn,
    # Urteil beim Übernehmen (season/next), gelesene Werte (JSON), nicht lesbare, abgeglichen, "Apply now" (1.4)
    "rule_versions": {"source": "TEXT", "vote_id": "INTEGER", "vote_start": "REAL", "vote_days": "INTEGER",
                      "verdict": "TEXT", "season_start": "REAL", "rule_values": "TEXT", "unreadable": "TEXT",
                      "checked": "INTEGER", "apply_now_at": "REAL", "apply_now_by": "INTEGER"},
}


def init():
    with _conn() as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.executescript(SCHEMA)
        for table, columns in MIGRATIONS.items():
            have = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            for column, kind in columns.items():
                if column not in have:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        conn.execute(
            "UPDATE alliance_identities SET applied_tag = tag, applied_name = name "
            "WHERE applied_tag IS NULL AND tag NOT LIKE '#%'"
        )


# ----------------- Konfiguration (pro Server, Schlüssel -> Wert) -----------------
def get_config_sync(guild_id: int) -> Dict[str, str]:
    with _conn() as conn:
        return dict(conn.execute("SELECT key, value FROM config WHERE guild_id = ?", (guild_id,)))


def set_config_sync(guild_id: int, values: Dict[str, Optional[str]]):
    """Setzt mehrere Werte auf einmal; None löscht den Schlüssel."""
    with _conn() as conn:
        for key, value in values.items():
            if value is None:
                conn.execute("DELETE FROM config WHERE guild_id = ? AND key = ?", (guild_id, key))
            else:
                conn.execute("INSERT INTO config (guild_id, key, value) VALUES (?, ?, ?) "
                             "ON CONFLICT (guild_id, key) DO UPDATE SET value = excluded.value", (guild_id, key, value))


get_config = _async(get_config_sync)
set_config = _async(set_config_sync)


# ----------------- letzter gültiger Stand aus dem Sheet -----------------
def save_alliances_sync(rows: List[Tuple[str, str, str, Optional[int], str, Optional[int]]]):
    """(tag, name, admiral_name, admiral_id, deputy_name, deputy_id) - ersetzt den Stand komplett. Ohne Admiral wird
    0 gespeichert (die Spalte ist NOT NULL), load_alliances liefert dafür wieder None."""
    with _conn() as conn:
        conn.execute("DELETE FROM alliances")
        conn.executemany("INSERT INTO alliances (tag, name, admiral_name, admiral_id, deputy_name, deputy_id) "
                         "VALUES (?, ?, ?, ?, ?, ?)", [(r[0], r[1], r[2], r[3] or 0, r[4], r[5]) for r in rows])


def load_alliances_sync() -> List[Tuple]:
    with _conn() as conn:
        return [(r[0], r[1], r[2], r[3] or None, r[4], r[5]) for r in conn.execute(
            "SELECT tag, name, admiral_name, admiral_id, deputy_name, deputy_id FROM alliances ORDER BY tag")]


def save_config_sheet_sync(types: List[str], settings: Dict[str, int]):
    with _conn() as conn:
        conn.execute("DELETE FROM report_types")
        conn.executemany("INSERT INTO report_types (position, name) VALUES (?, ?)", list(enumerate(types)))
        conn.execute("DELETE FROM sheet_settings")
        conn.executemany("INSERT INTO sheet_settings (key, value) VALUES (?, ?)", list(settings.items()))


def load_config_sheet_sync() -> Tuple[List[str], Dict[str, int]]:
    with _conn() as conn:
        types = [r[0] for r in conn.execute("SELECT name FROM report_types ORDER BY position")]
        settings = dict(conn.execute("SELECT key, value FROM sheet_settings"))
    return types, settings


def set_state_sync(**values: str):
    with _conn() as conn:
        for key, value in values.items():
            conn.execute("INSERT INTO sheet_state (key, value) VALUES (?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, str(value)))


def get_state_sync() -> Dict[str, str]:
    with _conn() as conn:
        return dict(conn.execute("SELECT key, value FROM sheet_state"))


def mark_synced_sync(errors: int):
    set_state_sync(last_sync=str(int(time.time())), errors=str(errors))


save_alliances = _async(save_alliances_sync)
load_alliances = _async(load_alliances_sync)
save_config_sheet = _async(save_config_sheet_sync)
load_config_sheet = _async(load_config_sheet_sync)
set_state = _async(set_state_sync)
get_state = _async(get_state_sync)
mark_synced = _async(mark_synced_sync)


# ----------------- Warteschlange für Sheet-Zeilen (übersteht Störungen bei Google) -----------------
def queue_row_sync(tab: str, row: List[str]):
    import json
    with _conn() as conn:
        conn.execute("INSERT INTO sheet_outbox (tab, row, created_at) VALUES (?, ?, ?)", (tab, json.dumps(row), time.time()))


def pending_rows_sync():
    """[(id, tab, row)] in Reihenfolge."""
    import json
    with _conn() as conn:
        return [(i, tab, json.loads(row)) for i, tab, row in conn.execute("SELECT id, tab, row FROM sheet_outbox ORDER BY id")]


def drop_rows_sync(ids: List[int]):
    with _conn() as conn:
        conn.executemany("DELETE FROM sheet_outbox WHERE id = ?", [(i,) for i in ids])


queue_row = _async(queue_row_sync)
pending_rows = _async(pending_rows_sync)
drop_rows = _async(drop_rows_sync)


# ----------------- Verifizierung (Tickets) -----------------
VERIFY_FIELDS = {"thread_id", "card_id", "server", "tag", "name", "alliance_name", "player_id", "rank", "level", "joined",
                 "stfc", "new_admiral", "status", "attempts", "decided_by", "decided_at", "reason", "guest", "kind",
                 "lang"}


def _row(conn):
    conn.row_factory = sqlite3.Row
    return conn


def create_verification_sync(guild_id: int, user_id: int, **fields) -> Optional[int]:
    """Neues Ticket; None, wenn die Person schon eines hat (offen/abgelehnt mit Thread oder gerade erst angelegt -
    zwei gleichzeitig abgeschickte Formulare ergeben nur ein Ticket)."""
    bad = set(fields) - VERIFY_FIELDS
    if bad:
        raise ValueError(bad)
    cols = ["guild_id", "user_id", "created_at"] + list(fields)
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM verifications WHERE guild_id = ? AND user_id = ? AND status IN ('open', "
                        "'rejected') AND (thread_id IS NOT NULL OR created_at > ?)",
                        (guild_id, user_id, time.time() - 300)).fetchone():
            return None
        cur = conn.execute(f"INSERT INTO verifications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                           (guild_id, user_id, time.time(), *fields.values()))
        return cur.lastrowid


def update_verification_sync(vid: int, **fields):
    bad = set(fields) - VERIFY_FIELDS
    if bad:
        raise ValueError(bad)
    with _conn() as conn:
        conn.execute(f"UPDATE verifications SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                     (*fields.values(), vid))


def get_verification_sync(vid: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM verifications WHERE id = ?", (vid,)).fetchone()
        return dict(row) if row else None


def open_verification_sync(guild_id: int, user_id: int):
    """Laufendes Ticket der Person (offen oder abgelehnt mit möglicher Neueinreichung)."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM verifications WHERE guild_id = ? AND user_id = ? "
                                 "AND status IN ('open', 'rejected') ORDER BY id DESC", (guild_id, user_id)).fetchone()
        return dict(row) if row else None


def expired_rejections_sync(older_than: float):
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM verifications WHERE status = 'rejected' AND decided_at < ?", (older_than,))]


def final_rejections_sync(older_than: float):
    """Endgültig abgelehnte Tickets, deren gesperrter Thread (zum Nachlesen für die Person) jetzt weg kann."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM verifications WHERE status = 'rejected_final' AND thread_id IS NOT NULL AND decided_at < ?",
            (older_than,))]


def close_verification_sync(vid: int, status: str, from_status=("open", "rejected"), **fields) -> bool:
    """Status setzen, nur wenn der Ticketstand noch passt (doppelte Klicks entscheiden nicht zweimal)."""
    with _conn() as conn:
        cur = conn.execute(f"UPDATE verifications SET status = ?{''.join(f', {k} = ?' for k in fields)} "
                           f"WHERE id = ? AND status IN ({', '.join('?' * len(from_status))})",
                           (status, *fields.values(), vid, *from_status))
        return cur.rowcount == 1


def save_member_sync(guild_id: int, user_id: int, server, tag, name: str, player_id, verified_by: Optional[int] = None):
    """Verknüpfung speichern; verified_at/verified_by nur beim ersten Mal (Namensänderungen ändern sie nicht)."""
    with _conn() as conn:
        conn.execute("INSERT INTO members (guild_id, user_id, server, tag, name, player_id, verified_at, verified_by) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (guild_id, user_id) DO UPDATE SET server = excluded.server, "
                     "tag = excluded.tag, name = excluded.name, player_id = excluded.player_id, missing_since = NULL",
                     (guild_id, user_id, server, tag, name, player_id, time.time(), verified_by))


def set_pronouns_sync(guild_id: int, user_id: int, pronouns: Optional[str]) -> bool:
    """Pronomen der verknüpften Person setzen (None = keine). False, wenn sie nicht verknüpft ist."""
    with _conn() as conn:
        return conn.execute("UPDATE members SET pronouns = ? WHERE guild_id = ? AND user_id = ?",
                            (pronouns, guild_id, user_id)).rowcount > 0


def get_member_sync(guild_id: int, user_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM members WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        return dict(row) if row else None


def list_members_sync(guild_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM members WHERE guild_id = ? ORDER BY user_id", (guild_id,))]


def member_by_player_sync(guild_id: int, player_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM members WHERE guild_id = ? AND player_id = ?",
                                 (guild_id, player_id)).fetchone()
        return dict(row) if row else None


def set_missing_sync(guild_id: int, user_id: int, since: Optional[float]):
    with _conn() as conn:
        conn.execute("UPDATE members SET missing_since = ? WHERE guild_id = ? AND user_id = ?", (since, guild_id, user_id))


def delete_member_sync(guild_id: int, user_id: int):
    with _conn() as conn:
        conn.execute("DELETE FROM members WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))


create_verification = _async(create_verification_sync)
update_verification = _async(update_verification_sync)
get_verification = _async(get_verification_sync)
open_verification = _async(open_verification_sync)
expired_rejections = _async(expired_rejections_sync)
final_rejections = _async(final_rejections_sync)
close_verification = _async(close_verification_sync)
save_member = _async(save_member_sync)
get_member = _async(get_member_sync)
set_pronouns = _async(set_pronouns_sync)
delete_member = _async(delete_member_sync)
list_members = _async(list_members_sync)
member_by_player = _async(member_by_player_sync)
set_missing = _async(set_missing_sync)


# ----------------- RoE-Bestätigung der Allianzen -----------------
def add_confirmation_sync(guild_id: int, tag: str, user_id: int, user_name: str, comment: str) -> bool:
    """Bestätigung eintragen; False, wenn die Allianz schon bestätigt hat (doppelte Klicks)."""
    with _conn() as conn:
        cur = conn.execute("INSERT OR IGNORE INTO roe_confirmations (guild_id, tag, confirmed_at, user_id, user_name, "
                           "comment) VALUES (?, ?, ?, ?, ?, ?)", (guild_id, tag, time.time(), user_id, user_name, comment))
        if cur.rowcount == 1:                   # R17-5: neue Bestätigung hebt einen Revoke auf
            conn.execute("DELETE FROM roe_revoked WHERE guild_id = ? AND UPPER(tag) = UPPER(?)", (guild_id, tag))
        return cur.rowcount == 1


def add_revoked_sync(guild_id: int, tag: str, stfc_id: Optional[int]):
    """R17-5 [N]: „Revoke eligibility“ gilt über die Season hinaus, bis die Allianz die RoE neu bestätigt hat."""
    with _conn() as conn:
        conn.execute("INSERT OR REPLACE INTO roe_revoked (guild_id, tag, stfc_id, revoked_at) VALUES (?, ?, ?, ?)",
                     (guild_id, tag, stfc_id, time.time()))


def revoked_sync(guild_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM roe_revoked WHERE guild_id = ? ORDER BY tag", (guild_id,))]


def update_confirmation_sync(guild_id: int, tag: str, **fields):
    if set(fields) - {"forum_id", "card_id"}:
        raise ValueError(fields)
    with _conn() as conn:
        conn.execute(f"UPDATE roe_confirmations SET {', '.join(f'{k} = ?' for k in fields)} WHERE guild_id = ? AND tag = ?",
                     (*fields.values(), guild_id, tag))


def get_confirmation_sync(guild_id: int, tag: str):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM roe_confirmations WHERE guild_id = ? AND tag = ?", (guild_id, tag)).fetchone()
        return dict(row) if row else None


def delete_confirmation_sync(guild_id: int, tag: str):
    with _conn() as conn:
        conn.execute("DELETE FROM roe_confirmations WHERE guild_id = ? AND tag = ?", (guild_id, tag))


add_confirmation = _async(add_confirmation_sync)
add_revoked = _async(add_revoked_sync)
revoked = _async(revoked_sync)
update_confirmation = _async(update_confirmation_sync)
get_confirmation = _async(get_confirmation_sync)
delete_confirmation = _async(delete_confirmation_sync)


# ----------------- Rollenvergaben der Admirale (aktuell = revoked_at IS NULL) -----------------
GRANT_LIMIT_REACHED = -1


def add_grant_sync(guild_id: int, tag: str, user_id: int, role: str, granted_by: int,
                   limit: Optional[int] = None) -> Optional[int]:
    """Neue Vergabe; None, wenn die Person die Rolle für diese Allianz schon hat, GRANT_LIMIT_REACHED, wenn die
    Allianz schon limit aktive Vergaben dieser Rolle hat. Prüfung und Eintrag in einer Schreib-Transaktion (sonst
    könnten zwei gleichzeitige Anfragen beide durchkommen)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM role_grants WHERE guild_id = ? AND tag = ? AND user_id = ? AND role = ? "
                        "AND revoked_at IS NULL", (guild_id, tag, user_id, role)).fetchone():
            return None
        if limit and conn.execute("SELECT COUNT(*) FROM role_grants WHERE guild_id = ? AND tag = ? AND role = ? "
                                  "AND revoked_at IS NULL", (guild_id, tag, role)).fetchone()[0] >= limit:
            return GRANT_LIMIT_REACHED
        cur = conn.execute("INSERT INTO role_grants (guild_id, tag, user_id, role, granted_by, granted_at) "
                           "VALUES (?, ?, ?, ?, ?, ?)", (guild_id, tag, user_id, role, granted_by, time.time()))
        return cur.lastrowid


def revoke_grant_sync(grant_id: int, revoked_by: int, note: str = "") -> bool:
    with _conn() as conn:
        cur = conn.execute("UPDATE role_grants SET revoked_by = ?, revoked_at = ?, note = ? "
                           "WHERE id = ? AND revoked_at IS NULL", (revoked_by, time.time(), note, grant_id))
        return cur.rowcount == 1


def active_grants_sync(guild_id: int, tag: Optional[str] = None, user_id: Optional[int] = None,
                       role: Optional[str] = None) -> List[dict]:
    where, args = ["guild_id = ?", "revoked_at IS NULL"], [guild_id]
    for col, value in (("tag", tag), ("user_id", user_id), ("role", role)):
        if value is not None:
            where.append(f"{col} = ?")
            args.append(value)
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            f"SELECT * FROM role_grants WHERE {' AND '.join(where)} ORDER BY granted_at", args)]


add_grant = _async(add_grant_sync)
revoke_grant = _async(revoke_grant_sync)
active_grants = _async(active_grants_sync)


# ----------------- RoE-Meldungen -----------------
REPORT_FIELDS = {"forum_id", "thread_id", "starter_id", "unrepresented", "status", "resolved_at", "last_activity",
                 "warned_at", "deleted_at"}


def public_id(report_id: int) -> str:
    return f"ROE-{report_id:04d}"


def create_report_sync(guild_id: int, reporter_id: int, reporter_tag: str, target_tag: str, player: str, rule: str,
                       description: str) -> int:
    with _conn() as conn:
        cur = conn.execute("INSERT INTO reports (guild_id, reporter_id, reporter_tag, target_tag, player, rule, "
                           "description, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (guild_id, reporter_id, reporter_tag, target_tag, player, rule, description, time.time()))
        return cur.lastrowid


def update_report_sync(report_id: int, **fields):
    if set(fields) - REPORT_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        conn.execute(f"UPDATE reports SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), report_id))


def set_report_status_sync(report_id: int, status: str, from_status=("open", "progress"), **fields) -> bool:
    """Status nur ändern, wenn der bisherige passt (doppelte Klicks entscheiden nicht zweimal)."""
    if set(fields) - REPORT_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE reports SET status = ?{''.join(f', {k} = ?' for k in fields)} "
                           f"WHERE id = ? AND status IN ({', '.join('?' * len(from_status))})",
                           (status, *fields.values(), report_id, *from_status))
        return cur.rowcount == 1


def get_report_sync(report_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        return dict(row) if row else None


def report_by_thread_sync(thread_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM reports WHERE thread_id = ?", (thread_id,)).fetchone()
        return dict(row) if row else None


def expired_unrepresented_sync(older_than: float) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM reports WHERE unrepresented = 1 AND status = 'open' AND created_at < ?", (older_than,))]


def active_reports_sync() -> List[dict]:
    """Offene Meldungen in Allianz-Foren (für Inaktivität)."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM reports WHERE status IN ('open', 'progress') AND unrepresented = 0 AND thread_id IS NOT NULL")]


def closed_reports_sync(older_than: float) -> List[dict]:
    """Gelöste/ungelöst geschlossene Meldungen, deren Beitrag gelöscht werden kann."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM reports WHERE status IN ('resolved', 'unsolved') AND resolved_at < ? AND deleted_at IS NULL "
            "AND thread_id IS NOT NULL", (older_than,))]


def open_close_requests_sync() -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM close_requests WHERE state = 'open' ORDER BY id")]


def set_reminded_sync(request_id: int, when: float):
    with _conn() as conn:
        conn.execute("UPDATE close_requests SET reminded_at = ? WHERE id = ?", (when, request_id))


def create_close_request_sync(report_id: int, side: str, requested_by: int, resolution: str = "") -> Optional[int]:
    """Neue Abschluss-Anfrage mit Grund; None, wenn schon eine offen ist."""
    with _conn() as conn:
        if conn.execute("SELECT 1 FROM close_requests WHERE report_id = ? AND state = 'open'", (report_id,)).fetchone():
            return None
        cur = conn.execute("INSERT INTO close_requests (report_id, side, requested_by, created_at, resolution) "
                           "VALUES (?, ?, ?, ?, ?)", (report_id, side, requested_by, time.time(), resolution))
        return cur.lastrowid


def get_close_request_sync(request_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM close_requests WHERE id = ?", (request_id,)).fetchone()
        return dict(row) if row else None


def open_close_request_sync(report_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM close_requests WHERE report_id = ? AND state = 'open'",
                                 (report_id,)).fetchone()
        return dict(row) if row else None


def decide_close_request_sync(request_id: int, state: str, decided_by: int, reason: str = "") -> bool:
    with _conn() as conn:
        cur = conn.execute("UPDATE close_requests SET state = ?, decided_by = ?, decided_at = ?, reason = ? "
                           "WHERE id = ? AND state = 'open'", (state, decided_by, time.time(), reason, request_id))
        return cur.rowcount == 1


def set_close_message_sync(request_id: int, message_id: int):
    with _conn() as conn:
        conn.execute("UPDATE close_requests SET message_id = ? WHERE id = ?", (message_id, request_id))


create_report = _async(create_report_sync)
update_report = _async(update_report_sync)
set_report_status = _async(set_report_status_sync)
get_report = _async(get_report_sync)
report_by_thread = _async(report_by_thread_sync)
expired_unrepresented = _async(expired_unrepresented_sync)
active_reports = _async(active_reports_sync)
closed_reports = _async(closed_reports_sync)
open_close_requests = _async(open_close_requests_sync)
set_reminded = _async(set_reminded_sync)
create_close_request = _async(create_close_request_sync)
get_close_request = _async(get_close_request_sync)
open_close_request = _async(open_close_request_sync)
decide_close_request = _async(decide_close_request_sync)
set_close_message = _async(set_close_message_sync)


# ----------------- Gebietswahl (Territory Draft) -----------------
DRAFT_FIELDS = {"qoda_start_at", "qoda_force_at", "paused_force", "frozen_values", "wait_until", "status", "start_date", "begin_at", "ranking_id", "paused_remind", "qoda_remind_at", "qoda_a", "qoda_b", "a_choice", "b_choice", "qoda_message_id", "paused_left",
                "finished_at", "final_message_id", "corrected_at", "restart_vote_id", "restart_handled",
                "restart_new_draft_id", "initial_ranking", "restart_stfc_since", "restart_stfc_next",
                "qoda_swapped", "season_pinged", "paused_from"}
# Stufe 2 Revisionen: nur fachliche Änderungen zählen (nicht turn_message_id, remind_at, deadline u. Ä.)
DRAFT_REV_FIELDS = {"status", "qoda_a", "qoda_b", "a_choice", "b_choice"}
SLOT_REV_FIELDS = {"tag", "count", "status", "picks", "qoda", "position"}
PAUSE_REASONS = ("manual", "help", "unknown_check")   # bekannte Gründe; weitere kommen mit ihren Karten
SLOT_FIELDS = {"tag", "count", "status", "picks", "qoda", "deadline", "picked_at", "picked_by", "misses",
               "turn_message_id", "remind_at", "position", "contacts", "submitted_at", "submitted_json", "rejected_json",
               "help_json", "full_ok", "deadend", "allowed", "resume_left"}
SLOT_ID_FIELDS = {"missing_since", "missing_obs", "dissolve_alerted_at", "merge_alerted_tag",
                  "prev_status", "prev_picks", "action_applied_at", "merge_event_json", "tag", "stfc_id",
                  "present_since", "present_obs", "restore_hint_at", "prev_position", "prev_ahead",
                  "shrink_alerted_at", "shrink_seen_at", "held", "held_alerted_at"}
MERGE_CHOICE_FIELDS = {"message_id", "status", "decided_by", "decided_at", "paused_left", "qoda"}


def upsert_alliance_identities_sync(items: List[Tuple[int, str, str]]) -> int:
    """Speichert/aktualisiert (stfc_id, tag, name) aus stfc.pro atomar (Tag-Tausch ohne UNIQUE-Fehler)."""
    valid = [(int(aid), str(tag).strip(), str(name).strip()) for aid, tag, name in items
             if isinstance(aid, int) and str(tag).strip()]
    if not valid:
        return 0
    now = time.time()
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        # 1) Potenzielle Tag-Kollisionen (Tag-Wechsel/-Tausch) sauber & lesbar freiräumen (2e.2)
        for aid, tag, _name in valid:
            for (old_id,) in conn.execute(
                "SELECT stfc_id FROM alliance_identities WHERE tag = ? AND stfc_id != ?", (tag, aid)
            ).fetchall():
                conn.execute("UPDATE alliance_identities SET tag = ? WHERE stfc_id = ?",
                             (f"#{old_id}:{tag}", old_id))
        for aid, tag, name in valid:
            conn.execute(
                "INSERT INTO alliance_identities (stfc_id, tag, name, applied_tag, applied_name, first_seen_at, last_seen_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (stfc_id) DO UPDATE SET "
                "tag = excluded.tag, name = excluded.name, last_seen_at = excluded.last_seen_at, "
                "missing_since = NULL, missing_obs = 0",
                (aid, tag, name, tag, name, now, now),
            )
        return len(valid)


def alliance_id_map_sync(applied: bool = False) -> Dict[str, int]:
    """Aktuelle Zuordnung Tag -> stfc.pro-Allianz-ID aus alliance_identities (ohne verdrängte '#id:tag'-Einträge).
    applied: das im Bot umgesetzte Kürzel statt des auf stfc.pro gesehenen (solange Umbenennungen nur gemeldet
    werden, Review R7)."""
    column = "COALESCE(applied_tag, tag)" if applied else "tag"
    out: Dict[str, int] = {}
    with _conn() as conn:                       # R8: gleiches umgesetztes Kürzel zweimal -> die zuerst gesehene ID
        for tag, sid in conn.execute(f"SELECT {column}, stfc_id FROM alliance_identities ORDER BY first_seen_at, "
                                     "stfc_id"):
            if not str(tag).startswith("#"):
                out.setdefault(tag, sid)
    return out


def applied_tags_sync() -> Dict[int, str]:
    """stfc.pro-ID -> im Bot umgesetztes Kürzel (nur Einträge mit applied_tag)."""
    out: Dict[int, str] = {}
    owner: Dict[str, int] = {}
    with _conn() as conn:
        for sid, tag in conn.execute("SELECT stfc_id, applied_tag FROM alliance_identities WHERE applied_tag IS NOT "
                                     "NULL AND applied_tag NOT LIKE '#%' ORDER BY first_seen_at, stfc_id"):
            if tag in owner:                    # R8: neue Allianz mit dem alten Kürzel einer umbenannten - nicht
                out[sid] = f"#{sid}:{tag}"      # unter diesem Kürzel führen (sonst doppelt im Ranking)
            else:
                owner[tag] = sid
                out[sid] = tag
    return out


def all_alliance_identities_sync() -> List[dict]:
    """Alle bekannten Allianz-Identitäten aus alliance_identities (inkl. noch nicht umgesetzter Tag-Wechsel)."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM alliance_identities WHERE COALESCE(applied_tag, tag) NOT LIKE '#%' ORDER BY stfc_id")]


def current_tag_for_sync(tag: str, since: Optional[float] = None) -> str:
    """Folgt alliance_tag_history (old_tag -> new_tag, optional ab since) bis zum aktuellen Kürzel (mit Zyklusschutz)."""
    cur, seen = tag, {tag}
    with _conn() as conn:
        while True:
            if since is not None:
                row = conn.execute(
                    "SELECT new_tag FROM alliance_tag_history "
                    "WHERE old_tag = ? AND changed_at >= ? ORDER BY id DESC LIMIT 1",
                    (cur, since),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT new_tag FROM alliance_tag_history WHERE old_tag = ? ORDER BY id DESC LIMIT 1",
                    (cur,),
                ).fetchone()
            if row is None or row[0] in seen:
                return cur
            cur = row[0]
            seen.add(cur)


def get_alliance_identity_sync(stfc_id: int) -> Optional[dict]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM alliance_identities WHERE stfc_id = ?", (stfc_id,)).fetchone()
        return dict(row) if row else None


def sync_identity_applied_sync(stfc_id: int, tag: str, name: str) -> bool:
    """Zieht applied_tag/applied_name einer fremden (nicht verfolgten) Allianz still nach (R51 2a)."""
    with _conn() as conn:
        return conn.execute(
            "UPDATE alliance_identities SET applied_tag = ?, applied_name = ? WHERE stfc_id = ?",
            (tag, name, stfc_id),
        ).rowcount == 1


ALLIANCE_ID_FIELDS = {"tag", "name", "applied_tag", "applied_name", "admiral_player_id", "admiral_name",
                      "missing_since", "missing_obs", "pending_admiral_id", "pending_admiral_name",
                      "pending_admiral_since", "last_leader_change_at", "last_rename_at",
                      "prev_admiral_player_id"}


def update_alliance_identity_sync(stfc_id: int, **fields) -> bool:
    bad = set(fields) - ALLIANCE_ID_FIELDS
    if bad:
        raise ValueError(bad)
    if not fields:
        return False
    with _conn() as conn:
        cur = conn.execute(
            f"UPDATE alliance_identities SET {', '.join(f'{k} = ?' for k in fields)} WHERE stfc_id = ?",
            (*fields.values(), stfc_id),
        )
        return cur.rowcount == 1


def upsert_pending_admiral_link_sync(guild_id: int, tag: str, stfc_id: Optional[int], player_id: int,
                                     player_name: str, created_at: Optional[float] = None,
                                     last_ping_at: Optional[float] = None):
    now = created_at if created_at is not None else time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO pending_admiral_links (guild_id, tag, stfc_id, player_id, player_name, created_at, last_ping_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (guild_id, tag) DO UPDATE SET "
            "stfc_id = excluded.stfc_id, player_id = excluded.player_id, player_name = excluded.player_name, "
            "last_ping_at = COALESCE(excluded.last_ping_at, pending_admiral_links.last_ping_at)",
            (guild_id, tag, stfc_id, player_id, player_name, now, last_ping_at),
        )


def pending_admiral_links_sync(guild_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM pending_admiral_links WHERE guild_id = ? ORDER BY tag", (guild_id,))]


def touch_pending_admiral_ping_sync(guild_id: int, tag: str, at: float) -> bool:
    with _conn() as conn:
        return conn.execute(
            "UPDATE pending_admiral_links SET last_ping_at = ? WHERE guild_id = ? AND tag = ?",
            (at, guild_id, tag),
        ).rowcount == 1


def delete_pending_admiral_link_sync(guild_id: int, tag: str) -> bool:
    with _conn() as conn:
        return conn.execute(
            "DELETE FROM pending_admiral_links WHERE guild_id = ? AND tag = ?", (guild_id, tag)
        ).rowcount == 1


ROE_PENDING_FIELDS = {"reminders", "last_reminded_at", "escalated_at", "reason"}


def add_roe_pending_sync(guild_id: int, tag: str, stfc_id: Optional[int], reason: str,
                         requested_at: Optional[float] = None):
    now = requested_at if requested_at is not None else time.time()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO roe_pending (guild_id, tag, stfc_id, reason, requested_at, reminders, last_reminded_at, escalated_at) "
            "VALUES (?, ?, ?, ?, ?, 0, NULL, NULL) ON CONFLICT (guild_id, tag) DO UPDATE SET "
            "stfc_id = excluded.stfc_id, reason = excluded.reason, requested_at = excluded.requested_at, "
            "reminders = 0, last_reminded_at = NULL, escalated_at = NULL",
            (guild_id, tag, stfc_id, reason, now),
        )


def get_roe_pending_sync(guild_id: int, tag: str) -> Optional[dict]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM roe_pending WHERE guild_id = ? AND tag = ?", (guild_id, tag)).fetchone()
        return dict(row) if row else None


def pending_roe_tags_sync(guild_id: int) -> List[str]:
    with _conn() as conn:
        return [r[0] for r in conn.execute("SELECT tag FROM roe_pending WHERE guild_id = ? ORDER BY tag", (guild_id,))]


def pending_roe_rows_sync(guild_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM roe_pending WHERE guild_id = ? ORDER BY requested_at, tag", (guild_id,))]


def update_roe_pending_sync(guild_id: int, tag: str, **fields) -> bool:
    bad = set(fields) - ROE_PENDING_FIELDS
    if bad:
        raise ValueError(bad)
    if not fields:
        return False
    with _conn() as conn:
        cur = conn.execute(
            f"UPDATE roe_pending SET {', '.join(f'{k} = ?' for k in fields)} WHERE guild_id = ? AND tag = ?",
            (*fields.values(), guild_id, tag),
        )
        return cur.rowcount == 1


def delete_roe_pending_sync(guild_id: int, tag: str) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM roe_pending WHERE guild_id = ? AND tag = ?", (guild_id, tag)).rowcount == 1


def tag_history_sync(stfc_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM alliance_tag_history WHERE stfc_id = ? ORDER BY id DESC", (stfc_id,))]


def _json_of(text, default):
    """JSON-Text lesen; bei Fehler oder anderem Typ als default: default (wie draft._json_of)."""
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _swap_tag(value, old_tag: str, new_tag: str):
    """Kürzel in JSON-Daten (Karten, Erinnerungen) ersetzen - nur exakt gleiche Texte, auch in Listen."""
    if isinstance(value, dict):
        return {k: _swap_tag(v, old_tag, new_tag) for k, v in value.items()}
    if isinstance(value, list):
        return [_swap_tag(v, old_tag, new_tag) for v in value]
    return new_tag if value == old_tag else value


def rename_alliance_sync(guild_id: int, stfc_id: Optional[int], old_tag: str, new_tag: str, new_name: str,
                         reason: str = "rename") -> dict:
    """Atomare botweite Umbenennung einer Allianz in allen Live-Tabellen (c1_v4).
    - Historische Einträge bleiben unverändert (widerrufene role_grants, abgeschlossene drafts/reports/proposals).
    - AAD-Schutz (R2): laufende geheime Admiral-Abstimmungen (vote_ballots.owner + votes.seats-Schlüssel) werden NICHT
      umgeschrieben, damit AES-GCM mit AAD f'{vote_id}:{owner}' entschlüsselbar bleibt!
    - sheet_outbox: Rename-Update für old_tag wird VOR allen umgeschriebenen Folge-Updates auf new_tag eingereiht."""
    old_tag, new_tag = (old_tag or "").strip(), (new_tag or "").strip()
    new_name = (new_name or "").strip()
    if not old_tag or not new_tag:
        return {"ok": False, "error": "empty_tag"}
    now = time.time()
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row_a = conn.execute(
            "SELECT name, admiral_name, admiral_id, deputy_name, deputy_id FROM alliances WHERE tag = ?",
            (old_tag,),
        ).fetchone()
        if old_tag != new_tag and conn.execute("SELECT 1 FROM alliances WHERE tag = ?", (new_tag,)).fetchone():
            conn.rollback()
            return {"ok": False, "error": "target_exists"}
        final_name = new_name or (row_a[0] if row_a else new_tag)

        # 1) alliance_identities ('gesehen' + 'umgesetzt' synchronisieren)
        if stfc_id is not None:
            for (other_id,) in conn.execute(
                "SELECT stfc_id FROM alliance_identities WHERE tag = ? AND stfc_id != ?", (new_tag, stfc_id)
            ).fetchall():
                conn.execute("UPDATE alliance_identities SET tag = ? WHERE stfc_id = ?",
                             (f"#{other_id}:{new_tag}", other_id))
            cur = conn.execute(
                "UPDATE alliance_identities SET tag = ?, name = ?, applied_tag = ?, applied_name = ?, "
                "last_seen_at = ? WHERE stfc_id = ?",
                (new_tag, final_name, new_tag, final_name, now, stfc_id),
            )
            if cur.rowcount == 0:
                conn.execute(
                    "INSERT INTO alliance_identities (stfc_id, tag, name, applied_tag, applied_name, first_seen_at, last_seen_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", (stfc_id, new_tag, final_name, new_tag, final_name, now, now))
            conn.execute("DELETE FROM sheet_state WHERE key = ?", (f"rename_conflict:{stfc_id}",))
        elif old_tag != new_tag:
            conn.execute(
                "UPDATE alliance_identities SET tag = ?, name = ?, applied_tag = ?, applied_name = ?, "
                "last_seen_at = ? WHERE COALESCE(applied_tag, tag) = ?",
                (new_tag, final_name, new_tag, final_name, now, old_tag),
            )

        if old_tag == new_tag:
            if row_a is not None and final_name != row_a[0]:
                conn.execute("UPDATE alliances SET name = ? WHERE tag = ?", (final_name, old_tag))
                conn.execute("INSERT INTO sheet_outbox (tab, row, created_at) VALUES (?, ?, ?)",
                             ("update:Alliances", json.dumps([old_tag, json.dumps({"Alliance": final_name})]), now))
            return {"ok": True, "old_tag": old_tag, "new_tag": new_tag, "old_name": row_a[0] if row_a else "",
                    "new_name": final_name, "members": 0, "grants": 0}

        # 2) alliances
        if row_a is not None:
            conn.execute("DELETE FROM alliances WHERE tag = ?", (old_tag,))
            conn.execute(
                "INSERT INTO alliances (tag, name, admiral_name, admiral_id, deputy_name, deputy_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (new_tag, final_name, row_a[1], row_a[2], row_a[3], row_a[4]),
            )

        # 3) alliance_sizes
        if conn.execute("SELECT 1 FROM alliance_sizes WHERE tag = ?", (old_tag,)).fetchone():
            conn.execute("DELETE FROM alliance_sizes WHERE tag = ?", (new_tag,))
            conn.execute("UPDATE alliance_sizes SET tag = ? WHERE tag = ?", (new_tag, old_tag))

        # 4) members (aktueller Stand)
        members_n = conn.execute(
            "UPDATE members SET tag = ? WHERE guild_id = ? AND tag = ?", (new_tag, guild_id, old_tag)
        ).rowcount

        # 5) roe_confirmations (bleibt bei reiner Umbenennung; entfällt bei rename_and_leader)
        had_roe = bool(conn.execute(
            "SELECT 1 FROM roe_confirmations WHERE guild_id = ? AND tag = ?", (guild_id, old_tag)
        ).fetchone())
        if reason == "rename_and_leader":
            conn.execute("DELETE FROM roe_confirmations WHERE guild_id = ? AND tag = ?", (guild_id, old_tag))
        elif had_roe:
            conn.execute("DELETE FROM roe_confirmations WHERE guild_id = ? AND tag = ?", (guild_id, new_tag))
            conn.execute("UPDATE roe_confirmations SET tag = ? WHERE guild_id = ? AND tag = ?",
                         (new_tag, guild_id, old_tag))

        # 6) role_grants: NUR aktive Vergaben (widerrufene bleiben Historie!)
        grants_n = conn.execute(
            "UPDATE role_grants SET tag = ? WHERE guild_id = ? AND tag = ? AND revoked_at IS NULL",
            (new_tag, guild_id, old_tag),
        ).rowcount

        # 7) offene Verifications & offene Reports
        conn.execute(
            "UPDATE verifications SET tag = ?, alliance_name = ? WHERE guild_id = ? AND tag = ? AND status = 'open'",
            (new_tag, final_name, guild_id, old_tag),
        )
        conn.execute(
            "UPDATE reports SET reporter_tag = ? WHERE guild_id = ? AND reporter_tag = ? "
            "AND status != 'resolved' AND deleted_at IS NULL",
            (new_tag, guild_id, old_tag),
        )
        conn.execute(
            "UPDATE reports SET target_tag = ? WHERE guild_id = ? AND target_tag = ? "
            "AND status != 'resolved' AND deleted_at IS NULL",
            (new_tag, guild_id, old_tag),
        )

        # 8) aktive/geplante Drafts (abgeschlossene/abgebrochene bleiben Historie!)
        active_dids = [r[0] for r in conn.execute(
            "SELECT id FROM drafts WHERE guild_id = ? "
            "AND status IN ('scheduled', 'launching', 'qoda', 'running', 'paused', 'failed')",
            (guild_id,),
        ).fetchall()]
        for did in active_dids:
            conn.execute("UPDATE drafts SET qoda_a = ? WHERE id = ? AND qoda_a = ?", (new_tag, did, old_tag))
            conn.execute("UPDATE drafts SET qoda_b = ? WHERE id = ? AND qoda_b = ?", (new_tag, did, old_tag))
            conn.execute("UPDATE draft_slots SET tag = ? WHERE draft_id = ? AND tag = ?", (new_tag, did, old_tag))
            conn.execute("UPDATE draft_slot_identities SET tag = ? WHERE draft_id = ? AND tag = ?",
                         (new_tag, did, old_tag))
            conn.execute(
                "UPDATE draft_merge_choices SET keep_tag = ? WHERE draft_id = ? AND keep_tag = ? AND status = 'pending'",
                (new_tag, did, old_tag),
            )
            conn.execute(
                "UPDATE draft_merge_choices SET drop_tag = ? WHERE draft_id = ? AND drop_tag = ? AND status = 'pending'",
                (new_tag, did, old_tag),
            )
            raw = conn.execute("SELECT initial_ranking FROM drafts WHERE id = ?", (did,)).fetchone()[0]
            items = _json_of(raw, [])                    # 4.3: Z übernimmt auch die gezogene Rangliste (Top 6, V3)
            if any(isinstance(i, dict) and i.get("tag") == old_tag for i in items):
                conn.execute("UPDATE drafts SET initial_ranking = ? WHERE id = ?", (json.dumps(
                    [dict(i, tag=new_tag) if isinstance(i, dict) and i.get("tag") == old_tag else i for i in items]), did))
            for aid, new_raw, aff_raw in conn.execute(
                "SELECT id, new, affected FROM draft_amends WHERE draft_id = ? AND status = 'pending'", (did,)
            ).fetchall():
                if old_tag in json.loads(aff_raw or "[]") or old_tag in json.loads(new_raw or "{}"):
                    conn.execute("UPDATE draft_amends SET status = 'cancelled', closed_at = ? WHERE id = ?",
                                 (now, aid))

        # 8b) offene Admin-Karten und Erinnerungen (Paket 4/5.4): Kürzel in ref und data mitziehen
        for table in ("admin_cards", "reminders"):
            for rid, ref, data in conn.execute(
                f"SELECT id, ref, data FROM {table} WHERE guild_id = ? AND status = 'open'", (guild_id,)  # nosec B608
            ).fetchall():
                new_data = _swap_tag(_json_of(data, {}), old_tag, new_tag)
                if ref == old_tag or new_data != _json_of(data, {}):
                    conn.execute(f"UPDATE {table} SET ref = ?, data = ? WHERE id = ?",  # nosec B608 - feste Namen
                                 (new_tag if ref == old_tag else ref, json.dumps(new_data), rid))

        # 9) offene Vote-Proposals & vote_support
        conn.execute(
            "UPDATE vote_proposals SET author_tag = ? WHERE guild_id = ? AND author_tag = ? "
            "AND status IN ('discussion', 'queued', 'voting')",
            (new_tag, guild_id, old_tag),
        )
        conn.execute(
            "UPDATE vote_support SET tag = ? WHERE tag = ? AND proposal_id IN "
            "(SELECT id FROM vote_proposals WHERE guild_id = ? AND status IN ('discussion', 'queued', 'voting'))",
            (new_tag, old_tag, guild_id),
        )

        # 10) laufende Votes: NUR Senat umschreiben (owner = user_id).
        # Laufende Admiral-Votes (owner = tag) bleiben UNVERÄNDERT wegen AES-GCM AAD f"{vote_id}:{owner}" (R2)!
        for vid, v_alliances, v_seats in conn.execute(
            "SELECT id, alliances, seats FROM votes WHERE guild_id = ? AND kind = 'senate' "
            "AND status IN ('running', 'blocked')",
            (guild_id,),
        ).fetchall():
            alist = json.loads(v_alliances or "[]")
            sdict = json.loads(v_seats or "{}")
            new_alist = [new_tag if t == old_tag else t for t in alist]
            new_sdict = {uid: (new_tag if t == old_tag else t) for uid, t in sdict.items()}
            if new_alist != alist or new_sdict != sdict:
                conn.execute("UPDATE votes SET alliances = ?, seats = ? WHERE id = ?",
                             (json.dumps(new_alist), json.dumps(new_sdict), vid))
            conn.execute("UPDATE vote_ballots SET tag = ? WHERE vote_id = ? AND tag = ?", (new_tag, vid, old_tag))

        # 11) sheet_state (Notice-Keys migrieren)
        old_adm_key = f"admiral_notice:{old_tag}"
        row_st = conn.execute("SELECT value FROM sheet_state WHERE key = ?", (old_adm_key,)).fetchone()
        if row_st is not None:
            conn.execute("DELETE FROM sheet_state WHERE key = ?", (old_adm_key,))
            conn.execute("INSERT INTO sheet_state (key, value) VALUES (?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (f"admiral_notice:{new_tag}", row_st[0]))
        prefix = f"leader_notice:{old_tag}:"
        for k, v in conn.execute("SELECT key, value FROM sheet_state WHERE key LIKE ?", (prefix + "%",)).fetchall():
            conn.execute("DELETE FROM sheet_state WHERE key = ?", (k,))
            conn.execute("INSERT INTO sheet_state (key, value) VALUES (?, ?) "
                         "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (f"leader_notice:{new_tag}:" + k[len(prefix):], v))

        # 12) sheet_outbox: erst etwaige wartende Allianz-Append-Zeile aktualisieren, dann update:Alliances neu ordnen
        for oid, raw in conn.execute("SELECT id, row FROM sheet_outbox WHERE tab = 'Alliances' ORDER BY id").fetchall():
            r = json.loads(raw)
            if len(r) >= 2 and r[1] == old_tag:
                r[0], r[1] = final_name, new_tag
                conn.execute("UPDATE sheet_outbox SET row = ? WHERE id = ?", (json.dumps(r), oid))
        pending_updates = []
        for oid, raw in conn.execute(
            "SELECT id, row FROM sheet_outbox WHERE tab = 'update:Alliances' ORDER BY id"
        ).fetchall():
            r = json.loads(raw)
            if len(r) >= 2 and r[0] == old_tag:
                pending_updates.append((oid, r[1]))
        if pending_updates:
            conn.executemany("DELETE FROM sheet_outbox WHERE id = ?", [(oid,) for oid, _ in pending_updates])
        if row_a is not None:
            conn.execute(
                "INSERT INTO sheet_outbox (tab, row, created_at) VALUES (?, ?, ?)",
                ("update:Alliances", json.dumps([old_tag, json.dumps({"Alliance": final_name, "Tag": new_tag})]), now),
            )
        for _oid, payload in pending_updates:
            conn.execute(
                "INSERT INTO sheet_outbox (tab, row, created_at) VALUES (?, ?, ?)",
                ("update:Alliances", json.dumps([new_tag, payload]), now),
            )

        # 13) pending_admiral_links, roe_pending & Historie der Kürzelwechsel
        if conn.execute("SELECT 1 FROM pending_admiral_links WHERE guild_id = ? AND tag = ?",
                        (guild_id, old_tag)).fetchone():
            conn.execute("DELETE FROM pending_admiral_links WHERE guild_id = ? AND tag = ?", (guild_id, new_tag))
            conn.execute("UPDATE pending_admiral_links SET tag = ? WHERE guild_id = ? AND tag = ?",
                         (new_tag, guild_id, old_tag))
        if conn.execute("SELECT 1 FROM roe_revoked WHERE guild_id = ? AND tag = ?", (guild_id, old_tag)).fetchone():
            conn.execute("DELETE FROM roe_revoked WHERE guild_id = ? AND tag = ?", (guild_id, new_tag))
            conn.execute("UPDATE roe_revoked SET tag = ? WHERE guild_id = ? AND tag = ?", (new_tag, guild_id, old_tag))
        if conn.execute("SELECT 1 FROM roe_pending WHERE guild_id = ? AND tag = ?",
                        (guild_id, old_tag)).fetchone():
            conn.execute("DELETE FROM roe_pending WHERE guild_id = ? AND tag = ?", (guild_id, new_tag))
            conn.execute("UPDATE roe_pending SET tag = ? WHERE guild_id = ? AND tag = ?",
                         (new_tag, guild_id, old_tag))
        if stfc_id is not None:
            conn.execute(
                "INSERT INTO alliance_tag_history (stfc_id, old_tag, new_tag, reason, changed_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (stfc_id, old_tag, new_tag, reason, now),
            )

        return {"ok": True, "old_tag": old_tag, "new_tag": new_tag, "members": members_n, "grants": grants_n,
                "had_roe": had_roe, "in_sheet": row_a is not None}


def _copy_values_in(conn, draft_id: int):
    """Review R11 M3: die eingefrorenen Werte des Rankings beim Start in den Draft kopieren - ab da fest, egal was
    später auf der Ranking-Zeile geschieht."""
    conn.execute("UPDATE drafts SET frozen_values = (SELECT rule_values FROM rankings r WHERE r.id = drafts.ranking_id) "
                 "WHERE id = ? AND ranking_id IS NOT NULL", (draft_id,))


def create_draft_sync(guild_id: int, season: str, start_date: str, slots: List[Tuple[int, str, int]],
                      qoda_a: Optional[str] = None, qoda_b: Optional[str] = None,
                      begin_at: Optional[float] = None, launching: bool = False,
                      initial_ranking: Optional[List[dict]] = None, ranking_id: Optional[int] = None) -> int:
    """slots: (Rang, Kürzel, Anzahl). ranking_id: Ranking-Datensatz (2.3), gleich beim Anlegen (Review R9 N3). Status "scheduled" bis begin_at (geplanter Start), "launching" während des
    Starts (Kanäle, Rangliste, Qoda-Frage), dann "qoda", solange A/B noch nicht geantwortet haben, sonst "running"."""
    status = "scheduled" if begin_at else "launching" if launching else "qoda" if qoda_a or qoda_b else "running"
    with _conn() as conn:
        id_map = dict(conn.execute("SELECT tag, stfc_id FROM alliance_identities"))
        init_list = initial_ranking if initial_ranking is not None else [
            {"rank": r, "tag": tag, "stfc_id": id_map.get(tag)} for r, tag, _c in slots
        ]
        cur = conn.execute("INSERT INTO drafts (guild_id, season, status, start_date, qoda_a, qoda_b, a_choice, "
                           "b_choice, created_at, begin_at, initial_ranking, ranking_id) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (guild_id, season, status, start_date, qoda_a, qoda_b, "pending" if qoda_a else "none",
                            "pending" if qoda_b else "none", time.time(), begin_at, json.dumps(init_list), ranking_id))
        did = cur.lastrowid
        conn.executemany("INSERT INTO draft_slots (draft_id, rank, tag, count) VALUES (?, ?, ?, ?)",
                         [(did, r, t, c) for r, t, c in slots])
        if status != "scheduled":
            _copy_values_in(conn, did)
        return did


def get_draft_sync(draft_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        return dict(row) if row else None


def current_draft_sync(guild_id: int):
    """Geplante oder laufende Gebietswahl des Servers (scheduled/qoda/running/paused, failed = Start gescheitert)
    oder None."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM drafts WHERE guild_id = ? "
                                 "AND status IN ('scheduled', 'launching', 'qoda', 'running', 'paused', 'failed') "
                                 "ORDER BY id DESC", (guild_id,)).fetchone()
        return dict(row) if row else None


def latest_draft_sync(guild_id: int):
    """Letzte nicht abgebrochene Gebietswahl (laufend oder fertig) oder None."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM drafts WHERE guild_id = ? AND status != 'cancelled' "
                                 "ORDER BY id DESC", (guild_id,)).fetchone()
        return dict(row) if row else None


def due_drafts_sync(now: float) -> List[dict]:
    """Geplante Gebietswahlen, deren Startzeit erreicht ist."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM drafts WHERE status = 'scheduled' "
                                                    "AND begin_at <= ?", (now,))]


def qoda_reminders_due_sync(now: float) -> List[dict]:
    """Gebietswahlen, deren Qoda-Frage noch offen ist und deren Erinnerungszeitpunkt erreicht ist."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM drafts WHERE status = 'qoda' "
                                                    "AND qoda_remind_at <= ?", (now,))]


def running_drafts_sync() -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM drafts WHERE status = 'running'")]


def season_ping_due_sync() -> List[dict]:
    """X6/F16: Drafts, die noch laufen (Qoda-Phase, Wahl, Pause) und deren Season-Start-Ping noch fehlt."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM drafts WHERE status IN ('qoda', 'running', 'paused') AND season_pinged = 0")]


season_ping_due = _async(season_ping_due_sync)


def undo_window_start(now: float) -> float:
    """4.2 W1 [N]: nächster Zeitpunkt 06:00 oder 18:00 UTC, der mindestens 2 h entfernt ist."""
    import datetime as _dt
    base = _dt.datetime.fromtimestamp(now, _dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    for days in range(0, 3):
        for hour in (6, 18):
            cand = (base.replace(hour=hour) + _dt.timedelta(days=days)).timestamp()
            if cand - now >= 2 * 3600:
                return cand
    return now + 2 * 3600


def qoda_deadline_due_sync(now: float) -> List[dict]:
    """4.2 U6.1: Qoda-Frage ohne Antwort nach Ablauf der Frist (eine Zugzeit ab der Frage, Pausen zählen nicht)."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM drafts WHERE status = 'qoda' AND qoda_force_at IS NOT NULL AND qoda_force_at <= ? AND "
            "(a_choice = 'pending' OR b_choice = 'pending') ORDER BY id", (now,))]


def qoda_start_due_sync(now: float) -> List[dict]:
    """4.2 W1: Rücknahme-Fenster nach einem Fristablauf-Pass vorbei - die Gebietswahl beginnt."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM drafts WHERE status = 'qoda' AND qoda_start_at IS NOT NULL AND qoda_start_at <= ? "
            "AND a_choice != 'pending' AND b_choice != 'pending' ORDER BY id", (now,))]


def pending_restart_drafts_sync() -> List[dict]:
    """Drafts mit gestarteter oder mittendrin abgebrochener (restart_handled=2) Senats-Neustart-Abstimmung."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM drafts WHERE (restart_vote_id IS NOT NULL AND restart_handled IN (0, 2)) OR "
            "(restart_vote_id IS NULL AND restart_handled = 2 AND restart_new_draft_id IS NULL) ORDER BY id")]


def create_restarted_draft_sync(old_draft_id: int, guild_id: int, season: str, start_date: str,
                                slots: List[Tuple[int, str, int]], qoda_a: Optional[str] = None,
                                qoda_b: Optional[str] = None,
                                initial_ranking: Optional[List[dict]] = None,
                                ranking_id: Optional[int] = None, status: str = "launching",
                                begin_at: Optional[float] = None) -> Optional[int]:
    """Legt den neu gestarteten Draft ('launching') atomar an und schließt restart_handled (2 -> 1) +
    restart_new_draft_id auf dem alten Draft in einer SQLite-Transaktion (schließt Crash-Fenster 2c).
    W9 [N]: status='scheduled' ohne Plätze (begin_at) - der Neustart wartet auf die Karte „Change Qoda“, die Plätze
    füllt dann der normale Start aus dem Ranking-Datensatz."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = conn.execute(
            "SELECT restart_handled, restart_new_draft_id FROM drafts WHERE id = ?", (old_draft_id,)
        ).fetchone()
        if old is None or old[0] != 2 or old[1] is not None:
            conn.rollback()
            return None
        id_map = dict(conn.execute("SELECT tag, stfc_id FROM alliance_identities"))
        init_list = initial_ranking if initial_ranking is not None else [
            {"rank": r, "tag": tag, "stfc_id": id_map.get(tag)} for r, tag, _c in slots
        ]
        cur = conn.execute(
            "INSERT INTO drafts (guild_id, season, status, start_date, qoda_a, qoda_b, a_choice, b_choice, "
            "created_at, begin_at, initial_ranking, ranking_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, season, status, start_date, qoda_a, qoda_b, "pending" if qoda_a else "none",
             "pending" if qoda_b else "none", time.time(), begin_at, json.dumps(init_list), ranking_id),
        )
        new_did = cur.lastrowid
        conn.executemany("INSERT INTO draft_slots (draft_id, rank, tag, count) VALUES (?, ?, ?, ?)",
                         [(new_did, r, t, c) for r, t, c in slots])
        _copy_values_in(conn, new_did)
        upd = conn.execute(
            "UPDATE drafts SET restart_handled = 1, restart_new_draft_id = ? "
            "WHERE id = ? AND restart_handled = 2 AND restart_new_draft_id IS NULL",
            (new_did, old_draft_id),
        )
        if upd.rowcount != 1:
            conn.rollback()
            return None
        return new_did


def update_draft_sync(draft_id: int, only_if: Optional[dict] = None, **fields) -> bool:
    """only_if: Spalte -> erwarteter Wert; nur dann ändern (zwei gleichzeitige Klicks entscheiden nicht beide)."""
    only_if = only_if or {}
    if set(fields) - DRAFT_FIELDS or set(only_if) - DRAFT_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE drafts SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?"
                           + "".join(f" AND {k} IS ?" for k in only_if), (*fields.values(), draft_id, *only_if.values()))
        if cur.rowcount == 1 and fields.get("status") == "cancelled":
            # R18-9 (Nachprüfung 18): Start-Entscheidungen gelten nur für den Draft, in dem sie fielen - ein neuer
            # Start auf demselben Ranking-Datensatz (auch Vorschau und W9-Neustart) prüft neu
            conn.execute("UPDATE rankings SET start_keep = '[]', start_missing = '{}', start_unreach_at = NULL "
                         "WHERE id = (SELECT ranking_id FROM drafts WHERE id = ?)", (draft_id,))
        if cur.rowcount == 1 and set(fields) & DRAFT_REV_FIELDS:
            rev = _bump(conn, draft_id)
            if "status" in fields:
                _event(conn, draft_id, f"draft:{fields['status']}", None, rev)
            else:                                       # Review R10 M5: Qoda-Antwort/-Halter bricht die Undo-Kette
                _event(conn, draft_id, "draft:qoda", None, rev)
        return cur.rowcount == 1


def _bump(conn, draft_id: int, *ranks: int) -> int:
    """Stufe 2: Brett-Revision des Drafts (und die Revision der genannten Plätze) in derselben Transaktion erhöhen.
    Rückgabe: neue Brett-Revision."""
    conn.execute("UPDATE drafts SET revision = revision + 1 WHERE id = ?", (draft_id,))
    for rank in ranks:
        conn.execute("UPDATE draft_slots SET revision = revision + 1 WHERE draft_id = ? AND rank = ?", (draft_id, rank))
    row = conn.execute("SELECT revision FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    return row[0] if row else 0


def _event(conn, draft_id: int, kind: str, slot: Optional[int], revision: int, feasible: Optional[bool] = None):
    """Stufe 2: Ereignisprotokoll (Undo-Kette, Verursacher). feasible dreiwertig: 1 / 0 / NULL = unbekannt."""
    seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM draft_events WHERE draft_id = ?", (draft_id,)).fetchone()[0]
    conn.execute("INSERT INTO draft_events (draft_id, seq, kind, slot, revision, feasible, created_at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (draft_id, seq, kind, slot, revision, None if feasible is None else int(bool(feasible)), time.time()))


def draft_events_sync(draft_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM draft_events WHERE draft_id = ? ORDER BY seq",
                                                    (draft_id,))]


def last_event_seq_sync(draft_id: int) -> int:
    with _conn() as conn:
        return conn.execute("SELECT COALESCE(MAX(seq), 0) FROM draft_events WHERE draft_id = ?", (draft_id,)).fetchone()[0]


def set_event_feasible_sync(draft_id: int, seq: int, feasible: Optional[bool]) -> bool:
    """2.7: Ergebnis der Neuberechnung „bekommen alle noch ihre volle Zahl?“ am Ereignis seq ablegen."""
    with _conn() as conn:
        return conn.execute("UPDATE draft_events SET feasible = ? WHERE draft_id = ? AND seq = ?",
                            (None if feasible is None else int(bool(feasible)), draft_id, seq)).rowcount == 1


def draft_revision_sync(draft_id: int) -> Tuple[int, Dict[int, int]]:
    """(Brett-Revision, {rank: Platz-Revision}) - für Karten, die beim Klick prüfen, ob sich der Stand geändert hat."""
    with _conn() as conn:
        row = conn.execute("SELECT revision FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        slots = dict(conn.execute("SELECT rank, revision FROM draft_slots WHERE draft_id = ?", (draft_id,)))
        return (row[0] if row else 0), slots


def _rev(conn, draft_id: int) -> int:
    """Aktuelle Brett-Revision ohne Erhöhung: Pause/Resume ändern das Brett nicht (Review R10, Z24) - sie stehen nur
    im Ereignisprotokoll; Karten mit gespeicherter Revision (Hilfe, W12) bleiben über eine Pause gültig."""
    row = conn.execute("SELECT revision FROM drafts WHERE id = ?", (draft_id,)).fetchone()
    return row[0] if row else 0


def _reasons(row) -> List[str]:
    """Pausengründe eines Drafts; ein alter pausierter Draft ohne Gründe gilt als manuell pausiert."""
    try:
        reasons = [r for r in json.loads(row["pause_reasons"] or "[]") if isinstance(r, str)]
    except (TypeError, ValueError):
        reasons = []
    return reasons or (["manual"] if row["status"] == "paused" else [])


def pause_draft_sync(draft_id: int, reason: str, now: Optional[float] = None) -> Optional[str]:
    """Stufe 2: Pausengrund hinzufügen. Aus qoda/running wird 'paused' (paused_from merkt den Status; Frist und
    Erinnerung des Zugs bzw. die Qoda-Erinnerung frieren als Restzeit ein). Rückgabe: 'paused' (neu pausiert),
    'added' (weiterer Grund), 'already' (Grund war schon da) oder None (Draft nicht pausierbar)."""
    now = time.time() if now is None else now
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _row(conn).execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if row is None:
            return None
        if row["status"] == "paused":
            reasons = _reasons(row)
            if reason in reasons:
                return "already"
            conn.execute("UPDATE drafts SET pause_reasons = ? WHERE id = ?", (json.dumps(reasons + [reason]), draft_id))
            _event(conn, draft_id, f"pause:{reason}", None, _rev(conn, draft_id))
            return "added"
        if row["status"] not in ("qoda", "running"):
            return None
        left = remind = None
        if row["status"] == "running":
            slot = _row(conn).execute("SELECT deadline, remind_at FROM draft_slots WHERE draft_id = ? AND "
                                      "status = 'active' LIMIT 1", (draft_id,)).fetchone()
            if slot is not None:
                left = max(0.0, slot["deadline"] - now) if slot["deadline"] else None
                remind = max(0.0, slot["remind_at"] - now) if slot["remind_at"] else None
        else:
            remind = max(0.0, row["qoda_remind_at"] - now) if row["qoda_remind_at"] else None
        force = max(0.0, row["qoda_force_at"] - now) if row["status"] == "qoda" and row["qoda_force_at"] else None
        conn.execute("UPDATE drafts SET status = 'paused', paused_from = ?, pause_reasons = ?, paused_left = ?, "
                     "paused_remind = ?, qoda_remind_at = NULL, paused_force = ? WHERE id = ?",
                     (row["status"], json.dumps([reason]), left, remind, force, draft_id))
        conn.execute("UPDATE reminders SET paused_at = ? WHERE draft_id = ? AND status = 'open' AND paused_at IS NULL",
                     (now, draft_id))                   # 5.4: Draft-Pausen frieren nur Draft-Erinnerungen ein
        conn.execute("UPDATE draft_merge_choices SET paused_left = MAX(0, deadline - ?) WHERE draft_id = ? AND "
                     "status = 'pending' AND paused_left IS NULL", (now, draft_id))   # 4.3: Fusionskarte friert ein
        _event(conn, draft_id, f"pause:{reason}", None, _rev(conn, draft_id))
        return "paused"


MIN_RESUME_LEFT = 3600.0      # R18-6 [N]: lief die Frist bei der Pause noch, danach mindestens 1 h


def resume_left(left: float) -> float:
    """Restzeit nach dem Fortsetzen: war die Frist bei der Pause schon vorbei (0, Z54), bleibt es dabei; sonst
    mindestens MIN_RESUME_LEFT."""
    left = float(left or 0)
    return left if left <= 0 else max(left, MIN_RESUME_LEFT)


def unpause_draft_sync(draft_id: int, reasons: Optional[List[str]] = None,
                       now: Optional[float] = None) -> Optional[dict]:
    """Stufe 2: Pausengründe entfernen (None = alle). Erst bei leerer Menge geht es zurück nach paused_from (Frist und
    Erinnerung laufen mit der gespeicherten Restzeit weiter). Rückgabe None (nicht pausiert) oder
    {"resumed": bool, "to": Status, "left": verbleibende Gründe, "changed": bool}."""
    now = time.time() if now is None else now
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _row(conn).execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if row is None or row["status"] != "paused":
            return None
        have = _reasons(row)
        left = [] if reasons is None else [r for r in have if r not in reasons]
        if left == have:
            return {"resumed": False, "to": "paused", "left": have, "changed": False}
        if left:
            conn.execute("UPDATE drafts SET pause_reasons = ? WHERE id = ?", (json.dumps(left), draft_id))
            _event(conn, draft_id, "unpause", None, _rev(conn, draft_id))
            return {"resumed": False, "to": "paused", "left": left, "changed": True}
        target = row["paused_from"] if row["paused_from"] in ("qoda", "running") else "running"
        if target == "running":
            slot = conn.execute("SELECT rank FROM draft_slots WHERE draft_id = ? AND status = 'active' LIMIT 1",
                                (draft_id,)).fetchone()
            if slot is not None and row["paused_left"] is not None:
                conn.execute("UPDATE draft_slots SET deadline = ? WHERE draft_id = ? AND rank = ?",
                             (now + resume_left(row["paused_left"]), draft_id, slot[0]))
            if slot is not None and row["paused_remind"] is not None:     # Erinnerung läuft weiter, wo sie stand
                conn.execute("UPDATE draft_slots SET remind_at = ? WHERE draft_id = ? AND rank = ?",
                             (now + row["paused_remind"], draft_id, slot[0]))
            qoda_remind = None
            force_at = row["qoda_force_at"]
        else:
            qoda_remind = None if row["paused_remind"] is None else now + row["paused_remind"]
            force_at = row["qoda_force_at"] if row["paused_force"] is None else now + resume_left(row["paused_force"])
            if row["qoda_start_at"] is not None and row["qoda_start_at"] <= now:
                # 4.2 W1/X2: der Zeitpunkt bleibt, solange er in der Zukunft liegt, sonst neu (2-h-Regel)
                conn.execute("UPDATE drafts SET qoda_start_at = ? WHERE id = ?", (undo_window_start(now), draft_id))
        conn.execute("UPDATE drafts SET status = ?, paused_from = NULL, pause_reasons = '[]', paused_left = NULL, "
                     "paused_remind = NULL, qoda_remind_at = ?, paused_force = NULL, qoda_force_at = ? WHERE id = ?",
                     (target, qoda_remind, force_at, draft_id))
        conn.execute("UPDATE reminders SET start_at = start_at + (? - paused_at), deadline = deadline + (? - paused_at), "
                     "next_at = next_at + (? - paused_at), paused_at = NULL WHERE draft_id = ? AND paused_at IS NOT NULL",
                     (now, now, now, draft_id))         # 5.4: alles um die Pausendauer verschieben
        conn.execute("UPDATE draft_merge_choices SET deadline = ? + paused_left, paused_left = NULL WHERE draft_id = ? "
                     "AND paused_left IS NOT NULL", (now, draft_id))
        _event(conn, draft_id, f"draft:{target}", None, _rev(conn, draft_id))
        return {"resumed": True, "to": target, "left": [], "changed": True}


def pause_reasons_sync(draft_id: int) -> List[str]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT status, pause_reasons FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        return _reasons(row) if row else []


AMEND_FIELDS = {"agreed", "status", "message_id", "closed_at"}


def create_amend_sync(draft_id: int, new: Dict[str, List[str]], affected: List[str], diff: List[str],
                      created_by: int) -> int:
    """Änderung während der Wahl (To-do 31): neue Gebiete je Kürzel (nur geänderte Allianzen), wer zustimmen muss,
    die Änderungen als Text (nach der Übernahme nicht mehr aus den Plätzen ablesbar)."""
    with _conn() as conn:
        return conn.execute("INSERT INTO draft_amends (draft_id, new, affected, diff, created_by, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (draft_id, json.dumps(new), json.dumps(affected),
                                                          json.dumps(diff), created_by, time.time())).lastrowid


def get_amend_sync(amend_id: int) -> Optional[dict]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM draft_amends WHERE id = ?", (amend_id,)).fetchone()
        return dict(row) if row else None


def pending_amends_sync(draft_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM draft_amends WHERE draft_id = ? AND status = 'pending' ORDER BY id", (draft_id,))]


def update_amend_sync(amend_id: int, only_if: Optional[dict] = None, **fields) -> bool:
    only_if = only_if or {}
    if set(fields) - AMEND_FIELDS or set(only_if) - AMEND_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE draft_amends SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?"
                           + "".join(f" AND {k} = ?" for k in only_if), (*fields.values(), amend_id, *only_if.values()))
        return cur.rowcount == 1


def apply_amend_sync(amend_id: int, draft_id: int, agreed: Dict[str, int],
                     slot_picks: Dict[int, List[str]]) -> bool:
    """Zustimmungen speichern, Änderung auf 'applied' setzen und alle betroffenen Plätze in einer SQLite-Transaktion
    aktualisieren. Nur wenn die Änderung noch 'pending' ist und alle betroffenen Plätze noch 'done' sind."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE draft_amends SET agreed = ?, status = 'applied', closed_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (json.dumps(agreed), time.time(), amend_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            return False
        for rank, picks in slot_picks.items():
            scur = conn.execute(
                "UPDATE draft_slots SET picks = ? WHERE draft_id = ? AND rank = ? AND status = 'done'",
                (json.dumps(picks), draft_id, rank),
            )
            if scur.rowcount != 1:
                conn.rollback()
                return False
        if slot_picks:
            rev = _bump(conn, draft_id, *slot_picks)
            for rank in slot_picks:
                _event(conn, draft_id, "slot:amend", rank, rev)
        return True


def draft_slots_sync(draft_id: int) -> List[dict]:
    """Plätze in der Reihenfolge des wirksamen Rangs (Paket 4: `position`, leer = rank). `rank` ist die feste Zeile
    (Knöpfe, Karten, update_slot), `position` bestimmt Reihenfolge, Anzeige und Gebietszahl."""
    with _conn() as conn:
        rows = [dict(r) for r in _row(conn).execute(
            "SELECT * FROM draft_slots WHERE draft_id = ? ORDER BY COALESCE(position, rank), rank", (draft_id,))]
    for row in rows:
        row["position"] = row.get("position") or row["rank"]
    return rows


def shift_up_sync(draft_id: int, gone_rank: int, counts: Optional[Dict[int, int]] = None) -> List[int]:
    """Paket 4 (4.1/4.3): Platz `gone_rank` entfällt - alle Plätze dahinter rücken eine Position auf. counts: neue
    Gebietszahl je Position (nur für Plätze, die noch nicht gewählt haben; wer gewählt hat, behält seine Zahl).
    Rückgabe: feste Zeilen (rank), deren Zahl sich geändert hat."""
    changed: List[int] = []
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        gone = conn.execute("SELECT COALESCE(position, rank) FROM draft_slots WHERE draft_id = ? AND rank = ?",
                            (draft_id, gone_rank)).fetchone()
        if gone is None:
            return changed
        moved = []
        for rank, pos, status, count in conn.execute(
                "SELECT rank, COALESCE(position, rank), status, count FROM draft_slots WHERE draft_id = ? AND rank != ? "
                "AND COALESCE(position, rank) > ? AND status NOT IN ('dissolved', 'merged', 'excluded')",
                (draft_id, gone_rank, gone[0])).fetchall():
            new_count = count
            if counts is not None and status in ("waiting", "active") and pos - 1 in counts:
                new_count = counts[pos - 1]
            conn.execute("UPDATE draft_slots SET position = ?, count = ? WHERE draft_id = ? AND rank = ?",
                         (pos - 1, new_count, draft_id, rank))
            moved.append(rank)
            if new_count != count:
                changed.append(rank)
        rev = _bump(conn, draft_id, *moved)
        _event(conn, draft_id, "slot:shift", gone_rank, rev)
    return changed


def update_slot_sync(draft_id: int, rank: int, only_if: Optional[dict] = None, **fields) -> bool:
    """only_if: Spalte -> erwarteter Wert; nur dann ändern (verhindert doppelte Zug-Aktivierung)."""
    only_if = only_if or {}
    if set(fields) - SLOT_FIELDS or set(only_if) - SLOT_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE draft_slots SET {', '.join(f'{k} = ?' for k in fields)} WHERE draft_id = ? AND rank = ?"
                           + "".join(f" AND {k} = ?" for k in only_if),
                           (*fields.values(), draft_id, rank, *only_if.values()))
        if cur.rowcount == 1 and set(fields) & SLOT_REV_FIELDS:
            rev = _bump(conn, draft_id, rank)
            if "status" in fields or "picks" in fields:
                _event(conn, draft_id, f"slot:{fields['status']}" if "status" in fields else "slot:picks", rank, rev)
        return cur.rowcount == 1


def shift_down_sync(draft_id: int, back_rank: int, position: int, status: str, picks: str,
                    counts: Optional[Dict[int, int]] = None) -> List[int]:
    """Paket 4: Umkehr von shift_up (/draft restore) - der Platz kommt auf `position` zurück, alle ab dort rücken eine
    Position ab (neue Zahl nur für die, die noch nicht gewählt haben). -> feste Zeilen mit geänderter Zahl."""
    changed: List[int] = []
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        moved = []
        for rank, pos, st, count in conn.execute(
                "SELECT rank, COALESCE(position, rank), status, count FROM draft_slots WHERE draft_id = ? AND rank != ? "
                "AND COALESCE(position, rank) >= ? AND status NOT IN ('dissolved', 'merged', 'excluded')",
                (draft_id, back_rank, position)).fetchall():
            new_count = count
            if counts is not None and st in ("waiting", "active") and pos + 1 in counts:
                new_count = counts[pos + 1]
            conn.execute("UPDATE draft_slots SET position = ?, count = ? WHERE draft_id = ? AND rank = ?",
                         (pos + 1, new_count, draft_id, rank))
            moved.append(rank)
            if new_count != count:
                changed.append(rank)
        conn.execute("UPDATE draft_slots SET position = ?, status = ?, picks = ? WHERE draft_id = ? AND rank = ?",
                     (position, status, picks, draft_id, back_rank))
        rev = _bump(conn, draft_id, back_rank, *moved)
        _event(conn, draft_id, "slot:unshift", back_rank, rev)
    return changed


def shift_since_sync(draft_id: int, since: float) -> bool:
    """Paket 4: hat sich die Rangfolge (Wegfall/Rücknahme) seit `since` geändert? (Amend erneut prüfen)"""
    with _conn() as conn:
        return conn.execute("SELECT 1 FROM draft_events WHERE draft_id = ? AND kind IN ('slot:shift', 'slot:unshift') "
                            "AND created_at > ? LIMIT 1", (draft_id, since)).fetchone() is not None


def swap_slots_sync(draft_id: int, rank_a: int, rank_b: int):
    """Positionen zweier Plätze tauschen (Regel 4.4) - die Anzahl bleibt an der Position, die Zeilen (Allianz,
    Versäumnisse, Knöpfe) bleiben fest (Paket 4: Knöpfe zeigen auf die Zeile, nicht auf die Position)."""
    with _conn() as conn:
        rows = {r["rank"]: dict(r) for r in _row(conn).execute(
            "SELECT rank, COALESCE(position, rank) AS pos, count FROM draft_slots WHERE draft_id = ? AND rank IN (?, ?)",
            (draft_id, rank_a, rank_b))}
        for mine, other in ((rank_a, rank_b), (rank_b, rank_a)):
            conn.execute("UPDATE draft_slots SET position = ?, count = ? WHERE draft_id = ? AND rank = ?",
                         (rows[other]["pos"], rows[other]["count"], draft_id, mine))
        rev = _bump(conn, draft_id, rank_a, rank_b)
        _event(conn, draft_id, "slot:swap", rank_a, rev)


def save_draft_snapshot_sync(draft_id: int,
                             entries: List[Tuple[int, str, Optional[int], Optional[int], List[int]]]) -> int:
    """Speichert je initial_rank die stfc.pro-Allianz-ID, Admiral-Spieler-ID und Mitglieder-IDs in der Bot-DB
    (nicht im Sheet) und ergänzt fehlende stfc_ids in drafts.initial_ranking.
    Upsert je Rang (auch zum Nachholen): vorhandene Zeilen behalten Kürzel, Alarme und Sicherungen (prev_picks);
    leere Werte überschreiben nie vorhandene, die Mitgliederliste wird nur durch eine nicht leere ersetzt.
    Rückgabe: Zahl der Ränge, die danach vollständig sind (stfc.pro-ID + Mitgliederliste)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        by_rank_id: Dict[int, Optional[int]] = {}
        for init_rank, tag, stfc_id, admiral_pid, members in entries:
            conn.execute(
                "INSERT INTO draft_slot_identities (draft_id, initial_rank, tag, stfc_id, admiral_player_id) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(draft_id, initial_rank) DO UPDATE SET "
                "stfc_id = COALESCE(excluded.stfc_id, stfc_id), "
                "admiral_player_id = COALESCE(excluded.admiral_player_id, admiral_player_id)",
                (draft_id, init_rank, tag, stfc_id, admiral_pid),
            )
            if members:
                conn.execute("DELETE FROM draft_slot_members WHERE draft_id = ? AND initial_rank = ?",
                             (draft_id, init_rank))
                conn.executemany(
                    "INSERT OR IGNORE INTO draft_slot_members (draft_id, initial_rank, player_id) VALUES (?, ?, ?)",
                    [(draft_id, init_rank, int(pid)) for pid in members],
                )
            if stfc_id is not None:
                by_rank_id[init_rank] = stfc_id
        row = conn.execute("SELECT initial_ranking FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if row and row[0]:
            init_list = json.loads(row[0])
            changed = False
            for item in init_list:
                sid = by_rank_id.get(item.get("rank"))
                if sid is not None and item.get("stfc_id") != sid:
                    item["stfc_id"] = sid
                    changed = True
            if changed:
                conn.execute("UPDATE drafts SET initial_ranking = ? WHERE id = ?",
                             (json.dumps(init_list), draft_id))
        return conn.execute(
            "SELECT COUNT(*) FROM draft_slot_identities i WHERE i.draft_id = ? AND i.stfc_id IS NOT NULL AND EXISTS "
            "(SELECT 1 FROM draft_slot_members m WHERE m.draft_id = i.draft_id AND m.initial_rank = i.initial_rank)",
            (draft_id,)).fetchone()[0]


def snapshot_complete(entry: dict) -> bool:
    """Ein Snapshot-Rang ist vollständig, wenn stfc.pro-ID und Mitgliederliste da sind."""
    return entry.get("stfc_id") is not None and bool(entry.get("members"))


def draft_snapshot_sync(draft_id: int) -> Dict[int, dict]:
    """Liest den Start-Snapshot eines Drafts: {initial_rank: {..., 'members': [player_id, ...]}}."""
    with _conn() as conn:
        out = {r["initial_rank"]: dict(r, members=[]) for r in _row(conn).execute(
            "SELECT * FROM draft_slot_identities WHERE draft_id = ? ORDER BY initial_rank", (draft_id,))}
        for init_rank, pid in conn.execute(
            "SELECT initial_rank, player_id FROM draft_slot_members WHERE draft_id = ? "
            "ORDER BY initial_rank, player_id", (draft_id,)
        ):
            if init_rank in out:
                out[init_rank]["members"].append(pid)
        return out


def update_slot_identity_sync(draft_id: int, initial_rank: int, **fields) -> bool:
    bad = set(fields) - SLOT_ID_FIELDS
    if bad:
        raise ValueError(bad)
    if not fields:
        return False
    with _conn() as conn:
        cur = conn.execute(
            f"UPDATE draft_slot_identities SET {', '.join(f'{k} = ?' for k in fields)} "
            "WHERE draft_id = ? AND initial_rank = ?",
            (*fields.values(), draft_id, initial_rank),
        )
        return cur.rowcount == 1


def create_merge_choice_sync(draft_id: int, keep_rank: int, drop_rank: int,
                             keep_tag: str, drop_tag: str, deadline: float) -> Optional[int]:
    """Legt eine 24-h-Fusions-Auswahlkarte atomar an (idempotent: None falls für dieses Paar schon 'pending')."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM draft_merge_choices WHERE draft_id = ? AND keep_rank = ? AND drop_rank = ? AND status = 'pending'",
            (draft_id, keep_rank, drop_rank),
        ).fetchone():
            return None
        return conn.execute(
            "INSERT INTO draft_merge_choices (draft_id, keep_rank, drop_rank, keep_tag, drop_tag, deadline) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (draft_id, keep_rank, drop_rank, keep_tag, drop_tag, deadline),
        ).lastrowid


def get_merge_choice_sync(choice_id: int) -> Optional[dict]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM draft_merge_choices WHERE id = ?", (choice_id,)).fetchone()
        return dict(row) if row else None


def pending_merge_choices_sync(draft_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM draft_merge_choices WHERE draft_id = ? AND status = 'pending' ORDER BY id", (draft_id,))]


def due_merge_choices_sync(now: float) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM draft_merge_choices WHERE status = 'pending' AND paused_left IS NULL AND deadline <= ? "
            "ORDER BY id", (now,))]


def update_merge_choice_sync(choice_id: int, only_if: Optional[dict] = None, **fields) -> bool:
    only_if = only_if or {}
    if set(fields) - MERGE_CHOICE_FIELDS or set(only_if) - MERGE_CHOICE_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(
            f"UPDATE draft_merge_choices SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?"
            + "".join(f" AND {k} = ?" for k in only_if),
            (*fields.values(), choice_id, *only_if.values()),
        )
        return cur.rowcount == 1


upsert_alliance_identities = _async(upsert_alliance_identities_sync)
alliance_id_map = _async(alliance_id_map_sync)
applied_tags = _async(applied_tags_sync)
all_alliance_identities = _async(all_alliance_identities_sync)
current_tag_for = _async(current_tag_for_sync)
update_alliance_identity = _async(update_alliance_identity_sync)
upsert_pending_admiral_link = _async(upsert_pending_admiral_link_sync)
pending_admiral_links = _async(pending_admiral_links_sync)
touch_pending_admiral_ping = _async(touch_pending_admiral_ping_sync)
delete_pending_admiral_link = _async(delete_pending_admiral_link_sync)
add_roe_pending = _async(add_roe_pending_sync)
get_roe_pending = _async(get_roe_pending_sync)
pending_roe_tags = _async(pending_roe_tags_sync)
pending_roe_rows = _async(pending_roe_rows_sync)
update_roe_pending = _async(update_roe_pending_sync)
delete_roe_pending = _async(delete_roe_pending_sync)
get_alliance_identity = _async(get_alliance_identity_sync)
sync_identity_applied = _async(sync_identity_applied_sync)
tag_history = _async(tag_history_sync)
rename_alliance = _async(rename_alliance_sync)
create_draft = _async(create_draft_sync)
get_draft = _async(get_draft_sync)
current_draft = _async(current_draft_sync)
latest_draft = _async(latest_draft_sync)
running_drafts = _async(running_drafts_sync)
last_event_seq = _async(last_event_seq_sync)
set_event_feasible = _async(set_event_feasible_sync)
pending_restart_drafts = _async(pending_restart_drafts_sync)
create_restarted_draft = _async(create_restarted_draft_sync)
due_drafts = _async(due_drafts_sync)
qoda_reminders_due = _async(qoda_reminders_due_sync)
update_draft = _async(update_draft_sync)
draft_slots = _async(draft_slots_sync)
create_amend = _async(create_amend_sync)
get_amend = _async(get_amend_sync)
pending_amends = _async(pending_amends_sync)
update_amend = _async(update_amend_sync)
apply_amend = _async(apply_amend_sync)
update_slot = _async(update_slot_sync)
swap_slots = _async(swap_slots_sync)
shift_up = _async(shift_up_sync)
shift_down = _async(shift_down_sync)
shift_since = _async(shift_since_sync)
qoda_deadline_due = _async(qoda_deadline_due_sync)
qoda_start_due = _async(qoda_start_due_sync)
save_draft_snapshot = _async(save_draft_snapshot_sync)
draft_snapshot = _async(draft_snapshot_sync)
update_slot_identity = _async(update_slot_identity_sync)
create_merge_choice = _async(create_merge_choice_sync)
get_merge_choice = _async(get_merge_choice_sync)
pending_merge_choices = _async(pending_merge_choices_sync)
due_merge_choices = _async(due_merge_choices_sync)
update_merge_choice = _async(update_merge_choice_sync)
draft_events = _async(draft_events_sync)
draft_revision = _async(draft_revision_sync)
pause_draft = _async(pause_draft_sync)
unpause_draft = _async(unpause_draft_sync)
pause_reasons = _async(pause_reasons_sync)


# ----------------- Kartenregister (Stufe 2): offene Admin-Karten -----------------
CARD_FIELDS = {"channel_id", "message_id", "revision", "data", "draft_id"}     # draft_id: Review R16 L3


def open_card_in(conn, guild_id: int, draft_id: Optional[int], kind: str, ref: str = "", revision: int = 0,
                 data: Optional[dict] = None) -> int:
    """Karte im Register anlegen - mit der Verbindung des Vorgangs, damit Zustand und Karte zusammen entstehen.
    Die Nachricht wird danach gepostet (set_card_message); recover postet Karten ohne message_id nach."""
    return conn.execute("INSERT INTO admin_cards (guild_id, draft_id, kind, ref, revision, data, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (guild_id, draft_id, kind, ref, revision,
                                                          json.dumps(data or {}), time.time())).lastrowid


def open_card_sync(guild_id: int, draft_id: Optional[int], kind: str, ref: str = "", revision: int = 0,
                   data: Optional[dict] = None) -> int:
    with _conn() as conn:
        return open_card_in(conn, guild_id, draft_id, kind, ref, revision, data)


def get_card_sync(card_id: int) -> Optional[dict]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM admin_cards WHERE id = ?", (card_id,)).fetchone()
        return dict(row) if row else None


def update_card_sync(card_id: int, only_open: bool = True, **fields) -> bool:
    if set(fields) - CARD_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE admin_cards SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?"
                           + (" AND status = 'open'" if only_open else ""), (*fields.values(), card_id))
        return cur.rowcount == 1


def close_card_sync(card_id: int, reason: str, status: str = "closed") -> bool:
    """Erste Aktion schließt die Karte (nur wenn sie noch offen ist - zwei Klicks entscheiden nicht beide)."""
    with _conn() as conn:
        return conn.execute("UPDATE admin_cards SET status = ?, closed_at = ?, closed_reason = ? "
                            "WHERE id = ? AND status = 'open'", (status, time.time(), reason, card_id)).rowcount == 1


def hold_for_card_sync(draft_id: int, guild_id: int, kind: str, data: Optional[dict] = None) -> Optional[int]:
    """Review R10 (Rahmen Kartenregister): geplanten Draft anhalten (begin_at leer) und die Admin-Karte in derselben
    Transaktion anlegen. Rückgabe: Karten-ID (neu oder schon offen) oder None (Draft nicht mehr geplant)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("UPDATE drafts SET begin_at = NULL WHERE id = ? AND status = 'scheduled'",
                        (draft_id,)).rowcount != 1:
            return None
        row = conn.execute("SELECT id FROM admin_cards WHERE draft_id = ? AND kind = ? AND status = 'open' "
                           "ORDER BY id LIMIT 1", (draft_id, kind)).fetchone()
        return row[0] if row else open_card_in(conn, guild_id, draft_id, kind, data=data)


def release_hold_sync(draft_id: int, kind: str, reason: str, begin_at: float,
                      wait_until: Optional[float]) -> Optional[List[int]]:
    """Review R14 M4 (Sonnet): angehaltenen Draft fortsetzen und seine offenen Karten `kind` schließen - in einer
    Transaktion (kein Fenster für hold_for_card dazwischen). Nur, wenn der Draft noch angehalten ist (begin_at leer).
    Rückgabe: IDs der geschlossenen Karten; None = nichts geändert (Review R15 L4: [] = Start gesetzt, keine Karte)."""
    now = time.time()
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("UPDATE drafts SET begin_at = ?, wait_until = COALESCE(?, wait_until) WHERE id = ? "
                        "AND status = 'scheduled' AND begin_at IS NULL", (begin_at, wait_until, draft_id)).rowcount != 1:
            return None
        ids = [r[0] for r in conn.execute("SELECT id FROM admin_cards WHERE draft_id = ? AND kind = ? AND "
                                          "status = 'open'", (draft_id, kind))]
        conn.executemany("UPDATE admin_cards SET status = 'closed', closed_at = ?, closed_reason = ? WHERE id = ?",
                         [(now, reason, i) for i in ids])
        return ids


def card_closed_with_sync(draft_id: int, kind: str, reason: str) -> bool:
    with _conn() as conn:
        return conn.execute("SELECT 1 FROM admin_cards WHERE draft_id = ? AND kind = ? AND status = 'closed' "
                            "AND closed_reason = ? LIMIT 1", (draft_id, kind, reason)).fetchone() is not None


def orphaned_hold_sync(guild_id: int, older_than: float) -> Optional[dict]:
    """Review R13 M1 (Sonnet): geplanter Draft ohne Startzeit und ohne offene Karte (Bot zwischen Karten-Klick und
    Start abgebrochen) - die letzte Karte wurde vor `older_than` geschlossen. Sonst None."""
    with _conn() as conn:
        row = _row(conn).execute(
            "SELECT d.* FROM drafts d WHERE d.guild_id = ? AND d.status = 'scheduled' AND d.begin_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM admin_cards c WHERE c.draft_id = d.id AND c.status = 'open') "
            "AND COALESCE((SELECT MAX(closed_at) FROM admin_cards c WHERE c.draft_id = d.id), 0) < ? "
            "ORDER BY d.id LIMIT 1", (guild_id, older_than)).fetchone()
        return dict(row) if row else None


def queue_announcement_sync(guild_id: int, draft_id: int, kind: str, data: dict, next_at: float) -> int:
    """Z50 [N]: öffentliche Ankündigung (Wahl, Qoda-Antwort), deren Posten scheiterte - später erneut versuchen."""
    with _conn() as conn:
        return conn.execute("INSERT INTO draft_outbox (guild_id, draft_id, kind, data, next_at, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (guild_id, draft_id, kind, json.dumps(data), next_at,
                                                          time.time())).lastrowid


def due_announcements_sync(guild_id: int, now: float) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM draft_outbox WHERE guild_id = ? AND next_at <= ? ORDER BY id", (guild_id, now))]


def announcement_failed_sync(outbox_id: int, tries: int, next_at: float):
    with _conn() as conn:
        conn.execute("UPDATE draft_outbox SET tries = ?, next_at = ? WHERE id = ?", (tries, next_at, outbox_id))


def drop_announcement_sync(outbox_id: int) -> bool:
    """Gepostet oder aufgegeben; False = schon von einem anderen Lauf erledigt."""
    with _conn() as conn:
        return conn.execute("DELETE FROM draft_outbox WHERE id = ?", (outbox_id,)).rowcount > 0


def unposted_cards_sync(guild_id: int, older_than: float) -> List[dict]:
    """Offene Register-Karten ohne Nachricht (Posten gescheitert) - der Takt postet sie nach."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM admin_cards WHERE guild_id = ? AND status = 'open' AND message_id IS NULL AND created_at < ? "
            "ORDER BY id", (guild_id, older_than))]


def open_cards_sync(guild_id: int, draft_id: Optional[int] = None, kind: Optional[str] = None) -> List[dict]:
    query = "SELECT * FROM admin_cards WHERE guild_id = ? AND status = 'open'"
    args: list = [guild_id]
    if draft_id is not None:
        query += " AND draft_id = ?"
        args.append(draft_id)
    if kind is not None:
        query += " AND kind = ?"
        args.append(kind)
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(query + " ORDER BY id", args)]


def close_draft_cards_sync(draft_id: int, reason: str) -> List[dict]:
    """cancel/restart/finish: alle offenen Karten des Drafts in einem Schritt schließen. Rückgabe: die geschlossenen
    Karten (zum Entfernen der Knöpfe)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = [dict(r) for r in _row(conn).execute(
            "SELECT * FROM admin_cards WHERE draft_id = ? AND status = 'open' ORDER BY id", (draft_id,))]
        conn.execute("UPDATE admin_cards SET status = 'closed', closed_at = ?, closed_reason = ? "
                     "WHERE draft_id = ? AND status = 'open'", (time.time(), reason, draft_id))
        return rows


# ----------------- Erinnerungshelfer 5.4 (Stufe 2) -----------------
def _reminder(row) -> dict:
    out = dict(row)
    for key, empty in (("steps", "[]"), ("data", "{}"), ("messages", "[]")):
        out[key] = json.loads(out.get(key) or empty)
    return out


def create_reminder_sync(guild_id: int, kind: str, base: str, start_at: float, steps: List[int],
                         deadline: Optional[float] = None, every: Optional[int] = None, ref: str = "",
                         draft_id: Optional[int] = None, data: Optional[dict] = None,
                         now: Optional[float] = None) -> int:
    """Neue Erinnerung. Zeitpunkte, die beim Anlegen schon vorbei sind, entfallen (kein Nachholen). Ist der Draft
    gerade pausiert, beginnt die Erinnerung eingefroren."""
    from bot401 import reminders as rm
    now = time.time() if now is None else now
    all_times = rm.times(base, start_at, deadline, steps, every)
    sent = sum(1 for x in all_times if x < now - REMINDER_CREATE_GRACE)   # Review R14 M2 (Opus)
    next_at = all_times[sent] if sent < len(all_times) else None
    with _conn() as conn:
        paused = None
        if draft_id is not None:
            row = conn.execute("SELECT status FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            paused = now if row and row[0] == "paused" else None
        return conn.execute(
            "INSERT INTO reminders (guild_id, kind, ref, draft_id, base, start_at, deadline, steps, every, sent, "
            "next_at, paused_at, status, data, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, kind, ref, draft_id, base, start_at, deadline, json.dumps([int(m) for m in steps]), every,
             sent, next_at, paused, "open" if next_at is not None else "done", json.dumps(data or {}), now)).lastrowid


def get_reminder_sync(reminder_id: int) -> Optional[dict]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        return _reminder(row) if row else None


def due_reminders_sync(now: float, kinds: Optional[List[str]] = None) -> List[dict]:
    query = "SELECT * FROM reminders WHERE status = 'open' AND paused_at IS NULL AND next_at <= ?"
    args: list = [now]
    if kinds:
        query += f" AND kind IN ({', '.join('?' for _ in kinds)})"
        args += list(kinds)
    with _conn() as conn:
        return [_reminder(r) for r in _row(conn).execute(query + " ORDER BY next_at", args)]


def claim_reminder_sync(reminder_id: int, now: float) -> Optional[int]:
    """Fällige Erinnerung atomar beanspruchen. Waren mehrere Schritte fällig (Bot war weg), zählt nur der letzte.
    Rückgabe: Nummer des gesendeten Schritts (0, 1, ...) oder None (nicht fällig, pausiert, erledigt)."""
    from bot401 import reminders as rm
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _row(conn).execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if row is None or row["status"] != "open" or row["paused_at"] is not None or row["next_at"] is None \
                or row["next_at"] > now:
            return None
        rem = _reminder(row)
        if rem["deadline"] is not None and now >= rem["deadline"]:   # Review R12 N1: nach der Frist nichts mehr senden
            conn.execute("UPDATE reminders SET next_at = NULL, status = 'done' WHERE id = ?", (reminder_id,))
            return None
        all_times = rm.times(rem["base"], rem["start_at"], rem["deadline"], rem["steps"], rem["every"],
                             limit=rem["sent"] + len(rem["steps"]) + 1 + int((now - rem["start_at"]) // 60) + 1)
        step = max(i for i, x in enumerate(all_times) if x <= now) if any(x <= now for x in all_times) else None
        if step is None or step < rem["sent"]:
            return None
        next_at = all_times[step + 1] if step + 1 < len(all_times) else None
        conn.execute("UPDATE reminders SET sent = ?, next_at = ?, status = ? WHERE id = ?",
                     (step + 1, next_at, "open" if next_at is not None else "done", reminder_id))
        return step


REMINDER_CREATE_GRACE = 60    # beim Anlegen zählt ein Zeitpunkt erst nach einem Takt als vergangen (Schritt 0)
REMINDER_RETRIES = 3          # Review R10 M1: so oft wird ein gescheiterter Schritt erneut versucht
REMINDER_RETRY_AFTER = 300


def retry_reminder_sync(reminder_id: int, sent_before: int, now: float) -> bool:
    """Handler ist gescheitert: Beanspruchen zurücknehmen und in 5 Min erneut versuchen (höchstens REMINDER_RETRIES
    Mal je Erinnerung). False = Versuche aufgebraucht, der Schritt bleibt verbraucht."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _row(conn).execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if row is None or row["status"] == "cancelled":
            return False
        try:
            data = json.loads(row["data"] or "{}")
        except (TypeError, ValueError):
            data = {}
        # Review R11 L1: Zähler je Schritt - ein neuer Schritt beginnt wieder bei 0
        fails = (int(data.get("fails", 0)) if data.get("fail_step") == sent_before else 0) + 1
        data["fails"], data["fail_step"] = fails, sent_before
        late = row["deadline"] is not None and now + REMINDER_RETRY_AFTER >= row["deadline"]   # Review R12 N1
        if fails > REMINDER_RETRIES or late:
            conn.execute("UPDATE reminders SET data = ? WHERE id = ?", (json.dumps(data), reminder_id))
            return False
        conn.execute("UPDATE reminders SET sent = ?, next_at = ?, status = 'open', data = ? WHERE id = ?",
                     (sent_before, now + REMINDER_RETRY_AFTER, json.dumps(data), reminder_id))
        return True


def move_reminder_deadline_sync(reminder_id: int, deadline: float, now: Optional[float] = None) -> bool:
    """Frist verschoben (z. B. /draft extend): Zeitpunkte neu setzen, nur künftige zählen."""
    from bot401 import reminders as rm
    now = time.time() if now is None else now
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _row(conn).execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if row is None or row["status"] not in ("open", "done"):
            return False
        rem = _reminder(row)
        ref = row["paused_at"] if row["paused_at"] is not None else now   # pausiert: Stand bei Pausenbeginn
        all_times = rm.times(rem["base"], rem["start_at"], deadline, rem["steps"], rem["every"])
        sent = sum(1 for x in all_times if x < ref)
        next_at = all_times[sent] if sent < len(all_times) else None
        conn.execute("UPDATE reminders SET deadline = ?, sent = ?, next_at = ?, status = ? WHERE id = ?",
                     (deadline, sent, next_at, "open" if next_at is not None else "done", reminder_id))
        return True


def cancel_reminders_sync(guild_id: Optional[int] = None, kind: Optional[str] = None, ref: Optional[str] = None,
                          draft_id: Optional[int] = None) -> List[dict]:
    """Erinnerungen beenden (Antwort da, Abstimmung vorbei, Draft beendet). Rückgabe: beendete Erinnerungen (mit
    ihren Nachrichten zum Löschen)."""
    conds, args = ["status IN ('open', 'done')"], []
    for col, val in (("guild_id", guild_id), ("kind", kind), ("ref", ref), ("draft_id", draft_id)):
        if val is not None:
            conds.append(f"{col} = ?")
            args.append(val)
    if len(conds) == 1:
        raise ValueError("cancel_reminders needs a filter")
    where = " AND ".join(conds)
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = [_reminder(r) for r in _row(conn).execute(f"SELECT * FROM reminders WHERE {where}", args)]
        conn.execute(f"UPDATE reminders SET status = 'cancelled', next_at = NULL WHERE {where}", args)
        return rows


def add_reminder_message_sync(reminder_id: int, channel_id: int, message_id: int):
    """Mehrere Erinnerungsnachrichten je Erinnerung speichern (zum späteren Löschen)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT messages FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        if row is None:
            return
        msgs = json.loads(row[0] or "[]") + [[int(channel_id), int(message_id)]]
        conn.execute("UPDATE reminders SET messages = ? WHERE id = ?", (json.dumps(msgs), reminder_id))


create_reminder = _async(create_reminder_sync)
get_reminder = _async(get_reminder_sync)
due_reminders = _async(due_reminders_sync)
claim_reminder = _async(claim_reminder_sync)
hold_for_card = _async(hold_for_card_sync)
unposted_cards = _async(unposted_cards_sync)
queue_announcement = _async(queue_announcement_sync)
due_announcements = _async(due_announcements_sync)
announcement_failed = _async(announcement_failed_sync)
drop_announcement = _async(drop_announcement_sync)
orphaned_hold = _async(orphaned_hold_sync)
card_closed_with = _async(card_closed_with_sync)


def closed_cards_sync(draft_id: int, kind: str, reason: str) -> List[dict]:
    """Review R16 N9 (Opus): geschlossene Karten einer Art mit diesem Grund (z. B. bestätigte Kürzel-Konflikte)."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM admin_cards WHERE draft_id = ? AND kind = ? AND status = 'closed' AND closed_reason = ? "
            "ORDER BY id", (draft_id, kind, reason))]


closed_cards = _async(closed_cards_sync)
release_hold = _async(release_hold_sync)
retry_reminder = _async(retry_reminder_sync)
move_reminder_deadline = _async(move_reminder_deadline_sync)
cancel_reminders = _async(cancel_reminders_sync)
add_reminder_message = _async(add_reminder_message_sync)


open_card = _async(open_card_sync)
get_card = _async(get_card_sync)
update_card = _async(update_card_sync)
close_card = _async(close_card_sync)
open_cards = _async(open_cards_sync)
close_draft_cards = _async(close_draft_cards_sync)


# ----------------- Spiele (Paket 10): Stand und Punkte, keine Nachrichteninhalte -----------------
def get_game_sync(guild_id: int, game: str) -> Dict[str, str]:
    with _conn() as conn:
        return dict(conn.execute("SELECT key, value FROM game_state WHERE guild_id = ? AND game = ?", (guild_id, game)))


def set_game_sync(guild_id: int, game: str, values: Dict[str, Optional[object]]):
    """Mehrere Werte auf einmal (in einer Transaktion); None löscht den Schlüssel."""
    with _conn() as conn:
        for key, value in values.items():
            if value is None:
                conn.execute("DELETE FROM game_state WHERE guild_id = ? AND game = ? AND key = ?", (guild_id, game, key))
            else:
                conn.execute("INSERT INTO game_state (guild_id, game, key, value) VALUES (?, ?, ?, ?) ON CONFLICT "
                             "(guild_id, game, key) DO UPDATE SET value = excluded.value", (guild_id, game, key, str(value)))


def add_game_score_sync(guild_id: int, game: str, user_id: int, delta: int = 1) -> int:
    with _conn() as conn:
        conn.execute("INSERT INTO game_scores (guild_id, game, user_id, score) VALUES (?, ?, ?, ?) ON CONFLICT "
                     "(guild_id, game, user_id) DO UPDATE SET score = score + excluded.score",
                     (guild_id, game, user_id, delta))
        return conn.execute("SELECT score FROM game_scores WHERE guild_id = ? AND game = ? AND user_id = ?",
                            (guild_id, game, user_id)).fetchone()[0]


def game_scores_sync(guild_id: int, game: str) -> List[Tuple[int, int]]:
    with _conn() as conn:
        return [(r[0], r[1]) for r in conn.execute(
            "SELECT user_id, score FROM game_scores WHERE guild_id = ? AND game = ?", (guild_id, game))]


get_game = _async(get_game_sync)
set_game = _async(set_game_sync)
add_game_score = _async(add_game_score_sync)
game_scores = _async(game_scores_sync)


# ----------------- Senat- und Admiral-Abstimmungen (Paket 9a) -----------------
PROPOSAL_FIELDS = {"title", "text", "options", "roe", "status", "edits", "history", "message_id", "requested_at",
                   "queued_until", "vote_id", "note", "archive_id", "rule_change", "review",
                   "closed_at"}
VOTE_FIELDS = {"status", "reminded", "message_id", "seats", "seat_changes", "result", "archive_id", "settings",
               "closed_at", "reminder_id", "reminder_ids", "draft_restart_id"}


def _update(table: str, allowed: set, row_id: int, fields: dict):
    bad = set(fields) - allowed
    if bad:
        raise ValueError(bad)
    if fields:
        with _conn() as conn:
            conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?",
                         (*fields.values(), row_id))


def create_proposal_sync(guild_id: int, kind: str, author_id: int, author_tag: str, title: str, text: str,
                         options: str, roe: bool) -> int:
    with _conn() as conn:
        return conn.execute("INSERT INTO vote_proposals (guild_id, kind, author_id, author_tag, title, text, options, "
                            "roe, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (guild_id, kind, author_id, author_tag, title, text, options, int(roe), time.time())).lastrowid


def get_proposal_sync(pid: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM vote_proposals WHERE id = ?", (pid,)).fetchone()
        return dict(row) if row else None


def update_proposal_sync(pid: int, **fields):
    _update("vote_proposals", PROPOSAL_FIELDS, pid, fields)


def proposals_sync(guild_id: int, status: Optional[str] = None) -> List[dict]:
    with _conn() as conn:
        sql, args = "SELECT * FROM vote_proposals WHERE guild_id = ?", [guild_id]
        if status:
            sql, args = sql + " AND status = ?", args + [status]
        return [dict(r) for r in _row(conn).execute(sql + " ORDER BY id", args)]


def set_support_sync(pid: int, user_id: int, tag: str, side: Optional[str]):
    """side "for"/"against"; None entfernt die Stimme."""
    with _conn() as conn:
        if side is None:
            conn.execute("DELETE FROM vote_support WHERE proposal_id = ? AND user_id = ?", (pid, user_id))
        else:
            conn.execute("INSERT INTO vote_support (proposal_id, user_id, tag, side, at, valid) VALUES (?, ?, ?, ?, ?, 1) "
                         "ON CONFLICT (proposal_id, user_id) DO UPDATE SET side = excluded.side, tag = excluded.tag, "
                         "valid = 1, at = excluded.at", (pid, user_id, tag, side, time.time()))


def mark_support_sync(pid: int, user_id: int, valid: bool, tag: Optional[str] = None):
    """Markiert einen Klick als gewertet/nicht gewertet (ohne ihn zu löschen), zieht bei Bedarf das Kürzel nach."""
    with _conn() as conn:
        if tag is not None:
            conn.execute("UPDATE vote_support SET valid = ?, tag = ? WHERE proposal_id = ? AND user_id = ?",
                         (1 if valid else 0, tag, pid, user_id))
        else:
            conn.execute("UPDATE vote_support SET valid = ? WHERE proposal_id = ? AND user_id = ?",
                         (1 if valid else 0, pid, user_id))


def support_sync(pid: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT user_id, tag, side, valid FROM vote_support WHERE proposal_id = ? ORDER BY at", (pid,))]


def clear_support_sync(pid: int):
    with _conn() as conn:
        conn.execute("DELETE FROM vote_support WHERE proposal_id = ?", (pid,))


def create_vote_sync(guild_id: int, kind: str, proposal_id: int, title: str, options: str, roe: bool, start_at: float,
                     end_at: float, alliances: str, key_check: str, seats: str, runoff_of: Optional[int] = None) -> int:
    with _conn() as conn:
        return conn.execute(
            "INSERT INTO votes (guild_id, kind, proposal_id, runoff_of, title, options, roe, start_at, end_at, "
            "alliances, key_check, seats) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, kind, proposal_id, runoff_of, title, options, int(roe), start_at, end_at, alliances, key_check,
             seats)).lastrowid


def delete_vote_sync(vote_id: int) -> bool:
    """Abstimmung ohne Nachricht wieder entfernen (Start gescheitert) - nur, solange noch niemand abgestimmt hat."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM vote_ballots WHERE vote_id = ?", (vote_id,)).fetchone():
            return False
        return conn.execute("DELETE FROM votes WHERE id = ? AND message_id IS NULL", (vote_id,)).rowcount == 1


def get_vote_sync(vote_id: int):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM votes WHERE id = ?", (vote_id,)).fetchone()
        return dict(row) if row else None


def update_vote_sync(vote_id: int, **fields):
    _update("votes", VOTE_FIELDS, vote_id, fields)


def votes_sync(guild_id: int, status: Optional[str] = None) -> List[dict]:
    with _conn() as conn:
        sql, args = "SELECT * FROM votes WHERE guild_id = ?", [guild_id]
        if status:
            sql, args = sql + " AND status = ?", args + [status]
        return [dict(r) for r in _row(conn).execute(sql + " ORDER BY id", args)]


def put_ballot_sync(vote_id: int, owner: str, voter_id: int, tag: str, sealed: str) -> bool:
    """Stimme abgeben oder ändern - nur, solange die Abstimmung läuft (in derselben Transaktion geprüft)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM votes WHERE id = ? AND status = 'running'", (vote_id,)).fetchone():
            return False
        conn.execute("INSERT INTO vote_ballots (vote_id, owner, voter_id, tag, sealed, at) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (vote_id, owner) DO UPDATE SET voter_id = excluded.voter_id, tag = excluded.tag, "
                     "sealed = excluded.sealed, at = excluded.at", (vote_id, owner, voter_id, tag, sealed, time.time()))
        return True


def get_ballot_sync(vote_id: int, owner: str):
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM vote_ballots WHERE vote_id = ? AND owner = ?", (vote_id, owner)).fetchone()
        return dict(row) if row else None


def ballots_sync(vote_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM vote_ballots WHERE vote_id = ? ORDER BY at",
                                                    (vote_id,))]


def drop_ballot_sync(vote_id: int, owner: str) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM vote_ballots WHERE vote_id = ? AND owner = ?", (vote_id, owner)).rowcount == 1


def finish_vote_sync(vote_id: int, status: str, result: str) -> bool:
    """Ergebnis speichern und die Zuordnung Person -> Wahl endgültig löschen - in einer Transaktion. False, wenn die
    Abstimmung nicht mehr lief (schon ausgewertet)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute("UPDATE votes SET status = ?, result = ?, closed_at = ? WHERE id = ? "
                           "AND status IN ('running', 'blocked')", (status, result, time.time(), vote_id))
        if cur.rowcount != 1:
            return False
        conn.execute("DELETE FROM vote_ballots WHERE vote_id = ?", (vote_id,))
        return True


def verified_counts_sync(guild_id: int, home_server: int) -> Dict[str, int]:
    with _conn() as conn:
        return dict(conn.execute("SELECT tag, COUNT(*) FROM members WHERE guild_id = ? AND tag IS NOT NULL AND "
                                 "(server IS NULL OR server = ?) GROUP BY tag", (guild_id, home_server)))


def save_alliance_size_sync(tag: str, members: int):
    """Mitgliederzahl einer Allianz im Spiel (stfc.pro) - nur die Zahl, keine Namen."""
    with _conn() as conn:
        conn.execute("INSERT INTO alliance_sizes (tag, members, fetched_at) VALUES (?, ?, ?) ON CONFLICT (tag) DO "
                     "UPDATE SET members = excluded.members, fetched_at = excluded.fetched_at",
                     (tag, members, time.time()))


def alliance_sizes_sync() -> Dict[str, int]:
    with _conn() as conn:
        return dict(conn.execute("SELECT tag, members FROM alliance_sizes"))


def confirmed_tags_sync(guild_id: int) -> List[str]:
    with _conn() as conn:
        return [r[0] for r in conn.execute("SELECT tag FROM roe_confirmations WHERE guild_id = ?", (guild_id,))]


# ----------------- Regeln (Paket 9b) -----------------
RULE_POST_FIELDS = {"channel_id", "message_ids", "version", "status", "replace", "tried_at"}


def add_rule_version_sync(guild_id: int, ruleset: str, blocks: str, created_by: Optional[int], reason: str) -> int:
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        version = (conn.execute("SELECT MAX(version) FROM rule_versions WHERE guild_id = ? AND ruleset = ?",
                                (guild_id, ruleset)).fetchone()[0] or 0) + 1
        conn.execute("INSERT INTO rule_versions (guild_id, ruleset, version, blocks, created_at, created_by, reason) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)", (guild_id, ruleset, version, blocks, time.time(), created_by, reason))
        return version


def rule_version_sync(guild_id: int, ruleset: str, version: Optional[int] = None):
    """Eine Fassung (ohne version: die neueste) oder None."""
    with _conn() as conn:
        sql = "SELECT * FROM rule_versions WHERE guild_id = ? AND ruleset = ?"
        args = [guild_id, ruleset]
        if version is not None:
            sql += " AND version = ?"
            args.append(version)
        row = _row(conn).execute(sql + " ORDER BY version DESC LIMIT 1", args).fetchone()
        return dict(row) if row else None


RULE_VERSION_FIELDS = {"source", "vote_id", "vote_start", "vote_days", "verdict", "season_start", "rule_values",
                       "unreadable", "checked", "apply_now_at", "apply_now_by"}


def update_rule_version_sync(guild_id: int, ruleset: str, version: int, only_if: Optional[dict] = None,
                             **fields) -> bool:
    bad = set(fields) - RULE_VERSION_FIELDS
    if bad:
        raise ValueError(bad)
    where, args = "guild_id = ? AND ruleset = ? AND version = ?", [guild_id, ruleset, version]
    for key, value in (only_if or {}).items():
        if key not in RULE_VERSION_FIELDS:
            raise ValueError(key)
        where += f" AND {key} IS ?"
        args.append(value)
    with _conn() as conn:
        return conn.execute(f"UPDATE rule_versions SET {', '.join(f'{k} = ?' for k in fields)} WHERE {where}",
                            (*fields.values(), *args)).rowcount > 0


def rule_versions_full_sync(guild_id: int, ruleset: str) -> List[dict]:
    """Alle Fassungen samt Inhalt und Gültigkeitsangaben, aufsteigend."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT * FROM rule_versions WHERE guild_id = ? AND ruleset = ? ORDER BY version", (guild_id, ruleset))]


def proposal_vote_start_sync(guild_id: int, proposal_id: int) -> Tuple[Optional[int], Optional[float]]:
    """Abstimmung zu einem Vorschlag: (erste Abstimmungs-ID, frühester Beginn) - eine Stichwahl zählt mit dem Beginn
    der ursprünglichen Abstimmung; abgebrochene Läufe zählen nicht (sonst ließe sich die Frist aus 1.2 umgehen)."""
    with _conn() as conn:
        row = conn.execute("SELECT MIN(id), MIN(start_at) FROM votes WHERE guild_id = ? AND proposal_id = ? "
                           "AND status != 'cancelled'", (guild_id, proposal_id)).fetchone()   # R8: Abbruch zählt nicht
        return (row[0], row[1]) if row and row[0] is not None else (None, None)


def season_dates_sync(guild_id: int) -> Tuple[Optional[str], Optional[str]]:
    """(Season-Start der geplanten/laufenden Gebietswahl, Season-Start der letzten Gebietswahl überhaupt) als
    JJJJMMTTHHMM oder None."""
    with _conn() as conn:
        current = conn.execute("SELECT start_date FROM drafts WHERE guild_id = ? AND status IN ('scheduled', "
                               "'launching', 'qoda', 'running', 'paused', 'failed') ORDER BY id DESC LIMIT 1",
                               (guild_id,)).fetchone()
        last = conn.execute("SELECT start_date FROM drafts WHERE guild_id = ? AND start_date != '' AND status IN "
                            "('qoda', 'running', 'paused', 'done') ORDER BY start_date DESC LIMIT 1",   # R8: nur echte
                            (guild_id,)).fetchone()
        return (current[0] if current and current[0] else None), (last[0] if last else None)


def draft_started_for_sync(guild_id: int, season_start: float, statuses, window_days: int = 7) -> bool:
    """Hat eine Gebietswahl für diese Season schon tatsächlich begonnen? Verglichen wird der UTC-Tag des
    Season-Starts ± window_days (Seasons liegen 12 Wochen auseinander) - nicht die Uhrzeit, weil eine Schätzung
    (z. B. aus dem Ranking-Termin) eine andere Uhrzeit oder einen Nachbartag haben kann (Review R8)."""
    day = dt.datetime.fromtimestamp(season_start, dt.timezone.utc)
    lo = (day - dt.timedelta(days=window_days)).strftime("%Y%m%d")
    hi = (day + dt.timedelta(days=window_days)).strftime("%Y%m%d")
    with _conn() as conn:
        # Review R9 M1: ein abgebrochener Draft, der schon Plätze hatte (also tatsächlich gestartet war), zählt mit -
        # sonst hebelt /draft cancel die Sperre bis zum Season-Start aus
        return conn.execute(f"SELECT 1 FROM drafts d WHERE guild_id = ? AND substr(start_date, 1, 8) BETWEEN ? AND ? "
                            f"AND (status IN ({', '.join('?' * len(statuses))}) OR (status = 'cancelled' AND EXISTS "
                            f"(SELECT 1 FROM draft_slots s WHERE s.draft_id = d.id))) LIMIT 1",
                            (guild_id, lo, hi, *statuses)).fetchone() is not None


def draft_seasons_sync(guild_id: int) -> List[str]:
    with _conn() as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT season FROM drafts WHERE guild_id = ?", (guild_id,))]


def scheduled_draft_for_sync(ranking_id: int) -> Optional[dict]:
    """Der geplante (noch nicht gestartete) Draft zu einem Ranking-Datensatz."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM drafts WHERE ranking_id = ? AND status = 'scheduled' "
                                 "ORDER BY id DESC LIMIT 1", (ranking_id,)).fetchone()
        return dict(row) if row else None


def ranking_started_sync(ranking_id: int) -> bool:
    """Review R16 N3 (Opus): hat ein Draft mit diesem Ranking-Datensatz schon begonnen (wie STARTED in cogs/draft.py,
    abgebrochene mit Plätzen zählen mit)?"""
    with _conn() as conn:
        return conn.execute("SELECT 1 FROM drafts d WHERE ranking_id = ? AND (status IN ('launching', 'qoda', 'running', "
                            "'paused', 'done', 'failed') OR (status = 'cancelled' AND EXISTS (SELECT 1 FROM draft_slots s "
                            "WHERE s.draft_id = d.id))) LIMIT 1", (ranking_id,)).fetchone() is not None


ranking_started = _async(ranking_started_sync)


def fill_draft_slots_sync(draft_id: int, slots: List[Tuple[int, str, int]], qoda_a: Optional[str],
                          qoda_b: Optional[str], initial_ranking: List[dict]) -> bool:
    """Geplanter Draft ohne Plätze startet (2.3): Plätze, Qoda A/B und Startrangliste aus dem eingefrorenen Ranking -
    in einer Transaktion und nur, solange der Draft "launching" ist und noch keine Plätze hat."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if row is None or row[0] != "launching" or conn.execute(
                "SELECT 1 FROM draft_slots WHERE draft_id = ? LIMIT 1", (draft_id,)).fetchone():
            return False
        conn.execute("UPDATE drafts SET qoda_a = ?, qoda_b = ?, a_choice = ?, b_choice = ?, initial_ranking = ? "
                     "WHERE id = ?", (qoda_a, qoda_b, "pending" if qoda_a else "none",
                                      "pending" if qoda_b else "none", json.dumps(initial_ranking), draft_id))
        conn.executemany("INSERT INTO draft_slots (draft_id, rank, tag, count) VALUES (?, ?, ?, ?)",
                         [(draft_id, r, tag, c) for r, tag, c in slots])
        _copy_values_in(conn, draft_id)
        _bump(conn, draft_id)
        return True


def save_stfc_snapshot_sync(server: int, taken_at: float, payload: str):
    with _conn() as conn:
        conn.execute("INSERT INTO stfc_snapshots (server, taken_at, payload) VALUES (?, ?, ?) ON CONFLICT (server) "
                     "DO UPDATE SET taken_at = excluded.taken_at, payload = excluded.payload", (server, taken_at, payload))


def stfc_snapshot_sync(server: int) -> Optional[dict]:
    """Letzte gespeicherte Serverseite von stfc.pro (übersteht einen Neustart, X12)."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM stfc_snapshots WHERE server = ?", (server,)).fetchone()
        return dict(row) if row else None


# ----------------- Ranking-Datensatz je Season (2.3) -----------------
RANKING_FIELDS = {"season", "season_start", "ranking_at", "draft_at", "status", "taken_at", "source", "entries",
                  "rosters", "missing_rosters", "rule_values", "value_sources", "qoda_a_id", "qoda_b_id", "qoda_hand",
                  "qoda_by", "excluded", "delayed_since", "delay_pinged_at", "card_message_id", "monitor_at",
                  "monitor_pre", "monitor_seen", "cache_offer_id", "cache_offered_at", "qoda_wait_until",
                  "cache_waited_at", "draft_planned_at", "merge_keep", "merge_new_choice", "qoda_unchecked",
                  "public_message_id", "start_keep", "start_missing", "start_unreach_at"}
RANKING_OPEN = ("planned", "frozen")


def create_ranking_sync(guild_id: int, season: str, season_start: float, ranking_at: Optional[float],
                        draft_at: Optional[float], created_by: Optional[int]) -> int:
    with _conn() as conn:
        return conn.execute("INSERT INTO rankings (guild_id, season, season_start, ranking_at, draft_at, "
                            "draft_planned_at, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (guild_id, season, season_start, ranking_at, draft_at, draft_at, time.time(),
                             created_by)).lastrowid


def set_merge_new_choice_sync(ranking_id: int, target_id, value: str, only_unset: bool = False) -> bool:
    """Review R16 N4 (Opus): F12-Wahl für ein Ziel Z atomar am Datensatz setzen (Lesen und Schreiben in einer
    Schreib-Transaktion) - zwei Karten oder Karte und Frist überschreiben sich nicht gegenseitig. only_unset: nur
    setzen, wenn für Z noch nichts gewählt ist (Vorgabe nach Fristablauf). -> True = gesetzt."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT merge_new_choice FROM rankings WHERE id = ?", (ranking_id,)).fetchone()
        if row is None:
            return False
        try:
            choice = json.loads(row[0]) if row[0] else {}
        except (TypeError, ValueError):
            choice = {}
        if not isinstance(choice, dict):
            choice = {}
        if only_unset and str(target_id) in choice:
            return False
        choice[str(target_id)] = value
        conn.execute("UPDATE rankings SET merge_new_choice = ? WHERE id = ?", (json.dumps(choice), ranking_id))
        return True


set_merge_new_choice = _async(set_merge_new_choice_sync)


def set_start_missing_choice_sync(ranking_id: int, tag: str, value: str, only_unset: bool = False) -> bool:
    """R18-9 [N]: Admin-Entscheidung „Drop/Keep [TAG]“ für eine beim Start fehlende Allianz atomar speichern; „keep“
    trägt das Kürzel auch in start_keep ein (der Start lässt es dann im Ranking). only_unset: nur, wenn für das Kürzel
    noch nichts entschieden ist (Vorgabe nach Fristablauf). -> True = gesetzt."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT start_missing, start_keep FROM rankings WHERE id = ?", (ranking_id,)).fetchone()
        if row is None:
            return False
        choice, keep = _json_load(row[0], {}), _json_load(row[1], [])
        if only_unset and tag in choice:
            return False
        choice[tag] = value
        keep = [x for x in keep if x != tag] + ([tag] if value == "keep" else [])
        conn.execute("UPDATE rankings SET start_missing = ?, start_keep = ? WHERE id = ?",
                     (json.dumps(choice), json.dumps(keep), ranking_id))
        return True


def add_start_keep_sync(ranking_id: int, tags: Iterable[str]) -> None:
    """R18-9: Allianzen, deren eigene Seite beim Start gefunden wurde, bleiben im Ranking (atomar ergänzt)."""
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT start_keep FROM rankings WHERE id = ?", (ranking_id,)).fetchone()
        if row is None:
            return
        keep = _json_load(row[0], [])
        keep += [x for x in tags if x not in keep]
        conn.execute("UPDATE rankings SET start_keep = ? WHERE id = ?", (json.dumps(keep), ranking_id))


def _json_load(text, default):
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


set_start_missing_choice = _async(set_start_missing_choice_sync)
add_start_keep = _async(add_start_keep_sync)


def get_ranking_sync(ranking_id: int) -> Optional[dict]:
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM rankings WHERE id = ?", (ranking_id,)).fetchone()
        return dict(row) if row else None


def season_ranking_sync(guild_id: int, season: str) -> Optional[dict]:
    """Der gültige Datensatz einer Season (geplant oder eingefroren), der neueste zuerst."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM rankings WHERE guild_id = ? AND season = ? AND status IN "
                                 "('planned', 'frozen') ORDER BY id DESC LIMIT 1", (guild_id, season)).fetchone()
        return dict(row) if row else None


def frozen_season_ranking_sync(guild_id: int, season: str) -> Optional[dict]:
    """F10: eingefrorener Datensatz einer Season auch nach dem Season-Start (frozen oder schon used), neuester zuerst."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM rankings WHERE guild_id = ? AND season = ? AND status IN "
                                 "('frozen', 'used') ORDER BY id DESC LIMIT 1", (guild_id, season)).fetchone()
        return dict(row) if row else None


def rankings_of_sync(guild_id: int) -> List[dict]:
    """Alle Datensätze eines Servers, älteste zuerst (F10: Season zu einem vergangenen Season-Start finden)."""
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM rankings WHERE guild_id = ? ORDER BY id",
                                                    (guild_id,))]


def open_rankings_sync(guild_id: Optional[int] = None) -> List[dict]:
    with _conn() as conn:
        sql, args = "SELECT * FROM rankings WHERE status IN ('planned', 'frozen')", []
        if guild_id is not None:
            sql += " AND guild_id = ?"
            args.append(guild_id)
        return [dict(r) for r in _row(conn).execute(sql + " ORDER BY id", args)]


def update_ranking_sync(ranking_id: int, only_if: Optional[dict] = None, **fields) -> bool:
    bad = set(fields) - RANKING_FIELDS
    if bad:
        raise ValueError(bad)
    where, args = "id = ?", [ranking_id]
    for key, value in (only_if or {}).items():
        if key not in RANKING_FIELDS:
            raise ValueError(key)
        where += f" AND {key} IS ?"
        args.append(value)
    with _conn() as conn:
        return conn.execute(f"UPDATE rankings SET {', '.join(f'{k} = ?' for k in fields)} WHERE {where}",
                            (*fields.values(), *args)).rowcount > 0


def restart_origin_sync(draft_id: int) -> Optional[dict]:
    """W9: der abgebrochene Draft, den dieser Neustart ersetzt (oder None)."""
    with _conn() as conn:
        row = _row(conn).execute("SELECT * FROM drafts WHERE restart_new_draft_id = ?", (draft_id,)).fetchone()
        return dict(row) if row else None


restart_origin = _async(restart_origin_sync)


def wake_waiting_start_sync(ranking_id: int, now: float) -> bool:
    """X14: Karte beantwortet - ein Start, der auf sie wartet (Draftstart schon vorbei), gleich fällig machen."""
    with _conn() as conn:
        return conn.execute("UPDATE drafts SET begin_at = ? WHERE ranking_id = ? AND status = 'scheduled' AND "
                            "begin_at > ? AND EXISTS (SELECT 1 FROM rankings r WHERE r.id = drafts.ranking_id AND "
                            "r.draft_at IS NOT NULL AND r.draft_at <= ?)", (now, ranking_id, now, now)).rowcount > 0


def close_past_rankings_sync(guild_id: int, now: float, grace: float = 86400) -> int:
    """Review R9 N1: Datensätze einen Tag nach dem Season-Start schließen - eingefroren -> used, nie eingefroren ->
    expired. Sonst wächst die Liste der offenen Datensätze je Season, und `/draft ranking` griffe eine alte."""
    with _conn() as conn:
        a = conn.execute("UPDATE rankings SET status = 'used' WHERE guild_id = ? AND status = 'frozen' "
                         "AND season_start < ?", (guild_id, now - grace)).rowcount
        b = conn.execute("UPDATE rankings SET status = 'expired' WHERE guild_id = ? AND status = 'planned' "
                         "AND season_start < ?", (guild_id, now - grace)).rowcount
        return a + b


def freeze_ranking_sync(ranking_id: int, replace_of: Optional[int], planned_only: bool = False, force: bool = False,
                        **fields) -> bool:
    """Einfrieren in einer Transaktion: der Datensatz wird frozen, ein älterer derselben Season (replace_of) replaced.
    force: Notausgang `/draft ranking force` - auch nach dem ersten Start (gilt erst für einen Neustart)."""
    bad = set(fields) - RANKING_FIELDS
    if bad:
        raise ValueError(bad)
    fields["status"] = "frozen"
    with _conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if force:
            return conn.execute(f"UPDATE rankings SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ? AND "
                                "status IN ('frozen', 'used')", (*fields.values(), ranking_id)).rowcount > 0
        states = "('planned')" if planned_only else "('planned', 'frozen')"   # Takt überschreibt nie ein Einfrieren
        # Review R10 N3: nie, wenn ein Draft aus diesem Datensatz schon begonnen hat (Start im selben Moment)
        ok = conn.execute(f"UPDATE rankings SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ? AND status IN "
                          f"{states} AND NOT EXISTS (SELECT 1 FROM drafts d WHERE d.ranking_id = rankings.id AND "
                          "(d.status NOT IN ('scheduled', 'cancelled') OR (d.status = 'cancelled' AND EXISTS "
                          "(SELECT 1 FROM draft_slots s WHERE s.draft_id = d.id))))",
                          (*fields.values(), ranking_id)).rowcount > 0
        if ok and replace_of and replace_of != ranking_id:
            conn.execute("UPDATE rankings SET status = 'replaced' WHERE id = ? AND status IN ('planned', 'frozen')",
                         (replace_of,))
        return ok


def rule_versions_sync(guild_id: int, ruleset: str) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute(
            "SELECT version, created_at, created_by, reason FROM rule_versions WHERE guild_id = ? AND ruleset = ? "
            "ORDER BY version DESC", (guild_id, ruleset))]


def rule_posts_sync(guild_id: int, ruleset: str) -> Dict[str, dict]:
    """Sprache -> Kanal, Beitrags-IDs, veröffentlichte Fassung, Status ("en" = Original)."""
    with _conn() as conn:
        return {r["lang"]: dict(r) for r in _row(conn).execute(
            "SELECT * FROM rule_posts WHERE guild_id = ? AND ruleset = ?", (guild_id, ruleset))}


def set_rule_posts_sync(guild_id: int, ruleset: str, lang: str, **fields):
    bad = set(fields) - RULE_POST_FIELDS
    if bad:
        raise ValueError(bad)
    with _conn() as conn:
        conn.execute("INSERT INTO rule_posts (guild_id, ruleset, lang, channel_id) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT (guild_id, ruleset, lang) DO NOTHING",
                     (guild_id, ruleset, lang, fields.get("channel_id", 0)))
        if fields:
            conn.execute(f"UPDATE rule_posts SET {', '.join(f'{k} = ?' for k in fields)} "
                         "WHERE guild_id = ? AND ruleset = ? AND lang = ?", (*fields.values(), guild_id, ruleset, lang))


def delete_rule_posts_sync(guild_id: int, ruleset: str, lang: str) -> bool:
    with _conn() as conn:
        return conn.execute("DELETE FROM rule_posts WHERE guild_id = ? AND ruleset = ? AND lang = ?",
                            (guild_id, ruleset, lang)).rowcount == 1


add_rule_version = _async(add_rule_version_sync)
rule_version = _async(rule_version_sync)
rule_versions = _async(rule_versions_sync)
update_rule_version = _async(update_rule_version_sync)
rule_versions_full = _async(rule_versions_full_sync)
proposal_vote_start = _async(proposal_vote_start_sync)
season_dates = _async(season_dates_sync)
draft_started_for = _async(draft_started_for_sync)


def draft_done_for_sync(guild_id: int, season_start: float, window_days: int = 7) -> bool:
    """Review R16 M4 (Opus): hat diese Season schon eine fertige Gebietswahl („done“, gleicher Tag-Vergleich wie
    draft_started_for)? Abgebrochene oder gescheiterte zählen hier nicht - danach ist der späte Start erlaubt (F10)."""
    day = dt.datetime.fromtimestamp(season_start, dt.timezone.utc)
    lo = (day - dt.timedelta(days=window_days)).strftime("%Y%m%d")
    hi = (day + dt.timedelta(days=window_days)).strftime("%Y%m%d")
    with _conn() as conn:
        return conn.execute("SELECT 1 FROM drafts WHERE guild_id = ? AND substr(start_date, 1, 8) BETWEEN ? AND ? "
                            "AND status = 'done' LIMIT 1", (guild_id, lo, hi)).fetchone() is not None


draft_done_for = _async(draft_done_for_sync)
draft_seasons = _async(draft_seasons_sync)
scheduled_draft_for = _async(scheduled_draft_for_sync)
fill_draft_slots = _async(fill_draft_slots_sync)
save_stfc_snapshot = _async(save_stfc_snapshot_sync)
stfc_snapshot = _async(stfc_snapshot_sync)
create_ranking = _async(create_ranking_sync)
get_ranking = _async(get_ranking_sync)
close_past_rankings = _async(close_past_rankings_sync)
wake_waiting_start = _async(wake_waiting_start_sync)
season_ranking = _async(season_ranking_sync)
frozen_season_ranking = _async(frozen_season_ranking_sync)
rankings_of = _async(rankings_of_sync)
open_rankings = _async(open_rankings_sync)
update_ranking = _async(update_ranking_sync)
freeze_ranking = _async(freeze_ranking_sync)
rule_posts = _async(rule_posts_sync)
set_rule_posts = _async(set_rule_posts_sync)
delete_rule_posts = _async(delete_rule_posts_sync)
create_proposal = _async(create_proposal_sync)
get_proposal = _async(get_proposal_sync)
update_proposal = _async(update_proposal_sync)
proposals = _async(proposals_sync)
set_support = _async(set_support_sync)
mark_support = _async(mark_support_sync)
support = _async(support_sync)
clear_support = _async(clear_support_sync)
create_vote = _async(create_vote_sync)
get_vote = _async(get_vote_sync)
delete_vote = _async(delete_vote_sync)
update_vote = _async(update_vote_sync)
votes = _async(votes_sync)
put_ballot = _async(put_ballot_sync)
get_ballot = _async(get_ballot_sync)
ballots = _async(ballots_sync)
drop_ballot = _async(drop_ballot_sync)
finish_vote = _async(finish_vote_sync)
verified_counts = _async(verified_counts_sync)
confirmed_tags = _async(confirmed_tags_sync)
save_alliance_size = _async(save_alliance_size_sync)
alliance_sizes = _async(alliance_sizes_sync)


# ---------- Paket 7: Aufräumliste alter Karten ----------
def add_cleanup_sync(guild_id: int, channel_id: int, message_id: int, what: str):
    with _conn() as conn:
        conn.execute("INSERT OR IGNORE INTO card_cleanup (guild_id, channel_id, message_id, what, created_at) "
                     "VALUES (?, ?, ?, ?, ?)", (guild_id, channel_id, message_id, what, time.time()))


def cleanups_sync(guild_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM card_cleanup WHERE guild_id = ? ORDER BY created_at",
                                              (guild_id,))]


def drop_cleanup_sync(channel_id: int, message_id: int):
    with _conn() as conn:
        conn.execute("DELETE FROM card_cleanup WHERE channel_id = ? AND message_id = ?", (channel_id, message_id))


def bump_cleanup_sync(channel_id: int, message_id: int):
    with _conn() as conn:
        conn.execute("UPDATE card_cleanup SET tries = tries + 1 WHERE channel_id = ? AND message_id = ?",
                     (channel_id, message_id))


add_cleanup = _async(add_cleanup_sync)
cleanups = _async(cleanups_sync)
drop_cleanup = _async(drop_cleanup_sync)
bump_cleanup = _async(bump_cleanup_sync)
