"""Video-Zeitstempel aus der Quell-MKV in eine fertige MP4 übernehmen.

WARUM es das gibt: Der Profil-7-Weg (konvertiere_dv_p7_zu_p8) muxt einen
ROHEN HEVC-Strom aus dovi_tool. Der kennt keine Zeitstempel; ffmpeg setzt dann
pts = dts in Decodier-Reihenfolge und schreibt keine ctts-Box. Bei B-Frames
stehen die Anzeigezeiten damit falsch: PC-Player sortieren das still um, der
LG G4 bleibt hängen und startet beim Spulen von vorn (Mission: Impossible
1996, Dez 2026).

Geprüft und verworfen: "-fflags +genpts" (bleibt pts = dts) und der
Bitstream-Filter dts2pts (an 20 s korrekt, über den ganzen Film ab dem
ersten kurzen GOP verrutscht – fast jedes Bild falsch).

Der Weg hier: dovi_tool ändert nur die RPU, Bildanzahl und -reihenfolge
bleiben exakt wie in der MKV. Schritt 1 schreibt deshalb neben dem
HEVC-Strom per "-f framecrc" die Zeitstempel jedes Video-Pakets mit
(Decodier-Reihenfolge, eine Zeile pro Paket). Nach dem Muxen werden daraus
stts, ctts, Edit-List und Dauer der Videospur im moov neu geschrieben.
Passt die Bildzahl nicht exakt, wird abgebrochen statt geraten.

Voraussetzung wie bei injiziere_dvcc_box(): moov liegt am Dateiende (vor
dem faststart). Die Chunk-Offsets (stco/co64) zeigen in mdat und bleiben
unverändert, weil sich nur moov am Ende ändert.
"""

import struct
from pathlib import Path

# Diese Boxen werden zerlegt, alle anderen bleiben unverändert als Bytes.
_CONTAINER = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}

# Zeitbasis der neu geschriebenen Videospur. Die MKV liefert Millisekunden;
# 16000 ist ein Vielfaches von 1000 (also verlustfrei) und dieselbe Zeitbasis,
# die ffmpeg beim direkten MKV->MP4-Remux wählt.
VIDEO_TIMESCALE = 16000


# ─── Zeitstempel aus der framecrc-Datei ──────────────────────────────────────

def lese_framecrc_pts(pfad: Path) -> tuple:
    """
    Liest eine von "ffmpeg ... -map 0:v:0 -c:v copy -f framecrc" erzeugte
    Datei. Rückgabe: (pts_liste, (tb_zaehler, tb_nenner)) in Paket-
    (= Decodier-)Reihenfolge. Wirft ValueError, wenn die Datei unbrauchbar ist.
    """
    pts = []
    tb = None
    with open(pfad, "r", encoding="utf-8", errors="replace") as f:
        for zeile in f:
            if zeile.startswith("#tb 0:"):
                z, n = zeile.split(":", 1)[1].strip().split("/")
                tb = (int(z), int(n))
                continue
            if not zeile.strip() or zeile.startswith("#"):
                continue
            teile = [t.strip() for t in zeile.split(",")]
            if teile[0] != "0":
                continue
            # Spalten: stream, dts, pts, duration, size, crc[, flags]
            if teile[2] in ("", "N/A"):
                raise ValueError("Paket ohne PTS in der Quelle")
            pts.append(int(teile[2]))
    if not pts or not tb or tb[0] <= 0 or tb[1] <= 0:
        raise ValueError("keine Video-Zeitstempel gefunden")
    return pts, tb


# ─── Box-Baum lesen / schreiben ──────────────────────────────────────────────

class _Box:
    __slots__ = ("typ", "kinder", "daten")

    def __init__(self, typ, kinder=None, daten=b""):
        self.typ = typ
        self.kinder = kinder      # Liste bei Containern, sonst None
        self.daten = daten        # Nutzdaten ohne Kopf (nur Blätter)

    def kind(self, typ):
        for k in self.kinder or ():
            if k.typ == typ:
                return k
        return None

    def bytes(self) -> bytes:
        inhalt = (b"".join(k.bytes() for k in self.kinder)
                  if self.kinder is not None else self.daten)
        groesse = 8 + len(inhalt)
        if groesse > 0xFFFFFFFF:
            return (struct.pack(">I4sQ", 1, self.typ, groesse + 8) + inhalt)
        return struct.pack(">I4s", groesse, self.typ) + inhalt


def _zerlege(daten: bytes, start: int, ende: int) -> list:
    boxen = []
    pos = start
    while pos + 8 <= ende:
        groesse, typ = struct.unpack_from(">I4s", daten, pos)
        kopf = 8
        if groesse == 1:
            groesse = struct.unpack_from(">Q", daten, pos + 8)[0]
            kopf = 16
        elif groesse == 0:
            groesse = ende - pos
        if groesse < kopf or pos + groesse > ende:
            raise ValueError(f"defekte Box {typ!r} bei {pos}")
        if typ in _CONTAINER:
            boxen.append(_Box(typ, _zerlege(daten, pos + kopf, pos + groesse)))
        else:
            boxen.append(_Box(typ, daten=daten[pos + kopf:pos + groesse]))
        pos += groesse
    return boxen


def _finde_top_level_moov(f, datei_sz: int) -> tuple:
    pos = 0
    moov = None
    while pos < datei_sz:
        f.seek(pos)
        kopf = f.read(16)
        if len(kopf) < 8:
            break
        groesse, typ = struct.unpack(">I4s", kopf[:8])
        if groesse == 1:
            groesse = struct.unpack(">Q", kopf[8:16])[0]
        elif groesse == 0:
            groesse = datei_sz - pos
        if groesse < 8:
            break
        if typ == b"moov":
            moov = (pos, groesse)
        pos += groesse
    return moov


# ─── Tabellen berechnen ──────────────────────────────────────────────────────

def _lauflaenge(werte: list) -> list:
    """[(anzahl, wert), ...] – Lauflängenkodierung wie in stts/ctts."""
    runs = []
    for w in werte:
        if runs and runs[-1][1] == w:
            runs[-1][0] += 1
        else:
            runs.append([1, w])
    return runs


def berechne_tabellen(pts_quelle: list, tb: tuple,
                      timescale: int = VIDEO_TIMESCALE) -> dict:
    """
    Aus den Quell-PTS (Decodier-Reihenfolge) die MP4-Zeiten berechnen.

    Vorgehen wie ffmpeg beim Remux: DTS = die sortierten PTS, so weit nach
    vorn geschoben, dass kein Bild vor seiner Decodierung angezeigt wird.
    Diesen Vorlauf ("shift") schneidet die Edit-List wieder ab, damit das
    erste angezeigte Bild bei 0 beginnt.
    """
    tb_z, tb_n = tb
    # Quell-Ticks -> Video-Timescale; muss ganzzahlig aufgehen
    faktor_z = timescale * tb_z
    if faktor_z % tb_n:
        raise ValueError(f"Zeitbasis {tb_z}/{tb_n} passt nicht in {timescale}")
    faktor = faktor_z // tb_n

    basis = min(pts_quelle)
    pts = [(p - basis) * faktor for p in pts_quelle]
    sortiert = sorted(pts)
    if any(b <= a for a, b in zip(sortiert, sortiert[1:])):
        raise ValueError("doppelte Zeitstempel in der Quelle")

    shift = max(s - p for s, p in zip(sortiert, pts))
    shift = max(shift, 0)
    dts = sortiert                       # dts[i] = sortiert[i], ab 0
    ctts = [p + shift - d for p, d in zip(pts, dts)]
    if min(ctts) < 0:
        raise ValueError("negative Kompositionsversätze")

    dauern = [b - a for a, b in zip(dts, dts[1:])]
    # Letztes Bild: so lang wie das häufigste Bild (bei 23,976 fps 41/42 ms)
    letzte = max(set(dauern), key=dauern.count) if dauern else timescale // 24
    dauern.append(letzte)

    media_dauer = dts[-1] + letzte
    return {
        "timescale": timescale,
        "stts": _lauflaenge(dauern),
        "ctts": _lauflaenge(ctts),
        "shift": shift,
        "media_dauer": media_dauer,
        # angezeigte Spanne: vom ersten bis hinter das letzte angezeigte Bild
        "praesentation": max(pts) + letzte,
        "start_versatz_quelle": basis,   # in Quell-Ticks
        "anzahl": len(pts),
    }


# ─── Boxen bauen ─────────────────────────────────────────────────────────────

def _stts_box(runs) -> _Box:
    daten = struct.pack(">II", 0, len(runs)) + b"".join(
        struct.pack(">II", n, d) for n, d in runs)
    return _Box(b"stts", daten=daten)


def _ctts_box(runs) -> _Box:
    daten = struct.pack(">II", 0, len(runs)) + b"".join(
        struct.pack(">II", n, o) for n, o in runs)
    return _Box(b"ctts", daten=daten)


def _elst_box(segmente) -> _Box:
    """segmente: [(dauer_in_movie_timescale, media_time), ...] – Version 1."""
    daten = struct.pack(">II", 0x01000000, len(segmente))
    for dauer, media_time in segmente:
        daten += struct.pack(">Qqhh", dauer, media_time, 1, 0)
    return _Box(b"elst", daten=daten)


def _sample_anzahl(stbl: _Box) -> int:
    stsz = stbl.kind(b"stsz")
    if stsz is None:
        raise ValueError("stsz fehlt")
    return struct.unpack_from(">I", stsz.daten, 8)[0]


def _ist_videospur(trak: _Box) -> bool:
    mdia = trak.kind(b"mdia")
    hdlr = mdia.kind(b"hdlr") if mdia else None
    return bool(hdlr and hdlr.daten[8:12] == b"vide")


def _lese_timescale_dauer(daten: bytes, ts_off_v0: int, ts_off_v1: int):
    if daten[0] == 1:
        ts, dauer = struct.unpack_from(">IQ", daten, ts_off_v1)
    else:
        ts, dauer = struct.unpack_from(">II", daten, ts_off_v0)
    return ts, dauer


def _setze_mdhd(mdhd: _Box, timescale: int, dauer: int) -> None:
    d = bytearray(mdhd.daten)
    if d[0] == 1:
        struct.pack_into(">IQ", d, 20, timescale, dauer)
    elif dauer <= 0xFFFFFFFF:
        struct.pack_into(">II", d, 12, timescale, dauer)
    else:
        # Version 0 fasst die Dauer nicht -> auf Version 1 umbauen
        erstellt, geaendert = struct.unpack_from(">II", d, 4)
        rest = bytes(d[20:])                    # language + pre_defined
        d = bytearray(struct.pack(">I", 0x01000000)
                      + struct.pack(">QQIQ", erstellt, geaendert,
                                    timescale, dauer) + rest)
    mdhd.daten = bytes(d)


def _setze_tkhd_dauer(tkhd: _Box, dauer: int) -> None:
    d = bytearray(tkhd.daten)
    if d[0] == 1:
        struct.pack_into(">Q", d, 28, dauer)
    elif dauer <= 0xFFFFFFFF:
        struct.pack_into(">I", d, 20, dauer)
    else:
        raise ValueError("tkhd-Dauer passt nicht in Version 0")
    tkhd.daten = bytes(d)


# ─── Überzählige Samples am Stromende ───────────────────────────────────────
#
# Manche Quellen haben im LETZTEN Paket hinter dem End-of-Sequence-NAL (Typ 36)
# noch die RPU (Typ 62) des letzten Bildes. Im rohen Annex-B-Strom beendet
# EOS die Access Unit; ffmpegs HEVC-Parser macht aus der RPU dahinter ein
# eigenes "Bild" ohne Bilddaten ("missing picture in access unit"). Die MP4
# hat dann ein Sample mehr als die MKV (Mission: Impossible 1996: 158 553
# statt 158 552). Solche Restpakete werden hier wieder an das letzte echte
# Bild angehängt – genau so lag es in der MKV.

MAX_UEBERZAEHLIG = 3


def entferne_eos_am_stromende(hevc_pfad: Path, ende_lesen: int = 1 << 20) -> int:
    """
    Entfernt End-of-Sequence/-Bitstream-NALs (Typ 36/37) hinter dem letzten
    Bild eines rohen HEVC-Stroms, wenn danach noch NALs folgen (typisch: die
    RPU des letzten Bildes). Ohne EOS bleibt die RPU beim letzten Bild, und
    die MP4 bekommt kein überzähliges Sample ohne Bild. Nur das Dateiende
    wird umgeschrieben. Rückgabe: Anzahl entfernter NALs.

    Im fertigen Film liegt das Restsample in einem eigenen Chunk hinter Ton-
    Chunks und lässt sich dort nicht mehr ans letzte Bild hängen – deshalb
    wird es hier schon vor dem Muxen verhindert.
    """
    with open(hevc_pfad, "r+b") as f:
        groesse = f.seek(0, 2)
        start = max(0, groesse - ende_lesen)
        f.seek(start)
        rest = f.read()

        # Startcodes finden (00 00 01, ggf. mit führender 00)
        nals = []
        i = rest.find(b"\x00\x00\x01")
        while i != -1:
            beginn = i - 1 if i > 0 and rest[i - 1] == 0 else i
            if i + 3 < len(rest):
                nals.append((beginn, (rest[i + 3] >> 1) & 0x3F))
            i = rest.find(b"\x00\x00\x01", i + 3)
        if not nals:
            return 0
        letzter_vcl = max((k for k, (_, typ) in enumerate(nals) if typ < 32),
                          default=None)
        if letzter_vcl is None:
            return 0
        weg = [k for k in range(letzter_vcl + 1, len(nals))
               if nals[k][1] in (36, 37)]
        # Nur sinnvoll, wenn hinter dem EOS noch etwas kommt
        if not weg or weg[-1] == len(nals) - 1:
            return 0

        neu = bytearray()
        pos = 0
        for k in weg:
            neu += rest[pos:nals[k][0]]
            pos = nals[k + 1][0] if k + 1 < len(nals) else len(rest)
        neu += rest[pos:]
        f.seek(start)
        f.write(neu)
        f.truncate(start + len(neu))
        return len(weg)


def _tabelle(box: _Box, fmt: str) -> list:
    n = struct.unpack_from(">I", box.daten, 4)[0]
    groesse = struct.calcsize(fmt)
    return [struct.unpack_from(fmt, box.daten, 8 + groesse * i)
            for i in range(n)]


def _nal_laengen_groesse(stbl: _Box) -> int:
    """lengthSizeMinusOne + 1 aus dem hvcC des Sample-Entrys (meist 4)."""
    stsd = stbl.kind(b"stsd").daten
    pos = stsd.find(b"hvcC")
    if pos < 4:
        raise ValueError("hvcC nicht gefunden")
    # hvcC-Nutzdaten beginnen hinter dem Typ; Byte 21 trägt lengthSizeMinusOne
    return (stsd[pos + 4 + 21] & 0x03) + 1


def _nur_nicht_vcl(daten: bytes, laengen_groesse: int) -> bool:
    """True, wenn das Sample ausschließlich Nicht-Bild-NALs (Typ ≥ 32) hat."""
    pos = 0
    gefunden = False
    while pos + laengen_groesse <= len(daten):
        n = int.from_bytes(daten[pos:pos + laengen_groesse], "big")
        pos += laengen_groesse
        if n < 2 or pos + n > len(daten):
            return False
        if (daten[pos] >> 1) & 0x3F < 32:
            return False
        gefunden = True
        pos += n
    return gefunden and pos == len(daten)


def verschmelze_restsamples(stbl: _Box, ueberzaehlig: int, f) -> None:
    """
    Hängt die letzten `ueberzaehlig` Samples an das Sample davor an. Nur
    erlaubt, wenn sie direkt dahinter in der Datei liegen und keine Bilddaten
    enthalten – sonst ValueError (dann stimmt wirklich etwas nicht).
    """
    stsz = stbl.kind(b"stsz")
    einheitlich, anzahl = struct.unpack_from(">II", stsz.daten, 4)
    if einheitlich:
        raise ValueError("stsz mit fester Samplegröße wird nicht unterstützt")
    groessen = list(struct.unpack_from(f">{anzahl}I", stsz.daten, 12))

    co_box = stbl.kind(b"co64") or stbl.kind(b"stco")
    co_fmt = ">Q" if co_box.typ == b"co64" else ">I"
    chunk_offs = [o for (o,) in _tabelle(co_box, co_fmt)]

    # stsc auf "Samples je Chunk" ausrollen
    stsc = _tabelle(stbl.kind(b"stsc"), ">III")
    je_chunk = []
    for i, (erster, n, sd) in enumerate(stsc):
        bis = stsc[i + 1][0] if i + 1 < len(stsc) else len(chunk_offs) + 1
        je_chunk += [(n, sd)] * (bis - erster)
    if len(je_chunk) != len(chunk_offs) or sum(n for n, _ in je_chunk) != anzahl:
        raise ValueError("stsc passt nicht zu stco/stsz")

    # Dateiposition jedes der letzten Samples bestimmen
    letzte = ueberzaehlig + 1
    lage = []                     # (chunk_index, offset) der letzten Samples
    s = anzahl
    for c in range(len(chunk_offs) - 1, -1, -1):
        n = je_chunk[c][0]
        erstes = s - n
        off = chunk_offs[c] + sum(groessen[erstes:erstes + n])
        for k in range(s - 1, erstes - 1, -1):
            off -= groessen[k]
            lage.insert(0, (c, off))
            if len(lage) == letzte:
                break
        s = erstes
        if len(lage) == letzte:
            break

    laengen_groesse = _nal_laengen_groesse(stbl)
    basis_idx = anzahl - letzte
    ende = lage[0][1] + groessen[basis_idx]
    for j in range(1, letzte):
        idx = basis_idx + j
        off = lage[j][1]
        if off != ende:
            raise ValueError("Restsample liegt nicht direkt hinter dem Bild")
        f.seek(off)
        if not _nur_nicht_vcl(f.read(groessen[idx]), laengen_groesse):
            raise ValueError("überzähliges Sample enthält Bilddaten")
        ende += groessen[idx]

    # stss: ein Restsample darf kein Keyframe sein
    stss = stbl.kind(b"stss")
    if stss and any(nr > basis_idx + 1 for (nr,) in _tabelle(stss, ">I")):
        raise ValueError("überzähliges Sample ist als Keyframe markiert")

    # Größen verschmelzen
    groessen[basis_idx] = ende - lage[0][1]
    del groessen[basis_idx + 1:]
    stsz.daten = (stsz.daten[:4]
                  + struct.pack(">II", 0, len(groessen))
                  + struct.pack(f">{len(groessen)}I", *groessen))

    # Chunks anpassen: Restsamples aus ihren Chunks nehmen, leere Chunks weg
    for c, _ in lage[1:]:
        n, sd = je_chunk[c]
        je_chunk[c] = (n - 1, sd)
    while je_chunk and je_chunk[-1][0] == 0:
        je_chunk.pop()
        chunk_offs.pop()
    if any(n == 0 for n, _ in je_chunk):
        raise ValueError("leerer Chunk mitten in der Spur")

    neue_stsc = []
    for i, (n, sd) in enumerate(je_chunk):
        if not neue_stsc or neue_stsc[-1][1:] != (n, sd):
            neue_stsc.append((i + 1, n, sd))
    stbl.kind(b"stsc").daten = (
        stbl.kind(b"stsc").daten[:4] + struct.pack(">I", len(neue_stsc))
        + b"".join(struct.pack(">III", *e) for e in neue_stsc))
    co_box.daten = (co_box.daten[:4] + struct.pack(">I", len(chunk_offs))
                    + b"".join(struct.pack(co_fmt, o) for o in chunk_offs))


# ─── Hauptfunktion ───────────────────────────────────────────────────────────

def uebernehme_video_zeitstempel(mp4_pfad: Path, pts_quelle: list,
                                 tb: tuple, quelle_start: int = None) -> str:
    """
    Schreibt stts/ctts/elst/Dauer der Videospur von mp4_pfad aus den
    Quell-PTS neu. quelle_start: Startzeit der Quelle in Quell-Ticks (die
    kleinste Startzeit aller Spuren); liegt das erste Videobild später, wird
    eine leere Edit davorgesetzt, damit Bild und Ton synchron bleiben.

    Rückgabe: "" bei Erfolg, sonst eine Fehlerbeschreibung. Die Datei wird
    nur angefasst, wenn alle Prüfungen vorher bestanden sind.
    """
    try:
        tab = berechne_tabellen(pts_quelle, tb)

        with open(mp4_pfad, "rb") as f:
            datei_sz = f.seek(0, 2)
            gefunden = _finde_top_level_moov(f, datei_sz)
            if not gefunden:
                return "kein moov gefunden"
            moov_off, moov_sz = gefunden
            if moov_off + moov_sz != datei_sz:
                return "moov liegt nicht am Dateiende"
            f.seek(moov_off)
            roh = f.read(moov_sz)

        moov = _zerlege(roh, 0, len(roh))[0]
        if moov.typ != b"moov":
            return "moov nicht lesbar"

        videospuren = [k for k in moov.kinder
                       if k.typ == b"trak" and _ist_videospur(k)]
        if len(videospuren) != 1:
            return f"{len(videospuren)} Videospuren statt genau einer"
        trak = videospuren[0]
        mdia = trak.kind(b"mdia")
        stbl = mdia.kind(b"minf").kind(b"stbl")

        anzahl_mp4 = _sample_anzahl(stbl)
        zuviel = anzahl_mp4 - tab["anzahl"]
        if 0 < zuviel <= MAX_UEBERZAEHLIG:
            with open(mp4_pfad, "rb") as f:
                verschmelze_restsamples(stbl, zuviel, f)
            anzahl_mp4 = _sample_anzahl(stbl)
        if anzahl_mp4 != tab["anzahl"]:
            return (f"Bildzahl passt nicht: MP4 {anzahl_mp4}, "
                    f"Quelle {tab['anzahl']}")

        mvhd = moov.kind(b"mvhd")
        movie_ts, movie_dauer = _lese_timescale_dauer(mvhd.daten, 12, 20)

        # stts ersetzen, ctts neu einfügen (direkt hinter stts)
        neue = []
        for k in stbl.kinder:
            if k.typ == b"ctts":
                continue
            if k.typ == b"stts":
                neue.append(_stts_box(tab["stts"]))
                neue.append(_ctts_box(tab["ctts"]))
            else:
                neue.append(k)
        stbl.kinder = neue

        _setze_mdhd(mdia.kind(b"mdhd"), tab["timescale"], tab["media_dauer"])

        # Edit-List: optional leerer Vorlauf, dann ab "shift" abspielen
        segmente = []
        vorlauf = 0
        if quelle_start is not None:
            versatz = tab["start_versatz_quelle"] - quelle_start
            if versatz > 0:
                vorlauf = versatz * movie_ts * tb[0] // tb[1]
                segmente.append((vorlauf, -1))
        anzeige = tab["praesentation"] * movie_ts // tab["timescale"]
        segmente.append((anzeige, tab["shift"]))
        trak.kinder = [k for k in trak.kinder if k.typ != b"edts"]
        edts = _Box(b"edts", [_elst_box(segmente)])
        # edts gehört hinter tkhd
        pos = next(i for i, k in enumerate(trak.kinder) if k.typ == b"tkhd")
        trak.kinder.insert(pos + 1, edts)

        spur_dauer = vorlauf + anzeige
        _setze_tkhd_dauer(trak.kind(b"tkhd"), spur_dauer)
        if spur_dauer > movie_dauer:
            d = bytearray(mvhd.daten)
            if d[0] == 1:
                struct.pack_into(">Q", d, 24, spur_dauer)
            else:
                struct.pack_into(">I", d, 16, min(spur_dauer, 0xFFFFFFFF))
            mvhd.daten = bytes(d)

        neu = moov.bytes()

        # Gegenprobe VOR dem Schreiben: neu erzeugtes moov wieder lesen und
        # die Anzeigezeit jedes Bildes mit der Quelle vergleichen.
        fehler = pruefe_moov_gegen_quelle(neu, pts_quelle, tb)
        if fehler:
            return "Gegenprobe: " + fehler

        with open(mp4_pfad, "r+b") as f:
            f.seek(moov_off)
            f.write(neu)
            f.truncate(moov_off + len(neu))
        return ""
    except Exception as e:                       # noqa: BLE001
        return f"{type(e).__name__}: {e}"


def video_anzeigezeiten(moov_bytes: bytes) -> tuple:
    """
    Liest aus einem moov die Anzeigezeit jedes Video-Samples (in Sample-
    Reihenfolge, Einheit: Media-Timescale, ohne Edit-List) und die Timescale.
    """
    moov = _zerlege(moov_bytes, 0, len(moov_bytes))[0]
    trak = next(k for k in moov.kinder
                if k.typ == b"trak" and _ist_videospur(k))
    mdia = trak.kind(b"mdia")
    ts, _ = _lese_timescale_dauer(mdia.kind(b"mdhd").daten, 12, 20)
    stbl = mdia.kind(b"minf").kind(b"stbl")

    def runs(box):
        n = struct.unpack_from(">I", box.daten, 4)[0]
        return [struct.unpack_from(">Ii", box.daten, 8 + 8 * i)
                for i in range(n)]

    dts = []
    t = 0
    for n, d in runs(stbl.kind(b"stts")):
        for _ in range(n):
            dts.append(t)
            t += d
    ctts_box = stbl.kind(b"ctts")
    offs = []
    if ctts_box:
        for n, o in runs(ctts_box):
            offs.extend([o] * n)
    else:
        offs = [0] * len(dts)
    return [d + o for d, o in zip(dts, offs)], ts


def pruefe_moov_gegen_quelle(moov_bytes: bytes, pts_quelle: list,
                             tb: tuple) -> str:
    """"" wenn jedes Bild exakt dieselbe (relative) Anzeigezeit wie in der
    Quelle hat, sonst eine Beschreibung der ersten Abweichung."""
    anzeige, ts = video_anzeigezeiten(moov_bytes)
    if len(anzeige) != len(pts_quelle):
        return f"Bildzahl {len(anzeige)} statt {len(pts_quelle)}"
    basis_q = min(pts_quelle)
    basis_m = min(anzeige)
    for i, (m, q) in enumerate(zip(anzeige, pts_quelle)):
        # beides in Quell-Ticks vergleichen, ganzzahlig
        if (m - basis_m) * tb[1] != (q - basis_q) * tb[0] * ts:
            return f"Bild {i}: MP4 {m - basis_m}/{ts}, Quelle {q - basis_q}"
    return ""
