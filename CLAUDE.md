# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Starten

```bash
python dv_remux_gui.py
```

**Voraussetzungen:** Python 3.8+, ffmpeg (nur im Echtlauf) + ffprobe (auch in der Simulation, siehe unten); dovi_tool 2.3.3+ in `tools/` nur für DV-Profil-7-Quellen.

## Zweck

`dv_remux_gui.py` ist nur der Einstiegspunkt; die Logik liegt im Paket `dv_remux/`.
Die Version steht an **einer** Stelle: `konstanten.py` → `VERSION` (aktuell **5.14.3**).

Drei Betriebsmodi (Toggle-Buttons in der GUI, Config-Key `"modus"`):
- **`"filme"`** – steuert `verarbeite_sammlung()`. `_sammle_filme()` akzeptiert
  **beide** Ablagearten: ein Unterordner je Film (`Root/Film/Film.mkv`) *und*
  lose MKVs direkt im Root (`Root/Film.mkv`). Bei loser Ablage ist der Root
  zugleich der Filmordner und die NFO heißt `<Film>.nfo`, nicht `movie.nfo`
- **`"serien"`** – Show/Staffel/Episode-Struktur, steuert `verarbeite_serien()`; überspringt Trickplay-Ordner (`trickplay` im Pfad). Ein Ordner zählt auch dann als Staffel, wenn er selbst MKVs enthält
- **`"ordner"`** – genau ein Film-Ordner, steuert `verarbeite_einzelordner()`

## ffmpeg-9.0-Falle: Re-Encode + Untertitel-Copy friert ein

**ffmpeg 9.0 bleibt beim Video-Re-Encode komplett stehen, sobald Untertitel
oder Anhänge per `-c copy` mitgemappt sind** (empirisch verifiziert, Aug 2026):
der Encoder liefert ~7 Frames, dann Stillstand **ohne Fehlermeldung**, 0 Bytes
geschrieben. Betrifft `hevc_amf` **und** `libx265` – kein GPU-Problem;
`-max_interleave_delta 0` hilft nicht. Reiner Stream-Copy (der gesamte
Remux-Teil dieses Tools) ist **nicht** betroffen.

- Workaround in `Filme verkleinern/Filme_verkleinern.py`: Zwei-Pass –
  erst Video+Ton encoden (ohne Subs), dann ein Copy-Durchgang, der
  Subs/Anhänge aus dem Original dazumuxt (`baue_sub_merge_befehl()`;
  liest das Original einmal komplett mit ~16×). `mov_text` aus MP4-Quellen
  wird dabei nach SRT gewandelt – MKV nimmt mov_text nicht per Copy an.
- **Der Hänger ist MKV-Muxer-spezifisch und pro Spur unvorhersehbar:** an
  derselben echten Datei hingen SRT-Copy-Spuren, während eine PGS-Spur
  durchlief; synthetische ffmpeg-eigene MKVs hängen nie. Der
  MP4/`mov_text`-Pfad des Video-Konverters (`dv_remux/konverter.py`,
  Untertitel werden **transkodiert**, nicht kopiert) lief in allen Tests
  sauber durch – auch mit den nachweislich hängenden Quell-Spuren. Als
  Schutz vor künftigen stillen Hängern hat `konvertiere_datei()` seit
  v5.11.1 trotzdem einen **Watchdog** (`STALL_TIMEOUT_S`, 5 min ohne
  ffmpeg-Ausgabe → kill → normale Fallback-Kette); das stderr-Lesen läuft
  dafür in einem Hilfsthread, wodurch auch der Stopp-Knopf bei stummem
  ffmpeg wieder reagiert.
- **`hevc_amf` schreibt ohne explizite Vorgabe Level 5.2 in den Header**
  (sogar bei 1080p). PC-Player ignorieren das Feld, der LG G4 lehnt solche
  Dateien komplett ab („wird nicht erkannt"). Deshalb setzen beide
  Encode-Pfade (`konverter.py` und `Filme verkleinern`) jetzt explizit
  `-level 5.1 -tier main` (deckt 4K/60 ab). `h264_amf` wählt sein Level
  selbst korrekt (4.2 bei 1080p).
- Positivbefund am Rande: `hevc_amf` reicht unter ffmpeg 9.0 statische
  HDR10-Metadaten (Mastering Display, MaxCLL/MaxFALL) vollständig durch –
  HDR10 übersteht den Re-Encode komplett (verifiziert an Flight Risk 2025
  und Borderlands 2024). HDR10+-Dynamikdaten und DV-RPU dagegen nicht.

## Unterordner „Filme verkleinern"

Eigenständiges Werkzeug (CLI `Filme_verkleinern.py` + GUI
`Filme_verkleinern_GUI.py`, eigene Nutzdaten `plan.csv`/`log.txt`/
`gui_config.json` per `.gitignore` ausgeschlossen). Drei Schritte:
Planen (schreibt `plan.csv`) → `--run` (Ton entrümpeln/EAC3 + optional
Re-Encode nach `Y:\_slim`) → `--zurueck --run` (fertige Dateien automatisch
an die Originalstelle, Zuordnung über die gespiegelte Ordnerstruktur;
Laufzeitprüfung ±2 s vor jedem Ersetzen). Die GUI ist ein
Subprocess-Wrapper im Stil von `dv_remux/gui.py` mit Plan-Editor
(MACHEN/AKTION direkt in der Tabelle umschalten, Spalten per Klick auf den
Kopf sortierbar – reine Anzeige, `plan.csv` bleibt in Planreihenfolge).
DV-Quellen werden nie neu kodiert, nur der Ton wird angefasst – außer bei
AKTION `hdr10` mit Profil 5 (siehe unten).

- **Start aus der Haupt-GUI** (seit v5.14.0): Button neben dem
  Video-Konverter, `App._verkleinerer_oeffnen()` startet
  `konstanten.VERKLEINERER_GUI` per `subprocess.Popen` als **eigenen
  Prozess** – bewusst kein Toplevel, weil beide GUIs `ttk.Style` global
  konfigurieren und sich im selben Tk-Interpreter gegenseitig umstylen
  würden. Ein zweiter Start wird verweigert, solange der erste Prozess lebt
  (eine `plan.csv`, eine Instanz).
- **`--arbeitsordner`** (GUI: „Lokal arbeiten, Server entlasten"): kopiert
  jeden Film vor dem Encode dorthin, encodet und mergt lokal und schiebt nur
  das Ergebnis zurück. Zu wenig Platz / Ordner nicht erreichbar / Kopie
  gescheitert → Rückfall auf die normale Arbeitsweise; das Original wird nur
  gelesen. `leere_statistik_tags()` entfernt dabei die mkvmerge-Tags
  (`BPS`, `NUMBER_OF_BYTES`, `_STATISTICS_*`) von neu kodierten Spuren, die
  sonst per `-map_metadata` die alte Datei beschreiben würden.

- **MP4 bleibt MP4, alles andere wird MKV** (`ziel_endung()`, seit v5.14.2).
  Bis v5.14.1 war das Ziel immer `.mkv` – webOS erkennt HDR in MKV aber
  unzuverlässig, genau deshalb gibt es die MP4s überhaupt. Beim MP4-Ziel
  (`mp4_video_argumente()`): `+faststart`; HEVC als `hvc1`; Text-Untertitel
  als `mov_text`, Bild-Untertitel und Anhänge fallen weg; Tonspuren außerhalb
  `MP4_TON` (DTS, TrueHD, FLAC, PCM) werden nach E-AC3 gewandelt.
  **Bleibt Dolby Vision erhalten (reines Copy), braucht der MP4-Muxer
  `-strict unofficial`** – ohne den Schalter schreibt ffmpeg 9.1 beim
  MP4→MP4-Copy **keine** dvcC/dvvC-Box, die Datei ist dann stumm kein DV
  mehr (an Do Not Enter P5 und Red One P8.1 geprüft; mit dem Schalter landet
  die 32-Byte-Box korrekt in `dvh1` bzw. `hvc1`). `finde_originale()` ordnet
  weiter über den Namensstamm zu, beim Zurückschieben wird das Original erst
  beiseitegeräumt und dann ersetzt – gleicher Name ist also kein Problem.
  `nur_umpacken()` sperrt weiter MP4-Quelle + reiner Ton-Lauf +
  `ton_ersparnis <= 0` (Plan **und** harter Skip im `--run`): der Lauf würde
  die Datei nur neu schreiben, ohne etwas zu sparen.
- **Die NFO wird beim Zurückschieben nachgezogen**, nicht beim `--run`:
  solange die neue Datei in `Y:\_slim` liegt, ist die NFO neben dem Original
  ja korrekt. `aktualisiere_nfo()` in `Filme_verkleinern.py` (eigene Funktion,
  **kein** Import aus `dv_remux/pipeline.py` – die dortige lässt Audio und
  Video ausdrücklich unangetastet und baut `<subtitle>` aus externen SRTs neu)
  schreibt `original_filename`, `<video>` und **alle `<audio>`-Einträge neu**
  (der Lauf wirft Spuren weg und wandelt TrueHD/DTS-MA nach E-AC3) und
  entfernt `<data>`. `<subtitle>` bleibt bewusst stehen, dort führt der
  Remux-Lauf die externen `.srt` – ein Neuaufbau würde die löschen. Backup
  nach `<name>.nfo.vor_slim.bak`, damit das `movie.nfo.bak` des Remux-Laufs
  erhalten bleibt. `finde_nfo()` nimmt `movie.nfo` nur, wenn höchstens **eine**
  Videodatei im Ordner liegt. Abschalten: `--keine-nfo`.
- **AKTION `hdr10` macht aus Dolby Vision normales HDR10** (Dez 2026,
  ffmpeg 9.1). Wird beim Planen nur mit `--dv-zu-hdr10` (GUI-Häkchen
  „Dolby Vision → HDR10") vorgeschlagen, sonst im Plan-Editor per Rechtsklick
  wählbar (nur bei `HDR=DolbyVision`). `dv_zu_hdr10_weg()` entscheidet:
  Profil 7/8 → `-bsf:v dovi_split=mode=bl,dovi_rpu=strip=1`, reines Copy
  (`dovi_split` allein lässt den DOVI-Record im Container, `dovi_rpu=strip`
  allein bei P7 den EL im Strom – erst die Kette entfernt beides). Profil 5 →
  `libplacebo` über Vulkan rechnet die RPU ins Bild ein (IPT-PQ-C2 →
  BT.2020/PQ), dann `hevc_amf`; Zielbitrate `min(ZIEL_BITRATE, Quelle × DV_P5_BITRATE_FAKTOR)`, Faktor 1,0 (Faktor 1,5 brachte an Do Not Enter nur +0,9 VMAF für +50 % Größe).
  Profil 5 läuft **auch bei `ton+video`** über libplacebo (`video_modus()`),
  sonst läge IPT mit BT.2020-Kennung in der Datei. Profil 10 (AV1) wird
  übersprungen. Nach dem Lauf wird geprüft, dass kein DOVI-Record mehr
  drinsteckt; `aktualisiere_nfo()` zieht ein vorhandenes `<hdrtype>` nach.
- **Ersparnis je AKTION im Plan:** Spalten `SPART_TON`/`SPART_VIDEO`/
  `SPART_HDR10`; der Plan-Editor setzt beim Umschalten der AKTION
  `SPART_GB`/`NEU_GB` daraus neu. Bei Profil 7 misst `schaetze_el_anteil()`
  beim Planen den EL-Anteil an 3 × 8 s (20/50/80 %, je zweimal lesen, einmal
  mit `dovi_split`); Der wilde Roboter: geschätzt 5,9 GB, tatsächlich ~5,7 GB.
  Echtlauf 15.12.2026: Do Not Enter (P5) 27,8 min, Der wilde Roboter (P7,
  52 GB) 41,3 min, beide ohne DOVI-Record; LG-G4-Test steht noch aus.
- **AC-4 kann ffmpeg 9.0 nicht anfassen.** `-codecs` zeigt `..A.L. ac4`,
  also leere Decode- *und* Encode-Felder; `-h encoder=ac4` meldet „no
  encoders available". Es gibt keine freie AC-4-Bibliothek (Dolby-Lizenz),
  weder zum Kodieren noch zum Dekodieren – solche Spuren sind nur
  kopierbar (`NUR_KOPIERBAR`, geprüft in `darf_umwandeln()` vor
  `ist_verlustfrei()`).

## Dolby-Vision-Box und anamorphe Quellen (Stolperfallen)

- **Es gibt zwei Boxnamen für denselben Record.** Nach der Dolby-ISOBMFF-Spec
  gehört `dvvC` in einen `hvc1`/`hev1`-Entry (cross-kompatible Profile 8.x) und
  `dvcC` in einen `dvh1`/`dvhe`-Entry. Aktuelle ffmpeg-Versionen schreiben `dvvC`
  beim Muxen bereits selbst – prüft man nur auf `dvcC`, landet eine zweite Box
  in derselben Sample-Entry. `_dvcc_vorhanden()` prüft deshalb `DV_BOX_TYPEN`.
- **Der Record ist 24 Byte lang** (Box also 32 Byte), inklusive der vier
  Reserved-Words. Eine kürzere Box ist defekt, auch wenn ffprobe die ersten
  Felder noch korrekt anzeigt.
- **DV Profil 5 wird nicht konvertiert, sondern nativ durchgereicht** (seit
  v5.9.2). Sein Basislayer liegt in IPT-PQ-C2 und ist damit kein gültiges HDR10.
  `dovi_tool -m 3` schreibt nur die RPU um und fasst kein einziges Pixel an – die
  so erzeugten Dateien meldeten `dv_profile=8, compat_id=1` auf IPT-Pixeln, eine
  laut Spec ungültige Kombination, und weder LG-Player noch Jellyfin öffneten
  sie. Messbar im SPS: `video_full_range_flag=1` und colour_primaries/transfer/
  matrix je `2` (unspecified), wo eine gesunde Datei `0 / 9 / 16 / 9` zeigt.
  Deshalb: `remux_zu_mp4(..., dv_profil=5)` setzt `-tag:v dvh1`,
  `nachbearbeite_dv_mp4(..., dv_profil=5, compat_id=0)` schreibt den ehrlichen
  Record. Am LG G4 verifiziert. `konvertiere_dv_p5_zu_p8()` steht als Gerüst mit
  Warnung im Docstring noch in pipeline.py, wird aber nicht mehr aufgerufen –
  ein echtes 8.1 bräuchte ein Re-Encode des Basislayers (libplacebo,
  IPT-PQ-C2 → BT.2020/PQ).
- **Forced- und Vollspur derselben Sprache sind keine Duplikate.** Der Zähler in
  `extrahiere_untertitel()` läuft über `(sprache, forced)`; Forced-Spuren gehen
  nach `.<lang>.forced.srt`. `aktualisiere_nfo()` schneidet die Marker aus
  `SRT_MARKER` ab, bevor es den Sprachcode aus dem Dateinamen liest – sonst
  landet `.ger.forced.srt` als `<language>und</language>` in der NFO.
- **Anamorphe Quellen** (SAR ≠ 1:1) lehnt Jellyfin für Direct Play ab
  („anamorphic video is not supported"). `anamorph_argumente()` in pipeline.py
  korrigiert bis 1 % Abweichung mit **`-aspect W:H` allein** – die `pasp`-Box im
  Container hat für ffprobe Vorrang vor der VUI. Über der Toleranz (echtes
  anamorphes Material wie PAL SAR 16:15) wird nicht gepatcht, sonst wäre das
  Bild sichtbar verzerrt; dort hilft nur Skalieren = Neucodierung.
- **Niemals `-bsf:v hevc_metadata` auf Dolby-Vision-Material anwenden.** Der
  Filter serialisiert VPS/SPS/PPS neu (im Test 12 → 6 Parametersätze), danach
  passt die RPU nicht mehr dazu: ffmpeg dekodiert die Datei klaglos, auf dem TV
  zerfällt das Bild in Farbschlieren. Am LG G4 verifiziert. Prüfmethode: NAL-Typen
  im Elementarstrom zählen (Typ 32/33/34 = VPS/SPS/PPS, Typ 62 = RPU) und mit der
  Quelle vergleichen.
- **DTS in MP4 ist eine Sackgasse.** ffmpeg schreibt es nur als `mp4a`+esds
  (OTI 0xA9); `-tag:a dtsc` lehnt der Muxer ab. Hardware-Player verweigern dann
  die **ganze Datei**, auch wenn sie DTS können. Deshalb `dts_audio_argumente()`
  → E-AC3 640k pro betroffener Spur, alle anderen bleiben `copy`.
- Ein MP4→MP4-Remux verliert die DV-Signalisierung, wenn der Muxer nicht
  `-strict unofficial` bekommt (siehe „Filme verkleinern"): Reparaturen immer aus der
  Original-MKV fahren.
- **`injiziere_dvcc_box()` setzt moov am Dateiende voraus** und prüft das seit
  v5.9.1 auch. Sie schreibt moov an seine alte Position und ruft `truncate()` –
  auf einer bereits gefaststarteten MP4 wäre das Video danach weg. Reihenfolge
  ist also immer: muxen ohne `+faststart` → injizieren → `mache_faststart_und_ftyp()`.
- **Dateien niemals mit `unlink()` + `rename()` ersetzen**, immer `os.replace()`.
  Unter Windows schlägt das Rename regelmäßig fehl (Virenscanner/Explorer halten
  die frische Datei kurz offen, `WinError 32`); zwischen beiden Aufrufen existiert
  sonst nur die Temp-Kopie, die der Fehlerpfad dann mitlöscht.
- **`kopiere_mit_fortschritt()` / `verschiebe_sicher()` prüfen auf Quelle == Ziel.**
  `open(ziel, "wb")` trunkiert vor dem Lesen; ohne die Prüfung wäre die Datei
  bei identischen Pfaden weg.

## Unterprogramm: Video-Konverter

Zweites, unabhängiges Fenster (Button „🎬 Video-Konverter" in der Button-Leiste,
`App._konverter_oeffnen()` → `dv_remux/konverter_gui.py`). Es hat **eigene** Queues,
ein eigenes `stopp_event` und einen eigenen Poll-Loop – die `done_queue`-Stats des
Hauptfensters (`remuxed`/`fehler`) und die des Konverters
(`konvertiert`/`fehler`/`uebersprungen`/`gefunden`) dürfen deshalb nicht vermischt werden.

- Logik in `dv_remux/konverter.py`, Worker `verarbeite_videoordner()`
- Phase 1 Scan (`analysiere_video()` via ffprobe: Auflösung, SAR, field_order, fps, Audio),
  Phase 2 Re-Encode aller Nicht-MP4-Dateien. `.mkv` steht bewusst **nicht** in
  `VIDEO_ENDUNGEN` (gehört zum Remux-Teil) und wird als SKIP gemeldet
- Encoder-Wahl: `ermittle_encoder()` prüft AMF **mit echtem 1-Sekunden-Testencode**
  (`-encoders` beweist nur Compile-Zeit-Support) und cached das Ergebnis;
  Fallback-Kette pro Datei: HW mit Subs → HW ohne Subs → `libx264`/`libx265`
- Zielcodec: nur **`h264`** oder **`hevc`** (`CODEC_WERTE` in konverter.py),
  Vorgabe `hevc`. `waehle_ziel_codec()` entscheidet nur noch dann nach Auflösung,
  wenn in der Config ein unbekannter Wert steht (Migration von altem `"auto"`)
- Info-Button (ℹ) im Konverter-Fenster: der Text steht als Zeilenliste in den
  Sprachdateien unter `konvgui.info_1`, `konvgui.info_2` … – `_info_dialog()`
  liest hoch, bis ein Key fehlt. Zeilen mit `# ` am Anfang werden Überschriften.
  **Beide Sprachdateien müssen gleich viele info_-Keys haben** (Konsistenzcheck)
- Ratenkontrolle über Zielbitrate
  (`berechne_bitrate()`, Peak-VBR) statt CQP – bei konstantem Quantizer werden
  verrauschte alte Quellen sonst größer als das Original
- Ausgabe: HEVC + `hvc1` bzw. H.264 High, `yuv420p`, AAC (Copy wenn Quelle schon AAC),
  `-movflags +faststart`, GOP = 2 s (Vorspulen), `yadif` bei interlaced,
  SAR ≠ 1:1 → auf quadratische Pixel skalieren, sonst Auflösung unverändert
- **Lokale Verarbeitung** (Standard an): Original per `verschiebe_sicher()` in
  `<Arbeitsordner>/dv_konverter`, dort konvertieren, MP4 zurück, Original löschen.
  Jeder Fehlerpfad (Encode, Rücktransfer, Abbruch) ruft `zurueck_an_ursprung()`
- **Alle Pfade kommen aus dem Hauptfenster**: das Konverter-Fenster bindet direkt
  an `app.var_root` / `app.var_lokale_kopie_pfad` und liest `old_mkv_pfad` +
  `ffbin` – keine eigenen Pfad-Config-Keys anlegen
- Eigene Config-Keys nur mit Präfix `konv_`; `App._config_dict()` baut auf
  `self.cfg` auf, damit die Keys des jeweils anderen Fensters erhalten bleiben

## Plausibilitätsprüfung nach dem Remux (seit v5.12.0)

**ffmpeg kann eine unvollständige Datei schreiben und trotzdem mit Returncode 0
enden.** Real beobachtet am Harry-Potter-Lauf 30.08.2026: fünf MP4s hatten
Tonspuren, die 13 bis 95 Minuten vor dem Bildende aufhörten, eine hatte nur
17 von 161 Minuten Video – das Log meldete acht Mal „Remux erfolgreich".
Deshalb prüft `pruefe_remux_plausibel()` (pipeline.py) nach jedem Remux die
Längen; aufgerufen wird sie in allen drei Workern direkt vor `erfolg = remux_ok`,
also auch im Profil-7-Zweig.

- Verglichen wird gegen **zwei** Bezugsgrößen: Video der MP4 gegen die
  Containerdauer der Quelle (erkennt abgebrochene Läufe), Ton der MP4 gegen das
  Video **derselben** MP4 (erkennt fehlende Tonspuren, ohne die Quelle zu
  brauchen). Toleranz `DAUER_TOLERANZ_S` = 15 s (fehlender Ton im Abspann ist normal).
- **Untertitel werden bewusst nicht geprüft** – die letzte Zeile eines Films
  liegt regelmäßig Minuten vor dem Abspann, das ist kein Fehler.
- Die Dauern liefert `ermittle_spurdauern()` (mkv_analyse.py) mit einem
  ffprobe-Aufruf aus dem Header. MP4 trägt die Dauer je Spur im moov (Feld
  `duration`); **MKV kennt dieses Feld pro Spur nicht** – dort schreibt
  mkvmerge sie als Stream-Tag `DURATION` (`"01:00:46.586000000"`), Fallback in
  `_dauer_aus_tag()`.
- Ein Treffer ist eine **WARNUNG**, kein Fehler: die MP4 bleibt liegen und wird
  nicht gelöscht. Bei einer kaputten Quelle würde ein erneuter Lauf ohnehin
  wieder dasselbe Ergebnis liefern. Gezählt wird in `stats["auffaellig"]`;
  die GUI färbt den Abschluss-Status dann gelb statt grün.

Verwandte Härtung in `mache_faststart_und_ftyp()`: die mdat-Kopierschleife
brach bei vorzeitigem EOF still ab (`if not chunk: break`), schob die
abgeschnittene Temp-Datei per `os.replace()` über das Original und gab
trotzdem `True` zurück. Jetzt wirft sie stattdessen – der except-Zweig räumt
auf und faststart meldet sauber `False`.

## Sicherungsordner wird nie mitgescannt

`_ist_sicherungsordner()` (worker.py) hält den Backup-Ordner aus dem Scan heraus –
den Standardnamen `SICHERUNGS_ORDNER_NAME` (`"old MKV"`) und, falls gesetzt, den
konfigurierten globalen Sicherungspfad. Ohne das sammelt der nächste Lauf bereits
gesicherte Originale wieder ein und legt das Ergebnis mitten ins Backup.
Geprüft werden nur **Unterordner** des gescannten Roots – wer den Sicherungsordner
absichtlich verarbeiten will, wählt ihn direkt als Root.

## Dolby-Vision-Profile: was womit passiert

Die Fallunterscheidung steht in allen drei Workern direkt nach `ermittle_dv_profil()`
(`ist_p5` / `ist_p7`). Sie sieht ähnlich aus, hat aber **zwei völlig verschiedene
Begründungen** – wer hier etwas ändert, sollte beide kennen:

| Quelle | Basislayer | Behandlung | Sample-Entry + Box |
|---|---|---|---|
| Profil 5 | IPT-PQ-C2, **kein** HDR10 | **keine** Konvertierung, nativ durchgereicht | `dvh1` + `dvcC`, compat_id 0 |
| Profil 7 | BT.2020/PQ, echtes HDR10 | `dovi_tool -m 2 convert --discard` → 8.1 | `hvc1` + `dvvC`, compat_id 1 |
| Profil 8 / 10 | – | nichts | Standardpfad |

**Warum Profil 7 konvertiert werden darf und Profil 5 nicht:** dovi_tool fasst
ausschließlich die RPU an, nie ein Pixel. Bei Profil 5 bliebe der Basislayer damit
IPT-PQ-C2, und ein 8.1-Record würde einen HDR10-Basislayer behaupten, den es nicht
gibt – am LG G4 und in Jellyfin führte genau das zu „Datei kann nicht erkannt
werden" (siehe die Warnung an `konvertiere_dv_p5_zu_p8`, die deshalb tot ist und
nicht reaktiviert werden darf). Bei Profil 7 ist der Basislayer schon HDR10; nach
dem Verwerfen des Enhancement-Layers stimmt der 8.1-Record.

Seine Zwischendateien (Rohstrom mit EL, umgewandelter Strom, Zeitstempel) legt der Profil-7-Weg seit v5.14.3 **neben die Ziel-MP4** (lokaler Arbeitsordner bzw. Filmordner), nicht mehr in den Windows-Temp-Ordner auf C:, und prüft vorher `P7_PLATZ_FAKTOR` × MKV-Größe freien Platz. Beide Rohströme werden gelöscht, sobald sie nicht mehr gebraucht werden.

`konvertiere_dv_p7_zu_p8()` (pipeline.py) baut die MP4 **selbst** zusammen und setzt
die Box – im Profil-7-Zweig also weder `remux_zu_mp4()` noch `nachbearbeite_dv_mp4()`
zusätzlich aufrufen. **Fehlt dovi_tool, wird eine Profil-7-Quelle seit v5.12.1
übersprungen** (`worker.p7_detected_no_tool`) – ein Remux ohne RPU-Konvertierung
ergäbe genau die unbrauchbare „Box 8.1 + RPU 7"-Datei aus dem Abschnitt unten.

**Der Profil-7→8.1-Weg ist am LG G4 verifiziert** (15.12.2026, Stand v5.14.0):
die umgewandelte MP4 läuft dort mit Dolby Vision.

**Bis v5.14.2 fehlte in diesen MP4s die `ctts`-Box** (gefunden 16.12.2026 an
Mission: Impossible 1996). Schritt 3 muxt den **rohen** HEVC-Strom aus
dovi_tool – der hat keine Zeitstempel, ffmpeg meldet „Timestamps are unset"
und setzt pts = dts in Decodier-Reihenfolge. Bei B-Frames stehen die
Anzeigezeiten dann falsch; PC-Player sortieren das still um, der LG G4 bleibt
hängen und startet beim Spulen von vorn. Erkennen: im `stbl` des
Videotracks fehlt `ctts`. **Seit v5.14.3 behoben** (`dv_remux/zeitstempel.py`):
Schritt 1 schreibt im selben Lesedurchgang per `-f framecrc` die PTS jedes
Video-Pakets mit (Decodier-Reihenfolge), Schritt 3b
(`uebernehme_video_zeitstempel()`) schreibt daraus stts, ctts, Edit-List und
Dauern der Videospur im moov neu – solange moov noch am Dateiende liegt, also
vor Schritt 4/5. dovi_tool ändert Bildanzahl und -reihenfolge nicht; passt die
Bildzahl trotzdem nicht exakt, bricht der Schritt ab. Ausnahme: liegt im letzten MKV-Paket die RPU **hinter** dem EOS-NAL (Typ 36), macht ffmpegs Annex-B-Parser daraus ein eigenes Sample ohne Bild (Mission: Impossible 1996: 158 553 statt 158 552). Deshalb entfernt `entferne_eos_am_stromende()` nach Schritt 2 EOS/EOB-NALs hinter dem letzten Bild, wenn danach noch etwas folgt. Im fertigen Film lässt sich so ein Restsample nicht mehr anhängen, weil es hinter Ton-Chunks liegt; `verschmelze_restsamples()` ist nur noch das Netz für den Fall, dass es direkt hinter dem Bild liegt. Vor dem Schreiben wird
das neue moov wieder gelesen und jede Bildzeit mit der Quelle verglichen.
Geprüft und verworfen: `-fflags +genpts` (bleibt pts = dts);
`-r 24000/1001` + `-bsf:v dts2pts` (an 20 s korrekt, über den ganzen Film ab
dem ersten 5-Bild-GOP verrutscht – fast jedes Bild falsch); `dovi_rpu`-BSF
(verweigert Profil 7 schon beim Initialisieren); `-f mkvtimestamp_v2` (gibt
die Zeiten sortiert aus, die Decodier-Reihenfolge fehlt). Betroffen war im
Bestand (Scan 16.12.2026) nur Mission: Impossible 1996 – inzwischen neu gebaut. Achtung beim Scannen: eine fehlende ctts ist nur bei Video **mit** B-Frames ein Fehler; re-encodete Dateien aus „Filme verkleinern" (hevc_amf, `has_b_frames=0`) brauchen keine.

**Zweiter Fehler derselben Herkunft: der Ton lag als Block am Dateiende**
(gefunden 16.12.2026, nachdem der LG an der ersten v5.14.3-Datei keinen Ton
mehr spielte und Spulen weiter nicht ging). Weil der Rohstrom keine
Zeitstempel hat, konnte ffmpeg in Schritt 3 Bild und Ton nicht verzahnen:
ab 0,26 s lag der gesamte Ton hinter 46,7 GB Bild – schon in der Datei vor
v5.14.3. Seit dem Umbau muxt Schritt 3 nur das Bild in eine Zwischen-MP4,
3b schreibt dort die Zeitstempel, 3c mischt Bild-MP4 + Ton aus der MKV zur
Ziel-MP4. Prüfen: Chunk-Offsets (`co64`) von Bild und Ton vergleichen – bei
sauber verzahnten Dateien liegen Ton- und Bild-Chunks derselben Filmzeit
weniger als eine Sekunde auseinander. Am LG G4 verifiziert (16.12.2026): Mission: Impossible 1996 spielt mit Ton, Spulen geht.

Ab FFmpeg 9.0 gibt es für den EL-Auswurf alternativ den Bitstream-Filter
`dovi_split=mode=bl_rpu`. Der ersetzt aber nur Schritt 1+2a, nicht die
RPU-Konvertierung – dovi_tool bleibt nötig.

`tools/dv_profil_scan.py` listet auf, welche Profile in einer Bibliothek vorkommen.
Seit v5.12.1 findet es außerdem Bestands-MP4s mit Box 8.1 + RPU 7 (die kaputten
Dateien aus dem nächsten Abschnitt) – die müssen aus der Original-MKV neu gebaut
werden, an der MP4 gibt es nichts zu reparieren.

### dovi_tool: `--edit-config` hebelt `-m` aus (seit v5.12.1 entschärft)

**Sobald `--edit-config` gesetzt ist, ignoriert dovi_tool 2.3.3 den `-m`-Schalter
der Kommandozeile** – ohne Meldung, mit Returncode 0, auch bei einer leeren
Config `{}`. Der Modus muss deshalb **in die JSON**:
`{"mode": 2, "add_cmv4_default_metadata": true}`.

Gemessen an 4 s aus einer Profil-7-FEL-Quelle, jeweils `-m 2 convert --discard`:

| Aufruf | `dovi_profile` im Ergebnis |
|---|---|
| ohne `--edit-config` | 8 ✔ |
| `--edit-config '{"add_cmv4_default_metadata": true}'` | 7 (FEL) ✘ |
| `--edit-config '{"mode": 2, "add_cmv4_default_metadata": true}'` | 8 ✔ |
| `--edit-config '{}'` | 7 (FEL) ✘ |

Der Enhancement-Layer wird dabei trotzdem verworfen, die Datei wird also
kleiner und alles sieht richtig aus. Zurück bleibt eine MP4, deren dvvC-Box
Profil 8.1 behauptet, während die RPU weiter einen Residual-Layer verlangt, den
es in der Datei nicht mehr gibt. **Der LG G4 öffnet solche Dateien gar nicht.**
So sind am 30.08.2026 vier Mission-Impossible-MP4s entstanden
(Log `logs/dv_remux_RUN_20260830_135626.log`); Profil-8-Quellen im selben Lauf
sind in Ordnung.

Deshalb glaubt `konvertiere_dv_p7_zu_p8()` seit v5.12.1 weder dem Returncode
noch der Dateigröße, sondern liest die RPU des Ergebnisses gegen:
`rpu_ist_einlagig()` in `dv_remux/rpu_analyse.py` sucht die erste RPU-NAL
(Typ 62) im Elementarstrom und prüft den Kopf. Ein Profil-8.1-Strom hat
`disable_residual_flag = 1` und `el_spatial_resampling_filter_flag = 0`, ein
Profil-7-FEL genau andersherum. Passt es nicht, bricht Schritt 2 hart ab.
Die Funktion gibt `None` zurück, wenn sich das nicht ablesen lässt (keine RPU
gefunden) – **`None` heißt „unbekannt", nicht „in Ordnung"** und führt nur zu
einer Warnung.

Prüfen von Hand geht so:
`ffmpeg -t 4 -i x.mp4 -c copy -bsf:v hevc_mp4toannexb -f hevc x.hevc`, dann
`dovi_tool extract-rpu x.hevc -o x.rpu && dovi_tool info -i x.rpu -f 0`.

## Verarbeitungs-Pipeline

Der Worker `verarbeite_sammlung()` läuft in einem eigenen Thread und durchläuft für jeden Unterordner:

1. `movie.nfo` einlesen → HDR-Typ prüfen (`hdrtype = "dolbyvision"`)
2. `.mkv`-Datei im Ordner finden
3. **Remux** via ffmpeg: `ffmpeg -i input.mkv -c copy -tag:v hvc1 -map 0:v -map 0:a:N … -movflags +faststart output.mp4`
   (bei DV-Profil-5-Quellen `-tag:v dvh1` statt `hvc1`, siehe oben). Welche
   Tonspuren gemappt werden, entscheidet `plane_audio_spuren()` – siehe
   „TrueHD-Rettungsfall" unten
4. Optional: **Untertitel** als `.srt` extrahieren (nur Text-Codecs: subrip, ass, ssa, webvtt, mov_text, text, srt)
5. Optional: **Untertitel einbetten** (`embed_subs`) – SRT-Streams als `-c:s mov_text` in die MP4 mappen
6. Optional: **`movie.nfo` aktualisieren** – `original_filename` (.mkv → .mp4) und `<subtitle>`-Einträge in `<streamdetails>` neu schreiben; Backup als `movie.nfo.bak`

HDR-Typ-Prüfung: primär aus `movie.nfo` (`lese_hdrtype_aus_nfo()`), alternativ direkt aus MKV-Metadaten via ffprobe DOVI side-data (`ermittle_hdrtype_aus_mkv()`).

## TrueHD-Rettungsfall (seit v5.13.0)

TrueHD fliegt grundsätzlich aus der MP4 (im MP4-Container experimentell, LG-TV
und Jellyfin spielen es nicht). **Verlöre eine Sprache dadurch ihre letzte
Tonspur**, behält `plane_audio_spuren()` (pipeline.py) genau **eine** TrueHD-Spur
dieser Sprache und gibt ihren Index als `rettungs_indizes` zurück; der Aufrufer
reicht sie an `dts_audio_argumente(..., wandel_indizes=…)` weiter, das sie nach
E-AC3 640k wandelt. ffmpeg kann kein Atmos/JOC encodieren: der Objektton geht
verloren, 7.1 wird auf 5.1 heruntergemischt. E-AC3-Atmos-Quellen sind nicht
betroffen, die werden weiter 1:1 kopiert.

- Gilt für den normalen Remux **und** beide DV-Konvertierungspfade – die
  Entscheidung liegt deshalb zentral in `plane_audio_spuren()`, nicht in den
  einzelnen Pfaden.
- `remux_zu_mp4()` plant das Audio-Mapping vorab, statt den ersten
  ffmpeg-Lauf an TrueHD scheitern zu lassen. Der alte Retry bleibt als Netz
  für Läufe ohne ffprobe.
- Die Sprache kommt aus `ermittle_audio_streams()` (Feld `sprache`); Spuren
  ohne Sprach-Tag zählen gemeinsam als `und`.

## Threading-Modell

**Alle drei Remux-Worker laufen durch `_worker_rahmen()`** (worker.py). Der Rahmen
legt `log_zeilen`/`stats`/`log()` an, ruft die `_..._impl()`-Funktion und garantiert
im `finally` genau **ein** `done_q`-Signal – auch bei unerwarteter Exception. Ohne das
stirbt der Thread stumm und die GUI wartet ewig (Start-Button bleibt deaktiviert).
Deshalb: in den Impl-Funktionen **niemals** selbst `done_q.put()` aufrufen oder
`schreibe_log_datei()` starten; ein einfaches `return` genügt. Der Konverter macht
dasselbe mit einem eigenen `try/except/finally` in `verarbeite_videoordner()`.

4 Queues für die GUI-Kommunikation:
- `log_queue` – farbige Log-Einträge (`"OK"`, `"ERR"`, `"SIM"`, `"SKIP"`, `"PROG"`, `"HEAD"`, `"INFO"`, `"WARN"`, `"FOLDER"`)
- `task_queue` – aktueller Film/Schritt/Sub-Fortschritt (`{"film": ..., "schritt": ..., "sub_prog": ...}`)
- `fort_queue` – Gesamt-Fortschritt 0–100
- `done_queue` – Ergebnis-Stats + Log-Pfad am Ende

Die GUI polt alle Queues via `self.after()` (`_poll()`-Methode) – kein direkter GUI-Zugriff aus dem Worker-Thread.

## Simulationsmodus

Simulation ist **kein** Config-Key, sondern ein Parameter der Start-Buttons
(`App._starten(simulation=True)`).

- ffmpeg wird nicht aufgerufen. **ffprobe schon** – die HDR-Erkennung läuft auch
  hier, deshalb prüft `_starten()` die Existenz von ffprobe auch in der Simulation.
  Fehlt sie, gilt jeder Film als "kein Dolby Vision" und der Lauf meldet 0 Treffer
- Es wird **keine** Datei und **kein** Ordner geschrieben (auch der Arbeitsordner
  wird nicht angelegt)
- Untertitel-Streams werden aus der NFO gelesen (`simuliere_streams_aus_nfo()`)
- Alle Aktionen werden als `[SIM]`-Einträge geloggt
- Log-Dateien bekommen das Suffix `_SIM_`

## Konfiguration

`config/dv_remux_config.json` (Pfad aus `konstanten.CONFIG_DATEI`) – wird beim Start
geladen und beim Schließen gespeichert. `config_speichern()` schreibt **atomar**
(Temp-Datei + `os.replace()`); eine beschädigte Datei wird beim Laden nach `.bak`
umbenannt statt still verworfen.

```json
{
  "ffbin":      "C:/ffmpeg/bin",   // Ordner mit ffmpeg.exe + ffprobe.exe
  "root":       "Y:/Shared Movies",// Root-Verzeichnis
  "behalten":   true,              // Original-MKV nach Remux sichern
  "subs":       false,             // Untertitel als externe .srt extrahieren
  "nfo":        true,              // movie.nfo aktualisieren
  "modus":      "filme",           // "filme" | "serien" | "ordner"
  "embed_subs": false,             // Untertitel in MP4 einbetten
  "sprache":    "de"               // "de" | "en"
}
```
Vollständiges Beispiel inkl. der `konv_*`-Keys: `dv_remux_config.example.json`.

## Ordner-Struktur (erwartet)

```
Root/
  Film A (2023)/
    Film A.mkv
    movie.nfo          ← muss <hdrtype>dolbyvision</hdrtype> enthalten
  Film B (2024)/
    Film B.mkv
    movie.nfo
```

## NFO-Aktualisierung

`aktualisiere_nfo()` verwendet `xml.etree.ElementTree` und schreibt das XML manuell zurück, um die `<?xml ...>`-Deklaration und tinyMediaManager-Kommentare (`<!-- ... -->`) zu erhalten. `ET.indent()` wird genutzt (Python 3.9+), mit Fallback für ältere Versionen.

## Rollback / Undo

Jeder Worker baut eine `undo_log`-Liste auf (Einträge mit `{"typ": "mp4"|"srt"|"nfo", "pfad": ...}`). `rollback_session()` wird **nur bei gesetztem `stopp_event`** aufgerufen (Benutzer-Abbruch), nicht bei einem Fehler in einer einzelnen Datei – dort räumt der jeweilige `finally`-Block auf und schiebt die Original-MKV aus dem Arbeitsordner an ihren Ursprungsort zurück.

Deshalb wartet `App._schliessen()` per `_warte_auf_ende()` auf das Ende des Threads, statt sofort `destroy()` zu rufen: die Worker sind `daemon=True` und würden sonst mitten im Rollback hart abgebrochen.

## GUI-Architektur

Klasse `App(tk.Tk)` mit Dark-Theme (GitHub-Farbschema: `#0d1117` BG, `#58a6ff` Accent). Stile via `ttk.Style` mit dem `"clam"`-Theme als Basis.

Kernmethoden: `_starten()` startet den Worker-Thread, `_poll()` liest alle Queues via `self.after()`, `_modus_update()` schaltet zwischen Filme/Serien-UI um.
