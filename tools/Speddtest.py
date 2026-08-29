"""
Durchsatz-Messung fuer das DV-Remux-Tool
========================================

Misst, wie schnell die drei beteiligten Speicherorte wirklich sind, und
rechnet daraus hoch, wie lange ein Remux pro Phase dauert. Damit laesst sich
beantworten, ob ein Prefetch-Thread ueberhaupt etwas bringt.

Aufruf (im Projektordner):

    python messung.py

Optionen:

    python messung.py --groesse 4        # Testdatei 4 GB statt 2 GB
    python messung.py --film 60          # Rechnung fuer einen 60-GB-Film

Das Skript schreibt nur eine Testdatei pro Ort und loescht sie danach wieder.
Es fasst KEINE deiner Filme an.
"""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

# --------------------------------------------------------------------------
# Einstellungen
# --------------------------------------------------------------------------

CONFIG_DATEI = Path("config") / "dv_remux_config.json"
BLOCK = 64 * 1024 * 1024          # 64 MB - genau wie kopiere_mit_fortschritt()
TESTDATEI_NAME = "_dv_remux_speedtest.tmp"


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------

def lies_config() -> dict:
    """Liest die Config des Tools. Fehlt sie, wird ein leeres dict geliefert."""
    if not CONFIG_DATEI.exists():
        print(f"  ! {CONFIG_DATEI} nicht gefunden - bitte im Projektordner starten.")
        return {}
    try:
        with open(CONFIG_DATEI, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"  ! Config nicht lesbar: {e}")
        return {}


def freier_platz_gb(ordner: Path) -> float:
    try:
        return shutil.disk_usage(ordner).free / 1024**3
    except OSError:
        return 0.0


def schreibe_test(ziel: Path, bytes_gesamt: int) -> float:
    """
    Schreibt eine Testdatei und gibt den Durchsatz in MB/s zurueck.
    Am Ende wird os.fsync() gerufen, damit der Schreib-Cache des Betriebssystems
    das Ergebnis nicht schoenrechnet.
    """
    puffer = os.urandom(BLOCK)        # zufaellige Daten -> keine Kompression im NAS
    geschrieben = 0
    start = time.perf_counter()
    with open(ziel, "wb") as f:
        while geschrieben < bytes_gesamt:
            rest = min(BLOCK, bytes_gesamt - geschrieben)
            f.write(puffer[:rest])
            geschrieben += rest
        f.flush()
        os.fsync(f.fileno())
    dauer = time.perf_counter() - start
    return (geschrieben / 1024**2) / dauer if dauer > 0 else 0.0


def lies_test(quelle: Path) -> float:
    """Liest die Testdatei zurueck und gibt den Durchsatz in MB/s zurueck."""
    gelesen = 0
    start = time.perf_counter()
    with open(quelle, "rb") as f:
        while True:
            chunk = f.read(BLOCK)
            if not chunk:
                break
            gelesen += len(chunk)
    dauer = time.perf_counter() - start
    return (gelesen / 1024**2) / dauer if dauer > 0 else 0.0


def miss_ort(name: str, ordner: Path, groesse_gb: float) -> dict | None:
    """Misst Schreiben und Lesen an einem Ort. None, wenn der Ort nicht geht."""
    print(f"\n  {name}")
    print(f"    Pfad: {ordner}")

    if not ordner.exists():
        print("    -> Ordner existiert nicht, uebersprungen.")
        return None

    frei = freier_platz_gb(ordner)
    print(f"    frei: {frei:.1f} GB")
    if frei < groesse_gb * 1.5:
        print("    -> zu wenig Platz fuer den Test, uebersprungen.")
        return None

    testdatei = ordner / TESTDATEI_NAME
    bytes_gesamt = int(groesse_gb * 1024**3)

    try:
        print("    schreibe ...", end="", flush=True)
        schreiben = schreibe_test(testdatei, bytes_gesamt)
        print(f" {schreiben:7.1f} MB/s")

        print("    lese     ...", end="", flush=True)
        lesen = lies_test(testdatei)
        print(f" {lesen:7.1f} MB/s")
    except Exception as e:
        print(f"\n    ! Fehler: {e}")
        return None
    finally:
        testdatei.unlink(missing_ok=True)

    return {"name": name, "schreiben": schreiben, "lesen": lesen}


def sek(text: str, sekunden: float) -> str:
    m, s = divmod(int(sekunden), 60)
    return f"    {text:<42} {m:3d}:{s:02d}"


# --------------------------------------------------------------------------
# Hochrechnung
# --------------------------------------------------------------------------

def rechne_hoch(nas: dict, temp: dict, oldmkv: dict | None, film_gb: float):
    """
    Rechnet die gemessenen Durchsaetze auf einen Film hoch und zeigt,
    wie viel Prefetch bzw. Faststart-direkt-aufs-NAS sparen wuerden.
    """
    mb = film_gb * 1024                       # Filmgroesse in MB

    # Phasen wie in worker.py / _verarbeite_*_impl()
    p1 = mb / nas["lesen"] + mb / temp["schreiben"]        # MKV NAS -> Temp
    p2 = mb / temp["lesen"] + mb / temp["schreiben"]       # Remux (-c copy)
    p3 = mb / temp["lesen"] + mb / temp["schreiben"]       # Faststart-Rewrite
    p4 = mb / temp["lesen"] + mb / nas["schreiben"]        # MP4 -> NAS
    if oldmkv:
        p5 = mb / temp["lesen"] + mb / oldmkv["schreiben"] # MKV -> old MKV
    else:
        p5 = 0.0

    gesamt = p1 + p2 + p3 + p4 + p5

    print("\n" + "=" * 62)
    print(f"  HOCHRECHNUNG fuer einen Film von {film_gb:.0f} GB")
    print("=" * 62)
    print(sek("1. MKV vom NAS in den Arbeitsordner", p1))
    print(sek("2. Remux (ffmpeg -c copy)", p2))
    print(sek("3. Faststart-Umbau (moov nach vorne)", p3))
    print(sek("4. MP4 zurueck aufs NAS", p4))
    if oldmkv:
        print(sek("5. MKV nach 'old MKV'", p5))
    print("    " + "-" * 46)
    print(sek("GESAMT heute", gesamt))

    # --- Variante A: Prefetch ---------------------------------------------
    # Der Download der naechsten Datei laeuft parallel zu Remux + Faststart
    # der aktuellen. Gespart wird der kleinere der beiden Bloecke.
    spart_prefetch = min(p1, p2 + p3)

    # --- Variante B: Faststart schreibt direkt aufs NAS --------------------
    # Phase 3 und 4 werden zu EINEM Durchgang: lesen aus Temp, schreiben aufs NAS.
    p34_neu = mb / temp["lesen"] + mb / nas["schreiben"]
    spart_faststart = (p3 + p4) - p34_neu

    print("\n" + "=" * 62)
    print("  MOEGLICHE EINSPARUNGEN (pro Film)")
    print("=" * 62)
    print(sek("A) Prefetch der naechsten Datei", spart_prefetch)
          + f"   ({spart_prefetch / gesamt * 100:4.1f} %)")
    print(sek("B) Faststart direkt aufs NAS", spart_faststart)
          + f"   ({spart_faststart / gesamt * 100:4.1f} %)")
    print(sek("A + B zusammen", spart_prefetch + spart_faststart)
          + f"   ({(spart_prefetch + spart_faststart) / gesamt * 100:4.1f} %)")

    print("\n  Hinweis: A und B ueberlappen sich leicht - der kombinierte Wert")
    print("  ist eine Obergrenze. Und bei A konkurrieren Download und Upload")
    print("  um dieselbe Netzwerkleitung, wenn das NAS der Engpass ist.")

    engpass = "NAS/Netzwerk" if nas["lesen"] < temp["lesen"] / 2 else "lokale Platte"
    print(f"\n  Gemessener Engpass: {engpass}")
    if engpass == "NAS/Netzwerk":
        print("  -> Prefetch bringt wenig, weil die Leitung ohnehin voll ist.")
    else:
        print("  -> Prefetch lohnt sich, weil lokal genug Reserve da ist.")


# --------------------------------------------------------------------------
# Hauptprogramm
# --------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="Durchsatz-Messung fuers DV-Remux-Tool")
    p.add_argument("--groesse", type=float, default=2.0,
                   help="Groesse der Testdatei in GB (Vorgabe 2)")
    p.add_argument("--film", type=float, default=50.0,
                   help="Filmgroesse fuer die Hochrechnung in GB (Vorgabe 50)")
    args = p.parse_args()

    print("=" * 62)
    print("  DV Remux - Durchsatz-Messung")
    print("=" * 62)
    print(f"  Testdatei: {args.groesse:.1f} GB pro Ort")

    cfg = lies_config()
    root      = cfg.get("root")
    temp_pfad = cfg.get("lokale_kopie_pfad")
    old_pfad  = cfg.get("old_mkv_pfad")

    if not root or not temp_pfad:
        print("\n  ! 'root' oder 'lokale_kopie_pfad' fehlt in der Config.")
        sys.exit(1)

    nas    = miss_ort("NAS / Quelle", Path(root), args.groesse)
    temp   = miss_ort("Lokaler Arbeitsordner", Path(temp_pfad), args.groesse)
    oldmkv = miss_ort("old-MKV-Ziel", Path(old_pfad), args.groesse) if old_pfad else None

    if not nas or not temp:
        print("\n  ! Ohne NAS- und Temp-Messung keine Hochrechnung moeglich.")
        sys.exit(1)

    rechne_hoch(nas, temp, oldmkv, args.film)
    print()


if __name__ == "__main__":
    main()