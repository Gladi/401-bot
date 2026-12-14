"""
401-Bot - wer darf für welche Allianz handeln (reine Logik, gut testbar).

Maßgeblich ist das Sheet (Blatt Alliances: Admiral und Stellvertreter) und die Rollenvergaben der Admirale in der
Datenbank (role_grants) - nie die Discord-Rollen allein.
"""
from typing import Dict, Iterable, List, Optional, Set

from bot401.sheets import Alliance
from bot401.stfc import HOME_SERVER


def leads(alliance: Alliance, user_id: int, link: Optional[dict] = None) -> bool:
    """Admiral/Vize laut Sheet - aber nicht mehr, sobald die Person beim Bot mit einer anderen Allianz verknüpft ist
    (Allianzwechsel erkannt; bis ein Admin das Sheet anpasst, ruhen die Rechte). Ohne Verknüpfung gilt das Sheet."""
    if user_id not in (alliance.admiral_id, alliance.deputy_id):
        return False
    return link is None or link.get("tag") == alliance.tag


def leader_tags(alliances: Dict[str, Alliance], user_id: int, link: Optional[dict] = None) -> List[str]:
    """Kürzel der Allianzen, deren Admiral oder Stellvertreter die Person laut Sheet ist (siehe leads)."""
    return sorted(tag for tag, a in alliances.items() if leads(a, user_id, link))


def granted_tags(grants: Iterable[dict], roles: Iterable[str]) -> List[str]:
    """Kürzel aus aktuellen Rollenvergaben der Person mit einer der Rollen (z. B. commodore)."""
    roles = set(roles)
    return sorted({g["tag"] for g in grants if g["role"] in roles})


def acting_tags(alliances: Dict[str, Alliance], user_id: int, grants: Iterable[dict], roles: Iterable[str],
                link: Optional[dict] = None) -> List[str]:
    """Admiral/Vize plus die vergebenen Rollen - nur Allianzen, die (noch) im Sheet stehen."""
    tags = set(leader_tags(alliances, user_id, link)) | {t for t in granted_tags(grants, roles) if t in alliances}
    return sorted(tags)


def leader_roles(alliances: Dict[str, Alliance], user_id: int, link: Optional[dict]) -> Set[str]:
    """Führungsrollen, die der Person laut Sheet zustehen: "admiral" bzw. "vice_admiral" - nur für die Allianz, mit der
    sie beim Bot als Mitglied verknüpft ist (nicht als Gast, nicht nach einem Allianzwechsel)."""
    if not link or link.get("tag") is None or link.get("server") not in (None, HOME_SERVER):
        return set()
    alliance = alliances.get(link["tag"])
    if alliance is None:
        return set()
    return ({"admiral"} if alliance.admiral_id == user_id else set()) | \
        ({"vice_admiral"} if alliance.deputy_id == user_id else set())


def confirmer_label(alliance: Optional[Alliance], user_id: int, display_name: str) -> str:
    """Wer die RoE bestätigt hat, so wie es zu dem Zeitpunkt aussah: Rolle + Name im Serverprofil ("Admiral [CORE]
    Veneziano61"), nicht der Discord-Kontoname (Nutzer 2026-12-13). Ohne Admiral/Vize im Sheet: Commodore (die
    einzige vergebene Rolle, die bestätigen darf)."""
    if alliance is not None and alliance.admiral_id == user_id:
        role = "Admiral"
    elif alliance is not None and alliance.deputy_id == user_id:
        role = "Vice Admiral"
    else:
        role = "Commodore"
    return f"{role} {display_name}"
