"""
Filmscan - Aufloesungs-Inventur und Aussortieren kleiner Filme
==============================================================

Durchsucht eine Filmsammlung, ermittelt per ffprobe die Aufloesung jedes Films
und verschiebt alles unterhalb einer waehlbaren Grenze samt komplettem
Filmordner in einen Backup-Ordner.

Ergebnis sind zwei Dateien:
  * ein HTML-Bericht mit ANKLICKBAREN Links direkt auf den jeweiligen
    Filmordner - kein Suchen auf dem NAS mehr
  * eine CSV-Tabelle zum Sortieren in Excel (die Einkaufsliste fuers Upgrade)

Das Skript ist eigenstaendig und braucht das dv_remux-Paket NICHT.
Es liest hoechstens die Config des Remux-Tools, um Vorgabewerte zu finden.


WICHTIG: Ohne --echt passiert NICHTS. Der Trockenlauf ist die Vorgabe.

   p ython filmscan.py "Y:\\Shared Movies" --grenze 1080

Erst wenn der Bericht passt, den Aufruf wiederholen mit:

    python filmscan.py "Y:\\Shared Movies" --grenze 1080 ^
                       --backup "F:\\Upgrade noetig" --echt


Weitere Optionen:

    --grenze 720     nur SD-Material (576p, 480p) aussortieren
    --grenze 1080    alles unter 1080p aussortieren  (Vorgabe)
    --grenze 2160    auch 1080p aussortieren, nur 4K bleibt
    --bericht NAME   Basisname fuer HTML und CSV
    --ffprobe PFAD   ffprobe.exe, falls nichts in der Remux-Config steht
"""

import argparse
import csv
import html
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# --------------------------------------------------------------------------
# Einstellungen
# --------------------------------------------------------------------------

CONFIG_DATEI = Path("config") / "dv_remux_config.json"

VIDEO_ENDUNGEN = {".mkv", ".mp4", ".m2ts", ".ts", ".avi", ".mov", ".wmv", ".m4v"}

# Ordnernamen, deren Videos nie als Hauptfilm zaehlen.
# Zusaetzlich wird alles ignoriert, was mit "." beginnt (.actors, .deletedByTMM)
# oder "trickplay" im Namen hat (Jellyfins Vorschaubilder).
IGNORIER_ORDNER = {
    "trailer", "trailers", "sample", "samples", "extras", "featurette",
    "featurettes", "behind the scenes", "deleted scenes", "interviews",
    "scenes", "shorts", "other", "specials", "bonus",
}

# Videodateien unter dieser Groesse sind Trailer/Schnipsel, kein Hauptfilm
MIN_FILM_BYTES = 50 * 1024 * 1024        # 50 MB

BLOCK = 8 * 1024 * 1024                  # 8 MB Kopierpuffer

GRENZEN = (576, 720, 1080, 2160)


# --------------------------------------------------------------------------
# Kleine Helfer
# --------------------------------------------------------------------------

def sichere_ausgabe() -> None:
    """Verhindert Abstuerze, wenn Filmtitel Umlaute enthalten."""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def lies_config() -> dict:
    if not CONFIG_DATEI.exists():
        return {}
    try:
        with open(CONFIG_DATEI, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def finde_ffprobe(vorgabe, cfg: dict):
    """ffprobe suchen: Parameter > Remux-Config > PATH."""
    if vorgabe:
        p = Path(vorgabe)
        return p if p.exists() else None
    ffbin = cfg.get("ffbin")
    if ffbin:
        for name in ("ffprobe.exe", "ffprobe"):
            p = Path(ffbin) / name
            if p.exists():
                return p
    gefunden = shutil.which("ffprobe")
    return Path(gefunden) if gefunden else None


def gb(bytes_: int) -> float:
    return bytes_ / 1024**3


def ordner_groesse(ordner: Path) -> int:
    summe = 0
    for p in ordner.rglob("*"):
        try:
            if p.is_file():
                summe += p.stat().st_size
        except OSError:
            pass
    return summe


def als_link(pfad: Path) -> str:
    """Windows-Pfad in eine anklickbare file:///-Adresse umwandeln."""
    try:
        return pfad.resolve().as_uri()
    except Exception:
        return "file:///" + str(pfad).replace("\\", "/").replace(" ", "%20")


def anzeigename(ordner: Path, root: Path) -> str:
    """
    Name fuer Bericht und Konsole. Liegt der Film in einer Filmreihe
    ("Alien/Alien 3 (1992)"), wird die Reihe mit angezeigt - sonst stuende
    dort nur "Season 1" und man wuesste nicht, wozu das gehoert.
    """
    try:
        teile = ordner.relative_to(root).parts
    except ValueError:
        return ordner.name
    return " / ".join(teile[-2:]) if len(teile) > 1 else ordner.name


def ist_ignoriert(teil: str) -> bool:
    """True fuer Hilfsordner, die nie einen Hauptfilm enthalten."""
    klein = teil.lower()
    return (teil.startswith(".")
            or "trickplay" in klein
            or klein in IGNORIER_ORDNER)


# --------------------------------------------------------------------------
# Aufloesung ermitteln
# --------------------------------------------------------------------------

def frage_ffprobe(ffprobe: Path, datei: Path):
    """
    Liest Breite, Hoehe, Codec und Laufzeit aus.

    'V:0' (grosses V) waehlt den ersten echten Videostream und ueberspringt
    eingebettete Cover-Bilder - die wuerden sonst als 600x900-"Video" zaehlen
    und den Film als SD einstufen.
    """
    def _lauf(selektor):
        befehl = [
            str(ffprobe), "-v", "error",
            "-select_streams", selektor,
            "-show_entries", "stream=width,height,codec_name:format=duration",
            "-of", "json", str(datei),
        ]
        return subprocess.run(befehl, capture_output=True, text=True, timeout=120)

    try:
        ergebnis = _lauf("V:0")
        daten = json.loads(ergebnis.stdout or "{}")
        if not daten.get("streams"):
            ergebnis = _lauf("v:0")          # aeltere ffprobe-Versionen
            daten = json.loads(ergebnis.stdout or "{}")
    except Exception:
        return None

    streams = daten.get("streams") or []
    if not streams:
        return None

    s = streams[0]
    breite, hoehe = int(s.get("width") or 0), int(s.get("height") or 0)
    if breite <= 0 or hoehe <= 0:
        return None

    try:
        dauer = float((daten.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        dauer = 0.0

    return {"breite": breite, "hoehe": hoehe,
            "codec": s.get("codec_name") or "?", "dauer_min": dauer / 60}


def klassifiziere(breite: int, hoehe: int) -> int:
    """
    Ordnet eine Aufloesung einer Klasse zu (2160 / 1080 / 720 / 576 / 480).

    Geprueft wird zuerst die BREITE, weil Cinemascope-Filme in der Hoehe
    beschnitten sind: 1920x800 ist 1080p, obwohl 800 kleiner als 1080 ist.
    Die Hoehe dient als zweites Kriterium fuer anamorphe Faelle wie 1440x1080.
    Reihenfolge von oben nach unten ist wichtig, sonst landet 1440x1080
    faelschlich in der 720er-Klasse.
    """
    if breite >= 3200 or hoehe >= 2000:
        return 2160
    if breite >= 1800 or hoehe >= 1000:
        return 1080
    if breite >= 1200 or hoehe >= 700:
        return 720
    if breite >= 1000 or hoehe >= 560:
        return 576
    return 480


def klassenname(klasse: int) -> str:
    return "2160p (4K)" if klasse == 2160 else f"{klasse}p"


# --------------------------------------------------------------------------
# Sammlung einlesen
# --------------------------------------------------------------------------

def sammle_filme(root: Path, backup):
    """
    Findet Filmordner. Rueckgabe: Liste aus (Filmordner, Liste der Videodateien).

    Als Filmordner gilt der Ordner, in dem eine Videodatei liegt. Bei
    Filmreihen wie "Alien/Alien 3 (1992)/film.mkv" ist das korrekt der
    Unterordner, nicht die Reihe.

    Ein Video direkt im Root wird uebersprungen - sonst wuerde das Skript
    versuchen, die ganze Bibliothek zu verschieben.
    """
    kandidaten = {}
    root_videos = 0

    print("  Durchsuche Sammlung ...", end="", flush=True)

    for datei in root.rglob("*"):
        try:
            if not datei.is_file() or datei.suffix.lower() not in VIDEO_ENDUNGEN:
                continue
            if datei.stat().st_size < MIN_FILM_BYTES:
                continue
        except OSError:
            continue

        if backup is not None:
            try:
                datei.relative_to(backup)
                continue                       # liegt schon im Backup
            except ValueError:
                pass

        rel_teile = datei.relative_to(root).parts[:-1]
        if any(ist_ignoriert(t) for t in rel_teile):
            continue

        ordner = datei.parent
        if ordner == root:
            root_videos += 1
            continue

        kandidaten.setdefault(ordner, []).append(datei)

    print(f" {len(kandidaten)} Filmordner gefunden")
    if root_videos:
        print(f"  ! {root_videos} Videodatei(en) liegen direkt im Root und wurden ignoriert.")

    return sorted(kandidaten.items())


# --------------------------------------------------------------------------
# Verschieben
# --------------------------------------------------------------------------

def kopiere_baum(quelle: Path, ziel: Path, gesamt_bytes: int) -> bool:
    """Kopiert einen Ordner mit Fortschritt und prueft danach jede Dateigroesse."""
    kopiert = 0
    try:
        for quell_datei in sorted(quelle.rglob("*")):
            ziel_datei = ziel / quell_datei.relative_to(quelle)
            if quell_datei.is_dir():
                ziel_datei.mkdir(parents=True, exist_ok=True)
                continue
            ziel_datei.parent.mkdir(parents=True, exist_ok=True)
            with open(quell_datei, "rb") as fin, open(ziel_datei, "wb") as fout:
                while True:
                    chunk = fin.read(BLOCK)
                    if not chunk:
                        break
                    fout.write(chunk)
                    kopiert += len(chunk)
                    if gesamt_bytes:
                        print(f"\r      kopiere ... {kopiert / gesamt_bytes * 100:5.1f} %",
                              end="", flush=True)
            shutil.copystat(quell_datei, ziel_datei, follow_symlinks=False)
        print("\r      kopiere ... fertig      ")
    except Exception as e:
        print(f"\n      ! Kopierfehler: {e}")
        return False

    for quell_datei in quelle.rglob("*"):
        if not quell_datei.is_file():
            continue
        ziel_datei = ziel / quell_datei.relative_to(quelle)
        try:
            if not ziel_datei.exists() or ziel_datei.stat().st_size != quell_datei.stat().st_size:
                print(f"      ! Pruefung fehlgeschlagen bei {quell_datei.name}")
                return False
        except OSError as e:
            print(f"      ! Pruefung nicht moeglich: {e}")
            return False
    return True


def verschiebe_ordner(quelle: Path, ziel: Path):
    """
    Verschiebt einen Filmordner. Auf demselben Laufwerk ist das ein reines
    Umbenennen (Sekundenbruchteile), sonst wird kopiert, geprueft, geloescht.
    Rueckgabe: (erfolg, hinweis)
    """
    if ziel.exists():
        return False, "Ziel existiert bereits"
    ziel.parent.mkdir(parents=True, exist_ok=True)

    try:
        os.rename(str(quelle), str(ziel))
        return True, "umbenannt"
    except OSError:
        pass

    gesamt = ordner_groesse(quelle)
    print(f"      anderes Laufwerk - {gb(gesamt):.1f} GB werden kopiert")
    if not kopiere_baum(quelle, ziel, gesamt):
        shutil.rmtree(ziel, ignore_errors=True)
        return False, "Kopie fehlgeschlagen"
    try:
        shutil.rmtree(quelle)
    except Exception as e:
        return True, f"kopiert, Quelle nicht loeschbar: {e}"
    return True, "kopiert"


# --------------------------------------------------------------------------
# Berichte
# --------------------------------------------------------------------------

SPALTEN = ["Aktion", "Klasse", "Aufloesung", "Codec", "Groesse_GB",
           "Laufzeit_min", "Film", "Datei", "Pfad"]


def schreibe_csv(pfad: Path, zeilen: list) -> None:
    # utf-8-sig + Semikolon, damit deutsches Excel die Datei direkt richtig oeffnet
    with open(pfad, "w", encoding="utf-8-sig", newline="") as f:
        schreiber = csv.DictWriter(f, fieldnames=SPALTEN, delimiter=";",
                                   extrasaction="ignore")
        schreiber.writeheader()
        schreiber.writerows(zeilen)


FARBEN = {
    "AUSSORTIEREN": "#f85149", "VERSCHOBEN": "#f85149",
    "BEHALTEN": "#3fb950", "MEHRERE VIDEOS": "#d29922",
    "FEHLER": "#d29922",
}


def schreibe_html(pfad: Path, zeilen: list, kopf: dict, statistik: dict) -> None:
    """Baut einen eigenstaendigen HTML-Bericht mit anklickbaren Ordner-Links."""
    zellen = []
    for z in zeilen:
        farbe = next((v for k, v in FARBEN.items() if z["Aktion"].startswith(k)), "#8b949e")
        link = z.get("Link") or ""
        titel = html.escape(z["Film"])
        name = (f'<a href="{html.escape(link)}" title="{html.escape(z["Pfad"])}">{titel}</a>'
                if link else titel)
        # data-sort haelt den numerischen Wert fuers Sortieren
        zellen.append(
            "<tr>"
            f'<td><span class="tag" style="background:{farbe}22;color:{farbe}">'
            f'{html.escape(z["Aktion"])}</span></td>'
            f'<td data-sort="{z.get("_klasse", 0)}">{html.escape(str(z["Klasse"]))}</td>'
            f'<td>{html.escape(str(z["Aufloesung"]))}</td>'
            f'<td>{html.escape(str(z["Codec"]))}</td>'
            f'<td class="num" data-sort="{z.get("_bytes", 0)}">{html.escape(str(z["Groesse_GB"]))}</td>'
            f'<td class="num" data-sort="{z.get("Laufzeit_min") or 0}">{html.escape(str(z["Laufzeit_min"]))}</td>'
            f"<td>{name}</td>"
            "</tr>"
        )

    balken = []
    hoechster = max(statistik.values()) if statistik else 1
    for kl in sorted(statistik, reverse=True):
        breite = statistik[kl] / hoechster * 100
        balken.append(
            f'<div class="bar"><span class="lbl">{klassenname(kl)}</span>'
            f'<span class="track"><span class="fill" style="width:{breite:.1f}%"></span></span>'
            f'<span class="cnt">{statistik[kl]}</span></div>'
        )

    doc = f"""<!DOCTYPE html>
<html lang="de"><head><meta charset="utf-8">
<title>Filmscan - {html.escape(kopf['datum'])}</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin:0; padding:24px; background:#0d1117; color:#c9d1d9;
       font:14px/1.5 -apple-system,"Segoe UI",Roboto,sans-serif; }}
h1 {{ font-size:20px; margin:0 0 4px; color:#e6edf3; }}
.sub {{ color:#8b949e; font-size:13px; margin-bottom:20px; }}
.karten {{ display:flex; flex-wrap:wrap; gap:12px; margin-bottom:20px; }}
.karte {{ background:#161b22; border:1px solid #30363d; border-radius:8px;
          padding:12px 16px; min-width:150px; }}
.karte .k {{ color:#8b949e; font-size:12px; text-transform:uppercase;
             letter-spacing:.4px; }}
.karte .v {{ font-size:22px; color:#e6edf3; font-weight:600; margin-top:2px; }}
.panel {{ background:#161b22; border:1px solid #30363d; border-radius:8px;
          padding:16px; margin-bottom:20px; }}
.bar {{ display:flex; align-items:center; gap:10px; margin:5px 0; }}
.bar .lbl {{ width:90px; color:#8b949e; font-size:13px; }}
.bar .track {{ flex:1; height:9px; background:#21262d; border-radius:5px; overflow:hidden; }}
.bar .fill {{ display:block; height:100%; background:#58a6ff; }}
.bar .cnt {{ width:45px; text-align:right; color:#e6edf3; }}
#filter {{ width:100%; padding:9px 12px; background:#0d1117; color:#c9d1d9;
           border:1px solid #30363d; border-radius:6px; font-size:14px;
           margin-bottom:12px; }}
#filter:focus {{ outline:none; border-color:#58a6ff; }}
table {{ width:100%; border-collapse:collapse; }}
th {{ text-align:left; padding:9px 10px; background:#161b22; color:#8b949e;
      font-size:12px; text-transform:uppercase; letter-spacing:.4px;
      border-bottom:1px solid #30363d; cursor:pointer; user-select:none;
      position:sticky; top:0; }}
th:hover {{ color:#58a6ff; }}
td {{ padding:8px 10px; border-bottom:1px solid #21262d; }}
tr:hover td {{ background:#161b22; }}
td.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
a {{ color:#58a6ff; text-decoration:none; }}
a:hover {{ text-decoration:underline; }}
.tag {{ display:inline-block; padding:2px 8px; border-radius:20px;
        font-size:11px; font-weight:600; white-space:nowrap; }}
.hinweis {{ color:#8b949e; font-size:12px; margin-top:16px; }}
</style></head><body>

<h1>Filmscan</h1>
<div class="sub">{html.escape(kopf['modus'])} &middot; {html.escape(kopf['datum'])}<br>
{html.escape(kopf['root'])}</div>

<div class="karten">
  <div class="karte"><div class="k">Filme</div><div class="v">{kopf['gesamt']}</div></div>
  <div class="karte"><div class="k">{html.escape(kopf['label_klein'])}</div>
       <div class="v" style="color:#f85149">{kopf['klein']}</div></div>
  <div class="karte"><div class="k">Behalten</div>
       <div class="v" style="color:#3fb950">{kopf['behalten']}</div></div>
  <div class="karte"><div class="k">Betroffen</div>
       <div class="v">{kopf['gb']:.0f} GB</div></div>
</div>

<div class="panel"><strong>Verteilung der Sammlung</strong>{''.join(balken)}</div>

<input id="filter" placeholder="Filtern - Titel, Aufloesung oder Codec eingeben ...">

<table id="tab"><thead><tr>
<th>Aktion</th><th>Klasse</th><th>Aufloesung</th><th>Codec</th>
<th>GB</th><th>Min</th><th>Film (anklickbar)</th>
</tr></thead><tbody>
{''.join(zellen)}
</tbody></table>

<div class="hinweis">
Ein Klick auf den Filmtitel oeffnet den Ordner direkt.<br>
Spalten lassen sich durch Klick auf die Ueberschrift sortieren.
</div>

<script>
const tab = document.getElementById('tab');

// Filter: blendet Zeilen aus, die den Suchtext nicht enthalten
document.getElementById('filter').addEventListener('input', e => {{
  const q = e.target.value.toLowerCase();
  for (const tr of tab.tBodies[0].rows)
    tr.style.display = tr.innerText.toLowerCase().includes(q) ? '' : 'none';
}});

// Sortieren: data-sort hat Vorrang (numerisch), sonst wird Text verglichen
tab.tHead.addEventListener('click', e => {{
  const th = e.target.closest('th');
  if (!th) return;
  const i = [...th.parentNode.children].indexOf(th);
  const auf = !(th.dataset.auf === 'true');
  th.dataset.auf = auf;
  const zeilen = [...tab.tBodies[0].rows];
  zeilen.sort((a, b) => {{
    const za = a.cells[i], zb = b.cells[i];
    const na = za.dataset.sort, nb = zb.dataset.sort;
    if (na !== undefined && nb !== undefined)
      return (auf ? 1 : -1) * (parseFloat(na) - parseFloat(nb));
    return (auf ? 1 : -1) * za.innerText.localeCompare(zb.innerText, 'de');
  }});
  zeilen.forEach(z => tab.tBodies[0].appendChild(z));
}});
</script>
</body></html>"""

    with open(pfad, "w", encoding="utf-8") as f:
        f.write(doc)


# --------------------------------------------------------------------------
# Hauptprogramm
# --------------------------------------------------------------------------

def main() -> int:
    sichere_ausgabe()

    p = argparse.ArgumentParser(
        description="Filme nach Aufloesung inventarisieren und kleine aussortieren")
    p.add_argument("root", nargs="?", default=None,
                   help="Wurzelordner der Sammlung (Vorgabe: 'root' aus der Remux-Config)")
    p.add_argument("--grenze", type=int, default=1080, choices=GRENZEN,
                   help="Alles UNTER dieser Klasse wird aussortiert (Vorgabe 1080)")
    p.add_argument("--backup", default=None,
                   help="Zielordner fuer die aussortierten Filme (nur fuer --echt noetig)")
    p.add_argument("--bericht", default=None, help="Basisname fuer HTML und CSV")
    p.add_argument("--ffprobe", default=None, help="Pfad zu ffprobe.exe")
    p.add_argument("--echt", action="store_true",
                   help="Wirklich verschieben. Ohne diesen Schalter passiert nichts.")
    args = p.parse_args()

    cfg = lies_config()

    root_str = args.root or cfg.get("root")
    if not root_str:
        print("  ! Kein Ordner angegeben und kein 'root' in der Config gefunden.")
        return 1
    root = Path(root_str)
    if not root.is_dir():
        print(f"  ! Ordner nicht erreichbar: {root}")
        return 1

    backup = Path(args.backup) if args.backup else None
    if args.echt and backup is None:
        print("  ! Fuer --echt wird --backup gebraucht.")
        return 1

    ffprobe = finde_ffprobe(args.ffprobe, cfg)
    if ffprobe is None:
        print("  ! ffprobe nicht gefunden. Mit --ffprobe den Pfad angeben.")
        return 1

    basis = Path(args.bericht) if args.bericht else Path(
        f"filmscan_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    html_pfad = basis.with_suffix(".html")
    csv_pfad = basis.with_suffix(".csv")

    modus = ("ECHTLAUF - es wird verschoben" if args.echt
             else "TROCKENLAUF - es wird nichts verschoben")

    print("=" * 68)
    print("  FILMSCAN")
    print("=" * 68)
    print(f"  Modus:   {modus}")
    print(f"  Ordner:  {root}")
    print(f"  Grenze:  alles unter {klassenname(args.grenze)} wird aussortiert")
    if backup:
        print(f"  Backup:  {backup}")
    print(f"  ffprobe: {ffprobe}")
    print("=" * 68)

    filme = sammle_filme(root, backup)
    if not filme:
        print("  Keine Filme gefunden.")
        return 0

    zeilen = []
    zaehler = {"behalten": 0, "klein": 0, "mehrere": 0, "fehler": 0}
    statistik = {}
    bytes_klein = 0

    print()
    for nr, (ordner, videos) in enumerate(filme, start=1):
        titel = anzeigename(ordner, root)
        print(f"  [{nr:>4}/{len(filme)}] {titel}")

        videodatei = max(videos, key=lambda v: v.stat().st_size)
        info = frage_ffprobe(ffprobe, videodatei)

        if info is None:
            print("      ! Aufloesung nicht lesbar - uebersprungen")
            zaehler["fehler"] += 1
            zeilen.append({"Aktion": "FEHLER", "Klasse": "-", "Aufloesung": "-",
                           "Codec": "-", "Groesse_GB": "-", "Laufzeit_min": "-",
                           "Film": titel, "Datei": videodatei.name,
                           "Pfad": str(ordner), "Link": als_link(ordner)})
            continue

        klasse = klassifiziere(info["breite"], info["hoehe"])
        statistik[klasse] = statistik.get(klasse, 0) + 1
        groesse = ordner_groesse(ordner)
        aufloesung = f"{info['breite']}x{info['hoehe']}"
        zu_klein = klasse < args.grenze

        # Sicherung: mehrere grosse Videos im selben Ordner bedeuten eine Serie
        # oder eine Sammlung. Den ganzen Ordner zu verschieben waere falsch -
        # gemessen wurde ja nur die groesste Datei.
        if len(videos) > 1:
            print(f"      {aufloesung:>11} -> {klassenname(klasse):<11} "
                  f"! {len(videos)} Videos im Ordner - NICHT angefasst")
            zaehler["mehrere"] += 1
            aktion = f"MEHRERE VIDEOS ({len(videos)})"
        elif not zu_klein:
            print(f"      {aufloesung:>11} -> {klassenname(klasse):<11} "
                  f"{info['codec']:<6} {gb(groesse):6.1f} GB   behalten")
            zaehler["behalten"] += 1
            aktion = "BEHALTEN"
        else:
            print(f"      {aufloesung:>11} -> {klassenname(klasse):<11} "
                  f"{info['codec']:<6} {gb(groesse):6.1f} GB   AUSSORTIEREN")
            bytes_klein += groesse
            zaehler["klein"] += 1
            if not args.echt:
                aktion = "AUSSORTIEREN (simuliert)"
            else:
                # Unterordner-Struktur im Backup beibehalten - verhindert
                # Kollisionen bei gleich benannten Filmen aus Filmreihen.
                ziel = backup / ordner.relative_to(root)
                erfolg, hinweis = verschiebe_ordner(ordner, ziel)
                if erfolg:
                    print(f"      -> {ziel}  ({hinweis})")
                    aktion = "VERSCHOBEN"
                    ordner = ziel                  # Link zeigt aufs neue Ziel
                else:
                    print(f"      ! nicht verschoben: {hinweis}")
                    zaehler["klein"] -= 1
                    zaehler["fehler"] += 1
                    aktion = f"FEHLER ({hinweis})"

        zeilen.append({
            "Aktion": aktion,
            "Klasse": klassenname(klasse),
            "Aufloesung": aufloesung,
            "Codec": info["codec"],
            "Groesse_GB": f"{gb(groesse):.2f}".replace(".", ","),
            "Laufzeit_min": f"{info['dauer_min']:.0f}",
            "Film": titel,
            "Datei": videodatei.name,
            "Pfad": str(ordner),
            "Link": als_link(ordner),
            "_klasse": klasse,
            "_bytes": groesse,
        })

    # --- Berichte schreiben ----------------------------------------------
    kopf = {
        "modus": modus,
        "datum": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "root": str(root),
        "gesamt": len(filme),
        "klein": zaehler["klein"],
        "behalten": zaehler["behalten"],
        "gb": gb(bytes_klein),
        "label_klein": ("Verschoben" if args.echt
                        else f"Unter {klassenname(args.grenze)}"),
    }
    try:
        schreibe_html(html_pfad, zeilen, kopf, statistik)
        schreibe_csv(csv_pfad, zeilen)
    except Exception as e:
        print(f"\n  ! Bericht konnte nicht geschrieben werden: {e}")

    # --- Zusammenfassung --------------------------------------------------
    print("\n" + "=" * 68)
    print("  ZUSAMMENFASSUNG")
    print("=" * 68)
    for kl in sorted(statistik, reverse=True):
        print(f"    {klassenname(kl):<12} {statistik[kl]:>5} Filme")
    print()
    print(f"  Behalten:        {zaehler['behalten']:>5}")
    print(f"  Unter Grenze:    {zaehler['klein']:>5}   ({gb(bytes_klein):.1f} GB)")
    print(f"  Mehrere Videos:  {zaehler['mehrere']:>5}   (nicht angefasst)")
    print(f"  Fehler:          {zaehler['fehler']:>5}")
    print(f"\n  Bericht: {html_pfad.resolve()}")
    print(f"  Tabelle: {csv_pfad.resolve()}")

    if not args.echt and zaehler["klein"]:
        print("\n  Das war ein TROCKENLAUF - es wurde nichts angefasst.")
        print("  Zum wirklichen Verschieben denselben Aufruf wiederholen und")
        print('  --backup "<Zielordner>" --echt anhaengen.')
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())