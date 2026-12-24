"""
401-Bot - Google Sheet: Aufbau der Blätter, Prüfen der von Admins gepflegten Blätter (ohne Netz, gut testbar) und
ein kleiner Zugriff über gspread (Dienstkonto, nur Sheets-API; Aufrufe laufen in einem Worker-Thread).

Blätter:
  Alliances         Admins pflegen: Allianzen, Admiral und Stellvertreter (maßgeblich für Berechtigungen)
  Role Assignments  Bot schreibt: aktuell vergebene Rollen (Ist-Zustand aus der Datenbank, nur lesen)
  Members           Bot schreibt: aktuell verifizierte Mitglieder (Ist-Zustand aus der Datenbank, nur lesen)
  RoE Reports       Bot schreibt: alle Meldungen, eine Zeile pro Meldung mit aktuellem Status (Register)
  Config            Admins pflegen: Meldungsarten (A-C) und Einstellungen (E-F)
  Votes             Bot schreibt: Ergebnisse der Senat- und Admiral-Abstimmungen (nur Summen)
Discord-IDs stehen als TEXT im Sheet - als Zahl würde Google sie runden (1,23E+18). Der Bot formatiert die
ID-Spalten beim Anlegen als Text und meldet gerundete IDs als Fehler.
"""
import asyncio
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

ALLIANCES, ROLES, REPORTS, CONFIG = "Alliances", "Role Assignments", "RoE Reports", "Config"
MEMBERS = "Members"
TERRITORY, QODA = "Territory Draft", "Qoda History"
VOTES = "Votes"
RANKING = "Server Ranking"   # Allianzen des Servers von stfc.pro, regelmäßig neu geschrieben
MIRRORED = [ROLES, MEMBERS]          # schreibt der Bot komplett neu, sobald sich der Stand ändert
HEADERS = {
    ALLIANCES: ["Alliance name", "Tag", "Admiral (in-game)", "Admiral Discord ID", "Deputy (in-game)",
                "Deputy Discord ID"],
    ROLES: ["Alliance", "Discord name", "Discord ID", "Role", "Given by", "Given on"],
    REPORTS: ["ID", "Date", "Reporting alliance", "Reporter", "Offending alliance", "Player", "Has forum", "Rule",
              "Status", "Resolved on", "Resolution"],                   # kein Link: der Thread wird nach dem Abschluss gelöscht
    MEMBERS: ["Discord name", "Discord ID", "In-game name", "Alliance", "Server", "Verified on", "Verified by"],
    TERRITORY: ["Rank", "Territories", "Alliance", "Picks", "Status"],
    QODA: ["Season", "Alliance A", "Alliance B", "Passed", "Note", "Top 6"],   # Top 6 = Reihenfolge beim Ranking
    VOTES: ["Date", "Type", "Title", "Result", "Participation", "Archive"],
    RANKING: ["Rank", "Tag", "Name", "Power", "Players"],
}
# Spalten hinter F schreibt der Bot selbst (fehlen sie in einem älteren Sheet, legt er sie an)
ALLIANCE_EXTRA = ["RoE confirmed", "Confirmed by"]
KEY_COLUMNS = {ALLIANCES: 1, REPORTS: 0}                              # Spalte mit dem Schlüssel der Zeile
ID_COLUMNS = {ALLIANCES: ["D", "F"], ROLES: ["C"], REPORTS: [], MEMBERS: ["B"], TERRITORY: [], QODA: ["A"], VOTES: [],
              RANKING: ["B", "C"]}
CONFIG_TYPES_HEADER = ["Report type", "Active", "Order"]              # Spalten A-C
CONFIG_SETTINGS_HEADER = ["Setting", "Value"]                         # Spalten E-F
DEFAULT_TYPES = ["UPC", "Token Area", "Armada Circle", "Insult", "Autogrinder", "Other"]
SETTINGS = {   # Name im Sheet -> (Schlüssel, Standard, kleinster, größter Wert)
    "Sync interval (minutes)": ("sync_minutes", 10, 2, 120),
    "Unrepresented: delete after days": ("unrepresented_days", 7, 1, 90),
    "Reports: close after inactive days": ("inactive_days", 14, 4, 365),
    "Resolve request: agreed after days": ("answer_days", 7, 2, 60),
    "Closed reports: delete after days": ("closed_delete_days", 21, 1, 365),
    "Territory draft: starts days before season": ("draft_lead_days", 10, 1, 60),     # Regel 1.3.4
    "Territory draft: reminder after hours": ("draft_remind_hours", 8, 1, 72),
    "Votes: minimum alliance members (in game)": ("vote_min_members", 10, 1, 1000),
    "Votes: discussion days": ("vote_discussion_days", 4, 1, 30),
    "Votes: minimum supporters": ("vote_min_support", 5, 1, 100),
    "Votes: supporters more than opponents": ("vote_min_margin", 3, 0, 100),
    "Votes: days between votes": ("vote_gap_days", 7, 0, 60),
    "Rules RoE: changed by (1 Senate, 2 Admirals, 3 both)": ("rules_roe_votes", 1, 1, 3),
    "Rules Territory: changed by (1 Senate, 2 Admirals, 3 both)": ("rules_territory_votes", 1, 1, 3),
}
SETTING_RENAMES = {   # alter Name im Sheet -> neuer (der Bot benennt die Zeile beim nächsten Abgleich um)
    "Votes: minimum verified members": "Votes: minimum alliance members (in game)",
}
# Zeilen, die nicht mehr gelten: still ignoriert, nicht neu angelegt (2.2: Stunden je Zug kommen aus Regel 4.3)
SETTINGS_RETIRED = {"Territory draft: hours per turn"}
DEFAULT_SHEET_NAMES = {"Sheet1", "Tabellenblatt1", "Tabelle1", "Feuille 1", "Hoja 1", "Foglio1", "Blad1", "Лист1"}
MAX_TYPES = 25                                                        # Grenze eines Discord-Auswahlfelds
TAG_RE = re.compile(r"^[^\W_]{1,6}$")   # Buchstaben/Ziffern, auch Ø, Ä …
ID_RE = re.compile(r"^\d{17,20}$")
TRUE = {"yes", "y", "true", "x", "1", "ja", "✓", "✔"}
FALSE = {"no", "n", "false", "0", "nein", ""}


@dataclass(frozen=True)
class Alliance:
    name: str
    tag: str
    admiral_name: str
    admiral_id: Optional[int]          # None: gerade kein Admiral eingetragen
    deputy_name: str = ""
    deputy_id: Optional[int] = None


def _id(raw: str, where: str, errors: List[str], required: bool) -> Optional[int]:
    value = raw.strip().lstrip("'")
    if not value:
        if required:
            errors.append(f"{where}: Discord ID is missing")
        return None
    if ID_RE.fullmatch(value):
        return int(value)
    if re.fullmatch(r"[\d.,]+(e\+?\d+)?", value, re.I):
        errors.append(f"{where}: Discord ID \"{value}\" was turned into a number by Google - format the column as "
                      f"plain text and enter the ID again")
    else:
        errors.append(f"{where}: \"{value}\" is not a Discord ID (17-20 digits)")
    return None


def _norm(cell: str) -> str:
    return " ".join(cell.split()).casefold()


def _header_ok(row: List[str], expected: List[str]) -> bool:
    return [_norm(c) for c in row[:len(expected)]] == [_norm(c) for c in expected]


def parse_alliances(rows: List[List[str]]) -> Tuple[List[Alliance], List[str], List[str]]:
    """Zeilen des Blatts Alliances (inkl. Kopfzeile) -> (gültige Allianzen, Fehler, Kürzel fehlerhafter Zeilen).
    Ungültige Zeilen werden übersprungen - für ihre Kürzel gilt der letzte gültige Stand weiter (siehe cogs.sheet);
    doppelte Kürzel: nur die erste Zeile zählt."""
    if not rows or not _header_ok(rows[0], HEADERS[ALLIANCES]):
        raise ValueError("header")
    out, errors, seen, broken = [], [], set(), []
    for number, row in enumerate(rows[1:], start=2):
        cells = (row + [""] * 6)[:6]
        if not any(c.strip() for c in cells):
            continue
        where = f"{ALLIANCES} row {number}"
        name, tag = cells[0].strip(), cells[1].strip().strip("[]").upper()
        before = len(errors)
        if not TAG_RE.fullmatch(tag):
            errors.append(f"{where}: tag \"{cells[1].strip()}\" must be 1-6 letters or digits")
        elif tag in seen:
            errors.append(f"{where}: tag {tag} appears twice - only the first row counts")
        admiral_id = _id(cells[3], where + " (admiral)", errors, required=bool(cells[2].strip()))
        if admiral_id and not cells[2].strip():
            errors.append(f"{where}: admiral name is missing")
        deputy_id = _id(cells[5], where + " (deputy)", errors, required=bool(cells[4].strip()))
        if deputy_id and not cells[4].strip():
            errors.append(f"{where}: deputy name is missing")
        if len(errors) > before:
            if TAG_RE.fullmatch(tag) and tag not in seen:
                broken.append(tag)
            continue
        seen.add(tag)
        out.append(Alliance(name or tag, tag, cells[2].strip(), admiral_id, cells[4].strip(), deputy_id))
    return out, errors, broken


def parse_config(rows: List[List[str]]) -> Tuple[List[str], Dict[str, int], List[str]]:
    """Blatt Config -> (aktive Meldungsarten in Reihenfolge, Einstellungen, Fehler). Fehlende Einstellungen ->
    Standardwert; mehr als 25 aktive Arten -> die ersten 25."""
    if not rows or not _header_ok(rows[0], CONFIG_TYPES_HEADER) or \
            not _header_ok((rows[0] + [""] * 6)[4:6], CONFIG_SETTINGS_HEADER):
        raise ValueError("header")
    errors, types, settings = [], [], {key: default for key, default, *_ in SETTINGS.values()}
    seen: Dict[str, int] = {}                           # Einstellung -> erste Zeile (doppelte Zeilen gelten nicht)
    for number, row in enumerate(rows[1:], start=2):
        cells = (row + [""] * 6)[:6]
        name, active, order = cells[0].strip(), cells[1].strip().casefold(), cells[2].strip()
        if name:
            if active not in TRUE | FALSE:
                errors.append(f"{CONFIG} row {number}: \"Active\" must be yes or no (is \"{cells[1].strip()}\")")
            elif active in TRUE:
                try:
                    position = float(order.replace(",", ".")) if order else float(number)
                except ValueError:
                    errors.append(f"{CONFIG} row {number}: \"Order\" must be a number")
                    position = float(number)
                types.append((position, number, name))
        key, value = cells[4].strip(), cells[5].strip()
        if key:
            key = next((new for old, new in SETTING_RENAMES.items() if _norm(old) == _norm(key)), key)
            if any(_norm(old) == _norm(key) for old in SETTINGS_RETIRED):
                continue
            match = next((v for k, v in SETTINGS.items() if _norm(k) == _norm(key)), None)
            if match is None:
                errors.append(f"{CONFIG} row {number}: unknown setting \"{key}\"")
                continue
            setting, _default, low, high = match
            if setting in seen:
                errors.append(f"{CONFIG} row {number}: \"{key}\" is already in row {seen[setting]} - "
                              f"this row is ignored, please delete it")
                continue
            seen[setting] = number
            try:
                number_value = int(value)
                if not low <= number_value <= high:
                    raise ValueError
                settings[setting] = number_value
            except ValueError:
                errors.append(f"{CONFIG} row {number}: \"{key}\" must be a whole number from {low} to {high}")
    names, dupes = [], set()
    for _pos, _row, name in sorted(types):
        if name.casefold() in dupes:
            continue
        dupes.add(name.casefold())
        names.append(name)
    if len(names) > MAX_TYPES:
        errors.append(f"{CONFIG}: more than {MAX_TYPES} active report types - only the first {MAX_TYPES} are used")
        names = names[:MAX_TYPES]
    if not names:
        errors.append(f"{CONFIG}: no active report types")
    return names, settings, errors


def parse_ranking(rows: List[List[str]]) -> Tuple[List[Tuple[int, str]], List[str]]:
    """Blatt Territory Draft -> ([(Rang, Kürzel)] bis Rang 18, Fehler). Leere Allianz-Zellen werden übersprungen."""
    if not rows or not _header_ok(rows[0], HEADERS[TERRITORY][:3]):
        raise ValueError("header")
    out, errors, seen = [], [], set()
    for number, row in enumerate(rows[1:], start=2):
        cells = (row + [""] * 3)[:3]
        rank_text, tag = cells[0].strip(), cells[2].strip().strip("[]").upper()
        if not tag:
            continue
        try:
            rank = int(rank_text)
        except ValueError:
            errors.append(f"{TERRITORY} row {number}: rank \"{rank_text}\" is not a number")
            continue
        if not TAG_RE.fullmatch(tag):
            errors.append(f"{TERRITORY} row {number}: tag \"{cells[2].strip()}\" must be 1-6 letters or digits")
        elif tag in seen:
            errors.append(f"{TERRITORY} row {number}: {tag} appears twice")
        else:
            seen.add(tag)
            out.append((rank, tag))
    ranks = [r for r, _ in out]
    if sorted(ranks) != list(range(1, len(ranks) + 1)):
        errors.append(f"{TERRITORY}: ranks must be 1, 2, 3 … without gaps")
    return sorted(out), errors


def parse_qoda_history(rows: List[List[str]]) -> List[Tuple[str, str, str, List[str]]]:
    """Blatt Qoda History -> [(Saison, A, B, gepasst)] in Reihenfolge.
    Steht dieselbe Saison mehrfach im Blatt (z. B. doppelt angehängt), ersetzt der spätere Eintrag den früheren."""
    out = []
    index = {}
    for row in rows[1:]:
        cells = (row + [""] * 4)[:4]
        if not any(c.strip() for c in cells):
            continue
        season = cells[0].strip()
        passed = [p.strip().strip("[]").upper() for p in re.split(r"[,;/ ]+", cells[3]) if p.strip()]
        entry = (season, cells[1].strip().strip("[]").upper(), cells[2].strip().strip("[]").upper(), passed)
        key = season.casefold()
        if key and key in index:
            out[index[key]] = entry
        else:
            if key:
                index[key] = len(out)
            out.append(entry)
    return out


LOST_NOTE = "lost (dissolved/merged)"


def parse_qoda_lost(rows: List[List[str]]) -> Dict[str, Set[str]]:
    """Paket 4.2 (T9): Spalte „Note“ der Qoda History -> {Saison (casefold): weggefallene Halter}. Eintrag „[TAG] lost
    (dissolved/merged)“; im Blatt stehen sie als „passed“ (Format bleibt)."""
    out: Dict[str, Set[str]] = {}
    for row in rows[1:]:
        cells = (row + [""] * 5)[:5]
        for tag in re.findall(r"\[([^\]]+)\]\s*" + re.escape(LOST_NOTE), cells[4]):
            out.setdefault(cells[0].strip().casefold(), set()).add(tag.strip().upper())
    return out


QODA_WINDOW = 3      # „Had their turn“: die letzten 3 Seasons (6 Allianzen, 2 je Season)
QODA_BLOCK = 2       # Regel 3.1.1 „30 weeks“ = die letzten zwei Seasons (so auch 5.2.3)


def parse_qoda_tops(rows: List[List[str]]) -> Dict[str, List[str]]:
    """Blatt Qoda History, Spalte F „Top 6“ -> {Saison: Kürzel in Rangfolge beim Ranking}. Leere Zellen fehlen."""
    out = {}
    for row in rows[1:]:
        cells = (row + [""] * 6)[:6]
        season = cells[0].strip()
        tags = [x.strip().strip("[]").upper() for x in re.split(r"[,;·/ ]+", cells[5]) if x.strip().strip("[]")]
        if season and tags:
            out[season.casefold()] = tags
    return out


def qoda_rotation(history: List[Tuple[str, str, str, List[str]]],
                  ranking: List[str], top: int = 6) -> Tuple[List[str], set, Optional[str]]:
    """Stand der Qoda-Rotation (Regel 3, laufend - Nutzer 2026-12-24 statt „Lesart 1“ mit Neustart):
    -> (dran gewesen in den letzten QODA_WINDOW Seasons - gehalten oder gepasst, in Reihenfolge; gesperrt nach 3.1.1 =
    in den letzten QODA_BLOCK Seasons gehalten; erste Season des Fensters). ranking/top bleiben für die Aufrufer."""
    window = history[-QODA_WINDOW:]
    turn = list(dict.fromkeys(x for _s, a, b, _p in window for x in (a, b) if x))
    held = set()
    for _season, a, b, passed in history[-QODA_BLOCK:]:
        held |= {x for x in (a, b) if x and x not in passed}
    return turn, held, (window[0][0] if window else None)


def qoda_proposal(history: List[Tuple[str, str, str, List[str]]], ranking: List[str],
                  top: int = 6) -> Tuple[Optional[str], Optional[str]]:
    """Regel 3 laufend, Gleichstand nach Variante 2 (Nutzer 2026-12-24): aus den Top N (3.1) ohne die nach 3.1.1
    Gesperrten die zwei, die am längsten nicht dran waren (gepasst zählt als dran, nie dran = zuerst), bei Gleichstand
    der bessere Rang. A/B nach Rang (A = besserer Rang). ranking: Kürzel nach Rang. -> (A, B)."""
    top6 = ranking[:top]
    _turn, held, _start = qoda_rotation(history, ranking, top)
    last: Dict[str, int] = {}
    for i, (_s, a, b, _p) in enumerate(history):
        for x in (a, b):
            if x:
                last[x] = i
    chosen = sorted((t for t in top6 if t not in held), key=lambda t: (last.get(t, -1), top6.index(t)))[:2]
    pair = sorted(chosen, key=top6.index)
    return (pair + [None, None])[0], (pair + [None, None])[1]


def config_template() -> List[List[str]]:
    """Startinhalt des Blatts Config."""
    rows = [CONFIG_TYPES_HEADER + [""] + CONFIG_SETTINGS_HEADER]
    settings = list(SETTINGS.items())
    for i in range(max(len(DEFAULT_TYPES), len(settings))):
        row = [DEFAULT_TYPES[i], "yes", str(i + 1), ""] if i < len(DEFAULT_TYPES) else ["", "", "", ""]
        row += [settings[i][0], str(settings[i][1][1])] if i < len(settings) else ["", ""]
        rows.append(row)
    return rows


def ranking_rows(ranking) -> List[list]:
    """stfc.pro-Allianzen (stfc.AllianceInfo) -> Zeilen des Blatts Server Ranking. Zahlen bleiben Zahlen (Power
    ungekürzt), damit die Admins im Sheet damit rechnen können."""
    return [[a.rank or "", a.tag, a.name, a.power, a.players] for a in ranking]


# ----------------- Zugriff (gspread im Worker-Thread) -----------------
class SheetClient:
    def __init__(self, credentials_file: str, sheet_id: str):
        self.credentials_file, self.sheet_id = credentials_file, sheet_id
        self._sheet = None

    def _open(self):
        if self._sheet is None:
            import gspread                              # erst hier: Tests ohne Netz brauchen es nicht
            client = gspread.service_account(filename=self.credentials_file, http_client=gspread.BackOffHTTPClient)
            self._sheet = client.open_by_key(self.sheet_id)
        return self._sheet

    def _ensure_layout(self) -> List[str]:
        """Fehlende Blätter mit Kopfzeile anlegen (vorhandene bleiben unangetastet). Liefert die angelegten Namen."""
        sheet = self._open()
        existing = {w.title: w for w in sheet.worksheets()}
        created = []
        for title in (ALLIANCES, ROLES, REPORTS, MEMBERS, TERRITORY, QODA, VOTES, RANKING, CONFIG):
            if title in existing:
                if title == CONFIG:
                    self._add_missing_settings(existing[title])
                if title == QODA:
                    self._add_missing_qoda_columns(existing[title])
                continue
            if title == CONFIG:
                rows = config_template()
                ws = sheet.add_worksheet(title=title, rows=100, cols=6)
                ws.update(rows, "A1", value_input_option="RAW")
                ws.format("A1:F1", {"textFormat": {"bold": True}})
            else:
                header = HEADERS[title] + (ALLIANCE_EXTRA if title == ALLIANCES else [])
                ws = sheet.add_worksheet(title=title, rows=500, cols=len(header))
                for col in ID_COLUMNS[title]:
                    ws.format(f"{col}:{col}", {"numberFormat": {"type": "TEXT"}})
                if title == RANKING:                    # volle Zahl mit Tausenderpunkten, z. B. 409,449,379,946
                    ws.format("D:D", {"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}})
                ws.update([header], "A1", value_input_option="RAW")
                ws.format("1:1", {"textFormat": {"bold": True}})
            ws.freeze(rows=1)
            created.append(title)
        # leeres Google-Startblatt entfernen, sobald es eigene Blätter gibt (nie andere Blätter der Admins)
        for title, ws in existing.items():
            if created and title in DEFAULT_SHEET_NAMES and not any(any(c.strip() for c in r) for r in ws.get_all_values()):
                sheet.del_worksheet(ws)
        return created

    @staticmethod
    def _add_missing_qoda_columns(ws):
        """Älteres Blatt Qoda History (5 Spalten): Spalte „Top 6“ anhängen; vorhandene Zellen bleiben unangetastet."""
        header = HEADERS[QODA]
        first = ws.row_values(1)
        missing = [i for i in range(5, len(header)) if i >= len(first) or not first[i].strip()]
        if not missing:
            return
        if ws.col_count < len(header):
            ws.add_cols(len(header) - ws.col_count)
        for i in missing:
            ws.update([[header[i]]], f"{chr(ord('A') + i)}1", value_input_option="RAW")

    def _add_missing_settings(self, ws):
        """Neue Einstellungen (z. B. Fristen) in ein vorhandenes Blatt Config eintragen - mit Standardwert in die
        nächsten freien Zeilen der Spalten E-F; vorhandene Einträge bleiben unangetastet."""
        import gspread
        rows = ws.get_all_values()
        have = {_norm(r[4]) for r in rows[1:] if len(r) > 4 and r[4].strip()}
        renames = {_norm(old): new for old, new in SETTING_RENAMES.items()}
        renamed = []
        for i, r in enumerate(rows[1:], start=2):
            if len(r) > 4 and _norm(r[4]) in renames:
                target = renames[_norm(r[4])]
                if _norm(target) not in have:        # nicht umbenennen, wenn der neue Name schon existiert
                    renamed.append(gspread.Cell(i, 5, target))
                    have.add(_norm(target))
        if renamed:                                  # Wert bleibt, nur der Name ändert sich
            ws.update_cells(renamed, value_input_option="RAW")
            for cell in renamed:
                rows[cell.row - 1][4] = cell.value
        missing = [(name, str(default)) for name, (_k, default, *_r) in SETTINGS.items() if _norm(name) not in have]
        if not missing:
            return
        free = [i for i, r in enumerate(rows[1:], start=2) if len(r) <= 4 or not "".join(r[4:6]).strip()]
        free += list(range(len(rows) + 1, len(rows) + 1 + len(missing)))
        if free[len(missing) - 1] > ws.row_count:
            ws.add_rows(free[len(missing) - 1] - ws.row_count)
        cells = []
        for (name, default), row in zip(missing, free):
            cells += [gspread.Cell(row, 5, name), gspread.Cell(row, 6, default)]
        ws.update_cells(cells, value_input_option="RAW")

    def _values(self, title: str) -> List[List[str]]:
        return self._open().worksheet(title).get_all_values()

    def _write_rows(self, title: str, rows: List[List[str]]):
        self._open().worksheet(title).append_rows(rows, value_input_option="RAW")

    def _set_cells(self, title: str, key: str, values: Dict[str, str]) -> bool:
        """Zellen in der Zeile mit dem Schlüssel setzen (Alliances: Kürzel in B, RoE Reports: ID in A; Spalten nach
        Überschrift, fehlende Überschriften werden hinten angefügt). False, wenn die Zeile nicht (mehr) existiert."""
        ws = self._open().worksheet(title)
        rows = ws.get_all_values()
        header = rows[0] if rows else []
        col_key = KEY_COLUMNS[title]
        number = next((i for i, row in enumerate(rows[1:], start=2)
                       if len(row) > col_key and row[col_key].strip().strip("[]").upper() == key.upper()), None)
        if number is None:
            return False
        cells = []
        for col_name, value in values.items():
            col = next((i for i, h in enumerate(header) if _norm(h) == _norm(col_name)), None)
            if col is None:
                header.append(col_name)
                col = len(header) - 1
                if col >= ws.col_count:
                    ws.add_cols(col + 1 - ws.col_count)
                cells.append((1, col + 1, col_name))
            cells.append((number, col + 1, value))
        import gspread
        ws.update_cells([gspread.Cell(r, c, v) for r, c, v in cells], value_input_option="RAW")
        return True

    async def set_cells(self, title: str, key: str, values: Dict[str, str]) -> bool:
        return await asyncio.to_thread(self._set_cells, title, key, values)

    async def set_alliance_cells(self, tag: str, values: Dict[str, str]) -> bool:
        return await self.set_cells(ALLIANCES, tag, values)

    def _replace(self, title: str, rows: List[List[str]]):
        """Blatt komplett ersetzen: Kopfzeile + Zeilen (für die Ist-Zustand-Blätter)."""
        payload = [HEADERS[title]] + rows            # zuerst: ein Blatt ohne feste Kopfzeile wird nie geleert
        ws = self._open().worksheet(title)
        if len(payload) > ws.row_count:
            ws.add_rows(len(payload) - ws.row_count)
        ws.clear()                                   # auch die Kopfzeile: alte Spalten dürfen nicht stehen bleiben
        ws.update(payload, "A1", value_input_option="RAW")

    async def replace(self, title: str, rows: List[List[str]]):
        await asyncio.to_thread(self._replace, title, rows)

    async def ensure_layout(self) -> List[str]:
        return await asyncio.to_thread(self._ensure_layout)

    async def values(self, title: str) -> List[List[str]]:
        return await asyncio.to_thread(self._values, title)

    async def append_rows(self, title: str, rows: List[List[str]]):
        await asyncio.to_thread(self._write_rows, title, rows)
