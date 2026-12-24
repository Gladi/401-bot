"""
401-Bot - Screenshot der stfc.pro-Serverseite zum Ranking (Regel 2.2.2/2.2.3) und Tabelle der Rangliste.

Beim Einfrieren macht der Bot mit Chromium (ohne Fenster) ein Bild von https://stfc.pro/servers/401 - wie die Admins
bisher von Hand (Ablauf 2026-12-09). Das Bild wird je Ranking gespeichert und beim Draft-Start erneut gepostet (der
Start leert den Kanal). Ohne Chromium oder bei einem Fehler: kein Bild, Grund zurück (der Aufrufer meldet es).
"""
import asyncio
import logging
import os
import shutil
import tempfile
from typing import List, Optional, Sequence, Tuple

log = logging.getLogger("bot401.snapshot")

URL = "https://stfc.pro/servers/401"
WIDTH, HEIGHT = 1400, 2600          # Fenster: Kopf der Seite + Top 25 der Serverrangliste
CROP_HEIGHT = 2225                   # ohne Fußzeile (wie 2026-12-09)
TIMEOUT = 90                         # Sekunden für Chromium
WAIT_MS = 15000                      # Seite lädt die Tabelle per Skript nach
FILENAME = "stfc-401-ranking.png"
KEEP = 6                             # so viele gespeicherte Bilder bleiben liegen
BROWSERS = ("chromium", "chromium-browser", "google-chrome")


def browser() -> Optional[str]:
    """Pfad zu Chromium (BOT401_CHROMIUM überschreibt), sonst None."""
    own = os.environ.get("BOT401_CHROMIUM", "").strip()
    if own:
        return own if os.path.exists(own) else None
    return next((p for p in map(shutil.which, BROWSERS) if p), None)


def data_dir() -> str:
    from bot401 import db
    return os.path.join(os.path.dirname(os.path.abspath(db.DB_FILE)), "ranking-shots")


def path_for(ranking_id: int) -> str:
    return os.path.join(data_dir(), f"ranking-{int(ranking_id)}.png")


def stored(ranking_id: Optional[int]) -> Optional[str]:
    """Gespeichertes Bild dieses Rankings oder None."""
    if not ranking_id:
        return None
    path = path_for(ranking_id)
    return path if os.path.isfile(path) and os.path.getsize(path) > 0 else None


def prune(keep: int = KEEP):
    """Nur die neuesten keep Bilder behalten."""
    folder = data_dir()
    try:
        files = sorted((os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".png")),
                       key=os.path.getmtime, reverse=True)
    except OSError:
        return
    for old in files[keep:]:
        try:
            os.remove(old)
        except OSError:
            pass


def _crop(src: str, dst: str):
    from PIL import Image
    with Image.open(src) as im:
        box = (0, 0, min(im.width, WIDTH), min(im.height, CROP_HEIGHT))
        im.crop(box).save(dst, optimize=True)


async def take(ranking_id: int, url: str = URL) -> Tuple[Optional[str], str]:
    """Screenshot für dieses Ranking -> (Pfad, "") oder (None, Grund)."""
    exe = browser()
    if exe is None:
        return None, "chromium not installed"
    os.makedirs(data_dir(), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bot401-shot-") as tmp:
        raw = os.path.join(tmp, "shot.png")
        args = [exe, "--headless", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--hide-scrollbars",
                "--no-first-run", "--no-default-browser-check", f"--user-data-dir={os.path.join(tmp, 'profile')}",
                f"--window-size={WIDTH},{HEIGHT}", f"--virtual-time-budget={WAIT_MS}", f"--screenshot={raw}", url]
        env = dict(os.environ, HOME=tmp)
        try:
            proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.DEVNULL,
                                                        stderr=asyncio.subprocess.DEVNULL, env=env)
        except OSError as exc:
            return None, f"chromium did not start ({type(exc).__name__})"
        try:
            await asyncio.wait_for(proc.wait(), TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return None, f"timeout after {TIMEOUT} s"
        if not os.path.isfile(raw) or os.path.getsize(raw) == 0:
            return None, f"no image (exit code {proc.returncode})"
        dst = path_for(ranking_id)
        try:
            await asyncio.to_thread(_crop, raw, dst)
        except Exception as exc:  # noqa: BLE001 - kaputtes Bild
            log.warning("Screenshot nicht zuschneidbar: %s", exc)
            return None, "image could not be processed"
    await asyncio.to_thread(prune)
    return dst, ""


def power(value) -> str:
    try:
        return f"{float(value) / 1e9:.2f}B"
    except (TypeError, ValueError):
        return "–"


def table(entries: Sequence[dict], bands: Sequence[Sequence[int]], alliance: str = "Alliance",
          power_head: str = "Power", width: int = 18) -> str:
    """Rangliste als Codeblock-Tabelle (#, Srv = Platz auf dem Server, Tag, Alliance, Power, TT = Gebiete); eine
    Leerzeile zwischen den Bändern, Ränge ohne Gebiete mit „–“."""
    def count_for(rank: int) -> Optional[int]:
        return next((n for lo, hi, n in bands if lo <= rank <= hi), None)

    tag_w = max([3] + [len(str(e.get("tag", ""))) for e in entries])
    lines: List[str] = [f"{'#':>2}  {'Srv':>3}  {'Tag':<{tag_w}}  {alliance[:width]:<{width}}  {power_head:>8}  TT"]
    last_band = None
    for e in entries:
        rank = int(e["rank"])
        band = next((i for i, (lo, hi, _n) in enumerate(bands) if lo <= rank <= hi), None)
        if last_band is not None and band != last_band:
            lines.append("")
        last_band = band
        count = count_for(rank)
        srv = e.get("server_rank") or "–"
        name = str(e.get("name") or e.get("tag") or "")[:width]
        lines.append(f"{rank:>2}  {srv:>3}  {e['tag']:<{tag_w}}  {name:<{width}}  {power(e.get('power')):>8}  "
                     f"{count if count else '–':>2}")
    return "\n".join(lines)
