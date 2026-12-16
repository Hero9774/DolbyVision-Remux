"""Kernpipeline: P5→P8-Konvertierung, Untertitel-Extraktion, NFO-Update,
normaler Remux, Log-Datei-Schreiben und Session-Rollback."""

import json
import queue
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from dv_remux.konstanten import LOG_ORDNER, TEXT_CODECS, VERSION
from dv_remux.sprache import t, _bereinige_log
from dv_remux.mkv_analyse import (ermittle_audio_streams, ermittle_spurdauern,
                                  ermittle_video_codec, ermittle_video_geometrie)
from dv_remux.mp4_binary import (_berechne_dv_level, _dvcc_vorhanden,
                                 injiziere_dvcc_box, mache_faststart_und_ftyp)
from dv_remux.rpu_analyse import rpu_ist_einlagig
from dv_remux.zeitstempel import (entferne_eos_am_stromende, lese_framecrc_pts,
                                  uebernehme_video_zeitstempel)

# Namensbestandteile, die HINTER dem Sprachcode einer SRT stehen können.
# Werden beim Auslesen der Sprache für die NFO abgeschnitten.
SRT_MARKER = {"forced", "erzwungen", "sdh", "cc", "hi"}


def konvertiere_dv_p5_zu_p8(
        ffmpeg: Path, dovi_tool: Path, ffprobe: Path,
        mkv_pfad: Path, mp4_pfad: Path,
        log_q: queue.Queue, task_q: queue.Queue,
        simulation: bool, log_zeilen: list,
        stopp_event=None, dts_zu_eac3: bool = False) -> bool:
    """
    !!! WIRD SEIT v5.9.2 NICHT MEHR AUFGERUFEN – NICHT REAKTIVIEREN !!!

    Die Funktion erzeugt KEIN gültiges Profil 8.1. dovi_tool schreibt nur die
    RPU um; die Bilddaten des Basislayers bleiben in IPT-PQ-C2. Das Ergebnis
    behauptet im dvcC-Record einen HDR10-kompatiblen Basislayer und liefert
    IPT-Pixel – gemessen an SNW S04E02/E03: video_full_range_flag=1 und
    colour_primaries/transfer/matrix jeweils 2 (unspecified), während eine
    gesunde Datei 0 / 9 / 16 / 9 zeigt. LG-Player und Jellyfin verweigern
    solche Dateien.

    Eine echte Konvertierung braucht zwischen Schritt 1 und 2 zusätzlich ein
    Re-Encode des Basislayers (libplacebo: IPT-PQ-C2 → BT.2020/PQ) – also
    verlustbehaftet und um Größenordnungen langsamer. Wer das will, baut es
    hier ein; der bestehende Ablauf allein genügt nicht.

    Ursprüngliche Beschreibung:
      Schritt 1: HEVC-Stream extrahieren (ffmpeg -c:v copy)
      Schritt 2: RPU konvertieren P5→P8.1 + CMv4.0-Metadaten
                 (dovi_tool --edit-config add_cmv4_default_metadata=true -m 3 convert)
      Schritt 3: MP4 zusammensetzen (P8-HEVC + Audio aus Original-MKV, kein faststart)
      Schritt 4: dvcC-Box injizieren (Dolby Vision Configuration Record)
      Schritt 5: faststart – moov vor mdat schieben, major_brand mp42
    Temp-Dateien werden in jedem Fall bereinigt (auch bei Fehler).
    """
    if simulation:
        text = t("p5p8.sim", mkv=mkv_pfad.name, mp4=mp4_pfad.name)
        log_q.put(("SIM", text))
        log_zeilen.append(_bereinige_log(text))
        for p in range(0, 101, 5):
            task_q.put({"sub_prog": p})
            time.sleep(0.04)
        return True

    tmp_dir        = Path(tempfile.gettempdir())
    tmp_hevc       = tmp_dir / f"_dv_remux_{mp4_pfad.stem}.hevc"
    tmp_hevc_p8    = tmp_dir / f"_dv_remux_{mp4_pfad.stem}_p8.hevc"
    tmp_editor_cfg = tmp_dir / f"_dv_remux_{mp4_pfad.stem}_editor.json"

    def cleanup():
        for tmp in (tmp_hevc, tmp_hevc_p8, tmp_editor_cfg):
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass

    proc = None
    try:
        # ── Schritt 1: HEVC extrahieren ────────────────────────────────────
        task_q.put({"schritt": t("p5p8.taskstep1"), "sub_prog": 0})
        text = t("p5p8.step1_start")
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))

        befehl1 = [str(ffmpeg), "-i", str(mkv_pfad),
                   "-c:v", "copy", "-an", "-sn", "-y", str(tmp_hevc)]
        proc = subprocess.Popen(befehl1, stderr=subprocess.PIPE,
                                stdout=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace")
        dauer_sek = None
        for zeile in proc.stderr:
            if stopp_event and stopp_event.is_set():
                proc.terminate(); proc.wait(); cleanup()
                text = t("p5p8.abgebrochen")
                log_q.put(("WARN", text))
                log_zeilen.append(_bereinige_log(text))
                mp4_pfad.unlink(missing_ok=True)
                return False
            zeile = zeile.rstrip()
            if "Duration:" in zeile and dauer_sek is None:
                try:
                    teil = zeile.split("Duration:")[1].split(",")[0].strip()
                    h, m, s = teil.split(":")
                    dauer_sek = int(h)*3600 + int(m)*60 + float(s)
                except Exception:
                    pass
            if zeile.startswith("frame=") and "time=" in zeile:
                try:
                    zeit_str = zeile.split("time=")[1].split()[0]
                    h, m, s = zeit_str.split(":")
                    vergangen = int(h)*3600 + int(m)*60 + float(s)
                    if dauer_sek and dauer_sek > 0:
                        task_q.put({"sub_prog": min(int(vergangen / dauer_sek * 33), 32)})
                except Exception:
                    pass
        proc.wait()
        if proc.returncode != 0:
            text = t("p5p8.step1_failed")
            log_q.put(("ERR", text))
            log_zeilen.append(_bereinige_log(text))
            cleanup(); return False
        task_q.put({"sub_prog": 25})
        text = t("p5p8.step1_ok")
        log_q.put(("OK", text))
        log_zeilen.append(_bereinige_log(text))

        # ── Schritt 2: RPU P5 → P8.1 konvertieren + CMv4.0-Metadaten ────────
        task_q.put({"schritt": t("p5p8.taskstep2"), "sub_prog": 25})
        text = t("p5p8.step2_start")
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))

        # CMv4.0-Editor-Config schreiben (dovi_tool ≥ 2.3.3); ältere Versionen
        # ignorieren unbekannte JSON-Keys ohne Fehler.
        # "mode" MUSS mit in die Config: sobald --edit-config gesetzt ist,
        # ignoriert dovi_tool 2.3.3 den -m-Schalter der Kommandozeile – ohne
        # Meldung und mit Returncode 0 (siehe konvertiere_dv_p7_zu_p8).
        cmv4_aktiv = False
        try:
            tmp_editor_cfg.write_text(
                '{"mode": 3, "add_cmv4_default_metadata": true}',
                encoding="utf-8")
            befehl2 = [str(dovi_tool),
                       "--edit-config", str(tmp_editor_cfg),
                       "-m", "3", "convert",
                       str(tmp_hevc), "-o", str(tmp_hevc_p8)]
            cmv4_aktiv = True
        except Exception:
            befehl2 = [str(dovi_tool), "-m", "3", "convert",
                       str(tmp_hevc), "-o", str(tmp_hevc_p8)]

        erg2 = subprocess.run(befehl2, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
        if erg2.returncode != 0 and cmv4_aktiv:
            # Fallback: ohne --edit-config (sehr alte dovi_tool-Version)
            text = t("p5p8.cmv4_fallback")
            log_q.put(("WARN", text))
            log_zeilen.append(_bereinige_log(text))
            befehl2 = [str(dovi_tool), "-m", "3", "convert",
                       str(tmp_hevc), "-o", str(tmp_hevc_p8)]
            erg2 = subprocess.run(befehl2, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=600)
            cmv4_aktiv = False

        if erg2.returncode != 0:
            fehler = (erg2.stderr or erg2.stdout or "").strip()[-300:]
            text = t("p5p8.dovi_tool_error", code=erg2.returncode, fehler=fehler)
            log_q.put(("ERR", text))
            log_zeilen.append(_bereinige_log(text))
            cleanup(); return False

        task_q.put({"sub_prog": 50})
        cmv4_suffix = t("p5p8.cmv4_suffix") if cmv4_aktiv else ""
        text = t("p5p8.step2_ok", cmv4_suffix=cmv4_suffix)
        log_q.put(("OK", text))
        log_zeilen.append(_bereinige_log(text))

        # DV-Level für dvcC-Box aus Streaminfo bestimmen
        dv_level = 6
        try:
            s_info = json.loads(subprocess.run(
                [str(ffprobe), "-v", "quiet", "-print_format", "json",
                 "-show_streams", "-select_streams", "v:0", str(mkv_pfad)],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=30).stdout
            ).get("streams", [{}])[0]
            breite  = int(s_info.get("width",  3840))
            hoehe   = int(s_info.get("height", 2160))
            fps_raw = s_info.get("r_frame_rate", "24/1")
            fps_n, fps_d = (int(x) for x in fps_raw.split("/")) if "/" in fps_raw else (24, 1)
            dv_level = _berechne_dv_level(breite, hoehe, fps_n / max(fps_d, 1))
        except Exception:
            pass

        # ── Schritt 3: MP4 zusammensetzen (ohne faststart) ────────────────
        task_q.put({"schritt": t("p5p8.taskstep3"), "sub_prog": 50})
        text = t("p5p8.step3_start", mp4=mp4_pfad.name)
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))

        # Audio: TrueHD raus, Rettungsfall siehe plane_audio_spuren
        alle_audio = ermittle_audio_streams(ffprobe, mkv_pfad)
        gemappt3, rettung3 = plane_audio_spuren(alle_audio)
        ausgelassen3 = len(alle_audio) - len(gemappt3)
        if ausgelassen3:
            text = t("p5p8.truehd_excluded", anzahl=ausgelassen3)
            log_q.put(("WARN", text))
            log_zeilen.append(_bereinige_log(text))
        if rettung3:
            text = t("remux.truehd_rettung",
                     anzahl=len(rettung3), bitrate=EAC3_BITRATE)
            log_q.put(("WARN", text))
            log_zeilen.append(_bereinige_log(text))

        audio_maps = []
        for s in gemappt3:
            audio_maps += ["-map", f"1:{s['index']}"]

        # DTS ist im MP4-Container nur als mp4a/esds darstellbar; Hardware-Player
        # verweigern dann die GANZE Datei. Derselbe Fix wie in remux_zu_mp4().
        audio_codec_args3, anzahl_dts3 = dts_audio_argumente(
            gemappt3, wandel_indizes=rettung3, dts_wandeln=dts_zu_eac3)
        if anzahl_dts3:
            text = t("remux.dts_zu_eac3", anzahl=anzahl_dts3, bitrate=EAC3_BITRATE)
            log_q.put(("INFO", text))
            log_zeilen.append(_bereinige_log(text))

        # Anamorphe Quelle auch hier normalisieren (siehe anamorph_argumente)
        geometrie3 = ermittle_video_geometrie(ffprobe, mkv_pfad)
        anamorph3, status3 = anamorph_argumente(geometrie3)
        if status3:
            # Auch "zu_stark" melden – sonst bleibt die MP4 anamorph, Jellyfin
            # verweigert Direct Play und im Log steht kein Hinweis darauf.
            schluessel3 = {"fix": "p5p8.anamorph_fix",
                           "zu_stark": "p5p8.anamorph_zu_stark"}[status3]
            sar3 = geometrie3.get("sar", (1, 1))
            text = t(schluessel3, sar=f"{sar3[0]}:{sar3[1]}",
                     breite=geometrie3.get("breite", 0),
                     hoehe=geometrie3.get("hoehe", 0))
            log_q.put(("INFO" if status3 == "fix" else "WARN", text))
            log_zeilen.append(_bereinige_log(text))

        # Kein -movflags +faststart: moov landet am Ende → dvcC-Injektion
        # (Schritt 4) kann Box-Offsets unverändert lassen
        befehl3 = ([str(ffmpeg),
                    "-i", str(tmp_hevc_p8),
                    "-i", str(mkv_pfad)]
                   + ["-map", "0:v:0"] + audio_maps
                   + ["-c", "copy", "-strict", "unofficial",
                      "-tag:v", "dvh1"] + audio_codec_args3 + anamorph3
                   + ["-y", str(mp4_pfad)])

        proc = subprocess.Popen(befehl3, stderr=subprocess.PIPE,
                                stdout=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace")
        dauer_sek = None
        stderr_z3 = []
        for zeile in proc.stderr:
            if stopp_event and stopp_event.is_set():
                proc.terminate(); proc.wait(); cleanup()
                text = t("p5p8.abgebrochen")
                log_q.put(("WARN", text))
                log_zeilen.append(_bereinige_log(text))
                mp4_pfad.unlink(missing_ok=True)
                return False
            zeile = zeile.rstrip()
            stderr_z3.append(zeile)
            if "Duration:" in zeile and dauer_sek is None:
                try:
                    teil = zeile.split("Duration:")[1].split(",")[0].strip()
                    h, m, s = teil.split(":")
                    dauer_sek = int(h)*3600 + int(m)*60 + float(s)
                except Exception:
                    pass
            if zeile.startswith("frame=") and "time=" in zeile:
                try:
                    zeit_str = zeile.split("time=")[1].split()[0]
                    h, m, s = zeit_str.split(":")
                    vergangen = int(h)*3600 + int(m)*60 + float(s)
                    if dauer_sek and dauer_sek > 0:
                        pct = 50 + min(int(vergangen / dauer_sek * 45), 44)
                        task_q.put({"sub_prog": pct})
                except Exception:
                    pass
                log_q.put(("PROG", f"     {zeile}"))
        proc.wait()
        if proc.returncode != 0:
            for z in stderr_z3[-15:]:
                if z.strip():
                    log_q.put(("ERR", f"     {z}"))
                    log_zeilen.append(f"     {z}")
            text = t("p5p8.step3_failed")
            log_q.put(("ERR", text))
            log_zeilen.append(_bereinige_log(text))
            mp4_pfad.unlink(missing_ok=True)   # halbfertige Datei nicht liegen lassen
            return False

        # ── Schritt 4: dvcC-Box injizieren ────────────────────────────────
        task_q.put({"schritt": t("p5p8.taskstep4"), "sub_prog": 93})
        text = t("p5p8.step4_start", level=dv_level)
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))
        # Neuere ffmpeg-Versionen schreiben den DV-Record beim Muxen selbst –
        # dann ist nichts zu injizieren und das ist kein Fehler.
        if _dvcc_vorhanden(mp4_pfad):
            text = t("p5p8.step4_bereits")
            log_q.put(("OK", text))
            log_zeilen.append(_bereinige_log(text))
        elif not injiziere_dvcc_box(mp4_pfad, dv_profil=8, dv_level=dv_level, compat_id=1):
            text = t("p5p8.step4_failed")
            log_q.put(("ERR", text))
            log_zeilen.append(_bereinige_log(text))
            mp4_pfad.unlink(missing_ok=True)
            return False
        else:
            text = t("p5p8.step4_ok")
            log_q.put(("OK", text))
            log_zeilen.append(_bereinige_log(text))

        # ── Schritt 5: faststart – moov vor mdat schieben ─────────────────
        task_q.put({"schritt": t("p5p8.taskstep5"), "sub_prog": 96})
        text = t("p5p8.step5_start")
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))
        if mache_faststart_und_ftyp(mp4_pfad):
            task_q.put({"sub_prog": 100})
            cmv4_info = t("p5p8.cmv4_info_suffix") if cmv4_aktiv else ""
            text = t("p5p8.step5_ok", cmv4_info=cmv4_info)
            log_q.put(("OK", text))
            log_zeilen.append(_bereinige_log(text))
            return True
        else:
            # faststart-Fehler ist nicht fatal — dvcC ist bereits gesetzt
            text = t("p5p8.step5_warn")
            log_q.put(("WARN", text))
            log_zeilen.append(_bereinige_log(text))
            return True

    except Exception as e:
        text = t("p5p8.exception", fehler=e)
        log_q.put(("ERR", text))
        log_zeilen.append(_bereinige_log(text))
        return False
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate(); proc.wait()
        cleanup()


def _ffmpeg_mit_fortschritt(befehl: list, log_q: queue.Queue, task_q: queue.Queue,
                            log_zeilen: list, stopp_event,
                            prog_von: int, prog_bis: int,
                            prog_loggen: bool = False):
    """
    ffmpeg starten und stderr zeilenweise auswerten (Dauer + time= → Fortschritt).

    Rückgabe: (returncode, letzte_stderr_zeilen). returncode ist None, wenn der
    Lauf über stopp_event abgebrochen wurde.
    """
    proc = subprocess.Popen(befehl, stderr=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace")
    spanne   = max(prog_bis - prog_von, 1)
    dauer_sek = None
    zeilen    = []
    try:
        for zeile in proc.stderr:
            if stopp_event and stopp_event.is_set():
                proc.terminate(); proc.wait()
                return None, zeilen
            zeile = zeile.rstrip()
            zeilen.append(zeile)
            if "Duration:" in zeile and dauer_sek is None:
                try:
                    teil = zeile.split("Duration:")[1].split(",")[0].strip()
                    h, m, sek = teil.split(":")
                    dauer_sek = int(h) * 3600 + int(m) * 60 + float(sek)
                except Exception:
                    pass
            if zeile.startswith("frame=") and "time=" in zeile:
                try:
                    zeit_str = zeile.split("time=")[1].split()[0]
                    h, m, sek = zeit_str.split(":")
                    vergangen = int(h) * 3600 + int(m) * 60 + float(sek)
                    if dauer_sek and dauer_sek > 0:
                        anteil = min(vergangen / dauer_sek, 1.0)
                        task_q.put({"sub_prog": prog_von + int(anteil * spanne)})
                except Exception:
                    pass
                if prog_loggen:
                    log_q.put(("PROG", f"     {zeile}"))
        proc.wait()
        return proc.returncode, zeilen
    finally:
        if proc.poll() is None:
            proc.terminate(); proc.wait()


# Freier Platz im Zwischenordner des Profil-7-Wegs, als Vielfaches der MKV
P7_PLATZ_FAKTOR = 2.0


def _startzeit_ticks(ffprobe: Path, pfad: Path, zeitbasis: tuple):
    """Startzeit des Containers (kleinste Startzeit aller Spuren) in Ticks der
    gegebenen Zeitbasis, oder None wenn ffprobe sie nicht liefert."""
    try:
        erg = subprocess.run(
            [str(ffprobe), "-v", "error", "-show_entries", "format=start_time",
             "-of", "default=nw=1:nk=1", str(pfad)],
            capture_output=True, text=True, timeout=60)
        sek = float(erg.stdout.strip())
        return round(sek * zeitbasis[1] / zeitbasis[0])
    except Exception:
        return None


def konvertiere_dv_p7_zu_p8(
        ffmpeg: Path, dovi_tool: Path, ffprobe: Path,
        mkv_pfad: Path, mp4_pfad: Path,
        log_q: queue.Queue, task_q: queue.Queue,
        simulation: bool, log_zeilen: list,
        stopp_event=None, dts_zu_eac3: bool = False) -> bool:
    """
    DV Profil 7 (Dual-Layer) → Profil 8.1, ohne Re-Encoding.

    WARUM das hier funktioniert, bei Profil 5 aber nicht (siehe die Warnung an
    konvertiere_dv_p5_zu_p8): dovi_tool fasst ausschließlich die RPU an. Bei
    Profil 5 liegt der Basislayer in IPT-PQ-C2, ein Profil-8.1-Record wäre also
    eine Lüge über die Pixel. Bei Profil 7 ist der Basislayer per Definition
    schon BT.2020/PQ – echtes HDR10. Nach dem Wegwerfen des Enhancement-Layers
    beschreibt ein 8.1-Record die Datei korrekt.

    Der Enhancement-Layer steckt als UNSPEC63-NAL zwischen den Base-Layer-Frames,
    die RPU als UNSPEC62. MP4-Player können mit dem EL nichts anfangen; bliebe er
    drin, wäre er nur Ballast. "dovi_tool -m 2 convert --discard" wirft ihn weg
    und schreibt die RPU als Single-Layer 8.1.

      Schritt 1: HEVC-Stream extrahieren (BL + EL + RPU, ffmpeg -c:v copy)
      Schritt 2: dovi_tool -m 2 convert --discard  (+ CMv4.0-Metadaten)
      Schritt 3: Bild-MP4 aus dem Rohstrom (nur Video)
      Schritt 3b: Video-Zeitstempel aus der MKV in die Bild-MP4 schreiben
      Schritt 3c: Bild-MP4 + Ton aus der MKV zur Ziel-MP4 mischen – 'hvc1',
                  kein faststart
      Schritt 4: dvvC-Box injizieren, falls ffmpeg sie nicht selbst geschrieben hat
      Schritt 5: faststart – moov vor mdat, major_brand mp42

    Schritt 3 setzt bewusst 'hvc1' (nicht 'dvh1'): 8.1 ist cross-kompatibel und
    gehört laut Dolby-ISOBMFF-Spec in einen hvc1-Entry, wo die Box dvvC heißt.
    _dv_box_typ() leitet das aus Entry-Typ + Profil ab.
    """
    if simulation:
        text = t("p7p8.sim", mkv=mkv_pfad.name, mp4=mp4_pfad.name)
        log_q.put(("SIM", text))
        log_zeilen.append(_bereinige_log(text))
        for p in range(0, 101, 5):
            task_q.put({"sub_prog": p})
            time.sleep(0.04)
        return True

    def melde(typ, schluessel, **kw):
        text = t(schluessel, **kw)
        log_q.put((typ, text))
        log_zeilen.append(_bereinige_log(text))
        return text

    # Zwischendateien neben die Ziel-MP4 (= lokaler Arbeitsordner, wenn
    # aktiv, sonst der Filmordner) – NICHT in den Windows-Temp-Ordner auf C:.
    # Die Rohströme sind zusammen fast doppelt so groß wie der Film (Mission:
    # Impossible: 52 + 47 GB) und wurden dort früher ungeprüft abgelegt.
    tmp_dir        = mp4_pfad.parent
    tmp_hevc       = tmp_dir / f"_dv_remux_{mp4_pfad.stem}_p7.hevc"
    tmp_hevc_p8    = tmp_dir / f"_dv_remux_{mp4_pfad.stem}_p7_p8.hevc"
    tmp_editor_cfg = tmp_dir / f"_dv_remux_{mp4_pfad.stem}_p7_editor.json"
    tmp_zeiten     = tmp_dir / f"_dv_remux_{mp4_pfad.stem}_p7_zeiten.txt"
    tmp_bild_mp4   = tmp_dir / f"_dv_remux_{mp4_pfad.stem}_p7_bild.mp4"

    def cleanup():
        for tmp in (tmp_hevc, tmp_hevc_p8, tmp_editor_cfg, tmp_zeiten,
                    tmp_bild_mp4):
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass

    def abbruch():
        melde("WARN", "p7p8.abgebrochen")
        cleanup()
        mp4_pfad.unlink(missing_ok=True)
        return False

    # Platzbedarf im Zwischenordner: Spitze sind Rohstrom + umgewandelter
    # Strom in Schritt 2 bzw. MP4 + faststart-Kopie in Schritt 5, jeweils
    # knapp das Doppelte der MKV. Beide Rohströme werden gelöscht, sobald sie
    # nicht mehr gebraucht werden.
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        benoetigt = mkv_pfad.stat().st_size * P7_PLATZ_FAKTOR
        frei = shutil.disk_usage(tmp_dir).free
    except OSError as e:
        melde("ERR", "p7p8.platz_unbekannt", ordner=tmp_dir, fehler=e)
        return False
    if frei < benoetigt:
        melde("ERR", "p7p8.zu_wenig_platz", ordner=tmp_dir,
              frei=round(frei / 1024**3, 1),
              noetig=round(benoetigt / 1024**3, 1))
        return False

    try:
        # ── Schritt 1: HEVC extrahieren (enthält noch BL + EL + RPU) ───────
        task_q.put({"schritt": t("p7p8.taskstep1"), "sub_prog": 0})
        melde("INFO", "p7p8.step1_start")
        # Zweiter Ausgang im selben Lesedurchgang: die Zeitstempel jedes
        # Video-Pakets (framecrc). Der rohe HEVC-Strom verliert sie, Schritt
        # 3b schreibt sie aus dieser Liste zurück in die MP4.
        code, _ = _ffmpeg_mit_fortschritt(
            [str(ffmpeg), "-i", str(mkv_pfad),
             "-map", "0:v:0", "-c:v", "copy", "-an", "-sn", "-y", str(tmp_hevc),
             "-map", "0:v:0", "-c:v", "copy", "-f", "framecrc",
             "-y", str(tmp_zeiten)],
            log_q, task_q, log_zeilen, stopp_event, 0, 33)
        if code is None:
            return abbruch()
        if code != 0 or not tmp_hevc.exists() or tmp_hevc.stat().st_size == 0:
            melde("ERR", "p7p8.step1_failed")
            cleanup()
            return False
        task_q.put({"sub_prog": 33})
        melde("OK", "p7p8.step1_ok",
              groesse=round(tmp_hevc.stat().st_size / 1024 / 1024))

        # ── Schritt 2: RPU nach 8.1, Enhancement-Layer verwerfen ───────────
        task_q.put({"schritt": t("p7p8.taskstep2"), "sub_prog": 33})
        melde("INFO", "p7p8.step2_start")

        # CMv4.0-Editor-Config (dovi_tool ≥ 2.3.3); ältere Versionen ignorieren
        # unbekannte JSON-Keys nicht immer – deshalb der Fallback unten.
        #
        # ACHTUNG: "mode" gehört MIT in die Config. Sobald --edit-config gesetzt
        # ist, ignoriert dovi_tool 2.3.3 den -m-Schalter der Kommandozeile – ohne
        # Meldung, mit Returncode 0, und der Enhancement-Layer wird trotzdem
        # verworfen. Die RPU bleibt dann Profil 7 FEL, während die dvvC-Box in
        # Schritt 4 Profil 8.1 behauptet. Genau so sind am 30.08.2026 vier MP4s
        # entstanden, die der LG G4 gar nicht erst öffnet (nachgemessen: mit
        # --edit-config ohne "mode" bleibt dovi_profile 7, mit "mode": 2 wird
        # daraus 8 – auch eine leere Config {} hebelt -m aus). Das -m unten
        # bleibt trotzdem stehen, für den Fallback ohne Editor-Config.
        basis = [str(dovi_tool)]
        rest  = ["-m", "2", "convert", "--discard",
                 str(tmp_hevc), "-o", str(tmp_hevc_p8)]
        cmv4_aktiv = False
        try:
            tmp_editor_cfg.write_text(
                '{"mode": 2, "add_cmv4_default_metadata": true}',
                encoding="utf-8")
            befehl2 = basis + ["--edit-config", str(tmp_editor_cfg)] + rest
            cmv4_aktiv = True
        except Exception:
            befehl2 = basis + rest

        erg2 = subprocess.run(befehl2, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=3600)
        if erg2.returncode != 0 and cmv4_aktiv:
            melde("WARN", "p7p8.cmv4_fallback")
            befehl2 = basis + rest
            erg2 = subprocess.run(befehl2, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=3600)
            cmv4_aktiv = False

        if erg2.returncode != 0:
            fehler = (erg2.stderr or erg2.stdout or "").strip()[-300:]
            melde("ERR", "p7p8.dovi_tool_error",
                  code=erg2.returncode, fehler=fehler)
            cleanup()
            return False
        if not tmp_hevc_p8.exists() or tmp_hevc_p8.stat().st_size == 0:
            melde("ERR", "p7p8.step2_leer")
            cleanup()
            return False

        # Returncode und Dateigröße beweisen nichts: dovi_tool wirft den
        # Enhancement-Layer auch dann weg, wenn es die RPU unangetastet lässt.
        # Nur der RPU-Kopf sagt, ob wirklich Single-Layer herauskam.
        einlagig, rpu_kopf = rpu_ist_einlagig(tmp_hevc_p8)
        if einlagig is False:
            melde("ERR", "p7p8.rpu_nicht_konvertiert",
                  residual=rpu_kopf.get("disable_residual_flag"),
                  el_filter=rpu_kopf.get("el_spatial_resampling_filter_flag"))
            cleanup()
            return False

        gespart = (tmp_hevc.stat().st_size - tmp_hevc_p8.stat().st_size) / 1024 / 1024
        # Rohstrom mit Enhancement-Layer wird ab hier nicht mehr gebraucht
        tmp_hevc.unlink(missing_ok=True)
        # EOS-NAL vor der RPU des letzten Bildes entfernen, sonst macht
        # ffmpeg daraus ein überzähliges Sample (siehe zeitstempel.py)
        entferne_eos_am_stromende(tmp_hevc_p8)
        task_q.put({"sub_prog": 50})
        melde("OK", "p7p8.step2_ok",
              cmv4=t("p7p8.cmv4_suffix") if cmv4_aktiv else "",
              gespart=round(max(gespart, 0)))
        if einlagig:
            melde("OK", "p7p8.rpu_ok")
        else:
            melde("WARN", "p7p8.rpu_ungeprueft")

        if stopp_event and stopp_event.is_set():
            return abbruch()

        # DV-Level für die dvvC-Box aus der Quellgeometrie bestimmen
        geometrie = ermittle_video_geometrie(ffprobe, mkv_pfad) or {}
        dv_level = _berechne_dv_level(geometrie.get("breite") or 3840,
                                      geometrie.get("hoehe") or 2160,
                                      geometrie.get("fps") or 24.0)

        # ── Schritt 3: MP4 bauen (Video aus P8-HEVC, Ton aus der MKV) ──────
        task_q.put({"schritt": t("p7p8.taskstep3"), "sub_prog": 50})
        melde("INFO", "p7p8.step3_start", mp4=mp4_pfad.name)

        alle_audio = ermittle_audio_streams(ffprobe, mkv_pfad)
        gemappt, rettung = plane_audio_spuren(alle_audio)
        ausgelassen = len(alle_audio) - len(gemappt)
        if ausgelassen:
            melde("WARN", "p5p8.truehd_excluded", anzahl=ausgelassen)
        if rettung:
            melde("WARN", "remux.truehd_rettung",
                  anzahl=len(rettung), bitrate=EAC3_BITRATE)

        audio_maps = []
        for s in gemappt:
            audio_maps += ["-map", f"1:{s['index']}"]

        audio_codec_args, anzahl_dts = dts_audio_argumente(
            gemappt, wandel_indizes=rettung, dts_wandeln=dts_zu_eac3)
        if anzahl_dts:
            melde("INFO", "remux.dts_zu_eac3",
                  anzahl=anzahl_dts, bitrate=EAC3_BITRATE)

        anamorph, anamorph_status = anamorph_argumente(geometrie)
        if anamorph_status:
            sar_z, sar_n = geometrie["sar"]
            melde("INFO" if anamorph_status == "fix" else "WARN",
                  {"fix": "remux.anamorph_fix",
                   "zu_stark": "remux.anamorph_zu_stark"}[anamorph_status],
                  sar=f"{sar_z}:{sar_n}",
                  breite=geometrie["breite"], hoehe=geometrie["hoehe"])

        # Erst NUR das Bild in eine eigene MP4. Der Rohstrom aus dovi_tool hat
        # keine Zeitstempel; mischt man den Ton gleich mit dazu, kann ffmpeg
        # Bild und Ton nicht nach der Zeit verzahnen und hängt fast den
        # gesamten Ton als einen Block ans Dateiende (gefunden 16.12.2026 an
        # Mission: Impossible 1996, ab 0,26 s lag aller Ton hinter 46,7 GB
        # Bild). Ein Player am Netz müsste dann an zwei weit entfernten
        # Stellen gleichzeitig lesen – am LG G4 kam kein Ton, Spulen ging nicht.
        befehl3 = [str(ffmpeg), "-i", str(tmp_hevc_p8), "-map", "0:v:0",
                   "-c", "copy", "-strict", "unofficial", "-tag:v", "hvc1",
                   "-y", str(tmp_bild_mp4)]
        code, stderr3 = _ffmpeg_mit_fortschritt(
            befehl3, log_q, task_q, log_zeilen, stopp_event, 50, 70,
            prog_loggen=True)
        if code is None:
            return abbruch()
        if code != 0:
            for z in stderr3[-15:]:
                if z.strip():
                    log_q.put(("ERR", f"     {z}"))
                    log_zeilen.append(f"     {z}")
            melde("ERR", "p7p8.step3_failed")
            cleanup()
            return False

        # Umgewandelter Rohstrom steckt jetzt in der Bild-MP4
        tmp_hevc_p8.unlink(missing_ok=True)

        # ── Schritt 3b: Video-Zeitstempel aus der MKV übernehmen ───────────
        # Ohne das fehlt die ctts-Box und die B-Frames tragen ihre Zeiten in
        # Decodier-Reihenfolge – siehe dv_remux/zeitstempel.py.
        try:
            pts_quelle, zeitbasis = lese_framecrc_pts(tmp_zeiten)
            fehler_zs = uebernehme_video_zeitstempel(
                tmp_bild_mp4, pts_quelle, zeitbasis,
                quelle_start=_startzeit_ticks(ffprobe, mkv_pfad, zeitbasis))
        except Exception as e:
            fehler_zs = f"{type(e).__name__}: {e}"
        if fehler_zs:
            melde("ERR", "p7p8.zeitstempel_failed", fehler=fehler_zs)
            cleanup()
            return False
        melde("OK", "p7p8.zeitstempel_ok", anzahl=len(pts_quelle))

        if stopp_event and stopp_event.is_set():
            return abbruch()

        # ── Schritt 3c: Bild + Ton zur Ziel-MP4 mischen ────────────────────
        # Jetzt tragen beide Seiten echte Zeitstempel, ffmpeg verzahnt sauber.
        # Kein +faststart: moov muss am Dateiende liegen, sonst kann Schritt 4
        # die Box nicht injizieren (siehe injiziere_dvcc_box). Meist schreibt
        # ffmpeg dank "-strict unofficial" die dvvC-Box aber schon selbst.
        befehl3c = ([str(ffmpeg), "-i", str(tmp_bild_mp4), "-i", str(mkv_pfad),
                     "-map", "0:v:0"] + audio_maps
                    + ["-c", "copy", "-strict", "unofficial", "-tag:v", "hvc1"]
                    + audio_codec_args + anamorph + ["-y", str(mp4_pfad)])
        code, stderr3 = _ffmpeg_mit_fortschritt(
            befehl3c, log_q, task_q, log_zeilen, stopp_event, 70, 93,
            prog_loggen=True)
        if code is None:
            return abbruch()
        if code != 0:
            for z in stderr3[-15:]:
                if z.strip():
                    log_q.put(("ERR", f"     {z}"))
                    log_zeilen.append(f"     {z}")
            melde("ERR", "p7p8.step3_failed")
            cleanup()
            mp4_pfad.unlink(missing_ok=True)
            return False

        tmp_bild_mp4.unlink(missing_ok=True)

        # ── Schritt 4: dvvC-Box ────────────────────────────────────────────
        task_q.put({"schritt": t("p7p8.taskstep4"), "sub_prog": 93})
        melde("INFO", "p7p8.step4_start", level=dv_level)
        if _dvcc_vorhanden(mp4_pfad):
            melde("OK", "p7p8.step4_bereits")
        elif injiziere_dvcc_box(mp4_pfad, dv_profil=8,
                                dv_level=dv_level, compat_id=1):
            melde("OK", "p7p8.step4_ok")
        else:
            melde("ERR", "p7p8.step4_failed")
            cleanup()
            mp4_pfad.unlink(missing_ok=True)
            return False

        # ── Schritt 5: faststart ───────────────────────────────────────────
        task_q.put({"schritt": t("p7p8.taskstep5"), "sub_prog": 96})
        melde("INFO", "p7p8.step5_start")
        if mache_faststart_und_ftyp(mp4_pfad):
            task_q.put({"sub_prog": 100})
            melde("OK", "p7p8.step5_ok")
        else:
            # Nicht fatal: die DV-Signalisierung steht bereits.
            melde("WARN", "p7p8.step5_warn")
        return True

    except Exception as e:
        melde("ERR", "p7p8.exception", fehler=e)
        mp4_pfad.unlink(missing_ok=True)
        return False
    finally:
        cleanup()


def extrahiere_untertitel(ffmpeg: Path, mkv_pfad: Path, streams: list,
                           log_q: queue.Queue, task_q: queue.Queue,
                           simulation: bool, log_zeilen: list,
                           undo_log: list = None,
                           ziel_ordner: Path = None,
                           stopp_event=None) -> list:
    """
    Text-Untertitelspuren als .srt extrahieren.
    Gibt Liste der erfolgreich erstellten/vorhandenen SRT-Pfade zurück
    (wird von aktualisiere_nfo() benötigt).
    ziel_ordner: Ordner in den die SRTs geschrieben werden (Default: mkv_pfad.parent,
    relevant wenn mkv_pfad eine lokale Arbeitskopie ist und die SRTs trotzdem
    direkt im NAS-Zielordner landen sollen).
    """
    basis = mkv_pfad.with_suffix("")
    ziel_ordner = ziel_ordner or basis.parent
    sprachzaehler = {}
    text_streams   = [s for s in streams if s["codec"] in TEXT_CODECS]
    bitmap_streams = [s for s in streams if s["codec"] not in TEXT_CODECS]
    erstellte_srts = []   # ← Rückgabe-Liste

    for s in bitmap_streams:
        text = t("srt.bitmap_skip", index=s['index'], sprache=s['language'], codec=s['codec'].upper())
        log_q.put(("SKIP", text))
        log_zeilen.append(_bereinige_log(text))

    total = len(text_streams)
    for i, stream in enumerate(text_streams):
        # Stopp-Button auch hier auswerten – vorher lief die Schleife nach
        # einem Abbruch stumpf über alle Spuren weiter.
        if stopp_event and stopp_event.is_set():
            text = t("srt.abgebrochen")
            log_q.put(("WARN", text))
            log_zeilen.append(_bereinige_log(text))
            break
        sprache = stream["language"]
        idx     = stream["index"]
        # Forced- und Vollspur derselben Sprache werden getrennt gezählt: sie
        # bekommen unterschiedliche Dateinamen und dürfen sich deshalb nicht
        # gegenseitig als Duplikat verdrängen. '.forced.srt' ist die Endung,
        # an der Jellyfin eine Forced-Spur erkennt.
        forced  = bool(stream.get("forced"))
        zaehler_key = (sprache, forced)
        sprachzaehler[zaehler_key] = sprachzaehler.get(zaehler_key, 0) + 1
        if sprachzaehler[zaehler_key] > 1:
            text = t("srt.duplicate_skip", sprache=sprache, idx=idx)
            log_q.put(("SKIP", text))
            log_zeilen.append(_bereinige_log(text))
            continue
        suffix = f".{sprache}.forced.srt" if forced else f".{sprache}.srt"
        srt_pfad = ziel_ordner / (basis.name + suffix)

        task_q.put({
            "schritt":  f"SRT: {srt_pfad.name}",
            "sub_prog": int(i / total * 100)
        })

        if srt_pfad.exists():
            text = t("srt.already_exists", name=srt_pfad.name)
            log_q.put(("INFO", text))
            log_zeilen.append(_bereinige_log(text))
            erstellte_srts.append(srt_pfad)
            continue

        if simulation:
            text = t("srt.sim", name=srt_pfad.name)
            log_q.put(("SIM", text))
            log_zeilen.append(_bereinige_log(text))
            erstellte_srts.append(srt_pfad)  # auch im Sim merken für NFO-Update
            continue

        text = t("srt.running", name=srt_pfad.name)
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))
        befehl = [
            str(ffmpeg), "-i", str(mkv_pfad),
            "-map", f"0:{idx}", "-c:s", "srt", "-y", str(srt_pfad)
        ]
        try:
            # timeout: ein hängender ffmpeg (defekter Stream, NAS-Timeout) würde
            # den Worker-Thread sonst dauerhaft blockieren.
            subprocess.run(befehl, capture_output=True, check=True, timeout=900)
            text = t("srt.ok", name=srt_pfad.name)
            log_q.put(("OK", text))
            log_zeilen.append(_bereinige_log(text))
            erstellte_srts.append(srt_pfad)
            if undo_log is not None:
                undo_log.append({"typ": "srt", "pfad": srt_pfad})
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            srt_pfad.unlink(missing_ok=True)   # Torso nicht liegen lassen
            text = t("srt.failed", name=srt_pfad.name)
            log_q.put(("ERR", text))
            log_zeilen.append(_bereinige_log(text))

    task_q.put({"sub_prog": 100})
    return erstellte_srts


# ─────────────────────────────────────────────────────────────────────────────
# NFO-AKTUALISIERUNG
# ─────────────────────────────────────────────────────────────────────────────

def aktualisiere_nfo(
        nfo_pfad: Path,
        mp4_pfad: Path,
        srt_dateien: list,          # Liste der Path-Objekte zu .srt-Dateien
        log_q: queue.Queue,
        task_q: queue.Queue,
        simulation: bool,
        log_zeilen: list,
        undo_log: list = None):
    """
    Aktualisiert die movie.nfo für Jellyfin nach dem Remux.

    Änderungen:
      1. Backup: movie.nfo  →  movie.nfo.bak
         (vorhandenes Backup wird NICHT überschrieben – Sicherheit geht vor)
      2. <original_filename>  .mkv → .mp4
      3. <fileinfo><streamdetails>: alle <subtitle>-Einträge werden durch
         die tatsächlich vorhandenen SRT-Dateien ersetzt.
         Die Sprachcodes werden aus dem Dateinamen extrahiert:
           Film.deu.srt        → <language>deu</language>
           Film.deu.2.srt      → <language>deu</language>
           Film.deu.forced.srt → <language>deu</language>
         Alle anderen Stream-Details (Video, Audio) bleiben unverändert.

    tinyMediaManager-Kommentar und XML-Deklaration bleiben erhalten,
    da wir die Datei als Text lesen und gezielt Bereiche ersetzen.
    """
    task_q.put({"schritt": t("nfo.taskstep_updating"), "sub_prog": None})
    text = t("nfo.updating")
    log_q.put(("INFO", text))
    log_zeilen.append(_bereinige_log(text))

    # ── Backup erstellen ──────────────────────────────────────────────────
    bak_pfad = nfo_pfad.with_suffix(".nfo.bak")
    if not bak_pfad.exists():
        if simulation:
            text = t("nfo.backup_sim", name=bak_pfad.name)
            log_q.put(("SIM", text))
            log_zeilen.append(_bereinige_log(text))
        else:
            try:
                shutil.copy2(nfo_pfad, bak_pfad)
                text = t("nfo.backup_ok", name=bak_pfad.name)
                log_q.put(("OK", text))
                log_zeilen.append(_bereinige_log(text))
            except Exception as e:
                text = t("nfo.backup_failed", fehler=e)
                log_q.put(("ERR", text))
                log_zeilen.append(_bereinige_log(text))
                task_q.put({"schritt": t("nfo.taskstep_aborted"), "sub_prog": 100})
                return
    else:
        text = t("nfo.backup_exists", name=bak_pfad.name)
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))

    # ── XML parsen ────────────────────────────────────────────────────────
    try:
        # Rohtext aufbewahren um Kommentare später wieder einzufügen
        rohtext = nfo_pfad.read_text(encoding="utf-8")

        # ET-Parser ohne Namespace-Probleme
        baum = ET.parse(nfo_pfad)
        wurzel = baum.getroot()
    except Exception as e:
        text = t("nfo.parse_failed", fehler=e)
        log_q.put(("ERR", text))
        log_zeilen.append(_bereinige_log(text))
        task_q.put({"schritt": t("nfo.taskstep_failed"), "sub_prog": 100})
        return

    aenderungen = []

    # ── 1. original_filename aktualisieren ────────────────────────────────
    el_fn = wurzel.find("original_filename")
    if el_fn is not None and el_fn.text:
        alt = el_fn.text.strip()
        neu = mp4_pfad.name
        if alt != neu:
            el_fn.text = neu
            aenderungen.append(t("nfo.filename_change_summary", alt=alt, neu=neu))
            text = t("nfo.filename_change_ok", alt=alt, neu=neu)
            log_q.put(("OK", text))
            log_zeilen.append(_bereinige_log(text))

    # ── 2. Subtitle-Einträge in streamdetails ersetzen ────────────────────
    streamdetails = wurzel.find("./fileinfo/streamdetails")
    if streamdetails is not None and srt_dateien:

        # Alle alten <subtitle>-Elemente entfernen
        alte_subs = streamdetails.findall("subtitle")
        anzahl_alt = len(alte_subs)
        for sub in alte_subs:
            streamdetails.remove(sub)

        # Neue <subtitle>-Einträge aus SRT-Dateinamen erzeugen
        # Dateiname-Muster: FilmName.LANG.srt oder FilmName.LANG.N.srt
        # Sprachcode ist der vorletzte Punkt-Abschnitt vor .srt
        neue_subs_eingefuegt = 0
        for srt_pfad in sorted(srt_dateien):
            # Sprache aus Dateinamen extrahieren
            # z.B. "War Machine 2026.deu.srt" → "deu"
            #      "War Machine 2026.deu.2.srt" → "deu"
            teile = srt_pfad.stem.split(".")   # stem = ohne .srt
            # Nachgestellte Kennzeichnungen abschneiden, sonst wäre bei
            # "Film.ger.forced.srt" der Sprachcode "forced" – der fällt durch
            # die Längenprüfung und die Spur landete als <language>und</language>
            # in der NFO.
            while len(teile) >= 2 and teile[-1].lower() in SRT_MARKER:
                teile.pop()
            sprache = "und"
            if len(teile) >= 2:
                # letzter Teil könnte eine Zahl sein (deu.2) → dann vorletzter
                kandidat = teile[-1]
                if kandidat.isdigit() and len(teile) >= 3:
                    kandidat = teile[-2]
                # Sprachcodes sind 2-4 Buchstaben
                if 2 <= len(kandidat) <= 4 and kandidat.isalpha():
                    sprache = kandidat

            sub_el = ET.SubElement(streamdetails, "subtitle")
            lang_el = ET.SubElement(sub_el, "language")
            lang_el.text = sprache
            neue_subs_eingefuegt += 1

        aenderungen.append(
            t("nfo.subtitle_change_summary", alt=anzahl_alt, neu=neue_subs_eingefuegt))
        text = t("nfo.subtitle_change_ok", alt=anzahl_alt, neu=neue_subs_eingefuegt)
        log_q.put(("OK", text))
        log_zeilen.append(_bereinige_log(text))

    elif streamdetails is not None and not srt_dateien:
        text = t("nfo.subtitle_unchanged")
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))

    # ── Änderungen zusammenfassen ─────────────────────────────────────────
    if not aenderungen:
        text = t("nfo.already_current")
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))
        task_q.put({"schritt": t("nfo.taskstep_current"), "sub_prog": 100})
        return

    # ── XML zurückschreiben ───────────────────────────────────────────────
    if simulation:
        for a in aenderungen:
            text = t("nfo.change_sim", aenderung=a)
            log_q.put(("SIM", text))
            log_zeilen.append(_bereinige_log(text))
        task_q.put({"schritt": t("nfo.taskstep_sim"), "sub_prog": 100})
        return

    try:
        # XML-Deklaration und tinyMediaManager-Kommentar manuell vorhalten,
        # da ET sie beim Schreiben nicht automatisch beibehält.
        deklaration   = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        tmm_kommentar = ""
        for zeile in rohtext.splitlines():
            if zeile.strip().startswith("<!--"):
                tmm_kommentar = zeile + "\n"
                break

        # ET-Baum als String (ohne eigene XML-Deklaration)
        ET.indent(baum, space="  ")   # Einrückung (Python 3.9+)
        xml_inhalt = ET.tostring(
            wurzel,
            encoding="unicode",
            xml_declaration=False
        )

        # Alles zusammensetzen
        gesamt = deklaration + tmm_kommentar + xml_inhalt + "\n"
        nfo_pfad.write_text(gesamt, encoding="utf-8")
        if undo_log is not None:
            undo_log.append({"typ": "nfo", "nfo": nfo_pfad, "bak": bak_pfad})

        text = t("nfo.saved", name=nfo_pfad.name)
        log_q.put(("OK", text))
        log_zeilen.append(_bereinige_log(text))

    except AttributeError:
        # ET.indent nicht verfügbar (Python < 3.9) → ohne Einrückung
        xml_inhalt = ET.tostring(wurzel, encoding="unicode", xml_declaration=False)
        gesamt = deklaration + tmm_kommentar + xml_inhalt + "\n"
        nfo_pfad.write_text(gesamt, encoding="utf-8")
        if undo_log is not None:
            undo_log.append({"typ": "nfo", "nfo": nfo_pfad, "bak": bak_pfad})
        text = t("nfo.saved_no_indent", name=nfo_pfad.name)
        log_q.put(("OK", text))
        log_zeilen.append(_bereinige_log(text))

    except Exception as e:
        text = t("nfo.write_failed", fehler=e)
        log_q.put(("ERR", text))
        log_zeilen.append(_bereinige_log(text))

    task_q.put({"schritt": t("nfo.taskstep_done"), "sub_prog": 100})


def _ggt(a: int, b: int) -> int:
    while b:
        a, b = b, a % b
    return a or 1


# Zielbitrate für die DTS→E-AC3-Wandlung (5.1 in Referenzqualität)
EAC3_BITRATE = "640k"

# Bis zu dieser SAR-Abweichung wird auf quadratische Pixel normalisiert.
# 1 % ist unsichtbar; darüber müsste man skalieren – und das ginge nur mit
# Neucodierung, die beim Dolby-Vision-Remux gerade nicht stattfinden soll.
ANAMORPH_TOLERANZ = 0.01


def anamorph_argumente(geometrie: dict) -> tuple:
    """
    ffmpeg-Argumente, die eine leicht anamorphe Quelle auf quadratische Pixel
    normalisieren – ohne Neucodierung und ohne den Bitstream anzufassen.

    Nötig, weil Jellyfin für Videos mit SAR ≠ 1:1 die direkte Wiedergabe
    ablehnt ("anamorphes Video wird nicht unterstützt"). `-aspect` allein
    genügt: die pasp-Box im MP4-Container hat für ffprobe (und damit für
    Jellyfin) Vorrang vor der SAR im HEVC-VUI.

    WICHTIG – nicht auf `-bsf:v hevc_metadata=sample_aspect_ratio=1/1`
    umstellen: der Filter serialisiert VPS/SPS/PPS neu, und bei Dolby-Vision-
    Material passt die RPU danach nicht mehr zu den Parametersätzen. Das Bild
    zerfällt auf dem TV in Farbschlieren, obwohl ffmpeg die Datei anstandslos
    dekodiert (am LG G4 verifiziert). Der Container-Weg lässt VPS/SPS/PPS und
    alle RPU-NALs nachweislich unverändert.

    Rückgabe: (argumente, status) mit status ∈
      None       – Quelle ist bereits quadratisch, nichts zu tun
      "fix"      – wird korrigiert (Abweichung ≤ ANAMORPH_TOLERANZ)
      "zu_stark" – echtes anamorphes Bild (z. B. PAL SAR 16:15): NICHT
                   angefasst, weil das Bild sonst spürbar verzerrt wäre
    """
    sar_z, sar_n = geometrie.get("sar", (1, 1))
    breite = geometrie.get("breite", 0)
    hoehe  = geometrie.get("hoehe", 0)
    if sar_z == sar_n or breite <= 0 or hoehe <= 0:
        return [], None

    if abs(sar_z / sar_n - 1.0) > ANAMORPH_TOLERANZ:
        return [], "zu_stark"

    teiler = _ggt(breite, hoehe)
    return ["-aspect", f"{breite // teiler}:{hoehe // teiler}"], "fix"


def plane_audio_spuren(alle_audio: list) -> tuple:
    """
    Entscheidet, welche Tonspuren in die MP4 kommen.

    TrueHD fliegt grundsätzlich raus – im MP4-Container ist es experimentell
    und wird von Hardware-Playern (LG TV, Jellyfin) nicht abgespielt. Die
    AUSNAHME ist der Rettungsfall: verlöre eine Sprache dadurch ihre letzte
    Tonspur, wird genau EINE TrueHD-Spur dieser Sprache behalten, und der
    Aufrufer MUSS sie nach E-AC3 wandeln (ffmpeg kann kein Atmos/JOC
    encodieren – der Objektton geht verloren, der Kanalton bleibt als 5.1).

    Rückgabe: (gemappte_streams, rettungs_indizes)
      gemappte_streams  – Streams in Mapping-Reihenfolge (kompatible zuerst,
                          dann die geretteten TrueHD-Spuren)
      rettungs_indizes  – set der Quell-Indizes, die zu wandeln sind; an
                          dts_audio_argumente als wandel_indizes durchreichen
    """
    kompatibel = [s for s in alle_audio if s.get("codec") != "truehd"]
    versorgt   = {s.get("sprache") or "und" for s in kompatibel}
    rettung, schon_gerettet = [], set()
    for s in alle_audio:
        if s.get("codec") != "truehd":
            continue
        sprache = s.get("sprache") or "und"
        if sprache not in versorgt and sprache not in schon_gerettet:
            rettung.append(s)
            schon_gerettet.add(sprache)
    return kompatibel + rettung, {s["index"] for s in rettung}


def dts_audio_argumente(audio_streams: list,
                        wandel_indizes: "set | frozenset" = frozenset(),
                        dts_wandeln: bool = True) -> tuple:
    """
    Pro-Spur-Audioargumente, die DTS nach E-AC3 wandeln und alles andere
    unverändert kopieren.

    wandel_indizes: Quell-Indizes, die UNABHÄNGIG vom Codec nach E-AC3
    gewandelt werden (die TrueHD-Rettungsspuren aus plane_audio_spuren).
    dts_wandeln: False = DTS in Ruhe lassen (nur die wandel_indizes wandeln).
    Die zurückgegebene Anzahl zählt weiterhin NUR gewandelte DTS-Spuren –
    die Rettungsspuren meldet der Aufrufer selbst.

    Hintergrund: ffmpeg kann DTS im MP4-Container ausschließlich als
    mp4a-Sample-Entry mit esds (objectTypeIndication 0xA9) schreiben – ein
    eigener dtsc-Entry wird abgelehnt ("codec not currently supported in
    container"). Hardware-Player erkennen diese Konstruktion nicht und
    verweigern die ganze Datei, selbst wenn sie DTS eigentlich beherrschen
    (am LG G4 verifiziert). E-AC3 640k ist der verlustarme Ausweg, der überall
    läuft; das Video bleibt dabei unangetastet.

    audio_streams: Liste in der Reihenfolge, in der die Spuren gemappt werden.
    Rückgabe: (argumente, anzahl_gewandelter_dts_spuren).
    """
    dts_dabei = dts_wandeln and any(s.get("codec") == "dts"
                                    for s in audio_streams)
    if not dts_dabei and not wandel_indizes:
        return [], 0

    argumente, gewandelt = [], 0
    for n, s in enumerate(audio_streams):
        ist_dts = dts_wandeln and s.get("codec") == "dts"
        if ist_dts or s.get("index") in wandel_indizes:
            argumente += [f"-c:a:{n}", "eac3", f"-b:a:{n}", EAC3_BITRATE]
            # E-AC3 kann höchstens 5.1 – 7.1-Quellen (TrueHD-Atmos!) heruntermischen
            if int(s.get("kanaele") or 2) > 6:
                argumente += [f"-ac:a:{n}", "6"]
            if ist_dts:
                gewandelt += 1
        else:
            argumente += [f"-c:a:{n}", "copy"]
    return argumente, gewandelt


def remux_zu_mp4(ffmpeg: Path, mkv_pfad: Path, mp4_pfad: Path,
                 log_q: queue.Queue, task_q: queue.Queue,
                 simulation: bool, log_zeilen: list,
                 stopp_event=None, text_sub_indices=None,
                 ffprobe_pfad: Path = None,
                 audio_indices: list = None,
                 kein_faststart: bool = False,
                 dts_zu_eac3: bool = False,
                 dv_profil: int = None) -> bool:
    """Remux MKV -> MP4 ohne Re-Encoding (Video immer -c copy).
    text_sub_indices: Stream-Indizes für Text-Untertitel → mov_text einbetten.
    audio_indices: Explizite Audio-Stream-Indizes (None = alle via -map 0:a).
    ffprobe_pfad: Wird für TrueHD-Retry benötigt.
    kein_faststart: True = kein -movflags +faststart (für nachgelagerte dvcC-Injektion).
    dts_zu_eac3: DTS-Tonspuren nach E-AC3 wandeln (siehe dts_audio_argumente);
                 alle übrigen Spuren werden weiterhin nur kopiert.
    dv_profil: Dolby-Vision-Profil der Quelle. Nur 5 wird gesondert behandelt
               (Sample-Entry dvh1 statt hvc1) – siehe Kommentar bei video_tag.
    """
    if simulation:
        embed_info = t("remux.sim_embed_info", anzahl=len(text_sub_indices)) if text_sub_indices else ""
        text = t("remux.sim", mkv=mkv_pfad.name, mp4=mp4_pfad.name, embed_info=embed_info)
        log_q.put(("SIM", text))
        log_zeilen.append(_bereinige_log(text))
        for p in range(0, 101, 5):
            task_q.put({"sub_prog": p})
            time.sleep(0.04)
        return True

    # Audio-Maps aufbauen: explizite Indizes (TrueHD-Retry) oder alle Streams
    if audio_indices is not None:
        audio_maps = []
        for idx in audio_indices:
            audio_maps += ["-map", f"0:{idx}"]
    else:
        audio_maps = ["-map", "0:a"]

    # DTS ist im MP4-Container nur als mp4a/esds darstellbar und wird von
    # Hardware-Playern nicht erkannt → auf Wunsch nach E-AC3 wandeln.
    # TrueHD wird hier gleich mitgeplant (plane_audio_spuren): raus, außer
    # eine Sprache verlöre ihre letzte Spur – dann E-AC3-Rettung. So scheitert
    # der erste ffmpeg-Lauf gar nicht erst; der TrueHD-Retry weiter unten
    # bleibt nur als Netz für Läufe ohne ffprobe.
    audio_codec_args = []
    if ffprobe_pfad:
        alle_audio = ermittle_audio_streams(ffprobe_pfad, mkv_pfad)
        if audio_indices is not None:
            gemappt, rettung = ([s for s in alle_audio
                                 if s["index"] in audio_indices], set())
        else:
            gemappt, rettung = plane_audio_spuren(alle_audio)
            if len(gemappt) < len(alle_audio) or rettung:
                audio_maps = []
                for s in gemappt:
                    audio_maps += ["-map", f"0:{s['index']}"]
                ausgelassen = len(alle_audio) - len(gemappt)
                if ausgelassen:
                    text = t("p5p8.truehd_excluded", anzahl=ausgelassen)
                    log_q.put(("WARN", text))
                    log_zeilen.append(_bereinige_log(text))
                if rettung:
                    text = t("remux.truehd_rettung",
                             anzahl=len(rettung), bitrate=EAC3_BITRATE)
                    log_q.put(("WARN", text))
                    log_zeilen.append(_bereinige_log(text))
        audio_codec_args, anzahl_dts = dts_audio_argumente(
            gemappt, wandel_indizes=rettung, dts_wandeln=dts_zu_eac3)
        if anzahl_dts:
            text = t("remux.dts_zu_eac3", anzahl=anzahl_dts, bitrate=EAC3_BITRATE)
            log_q.put(("INFO", text))
            log_zeilen.append(_bereinige_log(text))

    # Video-Tag codec-abhängig wählen: 'hvc1' gilt nur für HEVC (LG-TV-Kompatibilität).
    # Bei AV1 (Dolby Vision Profil 10) ist hvc1 inkompatibel → ffmpeg bricht ab
    # ("Tag hvc1 incompatible with output codec id 'av01'"). Dort keinen Tag setzen –
    # ffmpeg vergibt den korrekten 'av01'-Tag automatisch.
    geometrie   = ermittle_video_geometrie(ffprobe_pfad, mkv_pfad) if ffprobe_pfad else {}
    video_codec = geometrie.get("codec") or (
        ermittle_video_codec(ffprobe_pfad, mkv_pfad) if ffprobe_pfad else None)
    # Profil 5 ist die Ausnahme: sein Basislayer liegt in IPT-PQ-C2, ist also
    # KEIN gültiges HDR10. 'hvc1' + dvvC würde dem Player Cross-Kompatibilität
    # versprechen, die die Datei nicht einlösen kann – LG-Player und Jellyfin
    # verweigern sie dann (am G4 verifiziert). Korrekt ist hier 'dvh1' + dvcC
    # mit compat_id 0. Wer echtes 8.1 will, kommt um ein Re-Encode des
    # Basislayers (IPT → BT.2020/PQ) nicht herum; dovi_tool allein reicht
    # nicht, es fasst ausschließlich die RPU an.
    if video_codec == "av1":
        video_tag = []
        text = t("remux.av1_detected")
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))
    elif dv_profil == 5:
        video_tag = ["-tag:v", "dvh1"]
        text = t("remux.p5_nativ")
        log_q.put(("INFO", text))
        log_zeilen.append(_bereinige_log(text))
    else:
        video_tag = ["-tag:v", "hvc1"]

    # Anamorphe Quelle (SAR ≠ 1:1) auf quadratische Pixel normalisieren –
    # sonst lehnt Jellyfin die direkte Wiedergabe ab.
    anamorph, anamorph_status = anamorph_argumente(geometrie)
    if anamorph_status:
        sar_z, sar_n = geometrie["sar"]
        schluessel = {"fix": "remux.anamorph_fix",
                      "zu_stark": "remux.anamorph_zu_stark"}[anamorph_status]
        text = t(schluessel, sar=f"{sar_z}:{sar_n}",
                 breite=geometrie["breite"], hoehe=geometrie["hoehe"])
        log_q.put(("INFO" if anamorph_status == "fix" else "WARN", text))
        log_zeilen.append(_bereinige_log(text))

    # Kommando aufbauen – 0:v:0 = nur Haupt-Videostream (kein MJPEG-Cover)
    fs_flags = [] if kein_faststart else ["-movflags", "+faststart"]
    if text_sub_indices:
        # Video + Audio + ausgewählte Text-Untertitel (→ mov_text)
        befehl = [str(ffmpeg), "-i", str(mkv_pfad), "-map", "0:v:0"] + audio_maps
        for idx in text_sub_indices:
            befehl += ["-map", f"0:{idx}"]
        befehl += (["-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
                    "-strict", "unofficial"] + audio_codec_args
                   + video_tag + anamorph
                   + fs_flags + ["-y", str(mp4_pfad)])
    else:
        # Nur Haupt-Video + Audio mappen
        befehl = ([str(ffmpeg), "-i", str(mkv_pfad), "-map", "0:v:0"]
                  + audio_maps
                  + ["-c", "copy", "-strict", "unofficial"] + audio_codec_args
                  + video_tag + anamorph
                  + fs_flags + ["-y", str(mp4_pfad)])

    text = t("remux.running", mkv=mkv_pfad.name, mp4=mp4_pfad.name)
    log_q.put(("INFO", text))
    log_zeilen.append(_bereinige_log(text))

    proc = None
    try:
        proc = subprocess.Popen(
            befehl, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace"
        )
        dauer_sek = None
        stderr_zeilen = []   # Alle stderr-Zeilen sammeln für Fehlerdiagnose
        for zeile in proc.stderr:
            # Stop-Anfrage: ffmpeg-Prozess beenden
            if stopp_event and stopp_event.is_set():
                proc.terminate()
                proc.wait()
                text = t("remux.abgebrochen")
                log_q.put(("WARN", text))
                log_zeilen.append(_bereinige_log(text))
                return False
            zeile = zeile.rstrip()
            stderr_zeilen.append(zeile)
            if "Duration:" in zeile and dauer_sek is None:
                try:
                    teil = zeile.split("Duration:")[1].split(",")[0].strip()
                    h, m, s = teil.split(":")
                    dauer_sek = int(h)*3600 + int(m)*60 + float(s)
                except Exception:
                    pass
            if zeile.startswith("frame=") and "time=" in zeile:
                try:
                    zeit_str = zeile.split("time=")[1].split()[0]
                    h, m, s = zeit_str.split(":")
                    vergangen = int(h)*3600 + int(m)*60 + float(s)
                    if dauer_sek and dauer_sek > 0:
                        pct = min(int(vergangen / dauer_sek * 100), 99)
                        task_q.put({"sub_prog": pct})
                except Exception:
                    pass
                log_q.put(("PROG", f"     {zeile}"))
            elif "Error" in zeile or "error" in zeile:
                log_q.put(("ERR", f"     {zeile}"))
                log_zeilen.append(f"     {zeile}")
        proc.wait()
        if proc.returncode == 0:
            task_q.put({"sub_prog": 100})
            return True
        else:
            # Letzte stderr-Zeilen ausgeben für Fehlerdiagnose
            text = t("remux.stderr_header")
            log_q.put(("ERR", text))
            log_zeilen.append(_bereinige_log(text))
            for z in stderr_zeilen[-15:]:
                if z.strip():
                    log_q.put(("ERR", f"     {z}"))
                    log_zeilen.append(f"     {z}")

            if text_sub_indices:
                # Sub-Einbettung fehlgeschlagen → Wiederholung ohne Untertitel
                text = t("remux.sub_embed_failed")
                log_q.put(("WARN", text))
                log_zeilen.append(_bereinige_log(text))
                if mp4_pfad.exists():
                    mp4_pfad.unlink()
                return remux_zu_mp4(ffmpeg, mkv_pfad, mp4_pfad, log_q, task_q,
                                    simulation, log_zeilen,
                                    stopp_event=stopp_event,
                                    text_sub_indices=None,
                                    ffprobe_pfad=ffprobe_pfad,
                                    audio_indices=audio_indices,
                                    kein_faststart=kein_faststart,
                                    dts_zu_eac3=dts_zu_eac3,
                                    dv_profil=dv_profil)

            # TrueHD ist im MP4-Container experimentell und von LG TV / Jellyfin
            # nicht unterstützt. Bei entsprechendem ffmpeg-Fehler: Audio-Streams
            # per ffprobe ermitteln, TrueHD-Tracks herausfiltern und neu versuchen.
            truehd_fehler = any("truehd" in z.lower() for z in stderr_zeilen)
            if truehd_fehler and ffprobe_pfad and audio_indices is None:
                alle_audio = ermittle_audio_streams(ffprobe_pfad, mkv_pfad)
                kompatibel = [s["index"] for s in alle_audio if s["codec"] != "truehd"]
                if kompatibel:
                    text = t("remux.truehd_failed", anzahl=len(alle_audio) - len(kompatibel))
                    log_q.put(("WARN", text))
                    log_zeilen.append(_bereinige_log(text))
                    if mp4_pfad.exists():
                        mp4_pfad.unlink()
                    return remux_zu_mp4(ffmpeg, mkv_pfad, mp4_pfad, log_q, task_q,
                                        simulation, log_zeilen,
                                        stopp_event=stopp_event,
                                        text_sub_indices=text_sub_indices,
                                        ffprobe_pfad=ffprobe_pfad,
                                        audio_indices=kompatibel,
                                        kein_faststart=kein_faststart,
                                        dts_zu_eac3=dts_zu_eac3,
                                        dv_profil=dv_profil)

            # Return-Code: unsigned → signed für lesbare Anzeige (Windows)
            rc = proc.returncode
            if rc > 0x7FFFFFFF:
                rc = rc - 0x100000000
            text = t("remux.ffmpeg_error", code=rc)
            log_q.put(("ERR", text))
            log_zeilen.append(_bereinige_log(text))
            return False
    except FileNotFoundError:
        text = t("remux.not_found")
        log_q.put(("ERR", text))
        log_zeilen.append(_bereinige_log(text))
        return False
    except Exception as e:
        text = t("remux.unexpected_error", fehler=e)
        log_q.put(("ERR", text))
        log_zeilen.append(_bereinige_log(text))
        return False
    finally:
        # Prozess sicherstellen – falls Exception den Cleanup übersprungen hat
        if proc is not None and proc.poll() is None:
            proc.terminate()
            proc.wait()

# Zulässige Abweichung beim Längenvergleich Quelle <-> fertige MP4.
# Ein paar Sekunden sind normal: die letzte Tonspur endet oft ein bis zwei
# Frames vor dem Bild, und E-AC3-Frames sind 32 ms lang, lassen sich also
# nicht bildgenau abschneiden. Bei vielen Rips fehlt der Ton zudem in den
# letzten Sekunden des Abspanns (Blacklight 20 s, Beekeeper 14 s, Longlegs
# 16 s) – das ist kein Defekt. Erst ab 15 s gilt eine Spur als abgeschnitten;
# echte Defekte (John Wick 4: 8 Minuten) liegen weit darüber.
DAUER_TOLERANZ_S = 15.0


def pruefe_remux_plausibel(ffprobe: Path, quell_pfad: Path, mp4_pfad: Path,
                           log_q: queue.Queue, log_zeilen: list) -> bool:
    """
    Prüft nach dem Remux, ob die fertige MP4 wirklich so lang ist wie die Quelle
    und ob jede Tonspur bis zum Ende des Films reicht.

    Hintergrund: ffmpeg kann eine unvollständige Datei schreiben und trotzdem
    mit Returncode 0 enden – z. B. wenn die Quelle eine abgeschnittene Tonspur
    enthält oder der Schreibvorgang vorzeitig endet. Ohne diese Prüfung meldet
    das Tool dann "Remux erfolgreich", und der Fehler fällt erst beim Ansehen
    des Films auf.

    Verglichen wird bewusst gegen zwei verschiedene Bezugsgrößen:
      * Video der MP4  gegen die Dauer der Quelle  -> erkennt abgebrochene Läufe
      * Ton der MP4    gegen das Video der MP4     -> erkennt fehlende Tonspuren
        (dafür wird die Quelle nicht gebraucht: ein Film, dessen Ton eine Stunde
        vor dem Bild endet, ist in jedem Fall kaputt)

    Untertitel werden absichtlich NICHT geprüft: die letzte Zeile eines Films
    liegt regelmäßig Minuten vor dem Abspann, das ist kein Fehler.

    Gibt True zurück, wenn alles plausibel ist.
    """
    def melde(typ: str, key: str, **kwargs) -> None:
        text = "  " + t(key, **kwargs)
        log_q.put((typ, text))
        log_zeilen.append(_bereinige_log(text))

    ziel   = ermittle_spurdauern(ffprobe, mp4_pfad)
    quelle = ermittle_spurdauern(ffprobe, quell_pfad)

    video_ziel = ziel["video"]
    if not video_ziel:
        # Ohne Videodauer lässt sich nichts vergleichen (defekte oder von
        # ffprobe nicht lesbare Datei) – das ist selbst schon ein Warnsignal.
        melde("WARN", "pruef.nicht_lesbar", datei=mp4_pfad.name)
        return False

    in_ordnung = True

    # ── Video: fertige MP4 gegen die Quelle ───────────────────────────────
    video_quelle = quelle["container"] or quelle["video"]
    if video_quelle and video_quelle - video_ziel > DAUER_TOLERANZ_S:
        melde("WARN", "pruef.video_kurz",
              ist=_hms(video_ziel), soll=_hms(video_quelle))
        in_ordnung = False

    # ── Ton: jede Spur der MP4 gegen das Video der MP4 ────────────────────
    if not ziel["audio"]:
        if quelle["audio"]:
            melde("WARN", "pruef.audio_fehlt")
            in_ordnung = False
    else:
        # Für den Hinweistext: war die Spur schon in der Quelle zu kurz?
        quell_dauern = [s["dauer"] for s in quelle["audio"]]
        for nummer, spur in enumerate(ziel["audio"]):
            dauer = spur["dauer"]
            if dauer is None or video_ziel - dauer <= DAUER_TOLERANZ_S:
                continue
            melde("WARN", "pruef.audio_kurz",
                  sprache=spur["sprache"], ist=_hms(dauer), soll=_hms(video_ziel))
            quell_dauer = quell_dauern[nummer] if nummer < len(quell_dauern) else None
            if quell_dauer is not None and video_ziel - quell_dauer > DAUER_TOLERANZ_S:
                melde("WARN", "pruef.quelle_schon_kurz",
                      datei=quell_pfad.name, ist=_hms(quell_dauer))
            in_ordnung = False

    if in_ordnung:
        melde("OK", "pruef.ok", dauer=_hms(video_ziel),
              spuren=len(ziel["audio"]))
    return in_ordnung


def _hms(sekunden: float) -> str:
    """Sekunden als h:mm:ss darstellen (für die Prüfmeldungen)."""
    sekunden = int(round(sekunden or 0))
    return f"{sekunden // 3600}:{sekunden % 3600 // 60:02d}:{sekunden % 60:02d}"


def schreibe_log_datei(log_zeilen: list, simulation: bool) -> Path:
    """Log-Datei im logs/-Ordner speichern."""
    try:
        LOG_ORDNER.mkdir(exist_ok=True)
        ts    = datetime.now()
        modus = "SIM" if simulation else "RUN"
        pfad  = LOG_ORDNER / f"dv_remux_{modus}_{ts.strftime('%Y%m%d_%H%M%S')}.log"
        modus_text = t("logheader.sim") if simulation else t("logheader.run")
        kopf  = [
            f"DV Remux Tool v{VERSION}",
            t("logheader.date_label", datum=ts.strftime('%d.%m.%Y %H:%M:%S')),
            t("logheader.mode_label", modus=modus_text),
            "=" * 55, ""
        ]
        pfad.write_text("\n".join(kopf + log_zeilen), encoding="utf-8")
        return pfad
    except Exception as e:
        # Fallback: Log-Pfad trotzdem zurückgeben, damit GUI nicht crasht
        fallback = LOG_ORDNER / "dv_remux_error.log"
        try:
            fallback.write_text(t("logheader.save_failed", fehler=e), encoding="utf-8")
        except Exception:
            pass
        return fallback


def rollback_session(undo_log: list, log_func, task_q: queue.Queue):
    """Alle protokollierten Operationen der Session rückgängig machen (LIFO)."""
    if not undo_log:
        log_func("INFO", t("rollback.nothing"))
        return

    log_func("WARN", t("rollback.running"))
    task_q.put({"schritt": t("rollback.step_running"), "sub_prog": None})

    # MP4s, deren Original-MKV im selben Lauf GELÖSCHT wurde ("Original nicht
    # behalten"), dürfen nicht mit zurückgerollt werden: die MKV lässt sich
    # nicht wiederherstellen, ohne die MP4 wäre der Film komplett weg. Bis
    # v5.14.2 löschte ein Stopp-Klick so jeden schon fertigen Film des Laufs.
    geloeschte_stems = {(e["pfad"].parent, e["pfad"].stem)
                        for e in undo_log if e["typ"] == "mkv_del"}

    for eintrag in reversed(undo_log):
        typ = eintrag["typ"]

        if typ == "mp4":
            pfad = eintrag["pfad"]
            if (pfad.parent, pfad.stem) in geloeschte_stems:
                log_func("WARN", t("rollback.mp4_behalten", name=pfad.name))
                continue
            try:
                if pfad.exists():
                    pfad.unlink()
                    log_func("OK", t("rollback.mp4_deleted", name=pfad.name))
                else:
                    log_func("INFO", t("rollback.mp4_gone", name=pfad.name))
            except Exception as e:
                log_func("ERR", t("rollback.mp4_delete_failed", fehler=e))

        elif typ == "mkv_move":
            von  = eintrag["von"]   # aktueller Pfad (in "old MKV")
            nach = eintrag["nach"]  # ursprünglicher Pfad
            try:
                if von.exists():
                    shutil.move(str(von), str(nach))
                    log_func("OK", t("rollback.mkv_restored", name=nach.name))
                else:
                    log_func("WARN", t("rollback.mkv_gone", name=von.name))
            except Exception as e:
                log_func("ERR", t("rollback.mkv_restore_failed", fehler=e))

        elif typ == "mkv_del":
            pfad = eintrag["pfad"]
            log_func("WARN", t("rollback.mkv_del_unrecoverable", name=pfad.name))

        elif typ == "nfo":
            nfo = eintrag["nfo"]
            bak = eintrag["bak"]
            try:
                if bak.exists():
                    shutil.copy2(str(bak), str(nfo))
                    bak.unlink()
                    log_func("OK", t("rollback.nfo_restored", name=nfo.name))
                else:
                    log_func("WARN", t("rollback.nfo_backup_missing", name=bak.name))
            except Exception as e:
                log_func("ERR", t("rollback.nfo_restore_failed", fehler=e))

        elif typ == "srt":
            pfad = eintrag["pfad"]
            try:
                if pfad.exists():
                    pfad.unlink()
                    log_func("OK", t("rollback.srt_deleted", name=pfad.name))
            except Exception as e:
                log_func("ERR", t("rollback.srt_delete_failed", fehler=e))

    log_func("OK", t("rollback.done"))
    task_q.put({"schritt": t("rollback.step_done"), "sub_prog": 100})
