"""Modulweite Konstanten und Ordnerstruktur."""

import sys
from pathlib import Path

# Dieses Modul liegt in dv_remux/ – der Projekt-Root ist eine Ebene höher.
PROJEKT_ROOT = Path(__file__).resolve().parent.parent

VERSION      = "5.14.3"
CONFIG_ORDNER = PROJEKT_ROOT / "config"
CONFIG_DATEI  = CONFIG_ORDNER / "dv_remux_config.json"
LOG_ORDNER    = PROJEKT_ROOT / "logs"
LANG_ORDNER   = PROJEKT_ROOT / "lang"
TEXT_CODECS   = {"subrip", "ass", "ssa", "webvtt", "mov_text", "text", "srt"}
# Unterordner, in den die Original-MKV gesichert wird, wenn kein globaler
# Sicherungspfad gesetzt ist. Wird beim Scannen ausgelassen, damit bereits
# gesicherte Originale nicht erneut verarbeitet werden.
SICHERUNGS_ORDNER_NAME = "old MKV"
# Seit v5.9.2 vom Remux-Pfad nicht mehr benutzt (Profil 5 wird nativ belassen,
# siehe konvertiere_dv_p5_zu_p8). Bleibt für die Statusanzeige in der GUI.
# Auf Windows heißt das Tool dovi_tool.exe, sonst dovi_tool.
DOVI_TOOL     = PROJEKT_ROOT / "tools" / (
    "dovi_tool.exe" if sys.platform == "win32" else "dovi_tool")
LOKALE_KOPIE_PUFFER = 2.3   # Sicherheitsfaktor für Platzbedarf bei lokaler Arbeitskopie
# Höchstzahl Zeilen im Log-Fenster der GUIs (die Log-Datei bleibt vollständig)
LOG_MAX_ZEILEN = 5000
# Unterprogramm "Filme verkleinern": eigenständige GUI im Nachbarordner.
# Wird aus der Haupt-GUI als EIGENER Prozess gestartet (kein Toplevel):
# beide GUIs konfigurieren ttk.Style global und würden sich im selben
# Tk-Interpreter gegenseitig umstylen; außerdem treibt die Verkleinerer-GUI
# ihr CLI-Skript ohnehin per Subprozess.
VERKLEINERER_GUI = PROJEKT_ROOT / "Filme verkleinern" / "Filme_verkleinern_GUI.py"
SPRACHEN      = {"de": "Deutsch", "en": "English"}
SPRACHE_DEFAULT = "en"


def stelle_ordner_sicher() -> None:
    """
    Legt die Projektordner an. Bewusst KEIN Import-Nebeneffekt: läge das
    Projekt auf einem schreibgeschützten Pfad, würde sonst schon der Import
    mit einem nackten Traceback scheitern statt mit einer Meldung.
    Wird beim Start aus dv_remux_gui.py aufgerufen.
    """
    for ordner in (CONFIG_ORDNER, LOG_ORDNER, LANG_ORDNER, DOVI_TOOL.parent):
        try:
            ordner.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            print(f"[Setup] Ordner {ordner} konnte nicht angelegt werden: {e}")
