#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
filme_verkleinern.py
====================

Verkleinert eine Filmbibliothek in zwei Stufen:

  Stufe 1 (Ton)   Ueberfluessige Tonspuren raus, verlustfreie Spuren nach EAC3.
                  Das Bild wird nur kopiert -> KEIN Qualitaetsverlust, schnell.

  Stufe 2 (Video) Video wird neu kodiert (Standard: hevc_amf auf der AMD-Karte).
                  Grosser Gewinn, aber es kostet Qualitaet und Zeit.

DAS SKRIPT AENDERT NIE ETWAS VON SELBST.
Es arbeitet immer in zwei Schritten:

  Schritt 1 - PLANEN (Simulation, aendert nichts):

      python filme_verkleinern.py

  Das schreibt eine Datei "plan.csv". Die kannst du in Excel oder LibreOffice
  oeffnen. In der Spalte MACHEN steht "ja" oder "nein" - das aenderst du
  einfach fuer jeden Film so, wie du es willst. In der Spalte AKTION steht
  "ton", "ton+video" oder "hdr10" - auch die darfst du aendern.

  "hdr10" (nur bei Dolby-Vision-Dateien) macht aus Dolby Vision normales
  HDR10, siehe dv_zu_hdr10_weg(). Beim Planen schlaegt das Script das nur
  vor, wenn --dv-zu-hdr10 gesetzt ist; sonst bleibt Dolby Vision erhalten.

  Schritt 2 - AUSFUEHREN (jetzt wird wirklich gearbeitet):

      python filme_verkleinern.py --run

  Es werden ausschliesslich die Zeilen bearbeitet, bei denen MACHEN auf "ja"
  steht. Alles Weitere landet im Protokoll "log.txt".

  Schritt 3 - ZURUECKSCHIEBEN (wenn du die neuen Dateien geprueft hast):

      python filme_verkleinern.py --zurueck          # zeigt nur, was passieren wuerde
      python filme_verkleinern.py --zurueck --run    # verschiebt wirklich

  Jede fertige Datei aus dem Zielordner wandert automatisch an die Stelle
  des Originals im Quellordner - die Zuordnung ergibt sich aus der
  Ordnerstruktur, du musst nichts suchen. Das Original wird dabei
  geloescht. Wer es lieber behalten will:

      python filme_verkleinern.py --zurueck --run --sicherung "Y:/_originale"

Weitere nuetzliche Aufrufe:

      python filme_verkleinern.py --stufe 1        # nur Ton planen
      python filme_verkleinern.py --run --limit 3  # nur die ersten 3 machen
      python filme_verkleinern.py --run --filter Covenant   # nur diesen Film
      python filme_verkleinern.py --run --testlauf # zeigt nur die Befehle an

  Wenn der Server nebenbei anderes zu tun hat, laesst sich lokal arbeiten:

      python filme_verkleinern.py --run --arbeitsordner E:\temp

  Dann wird jeder Film einmal dorthin kopiert, dort encodet und gemergt, und
  nur das fertige Ergebnis wandert zurueck auf den Server. Das Original wird
  dabei ausschliesslich gelesen. Ist im Arbeitsordner zu wenig Platz oder
  scheitert das Kopieren, arbeitet der Lauf einfach wie sonst direkt auf dem
  Server weiter. Ohne diesen Schalter aendert sich nichts.

Voraussetzung: ffmpeg und ffprobe muessen installiert und im PATH sein.

ERKENNTNISSE (empirisch verifiziert, Aug 2026, ffmpeg 9.0 / AMD hevc_amf):

  * ffmpeg 9.0 friert beim Video-RE-ENCODE komplett ein, sobald Untertitel
    oder Anhaenge per "-c copy" mitgemappt sind: der Encoder liefert ~7
    Frames, dann Stillstand ohne Fehlermeldung, 0 Bytes geschrieben.
    Betrifft hevc_amf UND libx265 (kein GPU-Problem), "-max_interleave_delta
    0" hilft nicht. Reiner Stream-Copy (Stufe "ton" und das DV-Remux-Tool)
    ist NICHT betroffen. Deshalb der Zwei-Pass-Ansatz in diesem Script:
    erst Video+Ton encoden (baue_befehl laesst Subs weg), danach ein
    Copy-Durchgang, der Subs/Anhaenge aus dem Original holt
    (baue_sub_merge_befehl). Der Merge liest das Original einmal komplett
    (~16x Geschwindigkeit, wenige Minuten pro Film).
  * mov_text-Untertitel aus MP4-Quellen kann Matroska nicht per Copy
    aufnehmen - sie werden im Merge nach SRT gewandelt (SUBS_NACH_SRT).
  * hevc_amf reicht unter ffmpeg 9.0 die statischen HDR10-Metadaten
    (Mastering Display, MaxCLL/MaxFALL) vollstaendig durch; zusammen mit
    "-pix_fmt p010le" und den bt2020/smpte2084-Flags bleibt HDR10 komplett
    erhalten. HDR10+-Dynamikdaten und Dolby-Vision-RPU ueberleben einen
    Re-Encode dagegen NICHT - DV-Quellen werden deshalb automatisch auf
    "ton" (reines Copy) zurueckgestuft.
  * mkvmerge-Statistik-Tags (BPS, NUMBER_OF_BYTES, _STATISTICS_*) wandern per
    "-map_metadata 0" mit und beschreiben nach dem Neukodieren die falsche
    Datei - an Covenant standen 35 Mbit und 32 GB in einer 22-Mbit-Datei von
    20 GB. leere_statistik_tags() loescht sie fuer die Spuren, die wirklich
    neu kodiert werden (Video und die nach E-AC3 gewandelten Tonspuren);
    kopierte Spuren behalten ihre korrekten Werte, die Sprache bleibt immer.
  * Der Untertitel-Merge liest das Original komplett und schreibt die neue
    Datei parallel; an Covenant (40 GB) waren das rund 69 MB/s gleichzeitig
    lesend und schreibend, also plausibel am Gigabit-Limit. Der Encode selbst
    las nur ~20 MB/s und haengt an der Grafikkarte, nicht am Netz. Wer also
    --arbeitsordner nutzt, beschleunigt vor allem den Merge-Durchgang.
  * 2160p-Ziel steht seit Aug 2026 auf 22 statt 28 Mbit. Der alte Wert war
    eine Vorsichtsmassnahme gegen Banding in dunklen HDR-Gradienten; an
    drei Filmen mit verlustfreier Referenz nachgemessen (Flight Risk,
    Insidious - The Red Door, Alien Covenant) trat an keiner Stufe bis
    hinunter zu 12 Mbit sichtbares Banding auf - auch nicht am
    Planeten-Terminator oder im Sternenfeld. Verloren geht Filmkorn, nicht
    Gradientenqualitaet. Kosten des Schritts 28 -> 22/23 Mbit: 0,17 bis 0,8
    VMAF-Punkte bei rund 20 Prozent weniger Groesse. Untergrenze ist etwa
    20 Mbit: bei 16 Mbit bricht der VMAF-Minimalwert ein (85,7 -> 76,9),
    einzelne Frames fallen dann zusammen.
  * -preanalysis und -usage high_quality scheitern bei hevc_amf mit
    "-pix_fmt p010le" IMMER ("encoder->Init() failed with error 4", 0 Bytes).
    In 8 Bit laufen sie, bringen dort aber messbar nichts (<= 0,02 VMAF).
    -vbaq laeuft in 10 Bit, war aber in jedem Test minimal schlechter.
    Also: Finger weg von allen dreien.
  * AC-4 ist in ffmpeg 9.0 nur eine Codec-ID, kein Codec: "-codecs" zeigt
    "..A.L. ac4" mit leeren Decode- UND Encode-Feldern, "-h encoder=ac4"
    antwortet "no encoders available". Es gibt keine freie AC-4-Bibliothek
    zum Einkompilieren (Dolby-Lizenz), also auch kein Neukodieren nach AC-4
    und kein Umwandeln VON AC-4. Solche Spuren koennen nur kopiert werden -
    siehe NUR_KOPIERBAR.
  * Erfahrungswerte RX-7000-Klasse: 2160p mit 22 Mbit/s ~90 fps (3,9x);
    1608p-Cinemascope mit 14 Mbit/s ~185 fps (7,8x).
  * Dolby Vision -> HDR10 (AKTION "hdr10", Dez 2026, ffmpeg 9.1):
    Profil 7 und 8 tragen schon ein echtes HDR10-Bild als Basisschicht. Dort
    reicht es, RPU (NAL 62) und Enhancement-Layer (NAL 63) herauszuschneiden:
    "-bsf:v dovi_split=mode=bl,dovi_rpu=strip=1". dovi_split allein laesst den
    DOVI-Record im Container stehen, dovi_rpu=strip allein laesst bei
    Profil 7 den EL im Strom - erst die Kette entfernt beides. Mastering
    Display / MaxCLL stecken als SEI im Basisstrom und bleiben erhalten.
    Profil 5 hat KEIN HDR10-Bild (IPT-PQ-C2-Farbraum), Weglassen der RPU
    ergaebe gruen/lila verfaelschte Farben. Dort rechnet libplacebo ueber
    Vulkan die RPU ins Bild ein (apply_dolbyvision ist Standard) und gibt
    BT.2020/PQ aus, danach normal hevc_amf. An "Do Not Enter" (P5) per
    Standbild gegen die DV-Wiedergabe von libplacebo verglichen: gleich.
    ~3,5x Echtzeit in 4K. Statische HDR10-Metadaten hat eine P5-Quelle
    nicht, die Datei traegt dann nur die PQ-Kennung im VUI.
"""

import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

# ===========================================================================
# EINSTELLUNGEN - hier darfst du gefahrlos aendern
# ===========================================================================

# Wo liegen die Filme?
QUELLE = r"Y:\Shared Movies"

# Wohin sollen die verkleinerten Dateien? (muss ein ANDERER Ordner sein!)
ZIEL = r"Y:\_slim"

# Welche Sprachen behalten? Reihenfolge = Reihenfolge im Ergebnis.
SPRACHEN = ["de", "en"]

# Welcher Video-Encoder fuer Stufe 2?
#   "hevc_amf"  -> deine AMD-Karte, schnell, laeuft auf allen Geraeten
#   "av1_amf"   -> deine AMD-Karte, kleinere Dateien, aber nicht ueberall abspielbar
#   "libx265"   -> Prozessor, beste Qualitaet, aber sehr langsam
ENCODER = "hevc_amf"

# Ziel-Bitrate fuer Video, je nach Bildhoehe (in Bit pro Sekunde).
# Kleiner = kleinere Datei, aber schlechteres Bild.
ZIEL_BITRATE = {
    2000: 22_000_000,   # 4K / 2160p (vorher 28 Mbit wegen befuerchtetem Banding
                        #             in dunklen HDR-Gradienten; an drei Filmen
                        #             gemessen und widerlegt - siehe Docstring)
    1400: 14_000_000,   # 1440p
     900:  9_000_000,   # 1080p
     600:  5_000_000,   # 720p
       0:  3_000_000,   # alles darunter
}

# Nur neu kodieren, wenn das Video mindestens so viel ueber dem Ziel liegt.
# 1.25 heisst: erst ab 25 Prozent Ueberschuss lohnt sich der Aufwand.
KODIER_SCHWELLE = 1.25

# Dateien, die weniger als so viel MB sparen wuerden, kommen mit MACHEN=nein
# in den Plan.
MIN_ERSPARNIS_MB = 300

# Nur Dateien ab dieser Groesse (in GB) werden mit MACHEN=ja vorgeschlagen.
# 0 bedeutet: keine Untergrenze. Ueber die Kommandozeile: --ab-groesse 16
MIN_GROESSE_GB = 0


# Arbeitsordner fuer die lokale Verarbeitung. Leer = alles direkt auf dem
# Server. Ist hier ein Pfad eingetragen (oder --arbeitsordner gesetzt), wird
# die Quelle einmal dorthin kopiert und alles Weitere passiert auf der
# lokalen Platte - sinnvoll, wenn der Server nebenbei anderes zu tun hat.
# Das Original wird nur GELESEN, es kann also nichts verlorengehen.
ARBEITSORDNER = ""
ARBEITS_UNTERORDNER = "filme_verkleinern"

# Bitrate fuer umgewandelte verlustfreie Tonspuren, je nach Kanalzahl.
EAC3_BITRATE = {1: 128_000, 2: 256_000, 3: 384_000,
                4: 448_000, 5: 448_000, 6: 640_000}

# ===========================================================================
# Ab hier ist es Technik - du musst nichts davon aendern
# ===========================================================================

VIDEO_ENDUNGEN = {".mkv", ".mp4", ".m4v", ".avi", ".ts", ".m2ts"}

VERLUSTFREI = {"truehd", "mlp", "flac", "pcm_s16le", "pcm_s24le",
               "pcm_bluray", "pcm_dvd", "alac"}

# Codecs, die ffmpeg 9.0 weder dekodieren noch kodieren kann - fuer sie gibt
# es nur "copy". Ein eac3-Versuch wuerde sofort mit "Decoder not found"
# abbrechen, egal was die Bewertung sagt. AC-4 steht hier, weil ffmpeg den
# Codec nur kennt (Demuxen/Copy), aber keinen Coder mitbringt.
NUR_KOPIERBAR = {"ac4"}

# Quell-Container, die beim Verkleinern zwangslaeufig auf .mkv wechseln
# (seit v5.14.2 bleibt das Ziel dann ebenfalls MP4, siehe ziel_endung()).
MP4_ENDUNGEN = {".mp4", ".m4v"}

SPRACH_ALIASSE = {
    "de": "de", "deu": "de", "ger": "de", "german": "de",
    "en": "en", "eng": "en", "english": "en",
}

# Grobe Schaetzwerte in Bit pro Sekunde, falls ffprobe keine Bitrate liefert.
SCHAETZUNG = {
    "truehd": 5_500_000, "mlp": 5_500_000, "flac": 3_000_000,
    "pcm_s16le": 4_600_000, "pcm_s24le": 6_900_000, "pcm_bluray": 4_600_000,
    "eac3": 640_000, "ac3": 448_000, "dts": 1_500_000,
    "aac": 256_000, "opus": 256_000, "vorbis": 224_000, "mp3": 192_000,
    # AC-4 ist sehr effizient; Streaming-Atmos liegt meist bei 256-448k.
    # Ohne Decoder liefert ffprobe hier ohnehin selten eine echte Bitrate.
    "ac4": 320_000,
}

# Gueltige Werte der Plan-Spalte AKTION
AKTIONEN = ("ton", "ton+video", "hdr10")

# Beim Planen Dolby-Vision-Dateien gleich auf "hdr10" setzen (--dv-zu-hdr10)
DV_ZU_HDR10 = False

# Profil 7/8: RPU und Enhancement-Layer herausschneiden, Bild bleibt unberuehrt
DV_STRIP_BSF = "dovi_split=mode=bl,dovi_rpu=strip=1"

# Profil 5: libplacebo rechnet die RPU ins Bild ein und gibt HDR10 aus
DV_P5_FILTER = ("hwupload,libplacebo=format=p010le:colorspace=bt2020nc:"
                "color_primaries=bt2020:color_trc=smpte2084:range=tv,"
                "hwdownload,format=p010le")

# Zielbitrate fuer Profil 5 = Quellbitrate x Faktor, gedeckelt durch
# ZIEL_BITRATE. Gemessen an 20 s "Do Not Enter" (Quelle 4,9 Mbit), VMAF gegen
# die libplacebo-Umrechnung der Quelle: Faktor 1,0 -> 88,8, Faktor 1,5 ->
# 89,7. Die 50 Prozent mehr Platz bringen also fast nichts - 1,0 haelt die
# Datei etwa so gross wie das Original.
DV_P5_BITRATE_FAKTOR = 1.0

JA_WOERTER = {"ja", "j", "yes", "y", "x", "1", "true", "wahr"}

GB = 1024 ** 3
MB = 1024 ** 2

PROTOKOLL = None          # wird in main() geoeffnet


def sag(text=""):
    """Schreibt gleichzeitig auf den Bildschirm und ins Protokoll."""
    try:
        print(text)
    except UnicodeEncodeError:
        # Manche Windows-Konsolen koennen nicht alle Zeichen darstellen.
        # Dann lieber ein Fragezeichen als ein Absturz.
        print(text.encode("ascii", "replace").decode("ascii"))
    if PROTOKOLL:
        PROTOKOLL.write(text + "\n")
        PROTOKOLL.flush()


# ---------------------------------------------------------------------------
# Spuren lesen und bewerten
# ---------------------------------------------------------------------------

def sprache_von(stream):
    tags = stream.get("tags") or {}
    roh = (tags.get("language") or tags.get("LANGUAGE") or "").lower().strip()
    return SPRACH_ALIASSE.get(roh, roh)


def ist_kommentar(stream):
    tags = stream.get("tags") or {}
    titel = (tags.get("title") or tags.get("TITLE") or "").lower()
    for wort in ("comment", "kommentar", "descri", "audiodeskription", "hoerfilm"):
        if wort in titel:
            return True
    disp = stream.get("disposition") or {}
    return bool(disp.get("comment") or disp.get("visual_impaired"))


def ist_verlustfrei(stream):
    codec = (stream.get("codec_name") or "").lower()
    if codec in VERLUSTFREI:
        return True
    profil = (stream.get("profile") or "").upper()
    return codec == "dts" and ("MA" in profil or "LOSSLESS" in profil)


def darf_umwandeln(stream):
    """
    Wahr, wenn die Spur nach EAC3 umgewandelt werden darf: verlustfrei (lohnt
    sich) und von ffmpeg dekodierbar (geht ueberhaupt). Die zweite Bedingung
    hat Vorrang - ohne Decoder wuerde ffmpeg die ganze Datei abbrechen.
    """
    codec = (stream.get("codec_name") or "").lower()
    if codec in NUR_KOPIERBAR:
        return False
    return ist_verlustfrei(stream)


def bitrate_von(stream):
    """Bitrate der Spur - echt wenn bekannt, sonst geschaetzt."""
    tags = stream.get("tags") or {}
    for schluessel in ("bit_rate", "BPS", "BPS-eng", "BPS-de", "BPS-ger"):
        wert = stream.get(schluessel) or tags.get(schluessel)
        if wert:
            try:
                return int(wert)
            except (TypeError, ValueError):
                pass
    codec = (stream.get("codec_name") or "").lower()
    kanaele = int(stream.get("channels") or 6)
    basis = SCHAETZUNG.get(codec, 640_000)
    if codec in ("truehd", "mlp", "pcm_s16le", "pcm_s24le", "pcm_bluray", "flac"):
        basis = int(basis * kanaele / 8)
    return basis


def ziel_ton_bitrate(stream):
    """EAC3 kann hoechstens 5.1 - danach richtet sich auch die Zielbitrate."""
    return EAC3_BITRATE.get(min(int(stream.get("channels") or 6), 6), 640_000)


def waehle_tonspuren(audiospuren):
    """Sucht pro Sprache die beste Spur. Gibt [(stream, "copy"|"eac3")] zurueck."""
    gewaehlt = []
    for sprache in SPRACHEN:
        kandidaten = [s for s in audiospuren
                      if sprache_von(s) == sprache and not ist_kommentar(s)]
        if kandidaten:
            gewaehlt.append(max(kandidaten,
                                key=lambda s: (int(s.get("channels") or 0),
                                               bitrate_von(s))))
    # Notfall: keine passende Sprache -> beste Spur ueberhaupt, damit der Film
    # niemals ohne Ton endet.
    if not gewaehlt:
        kandidaten = [s for s in audiospuren if not ist_kommentar(s)] or audiospuren
        if kandidaten:
            gewaehlt.append(max(kandidaten,
                                key=lambda s: (int(s.get("channels") or 0),
                                               bitrate_von(s))))
    return [(s, "eac3" if darf_umwandeln(s) else "copy") for s in gewaehlt]


# ---------------------------------------------------------------------------
# Video bewerten
# ---------------------------------------------------------------------------

def ziel_video_bitrate(hoehe):
    for grenze in sorted(ZIEL_BITRATE, reverse=True):
        if hoehe >= grenze:
            return ZIEL_BITRATE[grenze]
    return ZIEL_BITRATE[0]


def hdr_art(video):
    """Gibt "SDR", "HDR10", "HLG" oder "DolbyVision" zurueck."""
    for eintrag in video.get("side_data_list") or []:
        typ = str(eintrag.get("side_data_type", "")).lower()
        if "dovi" in typ or "dolby vision" in typ:
            return "DolbyVision"
    trc = (video.get("color_transfer") or "").lower()
    if trc == "smpte2084":
        return "HDR10"
    if trc in ("arib-std-b67", "hlg"):
        return "HLG"
    return "SDR"


def dv_profil(video):
    """Gibt das Dolby-Vision-Profil als Text zurueck, z.B. "8.1", "7" oder "5".

    ffprobe liefert es im side_data-Eintrag "DOVI configuration record":
    dv_profile ist das Profil, dv_bl_signal_compatibility_id die Kennung
    des Basislayers (bei Profil 8 die Zahl hinter dem Punkt: 8.1 = HDR10,
    8.4 = HLG). Ohne Dolby Vision kommt ein leerer Text zurueck.
    """
    for eintrag in video.get("side_data_list") or []:
        typ = str(eintrag.get("side_data_type", "")).lower()
        if "dovi" in typ or "dolby vision" in typ:
            profil = eintrag.get("dv_profile")
            if profil is None:
                return "?"
            kompat = eintrag.get("dv_bl_signal_compatibility_id")
            if int(profil) == 8 and kompat is not None:
                return f"{profil}.{kompat}"
            return str(profil)
    return ""


def dv_zu_hdr10_weg(profil):
    """
    Wie wird aus dieser Dolby-Vision-Datei HDR10?
      "strip"  - Profil 7 / 8.x: DV-Daten herausschneiden, kein Neukodieren
      "p5"     - Profil 5: Farbumrechnung mit libplacebo + Neukodieren
      None     - geht nicht (kein DV, Profil 10 = AV1, unbekannt)
    """
    profil = str(profil or "")
    if profil == "5":
        return "p5"
    if profil == "7" or profil.startswith("8"):
        return "strip"
    return None


def video_modus(daten):
    """
    Was passiert mit dem Bild?  "copy", "encode", "strip" oder "p5".
    Profil 5 wird bei JEDEM Neukodieren ueber libplacebo umgerechnet - auch
    bei "ton+video", sonst laege IPT-Farbraum mit BT.2020-Kennung in der Datei.
    """
    weg = dv_zu_hdr10_weg(daten.get("profil"))
    if daten["aktion"] == "hdr10":
        return weg or "copy"
    if daten["aktion"] == "ton+video":
        return "p5" if weg == "p5" else "encode"
    return "copy"


def nur_umpacken(endung, aktion, ton_ersparnis):
    """
    Wahr, wenn ein reiner Ton-Lauf an einer MP4 nichts sparen wuerde.

    Bis v5.14.1 wurde jede Datei zur MKV, ein solcher Lauf haette eine
    DV-MP4 also nur zurueck nach MKV umgepackt. Seit v5.14.2 bleibt MP4 MP4
    (ziel_endung), der Lauf waere also nur noch nutzlos: die Datei wuerde
    einmal komplett neu geschrieben und ersetzt das Original, ohne ein Byte
    zu sparen. Die Sperre bleibt deshalb bestehen.
    """
    return (endung.lower() in MP4_ENDUNGEN and aktion == "ton"
            and ton_ersparnis <= 0)


def analysiere(datei):
    """Fragt ffprobe nach allen Spuren. Gibt None zurueck, wenn das misslingt."""
    befehl = ["ffprobe", "-v", "quiet", "-print_format", "json",
              "-show_streams", "-show_format", str(datei)]
    try:
        # WICHTIG: ffprobe antwortet in UTF-8. Ohne diese Angabe versucht
        # Windows es mit cp1252 zu lesen und stuerzt bei Umlauten ab.
        roh = subprocess.run(befehl, capture_output=True, timeout=180)
        if roh.returncode != 0 or not roh.stdout:
            return None
        return json.loads(roh.stdout.decode("utf-8", "replace"))
    except (subprocess.TimeoutExpired, json.JSONDecodeError,
            ValueError, OSError):
        return None


def schaetze_el_anteil(datei, dauer):
    """
    Welcher Anteil des Videostroms ist bei Profil 7 der Enhancement-Layer?

    ffprobe kennt die Groesse nicht - EL und Basislayer stecken in denselben
    Paketen. Deshalb werden an drei Stellen (20/50/80 Prozent) je 8 s als
    roher HEVC-Strom ausgelesen, einmal komplett und einmal nur der
    Basislayer (dovi_split), und die Bytes verglichen. Eine einzelne Probe aus
    der Filmmitte lag an "Der wilde Roboter" deutlich daneben (9,1 statt
    6,0 GB). Laeuft nur beim Planen und nur fuer Profil 7. Rueckgabe
    0.0..1.0, 0.0 wenn die Messung nicht klappt - es bleibt eine Schaetzung.
    """
    def bytes_von(start, extra):
        befehl = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.0f}",
                  "-t", "8", "-i", str(datei), "-map", "0:v:0", "-c", "copy",
                  *extra, "-f", "hevc", "-"]
        try:
            erg = subprocess.run(befehl, capture_output=True, timeout=300)
        except (subprocess.TimeoutExpired, OSError):
            return 0
        return len(erg.stdout) if erg.returncode == 0 else 0

    alles = basis = 0
    for anteil in (0.2, 0.5, 0.8):
        start = max(0.0, dauer * anteil)
        a = bytes_von(start, [])
        b = bytes_von(start, ["-bsf:v", "dovi_split=mode=bl"])
        if a > 0 and 0 < b <= a:
            alles += a
            basis += b
    if alles <= 0:
        return 0.0
    return 1 - basis / alles


def bewerte(datei, info, stufe, el_messen=False):
    """
    Rechnet fuer eine Datei aus, was sich lohnt.
    Gibt ein dict mit allen Plan-Angaben zurueck (oder None bei Problemen).

    Fuer jede AKTION wird die Ersparnis getrennt ausgerechnet ("spart"), damit
    die GUI beim Umschalten im Plan die richtige Zahl zeigen kann.
    el_messen: bei Profil 7 die Groesse des Enhancement-Layers messen
    (nur beim Planen sinnvoll, siehe schaetze_el_anteil).
    """
    alle = info.get("streams", [])
    video = next((s for s in alle if s.get("codec_type") == "video"
                  and (s.get("disposition") or {}).get("attached_pic") != 1), None)
    audiospuren = [s for s in alle if s.get("codec_type") == "audio"]
    dauer = float(info.get("format", {}).get("duration") or 0)
    groesse = int(info.get("format", {}).get("size") or datei.stat().st_size)

    if video is None or dauer <= 0:
        return None

    gewaehlt = waehle_tonspuren(audiospuren)
    behalten = {s["index"] for s, _ in gewaehlt}

    # --- Stufe 1: was sparen wir am Ton? ---
    ton_bits = 0.0
    for spur in audiospuren:
        if spur["index"] not in behalten:
            ton_bits += bitrate_von(spur) * dauer
    for spur, modus in gewaehlt:
        if modus == "eac3":
            ton_bits += max(0, bitrate_von(spur) - ziel_ton_bitrate(spur)) * dauer
    ton_ersparnis = int(ton_bits / 8)

    # --- Stufe 2: was sparen wir am Video? ---
    ton_gesamt = sum(bitrate_von(s) for s in audiospuren)
    video_bitrate = max(0, int(groesse * 8 / dauer) - ton_gesamt)
    hoehe = int(video.get("height") or 0)
    ziel_bitrate = ziel_video_bitrate(hoehe)
    hdr = hdr_art(video)

    video_ersparnis = 0
    if video_bitrate > ziel_bitrate * KODIER_SCHWELLE:
        video_ersparnis = int((video_bitrate - ziel_bitrate) * dauer / 8)

    # --- Aktion vorschlagen ---
    warnungen = []
    if hdr == "DolbyVision":
        warnungen.append("Dolby Vision geht beim Kodieren verloren")
    elif hdr in ("HDR10", "HLG"):
        warnungen.append(f"{hdr} - nach dem Kodieren Bild pruefen")

    if stufe == 1 or video_ersparnis == 0:
        aktion, ersparnis = "ton", ton_ersparnis
    elif stufe == 2:
        aktion, ersparnis = "ton+video", ton_ersparnis + video_ersparnis
    else:
        aktion, ersparnis = "ton+video", ton_ersparnis + video_ersparnis

    # Dolby Vision standardmaessig NICHT kodieren - das waere ein echter Verlust
    machen = "ja"
    if ersparnis < MIN_ERSPARNIS_MB * MB:
        machen = "nein"
    if MIN_GROESSE_GB and groesse < MIN_GROESSE_GB * GB:
        machen = "nein"      # Datei ist kleiner als die gesetzte Untergrenze
    if aktion == "ton+video" and hdr == "DolbyVision":
        aktion = "ton"
        ersparnis = ton_ersparnis
        machen = "ja"
        if ersparnis < MIN_ERSPARNIS_MB * MB:
            machen = "nein"
        if MIN_GROESSE_GB and groesse < MIN_GROESSE_GB * GB:
            machen = "nein"

    # Dolby Vision -> HDR10 nur auf ausdruecklichen Wunsch (--dv-zu-hdr10)
    profil = dv_profil(video)
    weg = dv_zu_hdr10_weg(profil) if hdr == "DolbyVision" else None
    p5_bitrate = min(ziel_bitrate, int(video_bitrate * DV_P5_BITRATE_FAKTOR))
    if DV_ZU_HDR10 and weg:
        aktion = "hdr10"
        # Die Ersparnis dazu steht weiter unten in spart["hdr10"]
        if weg == "p5":
            ziel_bitrate = p5_bitrate
            warnungen = ["Profil 5 - wird fuer HDR10 neu kodiert"]
        else:
            warnungen = []
        machen = "ja"
        if MIN_GROESSE_GB and groesse < MIN_GROESSE_GB * GB:
            machen = "nein"
    elif hdr == "DolbyVision" and weg == "p5":
        # Auch fuer einen von Hand gewaehlten Lauf die passende Bitrate zeigen
        ziel_bitrate = p5_bitrate

    # --- Ersparnis je AKTION, fuer die Umschaltung im Plan-Editor ---
    # ton+video kodiert immer auf ziel_bitrate, auch unterhalb der
    # KODIER_SCHWELLE - die Zahl ist dann klein oder sogar negativ.
    # Bei Profil 5 gilt fuer beide Kodier-Wege dieselbe Zielbitrate.
    video_ziel = p5_bitrate if weg == "p5" else ziel_video_bitrate(hoehe)
    spart = {"ton": ton_ersparnis,
             "ton+video": ton_ersparnis
                          + int((video_bitrate - video_ziel) * dauer / 8)}
    if weg == "p5":
        spart["hdr10"] = spart["ton+video"]
    elif weg == "strip":
        el_anteil = 0.0
        if profil == "7" and el_messen:
            el_anteil = schaetze_el_anteil(datei, dauer)
        # Bei Profil 8 ist nur die RPU weg - wenige kB pro Minute, also 0
        spart["hdr10"] = ton_ersparnis + int(video_bitrate * el_anteil * dauer / 8)
    if aktion == "hdr10":
        ersparnis = spart["hdr10"]

    # Sperre gegen reines Umpacken (Begruendung siehe nur_umpacken)
    if nur_umpacken(datei.suffix, aktion, ton_ersparnis):
        machen = "nein"
        # Neutral formuliert: die Warnung wandert in den Plan und bleibt dort
        # stehen, auch wenn im Editor auf ton+video umgestellt wird - dann
        # greift die Sperre nicht mehr und "gesperrt" waere gelogen.
        warnungen.append("MP4 ohne Ton-Ersparnis - ein reiner Ton-Lauf "
                         "braechte nichts")

    return {
        "machen": machen,
        "aktion": aktion,
        "groesse": groesse,
        "ersparnis": ersparnis,
        "ton_ersparnis": ton_ersparnis,
        "video_ersparnis": video_ersparnis,
        "video_bitrate": video_bitrate,
        "ziel_bitrate": ziel_bitrate,
        "hoehe": hoehe,
        "codec": video.get("codec_name"),
        "hdr": hdr,
        "profil": profil,
        "spart": spart,
        "subs": sub_streams_von(info),
        "dauer": dauer,
        "n_audio": len(audiospuren),
        "gewaehlt": gewaehlt,
        "warnung": "; ".join(warnungen),
    }


# ---------------------------------------------------------------------------
# ffmpeg-Befehl bauen
# ---------------------------------------------------------------------------

def baue_befehl(quelle, ziel, daten, hwaccel=False):
    modus = video_modus(daten)
    kodieren = modus in ("encode", "p5")
    befehl = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-stats"]
    if modus == "p5":
        # libplacebo laeuft ueber Vulkan; -hwaccel wuerde die Frames schon
        # in D3D11 dekodieren, die hwupload nicht annimmt. Ausserdem braucht
        # libplacebo die RPU als Frame-Daten, die der Software-Decoder liefert.
        befehl += ["-init_hw_device", "vulkan=vk", "-filter_hw_device", "vk"]
    elif hwaccel:
        befehl += ["-hwaccel", "auto"]
    befehl += ["-i", str(quelle), "-map", "0:v:0"]

    for stream, _ in daten["gewaehlt"]:
        befehl += ["-map", f"0:{stream['index']}"]

    # Das Fragezeichen heisst: nimm mit, wenn vorhanden - sonst kein Fehler.
    # ACHTUNG: Beim Neukodieren (ton+video) duerfen Untertitel und Anhaenge
    # NICHT mitgemappt werden - ffmpeg 9.0 bleibt damit komplett stehen
    # (Encoder liefert 7 Frames, dann Stillstand; betrifft hevc_amf UND
    # libx265). Die Untertitel kommen in einem zweiten Copy-Durchgang dazu,
    # siehe baue_sub_merge_befehl().
    mp4 = ist_mp4(ziel)
    if not kodieren:
        if mp4:
            # MP4: nur Text-Untertitel (als mov_text), keine Anhaenge
            for index, codec in daten.get("subs") or []:
                if codec in TEXT_SUBS:
                    befehl += ["-map", f"0:{index}"]
        else:
            befehl += ["-map", "0:s?", "-map", "0:t?"]
    befehl += ["-map_chapters", "0", "-map_metadata", "0",
               "-c", "copy"]
    if not kodieren:
        if mp4:
            befehl += ["-c:s", "mov_text"]
        else:
            # mov_text aus MP4-Quellen nimmt Matroska nicht per Copy an
            for position, (_, codec) in enumerate(daten.get("subs") or []):
                if codec in SUBS_NACH_SRT:
                    befehl += [f"-c:s:{position}", "srt"]
    if mp4:
        befehl += mp4_video_argumente(daten, modus)

    # --- Video ---
    if modus == "strip":
        befehl += ["-bsf:v", DV_STRIP_BSF]
    if modus == "p5":
        befehl += ["-vf", DV_P5_FILTER]
    if kodieren:
        ziel_bit = daten["ziel_bitrate"]
        if ENCODER.startswith("lib"):
            # Prozessor-Encoder arbeiten mit CRF statt mit Bitrate
            befehl += ["-c:v", ENCODER, "-preset", "slow", "-crf", "21"]
        else:
            befehl += ["-c:v", ENCODER, "-quality", "quality",
                       "-rc", "vbr_peak",
                       "-b:v", str(ziel_bit),
                       "-maxrate", str(int(ziel_bit * 1.6)),
                       "-bufsize", str(int(ziel_bit * 2))]
            if ENCODER == "hevc_amf":
                # AMF schreibt sonst Level 5.2 in den Header - PC-Player
                # ignorieren das, aber der LG-TV lehnt die Datei dann komplett
                # ab ("Datei wird nicht erkannt"). 5.1 reicht bis 4K/60.
                befehl += ["-level", "5.1", "-tier", "main"]
        # Farbraum weitergeben, sonst wirkt HDR-Material blass
        if daten["hdr"] in ("HDR10", "DolbyVision"):
            # Bei Profil 5 stimmt das erst durch DV_P5_FILTER, bei 7/8 ist
            # der Basislayer ohnehin schon BT.2020/PQ.
            befehl += ["-pix_fmt", "p010le" if not ENCODER.startswith("lib")
                       else "yuv420p10le",
                       "-color_primaries", "bt2020",
                       "-color_trc", "smpte2084",
                       "-colorspace", "bt2020nc",
                       "-color_range", "tv"]
        elif daten["hdr"] == "HLG":
            befehl += ["-pix_fmt", "p010le" if not ENCODER.startswith("lib")
                       else "yuv420p10le",
                       "-color_primaries", "bt2020",
                       "-color_trc", "arib-std-b67",
                       "-colorspace", "bt2020nc"]
        befehl += leere_statistik_tags("v:0")

    # --- Ton ---
    for position, (stream, ton_modus) in enumerate(daten["gewaehlt"]):
        codec = (stream.get("codec_name") or "").lower()
        if (mp4 and ton_modus == "copy" and codec not in MP4_TON
                and codec not in NUR_KOPIERBAR):
            ton_modus = "eac3"      # DTS/TrueHD/FLAC/PCM vertraegt MP4 nicht
        if ton_modus == "eac3":
            kanaele = int(stream.get("channels") or 6)
            befehl += [f"-c:a:{position}", "eac3",
                       f"-b:a:{position}", str(ziel_ton_bitrate(stream))]
            if kanaele > 6:
                befehl += [f"-ac:a:{position}", "6"]
            sprache = (sprache_von(stream) or "??").upper()
            layout = "5.1" if min(kanaele, 6) >= 6 else "2.0"
            befehl += [f"-metadata:s:a:{position}", f"title={sprache} EAC3 {layout}"]
            befehl += leere_statistik_tags(f"a:{position}")

    befehl.append(str(ziel))
    return befehl


# mkvmerge schreibt in jede Spur Statistik-Tags. Beim Neukodieren beschreiben
# die den alten Zustand, wandern aber per "-map_metadata 0" mit: im Ergebnis
# stand dann BPS=35 Mbit und NUMBER_OF_BYTES=32 GB, obwohl die Datei 22 Mbit
# und 20 GB hat. Ein leerer Wert loescht ein Tag. Nur die Spuren, die wirklich
# neu kodiert werden, sind betroffen - kopierte Spuren behalten ihre richtigen
# Werte, und die Sprache bleibt in jedem Fall erhalten.
STATISTIK_TAGS = ("BPS", "DURATION", "NUMBER_OF_FRAMES", "NUMBER_OF_BYTES",
                  "SOURCE_ID", "_STATISTICS_WRITING_APP",
                  "_STATISTICS_WRITING_DATE_UTC", "_STATISTICS_TAGS")


def leere_statistik_tags(spur):
    """ffmpeg-Argumente, die die Statistik-Tags einer Spur loeschen."""
    argumente = []
    for tag in STATISTIK_TAGS:
        argumente += [f"-metadata:s:{spur}", f"{tag}="]
    return argumente


# Text-Untertitel, die Matroska nicht aufnehmen kann - werden nach SRT gewandelt
SUBS_NACH_SRT = {"mov_text", "tx3g", "text"}

# Text-Untertitel, die sich in MP4 als mov_text ablegen lassen. Bild-
# Untertitel (PGS, VobSub, DVB) kann MP4 nicht aufnehmen - die fallen weg.
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "tx3g", "text"}

# Tonformate, die Hardware-Player in MP4 abspielen. Alles andere (DTS,
# TrueHD, FLAC, PCM) wird bei MP4-Ziel nach E-AC3 gewandelt - DTS in MP4
# laesst den LG die ganze Datei ablehnen (siehe CLAUDE.md).
MP4_TON = {"aac", "ac3", "eac3", "mp3", "opus", "alac", "ac4"}


def ziel_endung(quelle):
    """
    MP4 bleibt MP4, alles andere wird MKV. webOS erkennt HDR in MKV
    unzuverlaessig - deshalb ist eine MP4 ueberhaupt erst entstanden, und
    der Lauf darf sie nicht wieder zur MKV machen.
    """
    return ".mp4" if quelle.suffix.lower() in MP4_ENDUNGEN else ".mkv"


def ist_mp4(pfad):
    return Path(pfad).suffix.lower() in MP4_ENDUNGEN


def mp4_video_argumente(daten, modus):
    """
    Was eine MP4 fuer den LG braucht:
      * +faststart (moov vorn, sonst langes Warten beim Start/Spulen)
      * bleibt Dolby Vision erhalten (reines Copy): "-strict unofficial",
        sonst schreibt der MP4-Muxer die dvcC/dvvC-Box NICHT - an Do Not
        Enter (P5) und Red One (P8.1) geprueft, mit dem Schalter landet die
        32-Byte-Box korrekt im dvh1- bzw. hvc1-Entry. Das Sample-Entry der
        Quelle wird dabei uebernommen.
      * sonst (HDR10/SDR, neu kodiert oder DV entfernt) HEVC als hvc1
    """
    args = ["-movflags", "+faststart"]
    if modus == "copy" and daten["hdr"] == "DolbyVision":
        args += ["-strict", "unofficial"]
    elif modus in ("encode", "p5"):
        if ENCODER in ("hevc_amf", "libx265", "hevc_nvenc", "hevc_qsv"):
            args += ["-tag:v", "hvc1"]
    elif (daten.get("codec") or "") == "hevc":
        args += ["-tag:v", "hvc1"]
    return args


def sub_streams_von(info):
    """[(index, codec_name)] aller Untertitelspuren aus einem ffprobe-Ergebnis."""
    return [(s["index"], (s.get("codec_name") or "").lower())
            for s in (info or {}).get("streams", [])
            if s.get("codec_type") == "subtitle"]


def hat_anhaenge(info):
    return any(s.get("codec_type") == "attachment"
               for s in (info or {}).get("streams", []))


def baue_sub_merge_befehl(encodiert, quelle, ziel, subs):
    """
    Zweiter Durchgang nach dem Neukodieren: Untertitel und Anhaenge aus dem
    Original dazumuxen. Als reiner Copy-Lauf ist das vom ffmpeg-9.0-Haenger
    (siehe baue_befehl) nicht betroffen; er muss dafuer allerdings das
    Original einmal komplett durchlesen (bei grossen Dateien einige Minuten).
    Text-Subs aus MP4-Quellen (mov_text) kann MKV nicht per Copy aufnehmen -
    die werden nach SRT gewandelt, alles andere wird kopiert.
    """
    befehl = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-stats",
              "-i", str(encodiert), "-i", str(quelle), "-map", "0"]
    if ist_mp4(ziel):
        # MP4: nur Text-Untertitel als mov_text, keine Anhaenge.
        # Das Video ist hier immer neu kodiert, also hvc1 (bzw. avc1).
        for index, codec in subs:
            if codec in TEXT_SUBS:
                befehl += ["-map", f"1:{index}"]
        befehl += ["-c", "copy", "-c:s", "mov_text", "-movflags", "+faststart"]
        if ENCODER in ("hevc_amf", "libx265", "hevc_nvenc", "hevc_qsv"):
            befehl += ["-tag:v", "hvc1"]
        befehl.append(str(ziel))
        return befehl
    for index, _ in subs:
        befehl += ["-map", f"1:{index}"]
    befehl += ["-map", "1:t?", "-c", "copy"]
    for position, (_, codec) in enumerate(subs):
        if codec in SUBS_NACH_SRT:
            befehl += [f"-c:s:{position}", "srt"]
    befehl.append(str(ziel))
    return befehl


# ---------------------------------------------------------------------------
# Schritt 1: planen
# ---------------------------------------------------------------------------

PLAN_SPALTEN = ["NR", "MACHEN", "AKTION", "SPART_GB", "GROESSE_GB", "NEU_GB",
                "VIDEO_MBIT", "ZIEL_MBIT", "AUFLOESUNG", "HDR", "PROFIL", "CODEC",
                "TONSPUREN", "BEHALTE", "WARNUNG", "DATEI",
                # Ersparnis je AKTION - die GUI rechnet SPART_GB/NEU_GB beim
                # Umschalten damit nach. Leer = Aktion fuer die Datei unmoeglich.
                "SPART_TON", "SPART_VIDEO", "SPART_HDR10"]


def planen(args, quelle_wurzel):
    # Versteckte Ordner (Namen mit fuehrendem Punkt) werden uebersprungen
    dateien = sorted(
        p for p in quelle_wurzel.rglob("*")
        if p.is_file() and p.suffix.lower() in VIDEO_ENDUNGEN
        and not any(t.startswith(".") for t in p.relative_to(quelle_wurzel).parts))
    if args.filter:
        dateien = [p for p in dateien if args.filter.lower() in str(p).lower()]

    sag(f"{len(dateien)} Videodateien gefunden. Analysiere ...")
    sag()

    zeilen = []
    fehler = []
    for nummer, datei in enumerate(dateien, 1):
        if nummer % 50 == 0:
            sag(f"   ... {nummer}/{len(dateien)}")
        # Eine einzelne kaputte Datei darf niemals den ganzen Durchlauf killen
        try:
            info = analysiere(datei)
            daten = (bewerte(datei, info, args.stufe, el_messen=True)
                     if info else None)
        except Exception as problem:                     # noqa: BLE001
            daten = None
            sag(f"   Problem bei {datei.name}: {problem}")
        if daten is None:
            fehler.append(str(datei.relative_to(quelle_wurzel)))
            continue
        daten["pfad"] = str(datei.relative_to(quelle_wurzel))
        zeilen.append(daten)

    zeilen.sort(key=lambda d: -d["ersparnis"])

    with open(args.plan, "w", newline="", encoding="utf-8-sig") as f:
        schreiber = csv.writer(f, delimiter=";")
        schreiber.writerow(PLAN_SPALTEN)
        for nummer, d in enumerate(zeilen, 1):
            behalte = ", ".join(
                f"{sprache_von(s) or '??'}/{s.get('codec_name')}"
                f"{'->eac3' if m == 'eac3' else ''}"
                for s, m in d["gewaehlt"])
            schreiber.writerow([
                nummer, d["machen"], d["aktion"],
                f"{d['ersparnis'] / GB:.2f}".replace(".", ","),
                f"{d['groesse'] / GB:.2f}".replace(".", ","),
                f"{(d['groesse'] - d['ersparnis']) / GB:.2f}".replace(".", ","),
                f"{d['video_bitrate'] / 1e6:.1f}".replace(".", ","),
                f"{d['ziel_bitrate'] / 1e6:.1f}".replace(".", ","),
                f"{d['hoehe']}p", d["hdr"], d["profil"], d["codec"],
                d["n_audio"], behalte, d["warnung"], d["pfad"],
                *[f"{d['spart'][a] / GB:.2f}".replace(".", ",")
                  if a in d["spart"] else ""
                  for a in ("ton", "ton+video", "hdr10")],
            ])

    ja = [d for d in zeilen if d["machen"] == "ja"]
    nur_ton = [d for d in ja if d["aktion"] == "ton"]
    mit_video = [d for d in ja if d["aktion"] == "ton+video"]
    zu_hdr10 = [d for d in ja if d["aktion"] == "hdr10"]

    sag()
    sag("=" * 70)
    sag("SIMULATION - es wurde NICHTS geaendert")
    sag("=" * 70)
    if MIN_GROESSE_GB:
        sag(f"Untergrenze            : nur Dateien ab {MIN_GROESSE_GB:g} GB")
    sag(f"Dateien analysiert     : {len(zeilen)}")
    sag(f"Nicht lesbar           : {len(fehler)}")
    sag(f"Groesse gesamt         : {sum(d['groesse'] for d in zeilen) / GB:,.0f} GB")
    sag()
    sag(f"Vorgeschlagen (MACHEN=ja): {len(ja)} Dateien")
    sag(f"  davon nur Ton          : {len(nur_ton):>4}  "
        f"spart {sum(d['ersparnis'] for d in nur_ton) / GB:>7,.0f} GB")
    sag(f"  davon Ton + Video      : {len(mit_video):>4}  "
        f"spart {sum(d['ersparnis'] for d in mit_video) / GB:>7,.0f} GB")
    if zu_hdr10:
        sag(f"  davon DV -> HDR10      : {len(zu_hdr10):>4}  "
            f"spart {sum(d['ersparnis'] for d in zu_hdr10) / GB:>7,.0f} GB")
    sag(f"  ERSPARNIS GESAMT       : {sum(d['ersparnis'] for d in ja) / GB:>12,.0f} GB")
    sag()
    if fehler:
        sag("Nicht lesbare Dateien:")
        for f in fehler[:10]:
            sag(f"   {f}")
        sag()
    sag("Die 10 groessten Einsparungen:")
    for d in zeilen[:10]:
        sag(f"   {d['ersparnis'] / GB:>6.1f} GB  "
            f"{d['groesse'] / GB:>6.1f} -> {(d['groesse'] - d['ersparnis']) / GB:>6.1f} GB  "
            f"[{d['aktion']}]  {d['pfad'][:52]}")
    sag()
    sag(f"Plan geschrieben: {args.plan}")
    sag()
    sag("So geht es weiter:")
    sag(f"  1. Oeffne {args.plan} in Excel oder LibreOffice.")
    sag("  2. Setze die Spalte MACHEN auf ja oder nein, wie du moechtest.")
    sag("     In AKTION kannst du zwischen 'ton' und 'ton+video' wechseln,")
    sag("     bei Dolby-Vision-Dateien auch 'hdr10' (DV wird zu HDR10).")
    sag("  3. Speichern (als CSV mit Semikolon!), dann:")
    sag(f"     python {Path(sys.argv[0]).name} --run")


# ---------------------------------------------------------------------------
# Schritt 2: ausfuehren
# ---------------------------------------------------------------------------

def kopiere_mit_fortschritt(quelle: Path, ziel: Path) -> bool:
    """
    Kopiert eine grosse Datei und zeigt dabei den Fortschritt an. Rueckgabe:
    True, wenn die Kopie vollstaendig ist. Bei jedem Fehler wird die
    angefangene Kopie geloescht - eine halbe Datei waere schlimmer als keine.
    """
    block = 64 * 1024 * 1024
    gesamt = quelle.stat().st_size
    getan = 0
    start = time.time()
    try:
        with open(quelle, "rb") as q, open(ziel, "wb") as z:
            while True:
                brocken = q.read(block)
                if not brocken:
                    break
                z.write(brocken)
                getan += len(brocken)
                vergangen = time.time() - start
                if vergangen > 0:
                    print(f"      kopiert {getan / GB:5.1f} / {gesamt / GB:.1f} GB"
                          f"  ({getan / 1e6 / vergangen:.0f} MB/s)   ",
                          end="\r", flush=True)
    except OSError as e:
        print()
        sag(f"      Kopieren fehlgeschlagen: {e}")
        ziel.unlink(missing_ok=True)
        return False
    print()
    if ziel.stat().st_size != gesamt:
        sag("      Kopieren fehlgeschlagen: Groesse stimmt nicht")
        ziel.unlink(missing_ok=True)
        return False
    return True


def ausfuehren(args, quelle_wurzel, ziel_wurzel):
    plan_datei = Path(args.plan)
    if not plan_datei.exists():
        sys.exit(f"FEHLER: {plan_datei} nicht gefunden. Erst ohne --run starten.")

    with open(plan_datei, newline="", encoding="utf-8-sig") as f:
        alle_zeilen = list(csv.DictReader(f, delimiter=";"))

    aufgaben = [z for z in alle_zeilen
                if (z.get("MACHEN") or "").strip().lower() in JA_WOERTER]
    if args.filter:
        aufgaben = [z for z in aufgaben
                    if args.filter.lower() in (z.get("DATEI") or "").lower()]
    if args.limit:
        aufgaben = aufgaben[:args.limit]

    sag(f"Plan: {len(alle_zeilen)} Zeilen, davon {len(aufgaben)} mit MACHEN=ja"
        + (f" (auf {args.limit} begrenzt)" if args.limit else ""))
    sag()

    fertig = uebersprungen = fehler = 0
    gespart_gesamt = 0

    for nummer, zeile in enumerate(aufgaben, 1):
        rel = zeile["DATEI"]
        quelle = quelle_wurzel / rel
        aktion = (zeile.get("AKTION") or "ton").strip().lower()
        kopf = f"[{nummer}/{len(aufgaben)}] {rel}"

        if not quelle.exists():
            sag(f"{kopf}\n      UEBERSPRUNGEN: Datei nicht gefunden")
            uebersprungen += 1
            continue

        # Immer frisch nachschauen - der Plan koennte veraltet sein
        info = analysiere(quelle)
        if info is None:
            sag(f"{kopf}\n      FEHLER: nicht lesbar")
            fehler += 1
            continue
        daten = bewerte(quelle, info, 3)
        if daten is None:
            sag(f"{kopf}\n      FEHLER: keine Videospur gefunden")
            fehler += 1
            continue
        daten["aktion"] = aktion if aktion in AKTIONEN else "ton"
        if daten["aktion"] == "hdr10":
            if daten["hdr"] != "DolbyVision":
                sag(f"{kopf}\n      UEBERSPRUNGEN: hdr10 gewaehlt, aber die Datei "
                    f"hat kein Dolby Vision ({daten['hdr']})")
                uebersprungen += 1
                continue
            if dv_zu_hdr10_weg(daten["profil"]) is None:
                sag(f"{kopf}\n      UEBERSPRUNGEN: Dolby Vision Profil "
                    f"{daten['profil'] or '?'} laesst sich nicht nach HDR10 wandeln")
                uebersprungen += 1
                continue
        modus = video_modus(daten)
        kodieren = modus in ("encode", "p5")

        # Harte Sperre - greift auch dann, wenn im Plan-Editor MACHEN auf "ja"
        # gestellt wurde. Geprueft wird gegen die Aktion aus dem Plan, ein
        # bewusst eingetragenes "ton+video" laeuft also weiterhin.
        if nur_umpacken(quelle.suffix, daten["aktion"], daten["ton_ersparnis"]):
            sag(f"{kopf}\n      GESPERRT: MP4-Quelle ohne Ersparnis - der Lauf "
                f"wuerde die Datei nur neu schreiben und beim "
                f"Zurueckschieben das Original ersetzen")
            uebersprungen += 1
            continue

        endung = ziel_endung(quelle)
        ziel = ziel_wurzel / Path(rel).with_suffix(endung)
        if ziel.exists() and ziel.stat().st_size > 0:
            sag(f"{kopf}\n      uebersprungen: gibt es im Zielordner schon")
            uebersprungen += 1
            continue

        vorher = quelle.stat().st_size
        sag(kopf)
        sag(f"      {aktion}  |  {vorher / GB:.1f} GB  |  {daten['hoehe']}p "
            f"{daten['hdr']}  |  Video {daten['video_bitrate'] / 1e6:.1f} Mbit/s"
            + (f" -> {daten['ziel_bitrate'] / 1e6:.1f} Mbit/s"
               if kodieren else ""))
        if modus == "strip":
            sag(f"      Dolby Vision Profil {daten['profil']} -> HDR10: "
                f"DV-Daten werden entfernt, das Bild wird nur kopiert")
        elif modus == "p5":
            sag("      Dolby Vision Profil 5 -> HDR10: Farbumrechnung mit "
                "libplacebo und Neukodieren")
        elif daten["warnung"] and kodieren:
            sag(f"      Achtung: {daten['warnung']}")

        # Lokale Verarbeitung: die Quelle einmal in den Arbeitsordner kopieren
        # und dort encoden. Klappt etwas davon nicht, wird einfach wie frueher
        # direkt auf dem Server gearbeitet - das Original wird nie angefasst.
        arbeit = None
        lese_quelle = quelle
        if args.arbeitsordner and not args.testlauf:
            arbeit = Path(args.arbeitsordner) / ARBEITS_UNTERORDNER
            frei = 0
            try:
                arbeit.mkdir(parents=True, exist_ok=True)
                frei = shutil.disk_usage(arbeit).free
            except OSError as e:
                sag(f"      WARNUNG: Arbeitsordner nicht nutzbar ({e})")
                arbeit = None
            # Quelle und Ergebnis liegen gleichzeitig dort, beim Untertitel-
            # Durchgang kurzzeitig sogar zwei Ergebnisdateien.
            noetig = int(vorher * 2.2)
            if arbeit and frei < noetig:
                sag(f"      WARNUNG: im Arbeitsordner sind {frei / GB:.0f} GB frei, "
                    f"gebraucht werden {noetig / GB:.0f} GB")
                arbeit = None
            if arbeit:
                sag(f"      kopiere nach {arbeit}")
                lese_quelle = arbeit / quelle.name
                t_kopie = time.time()
                if kopiere_mit_fortschritt(quelle, lese_quelle):
                    sag(f"      kopiert in {(time.time() - t_kopie) / 60:.1f} min")
                else:
                    arbeit = None
                    lese_quelle = quelle
            if arbeit is None:
                sag("      -> es wird direkt auf dem Server gearbeitet")

        def raeume_arbeitsordner():
            """Die lokale Kopie wegwerfen. Das Original bleibt unberuehrt."""
            if arbeit is not None and lese_quelle != quelle:
                lese_quelle.unlink(missing_ok=True)

        # Waehrend der Arbeit unter einem Zwischennamen speichern. Die Endung
        # muss .mkv bleiben, sonst weiss ffmpeg nicht, welches Format gemeint ist.
        temp_ordner = arbeit if arbeit is not None else ziel.parent
        temp = temp_ordner / (ziel.stem + ".unfertig" + endung)
        befehl = baue_befehl(lese_quelle, temp, daten, hwaccel=args.hwaccel)

        subs = sub_streams_von(info)
        if endung == ".mp4":
            merge_noetig = kodieren and any(c in TEXT_SUBS for _, c in subs)
        else:
            merge_noetig = kodieren and (subs or hat_anhaenge(info))

        if args.testlauf:
            if args.arbeitsordner:
                sag(f"      (im Echtlauf wuerde die Datei vorher nach "
                    f"{Path(args.arbeitsordner) / ARBEITS_UNTERORDNER} kopiert)")
            sag("      TESTLAUF, nichts wird ausgefuehrt. Befehl waere:")
            sag("      " + " ".join(f'"{t}"' if " " in t else t for t in befehl))
            if merge_noetig:
                merge = baue_sub_merge_befehl(
                    temp, quelle, ziel.with_name(ziel.stem + ".subs" + endung), subs)
                sag("      danach Untertitel dazu:")
                sag("      " + " ".join(f'"{t}"' if " " in t else t for t in merge))
            continue

        ziel.parent.mkdir(parents=True, exist_ok=True)
        start = time.time()
        ergebnis = subprocess.run(befehl)

        if ergebnis.returncode != 0 or not temp.exists():
            sag(f"      FEHLER: ffmpeg hat abgebrochen (Code {ergebnis.returncode})")
            temp.unlink(missing_ok=True)
            raeume_arbeitsordner()
            fehler += 1
            continue

        # Sicherheitspruefung: hat die neue Datei dieselbe Laufzeit?
        pruefung = analysiere(temp)
        neue_dauer = float((pruefung or {}).get("format", {}).get("duration") or 0)
        if daten["dauer"] and abs(neue_dauer - daten["dauer"]) > 2:
            sag(f"      FEHLER: Laufzeit weicht ab ({neue_dauer:.0f}s statt "
                f"{daten['dauer']:.0f}s) - Datei verworfen")
            temp.unlink(missing_ok=True)
            raeume_arbeitsordner()
            fehler += 1
            continue

        # Bei hdr10 darf im Ergebnis kein Dolby Vision mehr stecken
        if daten["aktion"] == "hdr10":
            neu_video = next((s for s in (pruefung or {}).get("streams", [])
                              if s.get("codec_type") == "video"), None)
            neu_hdr = hdr_art(neu_video) if neu_video else "?"
            if neu_hdr in ("DolbyVision", "?"):
                sag(f"      FEHLER: im Ergebnis steckt noch Dolby Vision "
                    f"({neu_hdr}) - Datei verworfen")
                temp.unlink(missing_ok=True)
                raeume_arbeitsordner()
                fehler += 1
                continue

        # Beim Neukodieren fehlen die Untertitel noch (ffmpeg-9.0-Haenger,
        # siehe baue_befehl) - jetzt per Copy-Durchgang aus dem Original holen.
        if merge_noetig:
            sag("      uebernehme Untertitel aus dem Original ...")
            temp2 = temp_ordner / (ziel.stem + ".subs" + endung)
            merge = baue_sub_merge_befehl(temp, lese_quelle, temp2, subs)
            erg2 = subprocess.run(merge)
            if (erg2.returncode == 0 and temp2.exists()
                    and temp2.stat().st_size >= temp.stat().st_size):
                temp.unlink()
                temp = temp2
            else:
                # Lieber ein Film ohne Untertitel als gar keiner
                temp2.unlink(missing_ok=True)
                sag("      WARNUNG: Untertitel-Uebernahme fehlgeschlagen - "
                    "Datei bleibt ohne Untertitel")

        if arbeit is not None:
            sag("      schiebe das Ergebnis auf den Server ...")
            shutil.move(str(temp), str(ziel))
        else:
            temp.rename(ziel)
        raeume_arbeitsordner()
        dauer_lauf = time.time() - start
        nachher = ziel.stat().st_size
        gespart_gesamt += vorher - nachher
        fertig += 1
        sag(f"      fertig in {dauer_lauf / 60:.1f} min  |  "
            f"{vorher / GB:.1f} -> {nachher / GB:.1f} GB  |  "
            f"gespart {(vorher - nachher) / GB:.1f} GB  |  "
            f"Summe {gespart_gesamt / GB:.0f} GB")
        sag()

    sag("=" * 70)
    sag(f"Fertig         : {fertig}")
    sag(f"Uebersprungen  : {uebersprungen}")
    sag(f"Fehler         : {fehler}")
    sag(f"Gespart gesamt : {gespart_gesamt / GB:,.1f} GB")
    sag()
    sag(f"Die neuen Dateien liegen in: {ziel_wurzel}")
    sag("Deine Originale wurden NICHT angefasst. Schau dir die neuen Dateien an,")
    sag("und wenn alles passt, schiebt dieser Befehl sie automatisch zurueck:")
    sag(f"  python {Path(sys.argv[0]).name} --zurueck --run")


# ---------------------------------------------------------------------------
# Schritt 3: fertige Dateien zurueck in den Quellordner schieben
# ---------------------------------------------------------------------------

def finde_originale(ziel_pfad):
    """Alle Videodateien im Zielordner-Pendant mit demselben Namensstamm."""
    if not ziel_pfad.parent.is_dir():
        return []
    stamm = ziel_pfad.stem.lower()
    return sorted(f for f in ziel_pfad.parent.iterdir()
                  if f.is_file() and f.suffix.lower() in VIDEO_ENDUNGEN
                  and f.stem.lower() == stamm)


# ---------------------------------------------------------------------------
# movie.nfo nachziehen
# ---------------------------------------------------------------------------

# Der Remux-Teil (dv_remux) legt sein Backup als "<name>.nfo.bak" ab. Wir
# nehmen absichtlich eine andere Endung, damit ein Verkleinern-Lauf den
# Remux-Stand nicht ueberschreibt.
NFO_BACKUP_ENDUNG = ".nfo.vor_slim.bak"

# ffprobe meldet je nach Container "ger" oder "deu"; die NFO benutzt die
# ISO-639-2/T-Form, die auch tinyMediaManager schreibt.
NFO_SPRACHE = {"de": "deu", "ger": "deu", "deu": "deu",
               "en": "eng", "eng": "eng"}


def finde_nfo(video_pfad):
    """
    Die NFO zur Videodatei. Zwei Ablagearten, wie im Remux-Teil:
      <Ordner>/<Stem>.nfo   eindeutig zugeordnet, hat Vorrang
      <Ordner>/movie.nfo    nur wenn hoechstens EINE Videodatei im Ordner
                            liegt - bei mehreren Filmen in einem Ordner waere
                            die Zuordnung geraten, und eine falsch gepatchte
                            NFO ist schlimmer als eine nicht gepatchte.
    """
    eigene = video_pfad.parent / (video_pfad.stem + ".nfo")
    if eigene.is_file():
        return eigene
    movie = video_pfad.parent / "movie.nfo"
    if not movie.is_file():
        return None
    videos = [d for d in video_pfad.parent.iterdir()
              if d.is_file() and d.suffix.lower() in VIDEO_ENDUNGEN]
    return movie if len(videos) <= 1 else None


def _nfo_setze(eltern, tag, wert):
    """<tag>wert</tag> schreiben - vorhandenes Element wird ueberschrieben."""
    el = eltern.find(tag)
    if el is None:
        el = ET.SubElement(eltern, tag)
    el.text = str(wert)


def _video_bitrate_aus_info(info, video):
    """Bitrate der Videospur - echt wenn ffprobe sie kennt, sonst gerechnet."""
    for quelle in (video, video.get("tags") or {}):
        wert = quelle.get("bit_rate") or quelle.get("BPS")
        if wert:
            try:
                return int(wert)
            except (TypeError, ValueError):
                pass
    # MKV liefert fuer HEVC meist keine Stream-Bitrate: Gesamt minus Ton
    fmt = info.get("format", {})
    try:
        gesamt = int(fmt["bit_rate"])
    except (KeyError, TypeError, ValueError):
        return 0
    ton = sum(bitrate_von(s) for s in info.get("streams", [])
              if s.get("codec_type") == "audio")
    return max(0, gesamt - ton)


def aktualisiere_nfo(nfo_pfad, video_pfad, info):
    """
    Zieht die NFO an die neue Datei nach, damit Jellyfin nicht mit veralteten
    Streamdetails weiterarbeitet. Gibt die Liste der Aenderungen zurueck
    (leer = nichts zu tun) oder None, wenn etwas schiefging.

    Angepasst wird:
      <original_filename>  neuer Dateiname (die Endung wechselt auf .mkv)
      <streamdetails><audio>  komplett neu aus den echten Spuren der neuen
                              Datei - der Lauf wirft Spuren weg und wandelt
                              TrueHD/DTS-MA nach EAC3, eine NFO mit fuenf
                              TrueHD-Spuren passt danach nicht mehr
      <streamdetails><video>  codec, micodec, bitrate, width, height
      <streamdetails><data>   raus; Datenspuren werden nie mitgemappt

    <subtitle> bleibt absichtlich unberuehrt: dort stehen auch die externen
    .srt-Dateien, die der Remux-Lauf eingetragen hat. Ein Neuaufbau aus den
    eingebetteten Spuren wuerde die loeschen. Der Lauf mappt alle Untertitel
    mit "-map 0:s?" durch, die Sprachen bleiben also gleich; nur der
    Codec-Name kann sich aendern (mov_text -> srt).
    """
    try:
        rohtext = nfo_pfad.read_text(encoding="utf-8")
        # insert_comments haelt Kommentare INNERHALB von <movie> fest. Ein
        # Kommentar im Prolog (vor <movie>) waere vom Wurzelelement aus nicht
        # erreichbar und ginge verloren - in der Bibliothek gibt es aktuell
        # keine NFO mit Kommentar (geprueft), deshalb kein Sonderfall dafuer.
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        wurzel = ET.fromstring(rohtext, parser=parser)
    except (OSError, ET.ParseError, TypeError) as problem:
        sag(f"      NFO nicht lesbar ({problem}) - bleibt unveraendert")
        return None

    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and (s.get("disposition") or {}).get("attached_pic") != 1), None)
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    aenderungen = []

    # --- 1. original_filename ---
    el_fn = wurzel.find("original_filename")
    if el_fn is not None and (el_fn.text or "").strip() != video_pfad.name:
        alt = (el_fn.text or "").strip()
        el_fn.text = video_pfad.name
        aenderungen.append(f"original_filename: {alt} -> {video_pfad.name}")

    details = wurzel.find("./fileinfo/streamdetails")
    if details is None:
        if aenderungen:
            _nfo_schreiben(nfo_pfad, rohtext, wurzel)
        return aenderungen

    # --- 2. Videospur ---
    if video is not None:
        codec = (video.get("codec_name") or "").lower()
        el_v = details.find("video")
        if el_v is None:
            el_v = ET.SubElement(details, "video")
        alt_codec = (el_v.findtext("codec") or "").lower()
        alt_rate = el_v.findtext("bitrate") or "?"
        neu_rate = _video_bitrate_aus_info(info, video)
        _nfo_setze(el_v, "codec", codec)
        _nfo_setze(el_v, "micodec", codec)
        if neu_rate:
            _nfo_setze(el_v, "bitrate", neu_rate)
        if video.get("width"):
            _nfo_setze(el_v, "width", int(video["width"]))
        if video.get("height"):
            _nfo_setze(el_v, "height", int(video["height"]))
        if alt_codec != codec:
            aenderungen.append(f"video codec: {alt_codec or '?'} -> {codec}")
        # hdrtype nur nachziehen, wenn die NFO das Feld fuehrt. Wichtig nach
        # AKTION hdr10: das Remux-Tool waehlt seine Filme ueber
        # hdrtype=dolbyvision aus und wuerde die Datei sonst wieder anfassen.
        el_hdr = el_v.find("hdrtype")
        if el_hdr is not None:
            neu_hdr = {"DolbyVision": "dolbyvision", "HDR10": "hdr10",
                       "HLG": "hlg"}.get(hdr_art(video), "")
            alt_hdr = (el_hdr.text or "").strip()
            # "hdr10+" ist fuer uns auch HDR10 - nicht herabstufen
            if alt_hdr != neu_hdr and not (neu_hdr == "hdr10"
                                           and alt_hdr.startswith("hdr10")):
                el_hdr.text = neu_hdr
                aenderungen.append(f"hdrtype: {alt_hdr or '-'} -> {neu_hdr or '-'}")
        if neu_rate and str(alt_rate) != str(neu_rate):
            aenderungen.append(f"video bitrate: {alt_rate} -> {neu_rate}")

    # --- 3. Tonspuren komplett neu ---
    alte_audio = details.findall("audio")
    alt_beschreibung = ", ".join(
        f"{(a.findtext('language') or '??')}/{(a.findtext('codec') or '?')}"
        for a in alte_audio) or "keine"
    for el in alte_audio:
        details.remove(el)
    for spur in audios:
        el_a = ET.SubElement(details, "audio")
        codec = (spur.get("codec_name") or "").lower()
        sprache = sprache_von(spur) or "und"
        disp = spur.get("disposition") or {}
        _nfo_setze(el_a, "codec", codec)
        _nfo_setze(el_a, "micodec", codec)
        _nfo_setze(el_a, "bitrate", bitrate_von(spur))
        _nfo_setze(el_a, "language", NFO_SPRACHE.get(sprache, sprache))
        _nfo_setze(el_a, "scantype", "progressive")
        _nfo_setze(el_a, "channels", int(spur.get("channels") or 2))
        _nfo_setze(el_a, "samplingrate", int(spur.get("sample_rate") or 48000))
        _nfo_setze(el_a, "default", "True" if disp.get("default") else "False")
        _nfo_setze(el_a, "forced", "True" if disp.get("forced") else "False")
    neu_beschreibung = ", ".join(
        f"{NFO_SPRACHE.get(sprache_von(s) or 'und', sprache_von(s) or 'und')}"
        f"/{(s.get('codec_name') or '?').lower()}" for s in audios) or "keine"
    if alt_beschreibung != neu_beschreibung:
        aenderungen.append(f"audio: {alt_beschreibung} -> {neu_beschreibung}")

    # --- 4. Datenspuren raus ---
    alte_daten = details.findall("data")
    for el in alte_daten:
        details.remove(el)
    if alte_daten:
        aenderungen.append(f"{len(alte_daten)} Datenspur-Eintrag/-Eintraege entfernt")

    if not aenderungen:
        return []
    if not _nfo_schreiben(nfo_pfad, rohtext, wurzel):
        return None
    return aenderungen


def _nfo_schreiben(nfo_pfad, rohtext, wurzel):
    """
    Schreibt die NFO zurueck: Backup, dann atomar ueber eine Temp-Datei.
    Die XML-Deklaration wird aus dem Original uebernommen - ET wuerde
    standalone="yes" verlieren.
    """
    kopf = '<?xml version="1.0" encoding="utf-8" standalone="yes"?>'
    if rohtext.lstrip().startswith("<?xml"):
        kopf = rohtext[:rohtext.index("?>") + 2].strip()

    bak = nfo_pfad.with_name(nfo_pfad.stem + NFO_BACKUP_ENDUNG)
    try:
        if not bak.exists():          # ein vorhandenes Backup ist heilig
            shutil.copy2(nfo_pfad, bak)
        try:
            ET.indent(wurzel, space="  ")      # Python 3.9+
        except AttributeError:
            pass
        temp = nfo_pfad.with_name(nfo_pfad.name + ".unfertig")
        temp.write_text(kopf + "\n" + ET.tostring(wurzel, encoding="unicode")
                        + "\n", encoding="utf-8")
        temp.replace(nfo_pfad)                 # nie unlink+rename, siehe CLAUDE.md
        return True
    except OSError as problem:
        sag(f"      NFO konnte nicht geschrieben werden: {problem}")
        return False


def zurueckschieben(args, quelle_wurzel, ziel_wurzel):
    sicherung_wurzel = Path(args.sicherung) if args.sicherung else None

    # Halbfertige Dateien (Abbruch waehrend des Kodierens) nie anfassen
    dateien = sorted(
        p for p in ziel_wurzel.rglob("*")
        if p.is_file() and p.suffix.lower() in VIDEO_ENDUNGEN
        and not p.stem.lower().endswith((".unfertig", ".subs")))
    if args.filter:
        dateien = [p for p in dateien if args.filter.lower() in str(p).lower()]
    if args.limit:
        dateien = dateien[:args.limit]

    if not dateien:
        sag(f"Keine fertigen Dateien in {ziel_wurzel} gefunden - nichts zu tun.")
        return

    sag(f"{len(dateien)} fertige Dateien in {ziel_wurzel} gefunden.")
    if sicherung_wurzel:
        sag(f"Originale werden nach {sicherung_wurzel} verschoben.")
    else:
        sag("Originale werden GELOESCHT (mit --sicherung ORDNER stattdessen sichern).")
    sag()

    verschoben = fehler = 0
    freigegeben = 0

    for nummer, datei in enumerate(dateien, 1):
        rel = datei.relative_to(ziel_wurzel)
        ziel_pfad = quelle_wurzel / rel
        originale = finde_originale(ziel_pfad)
        groesse_alt = sum(o.stat().st_size for o in originale)
        groesse_neu = datei.stat().st_size
        kopf = f"[{nummer}/{len(dateien)}] {rel}"

        if groesse_neu == 0:
            sag(f"{kopf}\n      FEHLER: Datei ist leer - bleibt liegen")
            fehler += 1
            continue

        if not args.run:
            if originale:
                was = "gesichert" if sicherung_wurzel else "geloescht"
                sag(f"{kopf}\n      wuerde Original ersetzen "
                    f"({groesse_alt / GB:.1f} -> {groesse_neu / GB:.1f} GB, "
                    f"Original wird {was})")
            else:
                sag(f"{kopf}\n      Original fehlt - wuerde nur verschoben")
            if not args.keine_nfo:
                nfo = finde_nfo(ziel_pfad)
                sag(f"      NFO: {nfo.name} wuerde nachgezogen" if nfo
                    else "      NFO: keine gefunden")
            verschoben += 1
            freigegeben += groesse_alt - groesse_neu
            continue

        # Sicherheitspruefung: ist die neue Datei lesbar und gleich lang?
        info = analysiere(datei)
        neue_dauer = float((info or {}).get("format", {}).get("duration") or 0)
        if neue_dauer <= 0:
            sag(f"{kopf}\n      FEHLER: nicht lesbar - bleibt liegen")
            fehler += 1
            continue
        if originale:
            info_alt = analysiere(originale[0])
            alte_dauer = float((info_alt or {}).get("format", {})
                               .get("duration") or 0)
            if alte_dauer and abs(neue_dauer - alte_dauer) > 2:
                sag(f"{kopf}\n      FEHLER: Laufzeit weicht ab "
                    f"({neue_dauer:.0f}s statt {alte_dauer:.0f}s) - "
                    f"nichts geaendert")
                fehler += 1
                continue

        # Originale erst beiseite raeumen (Sicherung oder Zwischenname),
        # damit sie bei einem Fehler wiederherstellbar sind.
        beiseite = []          # [(jetzt, vorher)]
        try:
            for orig in originale:
                if sicherung_wurzel:
                    ablage = sicherung_wurzel / orig.relative_to(quelle_wurzel)
                    ablage.parent.mkdir(parents=True, exist_ok=True)
                else:
                    ablage = orig.with_name(orig.name + ".alt")
                    ablage.unlink(missing_ok=True)   # Rest eines fruehen Abbruchs
                shutil.move(str(orig), str(ablage))
                beiseite.append((ablage, orig))

            ziel_pfad.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(datei), str(ziel_pfad))
        except OSError as problem:
            sag(f"{kopf}\n      FEHLER: {problem} - stelle Originale wieder her")
            for jetzt, vorher in reversed(beiseite):
                try:
                    shutil.move(str(jetzt), str(vorher))
                except OSError:
                    sag(f"      ACHTUNG: {vorher.name} liegt noch unter {jetzt}")
            fehler += 1
            continue

        # Erst jetzt, wo die neue Datei sicher am Platz ist, endgueltig loeschen
        if not sicherung_wurzel:
            for jetzt, _ in beiseite:
                jetzt.unlink(missing_ok=True)

        verschoben += 1
        freigegeben += groesse_alt - groesse_neu
        sag(f"{kopf}\n      zurueckgeschoben nach {ziel_pfad.parent}"
            + ("" if originale else "  (kein Original vorhanden)"))

        # Jetzt - und erst jetzt - ist die NFO falsch: die neue Datei steht an
        # der Stelle des Originals, hat aber anderen Namen, Codec und Tonspuren.
        # Vorher (nach --run) lag sie noch unangetastet in Y:\_slim.
        if not args.keine_nfo:
            nfo = finde_nfo(ziel_pfad)
            if nfo is None:
                sag("      keine NFO gefunden (nichts anzupassen)")
            else:
                aenderungen = aktualisiere_nfo(nfo, ziel_pfad, info)
                if aenderungen is None:
                    pass                     # Fehlermeldung kam schon
                elif not aenderungen:
                    sag(f"      {nfo.name} war schon aktuell")
                else:
                    sag(f"      {nfo.name} angepasst:")
                    for zeile in aenderungen:
                        sag(f"         {zeile}")

    # Leergewordene Ordner im Zielordner aufraeumen (tiefste zuerst)
    if args.run:
        for ordner in sorted((d for d in ziel_wurzel.rglob("*") if d.is_dir()),
                             key=lambda d: -len(d.parts)):
            try:
                ordner.rmdir()             # klappt nur, wenn wirklich leer
            except OSError:
                pass

    sag()
    sag("=" * 70)
    if args.run:
        sag(f"Zurueckgeschoben : {verschoben}")
        sag(f"Fehler           : {fehler}")
        sag(f"Platz freigegeben: {max(freigegeben, 0) / GB:,.1f} GB")
    else:
        sag("SIMULATION - es wurde NICHTS geaendert")
        sag(f"Wuerde zurueckschieben : {verschoben}")
        sag(f"Platz wird frei        : {max(freigegeben, 0) / GB:,.1f} GB")
        sag()
        sag("Wenn das so passt:")
        sag(f"  python {Path(sys.argv[0]).name} --zurueck --run")


# ---------------------------------------------------------------------------

def main():
    global ENCODER, MIN_ERSPARNIS_MB, MIN_GROESSE_GB, PROTOKOLL, DV_ZU_HDR10

    p = argparse.ArgumentParser(
        description="Verkleinert eine Filmbibliothek - immer erst als Simulation.")
    p.add_argument("--run", action="store_true",
                   help="Den Plan wirklich abarbeiten. Ohne das wird nur geplant.")
    p.add_argument("--zurueck", action="store_true",
                   help="Fertige Dateien aus dem Zielordner an die Stelle der "
                        "Originale schieben. Ohne --run nur als Vorschau.")
    p.add_argument("--sicherung", default="", metavar="ORDNER",
                   help="Beim Zurueckschieben die Originale in diesen Ordner "
                        "verschieben, statt sie zu loeschen.")
    p.add_argument("--stufe", type=int, choices=[1, 2, 3], default=3,
                   help="1 = nur Ton, 2 = Ton und Video, 3 = beides abwaegen (Standard)")
    p.add_argument("--quelle", default=QUELLE)
    p.add_argument("--ziel", default=ZIEL)
    p.add_argument("--plan", default="plan.csv")
    p.add_argument("--log", default="log.txt")
    p.add_argument("--limit", type=int, default=0,
                   help="Nur die ersten N Aufgaben abarbeiten")
    p.add_argument("--filter", default="",
                   help="Nur Dateien, deren Pfad diesen Text enthaelt")
    p.add_argument("--testlauf", action="store_true",
                   help="Mit --run: zeigt nur die ffmpeg-Befehle an, fuehrt sie nicht aus")
    p.add_argument("--encoder", default=ENCODER,
                   help=f"Video-Encoder fuer Stufe 2 (Standard: {ENCODER})")
    p.add_argument("--min-ersparnis", type=int, default=MIN_ERSPARNIS_MB,
                   dest="min_ersparnis",
                   help="Ab wie vielen MB Ersparnis eine Datei mit ja vorgeschlagen wird")
    p.add_argument("--ab-groesse", type=float, default=MIN_GROESSE_GB,
                   dest="ab_groesse", metavar="GB",
                   help="Nur Dateien ab dieser Groesse in GB anfassen, z.B. --ab-groesse 16")
    p.add_argument("--keine-nfo", action="store_true", dest="keine_nfo",
                   help="Beim Zurueckschieben die movie.nfo NICHT anpassen "
                        "(normalerweise wird sie an die neue Datei nachgezogen, "
                        "sonst arbeitet Jellyfin mit alten Streamdetails)")
    p.add_argument("--arbeitsordner", default=ARBEITSORDNER, metavar="ORDNER",
                   help="Filme zum Bearbeiten hierher kopieren, z.B. E:\\temp, "
                        "statt direkt auf dem Server zu arbeiten. Lohnt sich, "
                        "wenn der Server nebenbei anderes zu tun hat. "
                        "Leer = wie bisher direkt auf dem Server.")
    p.add_argument("--dv-zu-hdr10", action="store_true", dest="dv_zu_hdr10",
                   help="Beim Planen Dolby-Vision-Dateien auf AKTION hdr10 setzen: "
                        "Profil 7/8 verlieren nur die DV-Daten (kein Neukodieren), "
                        "Profil 5 wird mit Farbumrechnung neu kodiert. "
                        "Dolby Vision ist danach weg.")
    p.add_argument("--hwaccel", action="store_true",
                   help="Auch beim Dekodieren die Grafikkarte nutzen (schneller, "
                        "kann aber bei manchen Dateien Probleme machen)")
    args = p.parse_args()

    # Bildschirmausgabe auf UTF-8 umstellen, damit Umlaute und Sonderzeichen
    # in Dateinamen die Ausgabe nicht zum Absturz bringen.
    for kanal in (sys.stdout, sys.stderr):
        try:
            kanal.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    ENCODER = args.encoder
    MIN_ERSPARNIS_MB = args.min_ersparnis
    MIN_GROESSE_GB = args.ab_groesse
    DV_ZU_HDR10 = args.dv_zu_hdr10

    quelle_wurzel = Path(args.quelle)
    ziel_wurzel = Path(args.ziel)

    if not quelle_wurzel.is_dir():
        sys.exit(f"FEHLER: Quellordner nicht gefunden: {quelle_wurzel}")
    if ziel_wurzel == quelle_wurzel or quelle_wurzel in ziel_wurzel.parents:
        sys.exit("FEHLER: Der Zielordner darf nicht im Quellordner liegen.")
    if args.zurueck and not ziel_wurzel.is_dir():
        sys.exit(f"FEHLER: Zielordner nicht gefunden: {ziel_wurzel}")
    if args.sicherung:
        sicherung = Path(args.sicherung)
        if sicherung == quelle_wurzel or quelle_wurzel in sicherung.parents:
            sys.exit("FEHLER: Der Sicherungsordner darf nicht im Quellordner "
                     "liegen - der naechste Plan wuerde ihn sonst mitscannen.")
    for werkzeug in ("ffmpeg", "ffprobe"):
        if shutil.which(werkzeug) is None:
            sys.exit(f"FEHLER: '{werkzeug}' nicht gefunden. Ist ffmpeg im PATH?")

    if args.zurueck:
        modus = "ZURUECKSCHIEBEN" if args.run else "ZURUECKSCHIEBEN (Vorschau)"
    else:
        modus = "AUSFUEHREN" if args.run else "SIMULATION"

    PROTOKOLL = open(args.log, "a", encoding="utf-8")
    sag()
    sag("#" * 70)
    sag(f"# {datetime.now():%Y-%m-%d %H:%M:%S}   {modus}"
        f"{'  (Testlauf)' if args.testlauf else ''}")
    sag(f"# Quelle : {quelle_wurzel}")
    sag(f"# Ziel   : {ziel_wurzel}")
    if args.zurueck and args.sicherung:
        sag(f"# Sicherung: {args.sicherung}")
    if args.run and not args.zurueck:
        sag(f"# Encoder: {ENCODER}")
    sag("#" * 70)
    sag()

    try:
        if args.zurueck:
            zurueckschieben(args, quelle_wurzel, ziel_wurzel)
        elif args.run:
            ausfuehren(args, quelle_wurzel, ziel_wurzel)
        else:
            planen(args, quelle_wurzel)
    finally:
        sag(f"\nProtokoll: {args.log}")
        PROTOKOLL.close()


if __name__ == "__main__":
    main()