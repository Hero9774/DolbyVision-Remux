"""
Vollduplex-Test fuer das NAS
============================

Beantwortet die eine entscheidende Frage: Kann das NAS gleichzeitig lesen UND
schreiben, ohne dass der Durchsatz einbricht?

  - Bricht er NICHT ein  -> ein Prefetch-Thread halbiert die Bearbeitungszeit.
  - Bricht er EIN        -> Prefetch bringt nur ein paar Prozent, lohnt nicht.

Aufruf (im Projektordner):

    python duplex_test.py

Optionen:

    python duplex_test.py --groesse 8      # 8 GB pro Durchgang statt 4
    python duplex_test.py --film 50        # Hochrechnung fuer 50-GB-Film

Das Skript LIEST vorhandene Filmdateien (nur lesend, nie schreibend) und legt
EINE Testdatei "_dv_remux_speedtest.tmp" auf dem NAS an, die es danach wieder
loescht. Die Endung .tmp kennt Jellyfin nicht, es wird also nichts gescannt.
"""

import argparse
import json
import os
import threading
import time
from pathlib import Path

CONFIG_DATEI = Path("config") / "dv_remux_config.json"
BLOCK = 64 * 1024 * 1024                     # 64 MB, wie kopiere_mit_fortschritt()
TESTDATEI_NAME = "_dv_remux_speedtest.tmp"
MEDIEN_ENDUNGEN = (".mkv", ".mp4", ".m2ts", ".ts", ".avi")


# --------------------------------------------------------------------------
# Vorbereitung
# --------------------------------------------------------------------------

def lies_config() -> dict:
    if not CONFIG_DATEI.exists():
        print(f"  ! {CONFIG_DATEI} nicht gefunden - bitte im Projektordner starten.")
        return {}
    try:
        with open(CONFIG_DATEI, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"  ! Config nicht lesbar: {e}")
        return {}


def finde_lesequellen(root: Path, mindest_bytes: int) -> list[Path]:
    """
    Sucht vorhandene Mediendateien, die gross genug zum Lesen sind.
    Warum keine selbst geschriebene Testdatei? Windows haelt frisch geschriebene
    Daten im SMB-Cache - der Lesetest waere dann viel zu optimistisch.
    """
    treffer = []
    print("    suche Lesequellen ...", end="", flush=True)
    try:
        for p in root.rglob("*"):
            if p.suffix.lower() in MEDIEN_ENDUNGEN:
                try:
                    if p.stat().st_size >= mindest_bytes:
                        treffer.append(p)
                except OSError:
                    continue
            if len(treffer) >= 4:
                break
    except OSError as e:
        print(f"\n    ! Suche fehlgeschlagen: {e}")
    print(f" {len(treffer)} gefunden")
    return treffer


# --------------------------------------------------------------------------
# Messungen
# --------------------------------------------------------------------------

def lies_bytes(quelle: Path, anzahl: int, offset: int = 0) -> float:
    """Liest 'anzahl' Bytes ab 'offset'. Rueckgabe: MB/s."""
    gelesen = 0
    start = time.perf_counter()
    with open(quelle, "rb") as f:
        f.seek(offset)
        while gelesen < anzahl:
            chunk = f.read(min(BLOCK, anzahl - gelesen))
            if not chunk:
                break
            gelesen += len(chunk)
    dauer = time.perf_counter() - start
    return (gelesen / 1024**2) / dauer if dauer > 0 else 0.0


def schreibe_bytes(ziel: Path, anzahl: int) -> float:
    """Schreibt 'anzahl' Bytes. Rueckgabe: MB/s. fsync verhindert Schoenrechnen."""
    puffer = os.urandom(BLOCK)
    geschrieben = 0
    start = time.perf_counter()
    with open(ziel, "wb") as f:
        while geschrieben < anzahl:
            rest = min(BLOCK, anzahl - geschrieben)
            f.write(puffer[:rest])
            geschrieben += rest
        f.flush()
        os.fsync(f.fileno())
    dauer = time.perf_counter() - start
    return (geschrieben / 1024**2) / dauer if dauer > 0 else 0.0


def gleichzeitig(quelle: Path, offset: int, ziel: Path, anzahl: int) -> tuple:
    """
    Startet Lesen und Schreiben in zwei Threads gleichzeitig.
    Rueckgabe: (lese_MB_s, schreib_MB_s)
    """
    ergebnis = {}

    def _lesen():
        ergebnis["lesen"] = lies_bytes(quelle, anzahl, offset)

    def _schreiben():
        ergebnis["schreiben"] = schreibe_bytes(ziel, anzahl)

    t1 = threading.Thread(target=_lesen)
    t2 = threading.Thread(target=_schreiben)

    # Beide moeglichst zeitgleich starten
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    return ergebnis.get("lesen", 0.0), ergebnis.get("schreiben", 0.0)


# --------------------------------------------------------------------------
# Auswertung
# --------------------------------------------------------------------------

def mmss(sekunden: float) -> str:
    m, s = divmod(int(sekunden), 60)
    return f"{m:3d}:{s:02d}"


def bewerte(solo_lesen, solo_schreiben, par_lesen, par_schreiben, film_gb):
    mb = film_gb * 1024

    # Wirkungsgrad: wie viel vom Solo-Durchsatz bleibt im Parallelbetrieb uebrig?
    # Auf 100 % begrenzen: ein Wert ueber dem Solo-Ergebnis ist Messrauschen und
    # darf einen Einbruch in der anderen Richtung nicht ausgleichen.
    eff_l = min(par_lesen / solo_lesen, 1.0) if solo_lesen else 0
    eff_s = min(par_schreiben / solo_schreiben, 1.0) if solo_schreiben else 0
    eff   = min(eff_l, eff_s)

    print("\n" + "=" * 62)
    print("  ERGEBNIS")
    print("=" * 62)
    print(f"    {'':<14}{'allein':>12}{'gleichzeitig':>14}{'davon uebrig':>14}")
    print(f"    {'Lesen':<14}{solo_lesen:9.1f} MB/s{par_lesen:11.1f} MB/s{eff_l*100:12.0f} %")
    print(f"    {'Schreiben':<14}{solo_schreiben:9.1f} MB/s{par_schreiben:11.1f} MB/s{eff_s*100:12.0f} %")
    print(f"\n    Summe allein:       {solo_lesen + solo_schreiben:7.1f} MB/s")
    print(f"    Summe gleichzeitig: {par_lesen + par_schreiben:7.1f} MB/s")

    # --- Hochrechnung -----------------------------------------------------
    down_solo = mb / solo_lesen if solo_lesen else 0
    up_solo   = mb / solo_schreiben if solo_schreiben else 0
    lokal     = 97.0            # gemessene 1:37 fuer Remux + Faststart + old MKV

    heute = down_solo + up_solo + lokal

    down_par = mb / par_lesen if par_lesen else 0
    up_par   = mb / par_schreiben if par_schreiben else 0
    # Mit Prefetch laeuft der Download der naechsten Datei parallel zum Upload
    # der aktuellen. Im eingeschwungenen Zustand bestimmt der laengere von beiden
    # den Takt; das Lokale laeuft ebenfalls dahinter.
    mit_prefetch = max(down_par, up_par) + lokal

    print("\n" + "=" * 62)
    print(f"  HOCHRECHNUNG pro Film ({film_gb:.0f} GB)")
    print("=" * 62)
    print(f"    heute (alles nacheinander)      {mmss(heute)}")
    print(f"    mit Prefetch-Thread             {mmss(mit_prefetch)}")
    ersparnis = heute - mit_prefetch
    proz = ersparnis / heute * 100 if heute else 0
    print(f"    Ersparnis                       {mmss(ersparnis)}   ({proz:.0f} %)")

    # --- Empfehlung -------------------------------------------------------
    print("\n" + "=" * 62)
    print("  EMPFEHLUNG")
    print("=" * 62)
    if eff >= 0.80:
        print("    Das NAS haelt Lesen und Schreiben gleichzeitig fast voll durch.")
        print("    -> Prefetch lohnt sich deutlich. Umbau empfohlen.")
    elif eff >= 0.60:
        print("    Das NAS verliert im Parallelbetrieb spuerbar, aber nicht dramatisch.")
        print("    -> Prefetch lohnt sich noch. Abwaegen gegen den Aufwand.")
    else:
        print("    Der Durchsatz bricht im Parallelbetrieb stark ein - vermutlich")
        print("    Festplatten im NAS, die zwischen Lesen und Schreiben springen.")
        print("    -> Prefetch bringt kaum etwas. Nicht umbauen.")
    print()


# --------------------------------------------------------------------------
# Hauptprogramm
# --------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="Vollduplex-Test fuers NAS")
    p.add_argument("--groesse", type=float, default=4.0,
                   help="Datenmenge pro Durchgang in GB (Vorgabe 4)")
    p.add_argument("--film", type=float, default=50.0,
                   help="Filmgroesse fuer die Hochrechnung in GB (Vorgabe 50)")
    args = p.parse_args()

    anzahl = int(args.groesse * 1024**3)

    print("=" * 62)
    print("  NAS Vollduplex-Test")
    print("=" * 62)
    print(f"  Datenmenge: {args.groesse:.1f} GB pro Durchgang")

    cfg = lies_config()
    root = cfg.get("root")
    if not root:
        print("\n  ! 'root' fehlt in der Config.")
        return
    root = Path(root)
    if not root.exists():
        print(f"\n  ! {root} nicht erreichbar.")
        return

    print(f"  NAS-Pfad:   {root}")

    # Zwei verschiedene Lesequellen bzw. zwei Offsets, damit der SMB-Cache
    # den zweiten Lesetest nicht faelscht.
    quellen = finde_lesequellen(root, anzahl)
    if not quellen:
        print(f"\n  ! Keine Mediendatei >= {args.groesse:.0f} GB unter {root} gefunden.")
        print("    Mit --groesse 2 nochmal versuchen.")
        return

    quelle_solo = quellen[0]
    if len(quellen) > 1:
        quelle_par, offset_par = quellen[1], 0
        cache_hinweis = ""
    else:
        # Nur eine Datei: zweiten Durchgang aus einem anderen Bereich lesen
        groesse = quelle_solo.stat().st_size
        quelle_par = quelle_solo
        offset_par = anzahl if groesse >= anzahl * 2 else 0
        cache_hinweis = ("    Hinweis: nur eine Quelldatei gefunden - falls die Werte\n"
                         "    unrealistisch hoch sind, kann der SMB-Cache mitspielen.\n")

    ziel = root / TESTDATEI_NAME

    try:
        print("\n  Durchgang 1 von 3: nur Lesen")
        print(f"    Quelle: {quelle_solo.name}")
        solo_lesen = lies_bytes(quelle_solo, anzahl)
        print(f"    -> {solo_lesen:.1f} MB/s")

        print("\n  Durchgang 2 von 3: nur Schreiben")
        solo_schreiben = schreibe_bytes(ziel, anzahl)
        print(f"    -> {solo_schreiben:.1f} MB/s")

        print("\n  Durchgang 3 von 3: Lesen UND Schreiben gleichzeitig")
        print(f"    Quelle: {quelle_par.name}")
        par_lesen, par_schreiben = gleichzeitig(quelle_par, offset_par, ziel, anzahl)
        print(f"    -> Lesen {par_lesen:.1f} MB/s / Schreiben {par_schreiben:.1f} MB/s")
    except Exception as e:
        print(f"\n  ! Fehler waehrend der Messung: {e}")
        return
    finally:
        ziel.unlink(missing_ok=True)

    if cache_hinweis:
        print("\n" + cache_hinweis)

    bewerte(solo_lesen, solo_schreiben, par_lesen, par_schreiben, args.film)


if __name__ == "__main__":
    main()