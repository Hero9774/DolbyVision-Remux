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
import subprocess
import sys
from collections import Counter
from pathlib import Path

ENDUNGEN = {".mkv", ".mp4", ".m2ts", ".ts"}

PROFIL_INFO = {
    5:  "ICtCp/IPT-PQ – wird nativ durchgereicht (keine Konvertierung möglich)",
    7:  "Dual-Layer – Konvertierung nach 8.1 lohnt sich",
    8:  "Single-Layer, HDR10-kompatibel – nichts zu tun",
    9:  "AVC-basiert (selten)",
    10: "AV1-basiert",
}


def finde_ffprobe(ffbin: str) -> Path:
    """ffprobe im angegebenen Ordner oder im PATH suchen."""
    name = "ffprobe.exe" if sys.platform == "win32" else "ffprobe"
    if ffbin:
        pfad = Path(ffbin) / name
        if pfad.is_file():
            return pfad
        sys.exit(f"ffprobe nicht gefunden: {pfad}")
    return Path(name)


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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ordner", help="Wurzelverzeichnis, das durchsucht wird")
    ap.add_argument("--ffbin", default="", help="Ordner mit ffprobe(.exe)")
    ap.add_argument("--csv", default="", help="Ergebnis zusätzlich als CSV ablegen")
    args = ap.parse_args()

    wurzel = Path(args.ordner)
    if not wurzel.is_dir():
        return print(f"Kein Verzeichnis: {wurzel}") or 1

    ffprobe = finde_ffprobe(args.ffbin)
    dateien = sorted(p for p in wurzel.rglob("*")
                     if p.is_file()
                     and p.suffix.lower() in ENDUNGEN
                     and "trickplay" not in str(p).lower())
    if not dateien:
        return print("Keine Videodateien gefunden.") or 0

    print(f"{len(dateien)} Datei(en) unter {wurzel}\n")
    zaehler = Counter()
    treffer = []

    for i, datei in enumerate(dateien, 1):
        print(f"\r  prüfe {i}/{len(dateien)} …", end="", flush=True)
        profil, compat = dv_profil(ffprobe, datei)
        zaehler["kein DV" if profil is None else f"Profil {profil}"] += 1
        if profil is not None:
            treffer.append((profil, compat, datei))
    print("\r" + " " * 40 + "\r")

    print("Ergebnis")
    print("─" * 60)
    for name, anzahl in sorted(zaehler.items()):
        zusatz = ""
        if name.startswith("Profil"):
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
