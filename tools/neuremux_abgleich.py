"""
Neuremux-Abgleich - welche alten MP4s muessen nochmal durch das Tool?
=====================================================================

Hintergrund: Die ersten Filme wurden ab dem 1. Mai 2026 mit v5.0 des Remux-
Tools umgewandelt. Seitdem wurden mehrere Fehler behoben, die man den fertigen
MP4s nicht ansieht:

  * v5.9.2  (06.08.) - Profil 5 wird nativ belassen; davor entstanden MP4s
                        mit falscher Signalisierung, die am TV nicht starten
  * v5.12.0 (30.08.) - Plausibilitaetspruefung; davor konnte ein abgebrochener
                        Lauf trotzdem "Remux erfolgreich" melden
                      - Forced- und Vollspur derselben Sprache verdraengten
                        sich bei der SRT-Extraktion
  * v5.12.1 (31.08.) - --edit-config-Falle bei Profil 7 (dovi_tool 2.3.3)

Das Tool selbst schreibt keine Versionskennung in die MP4. Dieses Skript
vergleicht deshalb jede gesicherte Original-MKV (F:\\Movies\\old MKV) mit der
zugehoerigen MP4 in der Bibliothek (Y:\\Shared Movies) und prueft TECHNISCH,
ob die MP4 so aussieht, wie das heutige Tool sie bauen wuerde.

Geprueft wird pro Film:
  1. Dolby-Vision-Signalisierung   (Profil der Quelle vs. Sample-Entry, Box
                                     und Profil in der MP4)
  2. Laengen                        (MP4-Video so lang wie die Quelle? Jede
                                     Tonspur so lang wie das Video?)
  3. Tonspuren                      (gleich viele wie in der MKV?)
  4. Untertitel                     (Textspuren der MKV als SRT vorhanden?
                                     Forced-Spur vorhanden, wenn die MKV eine hat?)
  5. faststart                      (moov-Atom vor mdat?)
  6. Alter der MP4                  (vor dem Stichtag entstanden?)

Ergebnis sind zwei Dateien:
  * HTML-Bericht mit anklickbaren Links auf den jeweiligen Filmordner
  * CSV-Tabelle zum Sortieren in Excel

STUFE 1 (Pruefen) ist NUR LESEND. Es veraendert keine einzige Datei.

STUFE 2 (Austausch, --austausch) arbeitet die CSV ab - und zwar NUR die
Zeilen mit NEU REMUXEN = ja. Wer einen Film nicht anfassen will, setzt in
der CSV das Urteil auf "nein" oder loescht die Zeile. Pro Film:

  1. MKV aus dem Sicherungsordner in einen LOKALEN Arbeitsordner kopieren
     (mit movie.nfo), das Original in "old MKV" bleibt unangetastet
  2. den normalen Einzelordner-Worker des Remux-Tools auf diesen Ordner
     laufen lassen (mit deinen Einstellungen aus config/dv_remux_config.json:
     Untertitel, NFO, DTS->E-AC3). Die MKV geht also einmal von F: nach
     lokal, die MP4 einmal lokal auf den Server - NAS und Jellyfin sehen
     nichts vom Zwischenschritt
  3. nur wenn der Worker "remuxed" und die Plausibilitaetspruefung gruen
     meldet: alte MP4 + SRTs loeschen (oder mit --sicherung / Haekchen in der
     GUI wegsichern), neue Dateien unter Tmp-Namen hochladen und per os.replace
     auf den Endnamen ziehen (Jellyfin sieht genau ein Ereignis je Datei)
  4. Ergebnis in die CSV zurueckschreiben: "erledigt" bzw. "fehlgeschlagen"
     - ein zweiter Lauf ueberspringt erledigte Filme automatisch

Schlaegt der Remux fehl, wird auf dem Server NICHTS veraendert.
Ohne --echt ist auch Stufe 2 ein Trockenlauf und zeigt nur den Plan.

Aufruf:

    python tools/abgleich/neuremux_abgleich.py            -> oeffnet die kleine GUI

    python tools/abgleich/neuremux_abgleich.py --cli      -> Konsole mit Vorgabewerten
                                                    (aus config/dv_remux_config.json)

    python tools/abgleich/neuremux_abgleich.py --old "F:\\Movies\\old MKV" ^
                                      --ziel "Y:\\Shared Movies" --ziel "U:\\Movies" ^
                                      --stichtag 2026-04-01

Mehrere Ordner: --ziel bzw. --old einfach mehrfach angeben (oder mit ";"
getrennt). Die Bibliothek liegt aus Platzgruenden auf zwei Laufwerken,
die MP4 zu einer MKV wird in ALLEN angegebenen Bibliotheken gesucht.

Stufe 2:

    python tools/abgleich/neuremux_abgleich.py --austausch            (Plan)
    python tools/abgleich/neuremux_abgleich.py --austausch --echt     (los)
    --csv PFAD          andere Arbeitsliste (Vorgabe: der letzte Bericht)
    --sicherung PFAD    alte MP4s dorthin sichern statt loeschen (Vorgabe: loeschen,
                        die Original-MKV liegt ja weiterhin in old MKV)
    --arbeitsordner P   lokaler Arbeitsordner (Vorgabe: lokale_kopie_pfad aus
                        der Config, sonst der Temp-Ordner)
    --nochmal           Zeilen "fehlgeschlagen: ..." erneut versuchen

Weitere Optionen:

    --filter TEXT     nur Filme, deren Name TEXT enthaelt (fuer schnelle Tests)
    --bericht NAME    Basisname fuer HTML und CSV (Vorgabe: neuremux_abgleich,
                      Ablage im Ordner tools/abgleich/ neben dem Skript)
    --ffprobe PFAD    ffprobe.exe, falls nichts in der Remux-Config steht
    --ohne-datum      Stichtag ignorieren, nur technisch pruefen
    --toleranz SEK    ab wie viel Sekunden Differenz Ton/Video als
                      abgeschnitten gilt (Vorgabe 15 - Abspann ohne Ton ist
                      normal; wirkt in Stufe 1 UND im Remux-Worker)

Urteile in der Spalte NEU REMUXEN:
    ja              mindestens ein technischer Grund gefunden
    nein            alles in Ordnung
    Quelle defekt   die MKV selbst ist kaputt - neu remuxen bringt nichts,
                    der Film muss neu beschafft werden
    keine MP4       zur MKV wurde in der Bibliothek keine MP4 gefunden
    nicht lesbar    ffprobe konnte MKV oder MP4 nicht lesen
"""

import argparse
import csv
import html
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from datetime import datetime, date
from pathlib import Path

# --------------------------------------------------------------------------
# Einstellungen
# --------------------------------------------------------------------------

# Das Skript liegt in tools/abgleich/, das Projekt zwei Ebenen hoeher.
PROJEKT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DATEI = PROJEKT_ROOT / "config" / "dv_remux_config.json"

OLD_MKV_VORGABE  = [Path(r"F:\Movies\old MKV")]
SICHERUNG_VORGABE = Path(r"F:\Movies\ersetzt")   # alte MP4s landen hier (Stufe 2)
ZIEL_VORGABE     = [Path(r"Y:\Shared Movies"), Path(r"U:\Movies")]
GUI_CONFIG       = Path(__file__).resolve().parent / "neuremux_abgleich_gui.json"
STICHTAG_VORGABE = date(2026, 4, 1)    # MP4s vor diesem Datum gelten als "alt"

# Wie viel Sekunden duerfen Quelle und MP4 abweichen, bevor es zaehlt
# (gleicher Wert wie DAUER_TOLERANZ_S in dv_remux/pipeline.py). Meist fehlt
# der Ton nur in den letzten Sekunden des Abspanns - das ist kein Defekt.
DAUER_TOLERANZ_S = 15.0

# Untertitel-Codecs, die das Remux-Tool als .srt extrahiert
# (gleiche Menge wie TEXT_CODECS in dv_remux/konstanten.py).
TEXT_CODECS = {"subrip", "ass", "ssa", "webvtt", "mov_text", "text", "srt"}

# Namen der Dolby-Vision-Konfigurationsboxen in einer MP4.
DV_BOX_TYPEN = (b"dvcC", b"dvvC")


# --------------------------------------------------------------------------
# Kleine Helfer
# --------------------------------------------------------------------------

def konsole_utf8():
    """Windows-Konsole auf UTF-8 stellen, sonst stolpert print() ueber Umlaute."""
    if hasattr(sys.stdout, "reconfigure"):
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


def hms(sekunden) -> str:
    """Sekunden als h:mm:ss - fuer Menschen lesbar."""
    if sekunden is None:
        return "?"
    s = int(round(sekunden))
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def als_link(pfad: Path) -> str:
    """Windows-Pfad in eine anklickbare file:///-Adresse umwandeln."""
    try:
        return pfad.resolve().as_uri()
    except Exception:
        return "file:///" + str(pfad).replace("\\", "/").replace(" ", "%20")


def dauer_aus_tag(text) -> float:
    """
    mkvmerge schreibt Spurdauern als Tag "DURATION" im Format
    "02:37:12.345000000". Daraus Sekunden machen. Bei Unsinn -> None.
    """
    if not text:
        return None
    try:
        teile = str(text).split(":")
        h, m = int(teile[0]), int(teile[1])
        s = float(teile[2])
        return h * 3600 + m * 60 + s
    except Exception:
        return None


# --------------------------------------------------------------------------
# ffprobe - alles in EINEM Aufruf pro Datei
# --------------------------------------------------------------------------

def probe(ffprobe: Path, datei: Path) -> dict:
    """
    Liest Format und alle Streams einer Datei. Nur der Header wird gelesen,
    das geht auch bei 70-GB-Dateien in Sekundenbruchteilen.
    Gibt {} zurueck, wenn ffprobe scheitert.
    """
    befehl = [str(ffprobe), "-v", "quiet", "-print_format", "json",
              "-show_format", "-show_streams", str(datei)]
    try:
        erg = subprocess.run(befehl, capture_output=True, text=True,
                             encoding="utf-8", errors="replace",
                             check=True, timeout=120)
        return json.loads(erg.stdout)
    except Exception:
        return {}


def dv_profil_aus_frames(ffprobe: Path, datei: Path):
    """
    Fallback fuer aeltere ffprobe-Versionen, die die DV-Daten nicht auf
    Stream-Ebene liefern: den ersten Frame ansehen.
    """
    befehl = [str(ffprobe), "-v", "quiet", "-print_format", "json",
              "-read_intervals", "%+#1", "-show_frames",
              "-select_streams", "v:0", str(datei)]
    try:
        erg = subprocess.run(befehl, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=60)
        if erg.returncode != 0:
            return None, None
        for frame in json.loads(erg.stdout).get("frames", []):
            p, c = dv_aus_side_data(frame.get("side_data_list", []))
            if p is not None:
                return p, c
    except Exception:
        pass
    return None, None


def dv_aus_side_data(side_data_list: list):
    """
    Dolby-Vision-Profil und Kompatibilitaets-ID aus einer side_data-Liste.
    Gibt (profil, compat_id) zurueck, beides None wenn kein DV.
    """
    for entry in side_data_list:
        typ = str(entry.get("side_data_type", "")).upper()
        if "DOVI" not in typ and "DOLBY" not in typ:
            continue
        profil = compat = None
        try:
            profil = int(entry["dv_profile"])
        except (KeyError, ValueError, TypeError):
            pass
        try:
            compat = int(entry["dv_bl_signal_compatibility_id"])
        except (KeyError, ValueError, TypeError):
            pass
        # compat 0 ohne Profilangabe ist das typische Bild von Profil 5
        if profil is None and compat == 0:
            profil = 5
        return profil, compat
    return None, None


def werte_aus(ffprobe: Path, datei: Path, daten: dict) -> dict:
    """
    Aus dem rohen ffprobe-JSON die Werte ziehen, die der Vergleich braucht.
    """
    info = {
        "video_dauer": None, "container_dauer": None,
        "video_tag": "", "dv_profil": None, "dv_compat": None,
        "audio": [],          # [{"sprache":..., "dauer":...}, ...]
        "text_subs": [],      # [{"sprache":..., "forced": bool}, ...]
    }
    try:
        info["container_dauer"] = float(daten.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        pass

    def dauer(stream):
        roh = stream.get("duration")
        if roh is not None:
            try:
                return float(roh)
            except (TypeError, ValueError):
                pass
        return dauer_aus_tag(stream.get("tags", {}).get("DURATION"))

    erstes_video = True
    for s in daten.get("streams", []):
        typ = s.get("codec_type")
        tags = s.get("tags", {})
        if typ == "video" and erstes_video:
            # Nur der erste Videostream zaehlt - ein Cover-Bild (MJPEG)
            # meldet ffprobe ebenfalls als "video".
            erstes_video = False
            info["video_dauer"] = dauer(s)
            info["video_tag"]   = (s.get("codec_tag_string") or "").strip("\x00")
            p, c = dv_aus_side_data(s.get("side_data_list", []))
            if p is None:
                p, c = dv_profil_aus_frames(ffprobe, datei)
            info["dv_profil"], info["dv_compat"] = p, c
        elif typ == "audio":
            info["audio"].append({"sprache": tags.get("language", "und"),
                                  "dauer": dauer(s)})
        elif typ == "subtitle" and s.get("codec_name") in TEXT_CODECS:
            forced = bool(s.get("disposition", {}).get("forced"))
            titel = (tags.get("title") or "").lower()
            if any(w in titel for w in ("forced", "erzwungen")):
                forced = True
            info["text_subs"].append({"sprache": tags.get("language", "und"),
                                      "forced": forced})
    return info


# --------------------------------------------------------------------------
# MP4-Binaerpruefungen (ohne ffprobe, nur die Box-Struktur lesen)
# --------------------------------------------------------------------------

def mp4_boxen(mp4: Path):
    """
    Liefert (reihenfolge_der_top_level_boxen, moov_daten). Liest nur die
    Box-Koepfe - und das moov-Atom komplett, das ist bei faststart ein paar
    MB am Anfang der Datei.
    """
    reihenfolge, moov = [], b""
    try:
        with open(mp4, "rb") as f:
            total = f.seek(0, 2); f.seek(0)
            pos = 0
            while pos < total:
                f.seek(pos)
                h = f.read(8)
                if len(h) < 8:
                    break
                bsz = struct.unpack(">I", h[:4])[0]
                btyp = h[4:8]
                hdr = 8
                if bsz == 1:
                    ext = f.read(8); bsz = struct.unpack(">Q", ext)[0]; hdr = 16
                elif bsz == 0:
                    bsz = total - pos
                if bsz < 8:
                    break
                reihenfolge.append(btyp)
                if btyp == b"moov" and not moov:
                    moov = f.read(bsz - hdr)
                pos += bsz
    except Exception:
        pass
    return reihenfolge, moov


# --------------------------------------------------------------------------
# Der eigentliche Vergleich eines Films
# --------------------------------------------------------------------------

def pruefe_film(ffprobe: Path, mkv: Path, mp4: Path, stichtag) -> dict:
    """
    Vergleicht eine MKV mit ihrer MP4 und sammelt Gruende.
    Gibt ein Dictionary mit allen Spalten fuer den Bericht zurueck.
    """
    z = {
        "film": mkv.stem, "mkv": mkv, "mp4": mp4,
        "urteil": "nein", "gruende": [], "hinweise": [],
        "dv_quelle": "", "dv_mp4": "", "tag_mp4": "",
        "dauer_quelle": None, "dauer_mp4": None,
        "audio_quelle": 0, "audio_mp4": 0,
        "subs_quelle": 0, "srt_ordner": 0,
        "mp4_datum": None, "mp4_gb": 0.0, "mkv_gb": 0.0,
    }
    try:
        st = mp4.stat()
        z["mp4_datum"] = datetime.fromtimestamp(st.st_mtime)
        z["mp4_gb"] = gb(st.st_size)
        z["mkv_gb"] = gb(mkv.stat().st_size)
    except OSError:
        pass

    q_roh = probe(ffprobe, mkv)
    m_roh = probe(ffprobe, mp4)
    if not q_roh or not m_roh:
        z["urteil"] = "nicht lesbar"
        z["gruende"].append("ffprobe konnte MKV oder MP4 nicht lesen")
        return z
    q = werte_aus(ffprobe, mkv, q_roh)
    m = werte_aus(ffprobe, mp4, m_roh)

    z["dv_quelle"]    = f"P{q['dv_profil']}" if q["dv_profil"] else "-"
    z["dv_mp4"]       = f"P{m['dv_profil']}" if m["dv_profil"] else "-"
    z["tag_mp4"]      = m["video_tag"] or "?"
    z["dauer_quelle"] = q["container_dauer"] or q["video_dauer"]
    z["dauer_mp4"]    = m["video_dauer"]
    z["audio_quelle"] = len(q["audio"])
    z["audio_mp4"]    = len(m["audio"])
    z["subs_quelle"]  = len(q["text_subs"])

    # ── 0. Ist die Quelle selbst kaputt? Dann hilft kein Remux. ──────────
    video_q = z["dauer_quelle"]
    quelle_defekt = False
    if video_q:
        for spur in q["audio"]:
            if spur["dauer"] is not None and video_q - spur["dauer"] > DAUER_TOLERANZ_S:
                quelle_defekt = True
                z["gruende"].append(
                    f"Quelle: Tonspur {spur['sprache']} endet bei {hms(spur['dauer'])} "
                    f"(Video {hms(video_q)}) - Film neu beschaffen")
    if quelle_defekt:
        z["urteil"] = "Quelle defekt"
        return z

    # ── 1. Dolby-Vision-Signalisierung ────────────────────────────────────
    boxen, moov = mp4_boxen(mp4)
    hat_dv_box = any(name in moov for name in DV_BOX_TYPEN)
    qp, mp, tag = q["dv_profil"], m["dv_profil"], m["video_tag"]

    if qp == 7:
        # Muss nach 8.1 konvertiert sein: hvc1 + dvvC + Profil 8 + compat 1
        if not hat_dv_box:
            z["gruende"].append("DV: Quelle Profil 7, MP4 ohne DV-Box (nicht konvertiert)")
        elif mp == 7:
            z["gruende"].append("DV: Profil 7 nicht nach 8.1 konvertiert (EL noch drin)")
        elif mp != 8 or tag.lower() != "hvc1":
            z["gruende"].append(f"DV: erwartet P8/hvc1, MP4 hat {z['dv_mp4']}/{tag or '?'}")
        elif m["dv_compat"] not in (None, 1):
            z["gruende"].append(f"DV: 8.1 erwartet compat 1, MP4 hat {m['dv_compat']}")
    elif qp == 5:
        # Muss NATIV bleiben: dvh1 + dvcC + Profil 5 (seit v5.9.2)
        if tag.lower() != "dvh1":
            z["gruende"].append(f"DV: Profil 5 braucht dvh1, MP4 hat {tag or '?'} (falsch konvertiert, am TV nicht abspielbar)")
        elif not hat_dv_box:
            z["gruende"].append("DV: Profil 5 ohne dvcC-Box")
        elif mp not in (None, 5):
            z["gruende"].append(f"DV: Profil 5 nicht nativ belassen, MP4 meldet {z['dv_mp4']}")
    elif qp == 8:
        if tag.lower() != "hvc1":
            z["gruende"].append(f"DV: Profil 8 braucht hvc1, MP4 hat {tag or '?'}")
        elif not hat_dv_box:
            z["gruende"].append("DV: Profil 8 ohne dvvC-Box (Signalisierung fehlt)")
    elif qp is None and mp is not None:
        z["hinweise"].append(f"MP4 meldet {z['dv_mp4']}, Quelle kein DV erkannt")

    # ── 2. Laengen (wie pruefe_remux_plausibel im Tool) ───────────────────
    video_m = m["video_dauer"]
    if not video_m:
        z["gruende"].append("MP4: keine Videodauer lesbar")
    else:
        if video_q and video_q - video_m > DAUER_TOLERANZ_S:
            z["gruende"].append(f"Video zu kurz: {hms(video_m)} statt {hms(video_q)} (Lauf abgebrochen?)")
        if not m["audio"] and q["audio"]:
            z["gruende"].append("MP4 hat keine Tonspur")
        for spur in m["audio"]:
            d = spur["dauer"]
            if d is not None and video_m - d > DAUER_TOLERANZ_S:
                z["gruende"].append(f"Ton {spur['sprache']} endet bei {hms(d)} (Video {hms(video_m)})")

    # ── 3. Anzahl Tonspuren ───────────────────────────────────────────────
    if q["audio"] and m["audio"] and len(m["audio"]) < len(q["audio"]):
        z["gruende"].append(f"Tonspuren: MKV {len(q['audio'])}, MP4 {len(m['audio'])}")

    # ── 4. Untertitel ─────────────────────────────────────────────────────
    ordner = mp4.parent
    srts = [p for p in ordner.glob(f"{mp4.stem}*.srt")]
    z["srt_ordner"] = len(srts)
    if q["text_subs"]:
        if not srts:
            z["hinweise"].append(f"{len(q['text_subs'])} Textuntertitel in MKV, keine SRT im Ordner")
        else:
            forced_in_mkv = {s["sprache"] for s in q["text_subs"] if s["forced"]}
            voll_in_mkv   = {s["sprache"] for s in q["text_subs"] if not s["forced"]}
            namen = [p.name.lower() for p in srts]
            # Der v5.12-Fehler: Forced- und Vollspur derselben Sprache
            # verdraengten sich. Betroffen sind Sprachen, die BEIDES haben.
            # Dateinamen: Film.deu.srt / Film.deu.2.srt / Film.deu.forced.srt
            beides = forced_in_mkv & voll_in_mkv
            for sp in sorted(beides):
                hat_forced = any(n.endswith(f".{sp}.forced.srt") for n in namen)
                hat_voll   = any(f".{sp}." in n and ".forced." not in n for n in namen)
                if not hat_forced or not hat_voll:
                    z["gruende"].append(f"Untertitel {sp}: Forced- oder Vollspur fehlt als SRT (Verdraengungs-Fehler)")

    # ── 5. faststart ──────────────────────────────────────────────────────
    if boxen and b"moov" in boxen and b"mdat" in boxen:
        if boxen.index(b"moov") > boxen.index(b"mdat"):
            z["gruende"].append("moov hinter mdat (kein faststart)")

    # ── 6. Alter ──────────────────────────────────────────────────────────
    if stichtag and z["mp4_datum"] and z["mp4_datum"].date() < stichtag:
        z["hinweise"].append(f"MP4 vom {z['mp4_datum']:%d.%m.%Y} (vor Stichtag)")

    if z["gruende"]:
        z["urteil"] = "ja"
    return z


# --------------------------------------------------------------------------
# Suchen und Zuordnen
# --------------------------------------------------------------------------

def sammle_mkvs(olds: list) -> list:
    """Alle MKVs aus allen Sicherungsordnern (auch Unterordner)."""
    mkvs = []
    for old in olds:
        mkvs.extend(p for p in old.rglob("*.mkv") if p.is_file())
    return sorted(mkvs)


def indexiere_mp4s(ziele: list) -> dict:
    """Alle MP4s aller Bibliotheken nach Dateinamen (ohne Endung, klein) ablegen."""
    index = {}
    for ziel in ziele:
        for p in ziel.rglob("*.mp4"):
            if not p.is_file():
                continue
            if "old mkv" in [t.lower() for t in p.relative_to(ziel).parts[:-1]]:
                continue   # Sicherungsordner innerhalb der Bibliothek ueberspringen
            index.setdefault(p.stem.lower(), []).append(p)
    return index


def pfadliste(werte, vorgabe: list) -> list:
    """
    Aus CLI-/GUI-Eingaben eine Liste von Path-Objekten machen.
    Erlaubt sind: None (-> Vorgabe), ein String, eine Liste von Strings,
    jeweils auch mit ";" oder Zeilenumbruch getrennt.
    """
    if not werte:
        return list(vorgabe)
    if isinstance(werte, (str, Path)):
        werte = [werte]
    pfade = []
    for w in werte:
        for teil in str(w).replace("\n", ";").split(";"):
            teil = teil.strip().strip('"')
            if teil:
                pfade.append(Path(teil))
    return pfade or list(vorgabe)


# --------------------------------------------------------------------------
# Berichte
# --------------------------------------------------------------------------

def schreibe_csv(pfad: Path, zeilen: list):
    with open(pfad, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["NEU REMUXEN", "Film", "Gruende", "Hinweise",
                    "DV Quelle", "DV MP4", "Tag MP4",
                    "Dauer Quelle", "Dauer MP4", "Ton MKV", "Ton MP4",
                    "Textsubs MKV", "SRT im Ordner", "MP4 Datum",
                    "MKV GB", "MP4 GB", "MKV Pfad", "MP4 Pfad"])
        for z in zeilen:
            w.writerow([z["urteil"], z["film"],
                        " | ".join(z["gruende"]), " | ".join(z["hinweise"]),
                        z["dv_quelle"], z["dv_mp4"], z["tag_mp4"],
                        hms(z["dauer_quelle"]), hms(z["dauer_mp4"]),
                        z["audio_quelle"], z["audio_mp4"],
                        z["subs_quelle"], z["srt_ordner"],
                        z["mp4_datum"].strftime("%Y-%m-%d %H:%M") if z["mp4_datum"] else "",
                        f"{z['mkv_gb']:.1f}", f"{z['mp4_gb']:.1f}",
                        str(z["mkv"]), str(z["mp4"]) if z["mp4"] else ""])


FARBEN = {"ja": "#f85149", "nein": "#3fb950", "Quelle defekt": "#d29922",
          "keine MP4": "#8b949e", "nicht lesbar": "#8b949e"}


def schreibe_html(pfad: Path, zeilen: list, kopf: dict):
    zellen = []
    for z in zeilen:
        farbe = FARBEN.get(z["urteil"], "#8b949e")
        ordner = z["mp4"].parent if z["mp4"] else z["mkv"].parent
        text = "<br>".join(html.escape(g) for g in z["gruende"])
        if z["hinweise"]:
            text += ('<br><span class="hw">' +
                     "<br>".join(html.escape(h) for h in z["hinweise"]) + "</span>")
        datum = z["mp4_datum"].strftime("%d.%m.%Y") if z["mp4_datum"] else ""
        sort_datum = z["mp4_datum"].timestamp() if z["mp4_datum"] else 0
        zellen.append(
            f'<tr><td><span class="tag" style="background:{farbe}22;color:{farbe}">'
            f'{html.escape(z["urteil"])}</span></td>'
            f'<td><a href="{als_link(ordner)}">{html.escape(z["film"])}</a></td>'
            f'<td>{text}</td>'
            f'<td>{html.escape(z["dv_quelle"])} → {html.escape(z["dv_mp4"])}/{html.escape(z["tag_mp4"])}</td>'
            f'<td>{hms(z["dauer_quelle"])} / {hms(z["dauer_mp4"])}</td>'
            f'<td class="num">{z["audio_quelle"]}/{z["audio_mp4"]}</td>'
            f'<td class="num">{z["subs_quelle"]}/{z["srt_ordner"]}</td>'
            f'<td data-sort="{sort_datum}">{datum}</td>'
            f'<td class="num" data-sort="{z["mp4_gb"]:.2f}">{z["mp4_gb"]:.1f}</td></tr>')

    karten = "".join(
        f'<div class="karte"><div class="k">{html.escape(k)}</div>'
        f'<div class="v" style="color:{FARBEN.get(k, "#e6edf3")}">{v}</div></div>'
        for k, v in kopf["zaehler"].items())

    doc = f"""<!doctype html><html lang="de"><head><meta charset="utf-8">
<title>Neuremux-Abgleich</title>
<style>
body {{ font-family:Segoe UI,system-ui,sans-serif; background:#0d1117; color:#e6edf3;
       margin:0; padding:24px 32px; font-size:14px; }}
h1 {{ margin:0 0 4px; font-size:22px; }}
.sub {{ color:#8b949e; margin-bottom:20px; }}
.karten {{ display:flex; gap:14px; flex-wrap:wrap; margin-bottom:20px; }}
.karte {{ background:#161b22; border:1px solid #30363d; border-radius:8px; padding:12px 18px; min-width:120px; }}
.karte .k {{ color:#8b949e; font-size:12px; }}
.karte .v {{ font-size:24px; font-weight:600; }}
input {{ width:100%; box-sizing:border-box; padding:9px 12px; margin-bottom:12px;
         background:#161b22; border:1px solid #30363d; color:#e6edf3; border-radius:6px; }}
table {{ width:100%; border-collapse:collapse; }}
th {{ text-align:left; padding:8px 10px; background:#161b22; border-bottom:1px solid #30363d;
      cursor:pointer; position:sticky; top:0; }}
th:hover {{ color:#58a6ff; }}
td {{ padding:8px 10px; border-bottom:1px solid #21262d; vertical-align:top; }}
tr:hover td {{ background:#161b22; }}
td.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
a {{ color:#58a6ff; text-decoration:none; }}
a:hover {{ text-decoration:underline; }}
.tag {{ display:inline-block; padding:2px 8px; border-radius:20px; font-size:11px;
        font-weight:600; white-space:nowrap; }}
.hw {{ color:#8b949e; font-size:12px; }}
.hinweis {{ color:#8b949e; font-size:12px; margin-top:16px; }}
</style></head><body>

<h1>Neuremux-Abgleich</h1>
<div class="sub">{html.escape(kopf['datum'])} &middot; Stichtag {html.escape(kopf['stichtag'])}<br>
Sicherung: {html.escape(kopf['old'])}<br>Bibliothek: {html.escape(kopf['ziel'])}</div>

<div class="karten">{karten}</div>

<input id="filter" placeholder="Filtern - Titel, Urteil oder Grund eingeben ...">

<table id="tab"><thead><tr>
<th>Neu remuxen</th><th>Film (anklickbar)</th><th>Gruende</th>
<th>DV Quelle → MP4</th><th>Dauer Quelle / MP4</th><th>Ton</th><th>Subs</th>
<th>MP4 vom</th><th>MP4 GB</th>
</tr></thead><tbody>
{''.join(zellen)}
</tbody></table>

<div class="hinweis">
Nur lesend - es wurde nichts veraendert. Ein Klick auf den Titel oeffnet den Filmordner.<br>
Ton = Tonspuren MKV/MP4, Subs = Textuntertitel in MKV / SRT-Dateien im Ordner.
</div>

<script>
const tab = document.getElementById('tab');
document.getElementById('filter').addEventListener('input', e => {{
  const q = e.target.value.toLowerCase();
  for (const tr of tab.tBodies[0].rows)
    tr.style.display = tr.innerText.toLowerCase().includes(q) ? '' : 'none';
}});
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

def fuehre_abgleich_aus(olds: list, ziele: list, ffprobe: Path, stichtag,
                        filter_text=None, bericht="neuremux_abgleich",
                        melde=print, abbruch=None) -> tuple:
    """
    Der eigentliche Lauf - von Konsole UND GUI benutzt.
      melde(text)   bekommt jede Fortschrittszeile
      abbruch       optionales threading.Event; gesetzt -> Lauf hoert auf
    Gibt (html_pfad, csv_pfad, zaehler) zurueck.
    """
    melde(f"  Sicherung  : {', '.join(str(o) for o in olds)}")
    melde(f"  Bibliothek : {', '.join(str(z) for z in ziele)}")
    melde(f"  Stichtag   : {stichtag or 'keiner'}")
    melde(f"  ffprobe    : {ffprobe}")
    melde("")

    mkvs = sammle_mkvs(olds)
    if filter_text:
        mkvs = [m for m in mkvs if filter_text.lower() in m.stem.lower()]
    melde(f"  {len(mkvs)} MKVs gefunden, MP4-Index wird aufgebaut ...")
    index = indexiere_mp4s(ziele)
    melde(f"  {sum(len(v) for v in index.values())} MP4s in den Bibliotheken")
    melde("")

    zeilen = []
    for nr, mkv in enumerate(mkvs, 1):
        if abbruch is not None and abbruch.is_set():
            melde("  ! Abgebrochen - Bericht enthaelt nur die bis hier geprueften Filme")
            break
        treffer = index.get(mkv.stem.lower(), [])
        if not treffer:
            z = {"film": mkv.stem, "mkv": mkv, "mp4": None, "urteil": "keine MP4",
                 "gruende": ["keine MP4 mit diesem Namen in den Bibliotheken"], "hinweise": [],
                 "dv_quelle": "", "dv_mp4": "", "tag_mp4": "",
                 "dauer_quelle": None, "dauer_mp4": None,
                 "audio_quelle": 0, "audio_mp4": 0, "subs_quelle": 0, "srt_ordner": 0,
                 "mp4_datum": None, "mp4_gb": 0.0, "mkv_gb": gb(mkv.stat().st_size)}
        else:
            if len(treffer) > 1:
                melde(f"    ! {mkv.stem}: {len(treffer)} MP4s mit gleichem Namen, nehme {treffer[0]}")
            z = pruefe_film(ffprobe, mkv, treffer[0], stichtag)
        zeilen.append(z)
        kurz = z["gruende"][0] if z["gruende"] else ""
        melde(f"  [{nr:3d}/{len(mkvs)}] {z['urteil']:<14} {mkv.stem[:60]:<60} {kurz}")

    # Erst die Problemfaelle, dann der Rest - so steht oben, was zu tun ist.
    rang = {"ja": 0, "Quelle defekt": 1, "nicht lesbar": 2, "keine MP4": 3, "nein": 4}
    zeilen.sort(key=lambda z: (rang.get(z["urteil"], 9), z["film"].lower()))

    zaehler = {}
    for z in zeilen:
        zaehler[z["urteil"]] = zaehler.get(z["urteil"], 0) + 1
    zaehler = {k: zaehler.get(k, 0) for k in ("ja", "nein", "Quelle defekt", "keine MP4", "nicht lesbar")}
    kopf = {"datum": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "stichtag": str(stichtag or "keiner"),
            "old": " ; ".join(str(o) for o in olds),
            "ziel": " ; ".join(str(z) for z in ziele),
            "zaehler": zaehler}

    # Berichte landen neben dem Skript in tools/abgleich/ (dort per .gitignore ausgenommen),
    # es sei denn, der Name enthaelt selbst einen Pfad.
    basis = Path(bericht or "neuremux_abgleich")
    if basis.parent == Path("."):
        basis = Path(__file__).resolve().parent / basis
    html_pfad = basis.with_suffix(".html")
    csv_pfad  = basis.with_suffix(".csv")
    schreibe_html(html_pfad, zeilen, kopf)
    schreibe_csv(csv_pfad, zeilen)

    melde("")
    melde("  Ergebnis:")
    for k, v in zaehler.items():
        melde(f"    {k:<14} {v}")
    melde("")
    melde(f"  Bericht : {html_pfad}")
    melde(f"  CSV     : {csv_pfad}")
    return html_pfad, csv_pfad, zaehler


def arbeitsordner_waehlen(vorgabe, cfg: dict) -> Path:
    """Lokaler Arbeitsordner: Parameter > lokale_kopie_pfad aus der Config > Temp."""
    basis = vorgabe or cfg.get("lokale_kopie_pfad") or tempfile.gettempdir()
    return Path(basis) / "neuremux_abgleich"


def pruefe_ordner(pfade: list, was: str, melde=print) -> bool:
    ok = True
    for p in pfade:
        if not p.is_dir():
            melde(f"  ! {was} nicht gefunden: {p}")
            ok = False
    return ok


# --------------------------------------------------------------------------
# Stufe 2 - Austausch anhand der CSV
# --------------------------------------------------------------------------

def lade_dv_remux(cfg: dict):
    """
    Das dv_remux-Paket des Remux-Tools importieren (liegt zwei Ebenen hoeher).
    Wird erst hier importiert, damit Stufe 1 auch ohne das Paket laeuft.
    """
    if str(PROJEKT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJEKT_ROOT))
    from dv_remux import worker as dv_worker            # noqa: E402
    from dv_remux.sprache import setze_sprache          # noqa: E402
    from dv_remux.konstanten import stelle_ordner_sicher  # noqa: E402
    from dv_remux import pipeline as dv_pipeline   # noqa: E402
    stelle_ordner_sicher()
    setze_sprache(cfg.get("sprache", "de"))
    # Dieselbe Toleranz wie in Stufe 1 - sonst lehnt der Worker Filme ab,
    # die die Pruefung gerade noch durchgewinkt hat.
    dv_pipeline.DAUER_TOLERANZ_S = DAUER_TOLERANZ_S
    return dv_worker


def lies_arbeitsliste(csv_pfad: Path) -> tuple:
    """CSV einlesen. Gibt (kopfzeile, zeilen_als_dicts) zurueck."""
    with open(csv_pfad, "r", encoding="utf-8-sig", newline="") as f:
        leser = csv.DictReader(f, delimiter=";")
        return leser.fieldnames, list(leser)


def schreibe_arbeitsliste(csv_pfad: Path, felder: list, zeilen: list) -> None:
    tmp = csv_pfad.with_suffix(".csv.tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=felder, delimiter=";")
        w.writeheader()
        w.writerows(zeilen)
    tmp.replace(csv_pfad)


def kopiere_atomar(quelle: Path, ziel: Path) -> None:
    """
    Datei unter Tmp-Namen kopieren und erst am Ende auf den Endnamen ziehen.
    Jellyfin ueberwacht die Bibliothek in Echtzeit - so sieht es genau EIN
    Ereignis auf einer vollstaendigen Datei statt einer minutenlang
    wachsenden MP4.
    """
    tmp = ziel.with_name(ziel.name + ".tmp")
    shutil.copyfile(quelle, tmp)
    if tmp.stat().st_size != quelle.stat().st_size:
        tmp.unlink(missing_ok=True)
        raise OSError(f"Groesse nach dem Kopieren falsch: {ziel.name}")
    os.replace(tmp, ziel)


def freier_platz_gb(pfad: Path) -> float:
    try:
        return shutil.disk_usage(pfad).free / 1024**3
    except OSError:
        return 0.0


def remuxe_ordner_lokal(dv_worker, cfg: dict, ffbin: Path, ordner: Path,
                        melde, abbruch) -> dict:
    """
    Den Einzelordner-Worker des Remux-Tools auf einen lokalen Ordner loslassen
    und dessen Log durchreichen. Gibt die stats des Workers zurueck.
    """
    import queue
    import threading
    log_q, task_q, fort_q, done_q = queue.Queue(), queue.Queue(), queue.Queue(), queue.Queue()
    stopp = abbruch if abbruch is not None else threading.Event()
    ffmpeg  = ffbin / ("ffmpeg.exe"  if sys.platform == "win32" else "ffmpeg")
    ffprobe = ffbin / ("ffprobe.exe" if sys.platform == "win32" else "ffprobe")

    th = threading.Thread(
        target=dv_worker.verarbeite_einzelordner,
        args=(str(ffmpeg), str(ffprobe), str(ordner),
              False,                          # simulation
              False,                          # original_behalten: die lokale
                                              # MKV-Kopie darf weg, das Original
                                              # liegt weiterhin in "old MKV"
              bool(cfg.get("subs", True)),
              bool(cfg.get("nfo", True)),
              bool(cfg.get("embed_subs", True)),
              log_q, task_q, fort_q, done_q,
              stopp, None,                    # kein globaler Sicherungspfad
              False, None,                    # keine lokale Kopie - wir SIND lokal
              bool(cfg.get("dts_eac3", True))),
        daemon=True)
    th.start()

    stats = None
    while stats is None:
        try:
            typ, text = log_q.get(timeout=0.5)
            melde(f"      {typ:<6} {text.strip()}")
        except queue.Empty:
            pass
        try:
            stats, _log = done_q.get_nowait()
        except queue.Empty:
            pass
    # Rest des Logs leeren
    while True:
        try:
            typ, text = log_q.get_nowait()
            melde(f"      {typ:<6} {text.strip()}")
        except queue.Empty:
            break
    return stats


def fuehre_austausch_aus(csv_pfad: Path, cfg: dict, echt: bool,
                         sicherung: Path, ohne_sicherung: bool,
                         arbeitsordner: Path, filter_text=None,
                         melde=print, abbruch=None, nochmal: bool = False) -> dict:
    """
    Stufe 2. Arbeitet alle Zeilen mit NEU REMUXEN = ja aus der CSV ab.
    Gibt einen Zaehler {"erledigt":..,"fehlgeschlagen":..,"uebersprungen":..} zurueck.
    """
    felder, zeilen = lies_arbeitsliste(csv_pfad)
    def ist_kandidat(z):
        u = z.get("NEU REMUXEN", "").strip().lower()
        return u == "ja" or (nochmal and u.startswith("fehlgeschlagen"))
    kandidaten = [z for z in zeilen if ist_kandidat(z)]
    if filter_text:
        kandidaten = [z for z in kandidaten if filter_text.lower() in z.get("Film", "").lower()]

    modus = "ECHT" if echt else "TROCKENLAUF - es wird nichts veraendert"
    melde(f"  Arbeitsliste : {csv_pfad}")
    melde(f"  Modus        : {modus}")
    melde(f"  Arbeitsordner: {arbeitsordner}")
    melde(f"  Alte MP4s    : {'werden GELOESCHT' if ohne_sicherung else f'nach {sicherung}'}")
    melde(f"  {len(kandidaten)} Filme mit Urteil 'ja'{' oder fehlgeschlagen' if nochmal else ''}")
    melde("")

    zaehler = {"erledigt": 0, "fehlgeschlagen": 0, "uebersprungen": 0}
    if not kandidaten:
        return zaehler

    ffbin = Path(cfg.get("ffbin", ""))
    dv_worker = None
    if echt:
        if not ffbin.is_dir():
            melde("  ! 'ffbin' in config/dv_remux_config.json zeigt auf keinen Ordner")
            return zaehler
        dv_worker = lade_dv_remux(cfg)
        arbeitsordner.mkdir(parents=True, exist_ok=True)

    for nr, z in enumerate(kandidaten, 1):
        if abbruch is not None and abbruch.is_set():
            melde("  ! Abgebrochen")
            break
        film = z.get("Film", "?")
        mkv  = Path(z.get("MKV Pfad", ""))
        mp4  = Path(z.get("MP4 Pfad", ""))
        melde(f"  [{nr}/{len(kandidaten)}] {film}")
        melde(f"      Grund: {z.get('Gruende', '')}")

        def fehler(text):
            melde(f"      ! {text}")
            z["NEU REMUXEN"] = f"fehlgeschlagen: {text}" if echt else "ja"
            zaehler["fehlgeschlagen" if echt else "uebersprungen"] += 1

        # ── Vorbedingungen ────────────────────────────────────────────────
        if not mkv.is_file():
            fehler(f"MKV nicht gefunden: {mkv}"); continue
        if not mp4.is_file():
            fehler(f"MP4 nicht gefunden: {mp4}"); continue
        ordner = mp4.parent
        if any(ordner.glob("*.mkv")):
            fehler("im Filmordner liegt schon eine MKV - bitte von Hand pruefen"); continue
        mkv_gb = gb(mkv.stat().st_size)
        nfo = ordner / "movie.nfo"
        alte_srts = sorted(ordner.glob(f"{mp4.stem}*.srt"))
        lokal = arbeitsordner / ordner.name

        melde(f"      MKV {mkv_gb:.1f} GB -> {lokal}")
        melde(f"      danach: {mp4.name} + {len(alte_srts)} SRT + movie.nfo "
              f"{'loeschen' if ohne_sicherung else 'nach ' + str(sicherung / ordner.name)}")
        if not echt:
            zaehler["uebersprungen"] += 1
            continue

        # ── 1. Lokal bereitstellen ────────────────────────────────────────
        frei = freier_platz_gb(arbeitsordner)
        if frei < mkv_gb * 2.2:
            fehler(f"zu wenig Platz im Arbeitsordner ({frei:.0f} GB frei, {mkv_gb*2.2:.0f} noetig)"); continue
        try:
            if lokal.exists():
                shutil.rmtree(lokal)
            lokal.mkdir(parents=True)
            melde("      kopiere MKV in den Arbeitsordner ...")
            shutil.copyfile(mkv, lokal / mkv.name)
            if nfo.is_file():
                shutil.copyfile(nfo, lokal / "movie.nfo")
        except OSError as e:
            shutil.rmtree(lokal, ignore_errors=True)
            fehler(f"Kopieren fehlgeschlagen: {e}"); continue

        # ── 2. Remux durch das Tool ───────────────────────────────────────
        melde("      Remux-Tool laeuft ...")
        stats = remuxe_ordner_lokal(dv_worker, cfg, ffbin, lokal, melde, abbruch)
        neue_mp4 = lokal / mp4.name
        ok = (stats.get("remuxed", 0) == 1 and stats.get("fehler", 0) == 0
              and stats.get("auffaellig", 0) == 0 and neue_mp4.is_file())
        if not ok:
            shutil.rmtree(lokal, ignore_errors=True)
            fehler(f"Remux nicht sauber (remuxed={stats.get('remuxed')}, fehler={stats.get('fehler')}, "
                   f"auffaellig={stats.get('auffaellig')}) - Server unveraendert"); continue
        neue_srts = sorted(lokal.glob(f"{mp4.stem}*.srt"))
        melde(f"      Remux ok: {gb(neue_mp4.stat().st_size):.1f} GB, {len(neue_srts)} SRT")

        # ── 3. Auf dem Server austauschen ─────────────────────────────────
        try:
            alte_dateien = [mp4] + alte_srts + ([nfo] if nfo.is_file() else [])
            if ohne_sicherung:
                for p in alte_dateien:
                    if p.suffix != ".nfo":
                        p.unlink()
            else:
                ziel_sich = sicherung / ordner.name
                ziel_sich.mkdir(parents=True, exist_ok=True)
                for p in alte_dateien:
                    if p.suffix == ".nfo":
                        shutil.copyfile(p, ziel_sich / p.name)   # nfo bleibt, wird ersetzt
                    else:
                        shutil.move(str(p), str(ziel_sich / p.name))
            melde("      alte Dateien weggeraeumt, lade neue hoch ...")
            for p in [neue_mp4] + neue_srts + ([lokal / "movie.nfo"] if (lokal / "movie.nfo").is_file() else []):
                kopiere_atomar(p, ordner / p.name)
        except OSError as e:
            fehler(f"Austausch auf dem Server fehlgeschlagen: {e} - lokale Kopie bleibt in {lokal}"); continue

        shutil.rmtree(lokal, ignore_errors=True)
        z["NEU REMUXEN"] = "erledigt"
        zaehler["erledigt"] += 1
        melde("      erledigt")
        if echt:
            schreibe_arbeitsliste(csv_pfad, felder, zeilen)   # nach jedem Film sichern

    if echt:
        schreibe_arbeitsliste(csv_pfad, felder, zeilen)
    melde("")
    melde("  Ergebnis:")
    for k, v in zaehler.items():
        melde(f"    {k:<14} {v}")
    return zaehler


# --------------------------------------------------------------------------
# Kleine GUI
# --------------------------------------------------------------------------

def starte_gui(cfg: dict) -> int:
    import queue
    import threading
    import tkinter as tk
    import webbrowser
    from tkinter import ttk, filedialog

    BG, PANEL, BORDER = "#0d1117", "#161b22", "#30363d"
    TEXT, MUTED, ACCENT, RED, GREEN = "#e6edf3", "#8b949e", "#58a6ff", "#f85149", "#3fb950"

    def lade_gui_config() -> dict:
        try:
            with open(GUI_CONFIG, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    def speichere_gui_config(daten: dict) -> None:
        try:
            with open(GUI_CONFIG, "w", encoding="utf-8") as f:
                json.dump(daten, f, indent=2, ensure_ascii=False)
        except OSError:
            pass

    gcfg = lade_gui_config()
    old_start  = gcfg.get("old")  or cfg.get("old_mkv_pfad") or "\n".join(str(p) for p in OLD_MKV_VORGABE)
    ziel_start = gcfg.get("ziel") or "\n".join(str(p) for p in ZIEL_VORGABE)

    root = tk.Tk()
    root.title("Neuremux-Abgleich  •  alte MP4s pruefen")
    root.configure(bg=BG)
    root.geometry("980x680")
    root.minsize(760, 520)

    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure("TFrame", background=BG)
    s.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
    s.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
    s.configure("TEntry", fieldbackground=PANEL, foreground=TEXT, insertcolor=TEXT, bordercolor=BORDER)
    s.configure("TButton", background=PANEL, foreground=TEXT, bordercolor=BORDER, font=("Segoe UI", 10))
    s.map("TButton", background=[("active", BORDER)])
    s.configure("Start.TButton", background=ACCENT, foreground=BG, font=("Segoe UI", 10, "bold"))
    s.map("Start.TButton", background=[("active", "#79b8ff"), ("disabled", BORDER)],
          foreground=[("disabled", MUTED)])
    s.configure("Stop.TButton", background=PANEL, foreground=RED)
    s.configure("TCheckbutton", background=BG, foreground=TEXT, font=("Segoe UI", 10))
    s.map("TCheckbutton", background=[("active", BG)])

    aussen = ttk.Frame(root, padding=14)
    aussen.pack(fill="both", expand=True)
    aussen.columnconfigure(1, weight=1)

    def textfeld(zeile, label, inhalt, hoehe, hilfe):
        ttk.Label(aussen, text=label).grid(row=zeile, column=0, sticky="nw", pady=(0, 2))
        t = tk.Text(aussen, height=hoehe, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                    relief="flat", highlightthickness=1, highlightbackground=BORDER,
                    highlightcolor=ACCENT, font=("Consolas", 10), wrap="none")
        t.grid(row=zeile, column=1, sticky="ew", padx=(8, 6))
        t.insert("1.0", inhalt)
        def hinzu():
            p = filedialog.askdirectory(title=label)
            if p:
                vorhanden = t.get("1.0", "end").strip()
                t.delete("1.0", "end")
                t.insert("1.0", (vorhanden + "\n" if vorhanden else "") + p.replace("/", "\\"))
        ttk.Button(aussen, text="+", width=3, command=hinzu).grid(row=zeile, column=2, sticky="n")
        ttk.Label(aussen, text=hilfe, style="Muted.TLabel").grid(row=zeile + 1, column=1, sticky="w", padx=8, pady=(0, 8))
        return t

    old_feld  = textfeld(0, "Sicherung (MKV)", old_start, 2,
                         "Ordner mit den Original-MKVs - ein Ordner pro Zeile, Unterordner werden mitgesucht")
    ziel_feld = textfeld(2, "Bibliothek (MP4)", ziel_start, 3,
                         "Alle Bibliotheksordner - die MP4 zu einer MKV wird in allen gesucht")

    opt = ttk.Frame(aussen)
    opt.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(0, 8))
    ttk.Label(opt, text="Stichtag").pack(side="left")
    var_stichtag = tk.StringVar(value=gcfg.get("stichtag", STICHTAG_VORGABE.isoformat()))
    ttk.Entry(opt, textvariable=var_stichtag, width=12).pack(side="left", padx=(6, 18))
    ttk.Label(opt, text="Toleranz s").pack(side="left")
    var_toleranz = tk.StringVar(value=str(gcfg.get("toleranz", int(DAUER_TOLERANZ_S))))
    ttk.Entry(opt, textvariable=var_toleranz, width=5).pack(side="left", padx=(6, 18))
    ttk.Label(opt, text="Filter").pack(side="left")
    var_filter = tk.StringVar(value="")
    ttk.Entry(opt, textvariable=var_filter, width=28).pack(side="left", padx=(6, 18))
    ttk.Label(opt, text="(nur Filme, deren Name den Text enthaelt - zum Testen)", style="Muted.TLabel").pack(side="left")

    # Stufe 2 - Zeile mit Sicherungs- und Arbeitsordner
    st2 = ttk.Frame(aussen)
    st2.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(0, 8))
    # Alte MP4s sichern? Die Original-MKV liegt ohnehin noch in "old MKV",
    # deshalb ist das Backup abschaltbar (Vorgabe: aus).
    var_backup = tk.BooleanVar(value=bool(gcfg.get("backup", False)))
    var_sicherung = tk.StringVar(value=gcfg.get("sicherung", str(SICHERUNG_VORGABE)))
    ent_sicherung = ttk.Entry(st2, textvariable=var_sicherung, width=26)
    def backup_umschalten():
        ent_sicherung.configure(state="normal" if var_backup.get() else "disabled")
    ttk.Checkbutton(st2, text="Alte MP4s sichern nach", variable=var_backup,
                    command=backup_umschalten).pack(side="left")
    ent_sicherung.pack(side="left", padx=(6, 18))
    backup_umschalten()
    ttk.Label(st2, text="Arbeitsordner").pack(side="left")
    var_arbeit = tk.StringVar(value=gcfg.get("arbeitsordner", str(arbeitsordner_waehlen(None, cfg))))
    ttk.Entry(st2, textvariable=var_arbeit, width=30).pack(side="left", padx=(6, 6))
    def arbeit_waehlen():
        p = filedialog.askdirectory(title="Arbeitsordner")
        if p:
            var_arbeit.set(p.replace("/", "\\"))
    ttk.Button(st2, text="…", width=3, command=arbeit_waehlen).pack(side="left")
    var_nochmal = tk.BooleanVar(value=False)
    ttk.Checkbutton(st2, text="Fehlgeschlagene nochmal", variable=var_nochmal).pack(side="left", padx=(18, 0))

    knoepfe = ttk.Frame(aussen)
    knoepfe.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(0, 8))
    log = tk.Text(aussen, bg=PANEL, fg=TEXT, relief="flat", highlightthickness=1,
                  highlightbackground=BORDER, font=("Consolas", 9), state="disabled", wrap="none")
    log.grid(row=7, column=0, columnspan=3, sticky="nsew")
    aussen.rowconfigure(7, weight=1)
    log.tag_configure("ja", foreground=RED)
    log.tag_configure("nein", foreground=GREEN)
    log.tag_configure("warn", foreground="#d29922")

    q = queue.Queue()
    abbruch = threading.Event()
    zustand = {"laeuft": False, "html": None, "csv": None}

    def schreibe(text: str):
        log.configure(state="normal")
        tag = None
        if "] ja " in text or text.strip().startswith("!"):
            tag = "ja"
        elif "] nein " in text:
            tag = "nein"
        elif "Quelle defekt" in text or "keine MP4" in text:
            tag = "warn"
        log.insert("end", text + "\n", tag)
        log.see("end")
        log.configure(state="disabled")

    def pumpe():
        try:
            while True:
                art, inhalt = q.get_nowait()
                if art == "log":
                    schreibe(inhalt)
                elif art == "fertig":
                    zustand["laeuft"] = False
                    if inhalt is not None:
                        zustand["html"] = inhalt
                        zustand["csv"]  = inhalt.with_suffix(".csv")
                    knoepfe_frei()
        except queue.Empty:
            pass
        root.after(150, pumpe)

    def knoepfe_sperren():
        for b in (btn_start, btn_plan, btn_echt):
            b.configure(state="disabled")
        btn_stop.configure(state="normal")
        btn_bericht.configure(state="disabled")

    def knoepfe_frei():
        btn_start.configure(state="normal")
        btn_stop.configure(state="disabled")
        hat_csv = bool(zustand["csv"] and zustand["csv"].is_file())
        btn_plan.configure(state="normal" if hat_csv else "disabled")
        btn_echt.configure(state="normal" if hat_csv else "disabled")
        btn_bericht.configure(state="normal" if zustand["html"] else "disabled")

    def gui_config_sichern():
        speichere_gui_config({"old": old_feld.get("1.0", "end").strip(),
                              "ziel": ziel_feld.get("1.0", "end").strip(),
                              "stichtag": var_stichtag.get().strip(),
                              "sicherung": var_sicherung.get().strip(),
                              "backup": var_backup.get(),
                              "toleranz": var_toleranz.get().strip(),
                              "arbeitsordner": var_arbeit.get().strip()})

    def toleranz_uebernehmen() -> bool:
        global DAUER_TOLERANZ_S
        try:
            DAUER_TOLERANZ_S = float(var_toleranz.get().strip().replace(",", "."))
            return True
        except ValueError:
            schreibe("  ! Toleranz bitte als Zahl in Sekunden eingeben, z.B. 15")
            return False

    def austausch(echt: bool):
        if zustand["laeuft"] or not zustand["csv"] or not toleranz_uebernehmen():
            return
        if echt:
            from tkinter import messagebox
            if not messagebox.askyesno(
                    "Austausch wirklich starten?",
                    "Alle Filme mit Urteil 'ja' in der CSV werden neu remuxt und auf dem "
                    "Server ersetzt.\n" +
                    ("Alte MP4s wandern nach:\n" + var_sicherung.get() if var_backup.get()
                     else "Alte MP4s werden GELOESCHT (Original-MKV bleibt in old MKV).") +
                    "\n\nFortfahren?"):
                return
        gui_config_sichern()
        log.configure(state="normal"); log.delete("1.0", "end"); log.configure(state="disabled")
        abbruch.clear()
        zustand["laeuft"] = True
        knoepfe_sperren()

        def lauf():
            try:
                fuehre_austausch_aus(zustand["csv"], cfg, echt,
                                     Path(var_sicherung.get().strip() or SICHERUNG_VORGABE),
                                     not var_backup.get(),
                                     Path(var_arbeit.get().strip() or arbeitsordner_waehlen(None, cfg)),
                                     var_filter.get().strip() or None,
                                     melde=lambda t: q.put(("log", t)), abbruch=abbruch,
                                     nochmal=var_nochmal.get())
            except Exception as e:
                q.put(("log", f"  ! Fehler: {e!r}"))
            finally:
                q.put(("fertig", None))
        threading.Thread(target=lauf, daemon=True).start()

    def starten():
        if zustand["laeuft"]:
            return
        olds  = pfadliste(old_feld.get("1.0", "end"), OLD_MKV_VORGABE)
        ziele = pfadliste(ziel_feld.get("1.0", "end"), ZIEL_VORGABE)
        try:
            stichtag = date.fromisoformat(var_stichtag.get().strip()) if var_stichtag.get().strip() else None
        except ValueError:
            schreibe("  ! Stichtag bitte als JJJJ-MM-TT eingeben, z.B. 2026-04-01")
            return
        if not toleranz_uebernehmen():
            return
        ffprobe = finde_ffprobe(None, cfg)
        if ffprobe is None:
            schreibe("  ! ffprobe nicht gefunden - 'ffbin' in config/dv_remux_config.json pruefen")
            return
        if not (pruefe_ordner(olds, "Sicherungsordner", schreibe) and pruefe_ordner(ziele, "Bibliothek", schreibe)):
            return
        gui_config_sichern()
        log.configure(state="normal"); log.delete("1.0", "end"); log.configure(state="disabled")
        abbruch.clear()
        zustand["laeuft"] = True
        knoepfe_sperren()

        def lauf():
            html_pfad = None
            try:
                html_pfad, _, _ = fuehre_abgleich_aus(
                    olds, ziele, ffprobe, stichtag, var_filter.get().strip() or None,
                    melde=lambda t: q.put(("log", t)), abbruch=abbruch)
            except Exception as e:      # der Thread darf nie stumm sterben
                q.put(("log", f"  ! Fehler: {e!r}"))
            finally:
                q.put(("fertig", html_pfad))
        threading.Thread(target=lauf, daemon=True).start()

    def stoppen():
        abbruch.set()
        schreibe("  ... Abbruch angefordert, laufender Film wird noch beendet")

    def bericht_oeffnen():
        if zustand["html"]:
            webbrowser.open(als_link(zustand["html"]))

    btn_start = ttk.Button(knoepfe, text="▶  Pruefen (nur lesend)", style="Start.TButton", command=starten)
    btn_start.pack(side="left")
    btn_stop = ttk.Button(knoepfe, text="■  Stopp", style="Stop.TButton", command=stoppen, state="disabled")
    btn_stop.pack(side="left", padx=8)
    btn_bericht = ttk.Button(knoepfe, text="Bericht oeffnen", command=bericht_oeffnen, state="disabled")
    btn_bericht.pack(side="left")
    ttk.Label(knoepfe, text="   Stufe 2:", style="Muted.TLabel").pack(side="left", padx=(18, 4))
    btn_plan = ttk.Button(knoepfe, text="Austausch planen", command=lambda: austausch(False), state="disabled")
    btn_plan.pack(side="left")
    btn_echt = ttk.Button(knoepfe, text="Austausch ECHT", style="Stop.TButton",
                          command=lambda: austausch(True), state="disabled")
    btn_echt.pack(side="left", padx=8)
    ttk.Label(knoepfe, text="Pruefen veraendert nichts.", style="Muted.TLabel").pack(side="right")

    # Gibt es schon einen Bericht vom letzten Mal? Dann Stufe 2 gleich freigeben.
    letzte_csv = Path(__file__).resolve().parent / "neuremux_abgleich.csv"
    if letzte_csv.is_file():
        zustand["csv"]  = letzte_csv
        zustand["html"] = letzte_csv.with_suffix(".html")
        knoepfe_frei()
        schreibe(f"  Arbeitsliste vom letzten Lauf gefunden: {letzte_csv}")
        schreibe("  -> 'Austausch planen' zeigt, was passieren wuerde; 'Pruefen' erstellt eine neue Liste.")

    def schliessen():
        if zustand["laeuft"]:
            abbruch.set()
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", schliessen)
    root.after(150, pumpe)
    root.mainloop()
    return 0


# --------------------------------------------------------------------------
# Hauptprogramm
# --------------------------------------------------------------------------

def main() -> int:
    global DAUER_TOLERANZ_S
    konsole_utf8()
    p = argparse.ArgumentParser(
        description="Alte MP4s gegen die gesicherten Original-MKVs pruefen (nur lesend). Ohne Argumente: GUI.")
    p.add_argument("--cli", action="store_true", help="Konsole statt GUI, mit Vorgabewerten")
    p.add_argument("--old",  action="append", default=None,
                   help="Sicherungsordner mit den Original-MKVs (mehrfach moeglich)")
    p.add_argument("--ziel", action="append", default=None,
                   help="Bibliothek mit den MP4s (mehrfach moeglich; Vorgabe: Y:\\Shared Movies + U:\\Movies)")
    p.add_argument("--stichtag", default=STICHTAG_VORGABE.isoformat(),
                   help="MP4s vor diesem Datum gelten als alt (JJJJ-MM-TT)")
    p.add_argument("--ohne-datum", action="store_true", help="Stichtag ignorieren")
    p.add_argument("--filter", default=None, help="nur Filme, deren Name diesen Text enthaelt")
    p.add_argument("--bericht", default="neuremux_abgleich", help="Basisname fuer HTML und CSV")
    p.add_argument("--ffprobe", default=None, help="Pfad zu ffprobe.exe")
    p.add_argument("--toleranz", type=float, default=DAUER_TOLERANZ_S,
                   help="Sekunden, die Ton/Video kuerzer sein duerfen (Vorgabe 15)")
    g = p.add_argument_group("Stufe 2 - Austausch")
    g.add_argument("--austausch", action="store_true", help="CSV abarbeiten (Zeilen mit 'ja')")
    g.add_argument("--echt", action="store_true", help="wirklich austauschen (sonst Trockenlauf)")
    g.add_argument("--csv", default=None, help="Arbeitsliste (Vorgabe: <bericht>.csv)")
    g.add_argument("--sicherung", default=None,
                   help="alte MP4s in diesen Ordner sichern statt loeschen (Vorgabe: loeschen, "
                        "die Original-MKV liegt ja noch in old MKV)")
    g.add_argument("--arbeitsordner", default=None, help="lokaler Arbeitsordner fuer den Remux")
    g.add_argument("--nochmal", action="store_true",
                   help="auch Zeilen 'fehlgeschlagen: ...' erneut versuchen (z.B. nach hoeherer Toleranz)")
    args = p.parse_args()

    cfg = lies_config()
    if len(sys.argv) == 1:
        return starte_gui(cfg)

    DAUER_TOLERANZ_S = float(args.toleranz)

    if args.austausch:
        basis = Path(args.bericht)
        if basis.parent == Path("."):
            basis = Path(__file__).resolve().parent / basis
        csv_pfad = Path(args.csv) if args.csv else basis.with_suffix(".csv")
        if not csv_pfad.is_file():
            print(f"  ! Arbeitsliste nicht gefunden: {csv_pfad} - erst pruefen lassen")
            return 1
        fuehre_austausch_aus(csv_pfad, cfg, args.echt,
                             Path(args.sicherung) if args.sicherung else SICHERUNG_VORGABE,
                             args.sicherung is None,
                             arbeitsordner_waehlen(args.arbeitsordner, cfg), args.filter,
                             nochmal=args.nochmal)
        return 0

    olds  = pfadliste(args.old  or cfg.get("old_mkv_pfad"), OLD_MKV_VORGABE)
    ziele = pfadliste(args.ziel, ZIEL_VORGABE)
    stichtag = None if args.ohne_datum else date.fromisoformat(args.stichtag)

    if not (pruefe_ordner(olds, "Sicherungsordner") and pruefe_ordner(ziele, "Bibliothek")):
        return 1
    ffprobe = finde_ffprobe(args.ffprobe, cfg)
    if ffprobe is None:
        print("  ! ffprobe nicht gefunden. Mit --ffprobe den Pfad angeben.")
        return 1
    fuehre_abgleich_aus(olds, ziele, ffprobe, stichtag, args.filter, args.bericht)
    return 0


if __name__ == "__main__":
    sys.exit(main())
