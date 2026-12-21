"""
401-Bot - SQLite-Zugriff.

Eine Datei (Standard /app/data/bot401.db, Umgebungsvariable BOT401_DB_FILE). Jede Funktion öffnet ihre eigene
Verbindung (Commit bei Erfolg, Rollback bei Fehler); die async-Varianten laufen in einem Worker-Thread. Das Sheet ist die
Quelle für Allianzen und Meldungsarten - hier liegt nur der letzte gültige Stand, damit der Bot weiterläuft, wenn Google
nicht erreichbar ist.
"""
import asyncio
import contextlib
import functools
import json
import os
import sqlite3
import time
from typing import Dict, List, Optional, Tuple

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
    "members": {"missing_since": "REAL", "verified_by": "INTEGER",
                "pronouns": "TEXT"},                                # she/her, he/him, they/them, any (To-do 4)
    "verifications": {"kind": "TEXT NOT NULL DEFAULT 'verify'",       # verify / name (manuelle Prüfung)
                      "lang": "TEXT"},                                  # Discord-Sprache der Person (en, de, ...)
    "reports": {"last_activity": "REAL", "warned_at": "REAL", "deleted_at": "REAL"},
    "close_requests": {"reminded_at": "REAL",
                       "resolution": "TEXT"},                     # Grund des Abschlusses (vom Antragsteller)
    "drafts": {"final_message_id": "INTEGER", "corrected_at": "REAL",     # Abschluss-Post, letzte Korrektur
               "begin_at": "REAL",                                   # geplanter Start (/draft start draft_start)
               "paused_remind": "REAL",                     # Pause: Restzeit bis zur Erinnerung des Zugs
               "qoda_remind_at": "REAL"},                   # Erinnerung zur offenen Qoda-Frage
    "draft_slots": {"remind_at": "REAL"},                  # Erinnerung des Zugs (Territory, Admiral, Vize)
    "vote_support": {"valid": "INTEGER NOT NULL DEFAULT 1"},            # 0 = am Diskussionsende nicht mehr gewertet
    "vote_proposals": {"rule_change": "TEXT",                          # Regeländerung (Paket 9b), JSON
                       "review": "TEXT",              # KI-Prüfung eines normalen Vorschlags (Thema, Original), JSON
                       "closed_at": "REAL"},          # abgeschlossen (Karte wird CARD_KEEP danach gelöscht)
    "votes": {"settings": "TEXT",              # Admin-Abstimmung: Variante, Wähler, Kanal, Dauer, 51-%-Regel (JSON)
              "closed_at": "REAL",                # ausgewertet/abgebrochen (Nachrichten CARD_KEEP danach gelöscht)
              "reminder_id": "INTEGER"},          # Erinnerung im Abstimmungskanal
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
        return cur.rowcount == 1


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
DRAFT_FIELDS = {"status", "start_date", "begin_at", "paused_remind", "qoda_remind_at", "qoda_a", "qoda_b", "a_choice", "b_choice", "qoda_message_id", "paused_left",
                "finished_at", "final_message_id", "corrected_at"}
SLOT_FIELDS = {"tag", "count", "status", "picks", "qoda", "deadline", "picked_at", "picked_by", "misses",
               "turn_message_id", "remind_at"}


def create_draft_sync(guild_id: int, season: str, start_date: str, slots: List[Tuple[int, str, int]],
                      qoda_a: Optional[str] = None, qoda_b: Optional[str] = None,
                      begin_at: Optional[float] = None, launching: bool = False) -> int:
    """slots: (Rang, Kürzel, Anzahl). Status "scheduled" bis begin_at (geplanter Start), "launching" während des
    Starts (Kanäle, Rangliste, Qoda-Frage), dann "qoda", solange A/B noch nicht geantwortet haben, sonst "running"."""
    status = "scheduled" if begin_at else "launching" if launching else "qoda" if qoda_a or qoda_b else "running"
    with _conn() as conn:
        cur = conn.execute("INSERT INTO drafts (guild_id, season, status, start_date, qoda_a, qoda_b, a_choice, "
                           "b_choice, created_at, begin_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (guild_id, season, status, start_date, qoda_a, qoda_b, "pending" if qoda_a else "none",
                            "pending" if qoda_b else "none", time.time(), begin_at))
        did = cur.lastrowid
        conn.executemany("INSERT INTO draft_slots (draft_id, rank, tag, count) VALUES (?, ?, ?, ?)",
                         [(did, r, t, c) for r, t, c in slots])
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


def update_draft_sync(draft_id: int, only_if: Optional[dict] = None, **fields) -> bool:
    """only_if: Spalte -> erwarteter Wert; nur dann ändern (zwei gleichzeitige Klicks entscheiden nicht beide)."""
    only_if = only_if or {}
    if set(fields) - DRAFT_FIELDS or set(only_if) - DRAFT_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE drafts SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?"
                           + "".join(f" AND {k} = ?" for k in only_if), (*fields.values(), draft_id, *only_if.values()))
        return cur.rowcount == 1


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
        return True


def draft_slots_sync(draft_id: int) -> List[dict]:
    with _conn() as conn:
        return [dict(r) for r in _row(conn).execute("SELECT * FROM draft_slots WHERE draft_id = ? ORDER BY rank",
                                                    (draft_id,))]


def update_slot_sync(draft_id: int, rank: int, only_if: Optional[dict] = None, **fields) -> bool:
    """only_if: Spalte -> erwarteter Wert; nur dann ändern (verhindert doppelte Zug-Aktivierung)."""
    only_if = only_if or {}
    if set(fields) - SLOT_FIELDS or set(only_if) - SLOT_FIELDS:
        raise ValueError(fields)
    with _conn() as conn:
        cur = conn.execute(f"UPDATE draft_slots SET {', '.join(f'{k} = ?' for k in fields)} WHERE draft_id = ? AND rank = ?"
                           + "".join(f" AND {k} = ?" for k in only_if),
                           (*fields.values(), draft_id, rank, *only_if.values()))
        return cur.rowcount == 1


def swap_slots_sync(draft_id: int, rank_a: int, rank_b: int):
    """Allianzen zweier Ränge tauschen (Regel 4.4) - Anzahl bleibt am Rang, Versäumnisse wandern mit der Allianz."""
    with _conn() as conn:
        rows = {r["rank"]: dict(r) for r in _row(conn).execute(
            "SELECT * FROM draft_slots WHERE draft_id = ? AND rank IN (?, ?)", (draft_id, rank_a, rank_b))}
        for mine, other in ((rank_a, rank_b), (rank_b, rank_a)):
            conn.execute("UPDATE draft_slots SET tag = ?, misses = ?, qoda = ? WHERE draft_id = ? AND rank = ?",
                         (rows[other]["tag"], rows[other]["misses"], rows[other]["qoda"], draft_id, mine))


create_draft = _async(create_draft_sync)
get_draft = _async(get_draft_sync)
current_draft = _async(current_draft_sync)
latest_draft = _async(latest_draft_sync)
running_drafts = _async(running_drafts_sync)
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
               "closed_at", "reminder_id"}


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
