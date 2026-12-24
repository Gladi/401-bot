"""
401-Bot - welche Kanäle und Rollen der Bot kennen muss, und Prüfungen dafür (ohne Discord-Aufrufe, gut testbar).

Die Werte setzen Server-Admins mit /setup; gespeichert werden IDs in der Tabelle config.
"""
import re
from typing import Dict, List, Optional

CHANNEL_KEYS = {
    "verification": "Verification channel (button)",
    "tickets": "Verification tickets (private threads)",
    "log_verification": "Verification log",
    "update_name": "Update-name channel",
    "report_panel": "Report channel (button)",
    "roe_category": "RoE reports category (alliance forums)",
    "unrepresented": "Unrepresented forum",
    "log_reports": "RoE reports log",
    "log_admin": "Bot admin channel (notices for admins)",
    "admin_votes": "Admin votes channel (button)",
    "territory": "Territory draft channel (bot posts every step, picks via buttons, cleared at each start)",
    "qoda": "Qoda channel",
    "territory_discuss_en": "Draft discussion, English (bot posts short notices)",
    "territory_discuss_de": "Draft discussion, German (bot posts short notices)",
    "final_allocations": "Final allocations channel",
    "log_roles": "Role change log",
    "roe_confirm": "RoE confirmation channel (button)",
    "roe_verification": "RoE confirmations (cards)",
    "senate_proposals": "Senate proposals (button)",
    "senate_voting": "Senate voting",
    "admiral_proposals": "Admiral proposals (button)",
    "admiral_voting": "Admiral voting",
    "vote_archive": "Vote archive (forum)",
    "link_card": "Member linking card (temporary)",
    "staff_reach_out": "Staff reach-out (RoE re-confirmation)",
}
OPTIONAL_CHANNELS = {"territory_discuss_en", "territory_discuss_de", "link_card", "staff_reach_out"}   # fehlt er, ist das kein Mangel
# Rollen: globale Ränge des 401-Servers; Admirale vergeben nur GRANTABLE (für Leute ihrer eigenen Allianz)
ROLE_KEYS = {
    "admiral": "Admiral", "vice_admiral": "Vice Admiral", "diplomat": "Diplomat", "commodore": "Commodore", "territory": "Territory", "senate": "Senate",
    "verified": "Verified", "unverified": "Unverified", "member": "Member", "guest": "Guest",
    "admin": "Admins (may approve every ticket)",
}
AUTO_ROLES = ["verified", "unverified", "member", "guest"]     # vergibt/entfernt der Bot bei der Verifizierung
GRANTABLE = ["commodore", "diplomat", "territory", "senate"]
GRANT_LIMITS = {"senate": 2}           # höchstens so viele pro Allianz
# Führungsrollen: vergibt/entzieht der Bot selbst nach dem Sheet (Blatt Alliances: Admiral bzw. Stellvertreter)
LEADER_ROLES = ["admiral", "vice_admiral"]
# Hauptrolle (Admins 2026-12-12): jeder hat Verified + genau eine von Member / Commodore / Admiral; Commodore und
# Admiral ersetzen Member. Vice Admiral, Diplomat, Senate, Territory kommen zur Hauptrolle dazu.
RANK_ROLES = ["commodore", "admiral"]

# Spiele im Off-Topic-Bereich (Paket 10): Kanal gesetzt = an, ohne Kanal = aus (/setup games)
GAME_CHANNELS = {"counting": "Counting forever", "gif_battle": "GIF battle", "one_word_story": "One-word story"}


def game_key(game: str) -> str:
    return f"game_{game}"


# Senat- und Admiral-Abstimmungen (Paket 9a): Diskussionskanäle mit Sprache für die Notizen (/setup vote_notes)
VOTE_KINDS = {"senate": "Senate", "admiral": "Admirals"}


def vote_notes_key(kind: str) -> str:
    return f"vote_notes_{kind}"


# Tags der Allianz-Foren wie auf dem 401-Server (der Bot legt keine neuen an, nur bei neuen Foren ohne Vorbild)
REPORT_TAGS = {"new": "New Report", "progress": "Under Investigation", "resolved": "Resolved", "info": "Information"}

FORUM_SEPARATOR = "〢"       # Kanalnamen wie "✅〢abc" - das Kürzel steht hinter dem Trenner


def role_key(name: str) -> str:
    return f"role_{name}"


def channel_key(name: str) -> str:
    return f"channel_{name}"


def missing(config: Dict[str, str]) -> List[str]:
    """Noch nicht eingerichtete Einträge (Anzeigenamen)."""
    out = [label for key, label in ROLE_KEYS.items() if role_key(key) not in config]
    out += [label for key, label in CHANNEL_KEYS.items()
            if channel_key(key) not in config and key not in OPTIONAL_CHANNELS]
    return out


def channel_tag(name: str) -> Optional[str]:
    """Allianzkürzel aus einem Forum-Namen: "✅〢abc" -> "ABC"; ohne Trenner der ganze Name, wenn er ein Kürzel ist."""
    tail = name.split(FORUM_SEPARATOR)[-1].strip()
    return tail.upper() if re.fullmatch(r"[^\W_]{1,6}", tail) else None
