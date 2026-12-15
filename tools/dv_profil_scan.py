#!/usr/bin/env python3
"""
Bibliothek nach Dolby-Vision-Profilen durchsuchen.

Sagt dir, welche DV-Profile in deiner Sammlung tatsächlich vorkommen – vor
allem, ob es Profil-7-Material (Dual-Layer, UHD-Blu-ray-Rips) gibt, für das
das Remux-Tool die Konvertierung nach Profil 8.1 anbietet.

Aufruf:
    python tools/dv_profil_scan.py "Y:/Shared Movies"
    python tools/dv_profil_scan.py "Y:/Serien" --ffbin "C:/ffmpeg/bin"
    python tools/dv_profil_scan.py "Y:/Filme" --csv profile.csv

Nur lesend – es wird keine Datei verändert.
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ENDUNGEN = {".mkv", ".mp4", ".m2ts", ".ts"}

# rpu_analyse aus dem Paket nebenan: erlaubt die Konsistenzpruefung
# "Container sagt Profil 8, aber ist die RPU wirklich Single-Layer?".
# Liegt das Skript solo (ohne dv_remux/ daneben), faellt die Pruefung weg.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from dv_remux.rpu_analyse import rpu_ist_einlagig
except Exception:
    rpu_ist_einlagig = None

PROFIL_INFO = {
    5:  "ICtCp/IPT-PQ – wird nativ durchgereicht (keine Konvertierung möglich)",
    7:  "Dual-Layer – Konvertierung nach 8.1 lohnt sich",
    8:  "Single-Layer, HDR10-kompatibel – nichts zu tun",
    9:  "AVC-basiert (selten)",
    10: "AV1-basiert",
}


def finde_werkzeug(ffbin: str, werkzeug: str) -> Path:
    """ffprobe/ffmpeg im angegebenen Ordner oder im PATH suchen."""
    name = f"{werkzeug}.exe" if sys.platform == "win32" else werkzeug
    if ffbin:
        pfad = Path(ffbin) / name
        if pfad.is_file():
            return pfad
        sys.exit(f"ffprobe nicht gefunden: {pfad}")
    return Path(name)


def dv_per_nal(ffmpeg: Path, datei: Path, sekunden: int = 2):
    """
    DV am Elementarstrom erkennen, unabhängig von der ffprobe-Version.

    Im HEVC-Stream markiert NAL-Typ 62 (UNSPEC62) die RPU, Typ 63 (UNSPEC63)
    den Enhancement-Layer. Beides zusammen = Profil 7 (Dual-Layer), nur die RPU
    = Single-Layer (Profil 5 oder 8). Ältere ffprobe-Versionen melden die
    DOVI-Side-Data gar nicht, deshalb dieser Rückfallweg.
    """
    try:
        roh = subprocess.run(
            [str(ffmpeg), "-v", "quiet", "-t", str(sekunden), "-i", str(datei),
             "-c:v", "copy", "-an", "-sn", "-f", "hevc", "-"],
            capture_output=True, timeout=300).stdout
    except Exception:
        return None
    typen = set()
    i = 0
    while True:
        i = roh.find(b"\x00\x00\x01", i)
        if i < 0 or i + 4 > len(roh):
            break
        typen.add((roh[i + 3] >> 1) & 0x3F)
        i += 3
    if 62 not in typen:
        return None
    return 7 if 63 in typen else 0      # 0 = DV, Profil unbekannt


def dv_profil(ffprobe: Path, datei: Path):
    """
    (profil, compat_id) der Datei zurückgeben, oder (None, None).

    Erst die Stream-Ebene, dann das erste Frame als Fallback – manche
    ffprobe-Versionen zeigen die DOVI-Side-Data nur dort.
    """
    grund = [str(ffprobe), "-v", "quiet", "-print_format", "json"]
    versuche = [
        grund + ["-show_streams", "-select_streams", "v:0", str(datei)],
        grund + ["-read_intervals", "%+#1", "-show_frames",
                 "-select_streams", "v:0", str(datei)],
    ]
    for befehl in versuche:
        try:
            erg = subprocess.run(befehl, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=60)
            if erg.returncode != 0:
                continue
            daten = json.loads(erg.stdout or "{}")
            for eintrag in (daten.get("streams") or []) + (daten.get("frames") or []):
                for sd in eintrag.get("side_data_list", []):
                    typ = str(sd.get("side_data_type", "")).upper()
                    if "DOVI" not in typ and "DOLBY" not in typ:
                        continue
                    if "dv_profile" in sd:
                        return (int(sd["dv_profile"]),
                                sd.get("dv_bl_signal_compatibility_id"))
        except Exception:
            continue
    return None, None


def rpu_passt_zu_profil8(ffmpeg: Path, datei: Path):
    """
    True/False/None: beschreibt die RPU im Stream wirklich Single-Layer?

    Noetig, weil eine Datei mit Profil-8-Box eine unkonvertierte
    Profil-7-RPU tragen kann (dovi_tool-Aufruf ins Leere gelaufen, oder
    ffmpeg hat die Box beim Copy selbst herabgestuft). ffprobe liest nur
    die Box - der Widerspruch faellt erst am Elementarstrom auf, und
    Fernseher spielen solche Dateien gar nicht ab. None = nicht pruefbar.
    """
    if rpu_ist_einlagig is None:
        return None
    tmp = Path(tempfile.gettempdir()) / f"_dv_scan_rpu_{os.getpid()}.hevc"
    try:
        erg = subprocess.run(
            [str(ffmpeg), "-v", "quiet", "-t", "4", "-i", str(datei),
             "-map", "0:v:0", "-c", "copy", "-f", "hevc", "-y", str(tmp)],
            capture_output=True, timeout=300)
        if erg.returncode != 0:
            return None
        einlagig, _ = rpu_ist_einlagig(tmp)
        return einlagig
    except Exception:
        return None
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ordner", help="Wurzelverzeichnis, das durchsucht wird")
    ap.add_argument("--ffbin", default="", help="Ordner mit ffprobe(.exe) und ffmpeg(.exe)")
    ap.add_argument("--kein-nal-fallback", action="store_true",
                    help="Stream-Analyse überspringen, wenn ffprobe nichts meldet")
    ap.add_argument("--csv", default="", help="Ergebnis zusätzlich als CSV ablegen")
    args = ap.parse_args()

    wurzel = Path(args.ordner)
    if not wurzel.is_dir():
        return print(f"Kein Verzeichnis: {wurzel}") or 1

    ffprobe = finde_werkzeug(args.ffbin, "ffprobe")
    ffmpeg  = finde_werkzeug(args.ffbin, "ffmpeg")
    dateien = sorted(p for p in wurzel.rglob("*")
                     if p.is_file()
                     and p.suffix.lower() in ENDUNGEN
                     and "trickplay" not in str(p).lower())
    if not dateien:
        return print("Keine Videodateien gefunden.") or 0

    print(f"{len(dateien)} Datei(en) unter {wurzel}\n")
    zaehler = Counter()
    treffer = []
    defekte = []

    for i, datei in enumerate(dateien, 1):
        print(f"\r  prüfe {i}/{len(dateien)} …", end="", flush=True)
        profil, compat = dv_profil(ffprobe, datei)
        if profil is None and not args.kein_nal_fallback:
            # ffprobe hat nichts gemeldet – am Stream selbst nachsehen
            profil = dv_per_nal(ffmpeg, datei)
        if profil is None:
            zaehler["kein DV"] += 1
        elif profil == 0:
            zaehler["DV, Profil unklar"] += 1
            treffer.append((profil, compat, datei))
        else:
            eintrag = f"Profil {profil}"
            if profil == 8 and rpu_passt_zu_profil8(ffmpeg, datei) is False:
                eintrag = "Profil 8 DEFEKT"
                defekte.append(datei)
            zaehler[eintrag] += 1
            treffer.append((profil, compat, datei))
    print("\r" + " " * 40 + "\r")

    print("Ergebnis")
    print("─" * 60)
    for name, anzahl in sorted(zaehler.items()):
        zusatz = ""
        if name == "DV, Profil unklar":
            zusatz = "  – RPU im Stream gefunden, ffprobe meldet kein Profil"
        elif name == "Profil 8 DEFEKT":
            zusatz = "  – Box behauptet 8.1, RPU ist noch Dual-Layer: neu bauen!"
        elif name.startswith("Profil"):
            nummer = int(name.split()[1])
            zusatz = f"  – {PROFIL_INFO.get(nummer, 'unbekanntes Profil')}"
        print(f"  {name:<12} {anzahl:>5}{zusatz}")

    p7 = [x for x in treffer if x[0] == 7]
    if p7:
        print(f"\nProfil-7-Dateien ({len(p7)}):")
        for profil, compat, datei in p7:
            print(f"  {datei.relative_to(wurzel)}")
        print("\nFür diese lohnt sich die Konvertierung nach Profil 8.1.")
        print("Dazu dovi_tool in tools/ ablegen; das Remux-Tool erkennt sie dann selbst.")
    else:
        print("\nKein Profil-7-Material gefunden.")

    if defekte:
        print(f"\nDEFEKT ({len(defekte)}) – Container meldet Profil 8, "
              "die RPU beschreibt noch Dual-Layer (Profil 7):")
        for datei in defekte:
            print(f"  {datei.relative_to(wurzel)}")
        print("Fernseher spielen solche Dateien nicht ab. Reparieren laesst")
        print("sich das nur aus der Original-MKV (Remux-Tool ab v5.12.1).")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            schreiber = csv.writer(f, delimiter=";")
            schreiber.writerow(["Profil", "compat_id", "Datei"])
            for profil, compat, datei in treffer:
                schreiber.writerow([profil, compat if compat is not None else "",
                                    str(datei)])
        print(f"\nCSV geschrieben: {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
