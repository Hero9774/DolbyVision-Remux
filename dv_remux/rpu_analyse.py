"""RPU eines Dolby-Vision-HEVC-Elementarstroms lesen (NAL-Typ 62).

Gebraucht wird das nach der Profil-7→8.1-Konvertierung: dovi_tool meldet auch
dann Erfolg (Returncode 0, kleinere Ausgabedatei), wenn es die RPU gar nicht
umgeschrieben hat – etwa weil eine Editor-Config den -m-Schalter aushebelt.
Ob wirklich Single-Layer herauskam, steht nur im RPU-Kopf selbst.

Belegt am 31.08.2026 an vier Mission-Impossible-Dateien: der Container meldete
Profil 8.1, die RPU war weiter Profil 7 FEL – der LG G4 startete sie gar nicht.

Die Feldreihenfolge stammt aus der Dolby-Vision-Spec (rpu_data_header) und ist
an echtem Material gegen "dovi_tool info" gegengeprüft.
"""

from pathlib import Path

# So weit wird höchstens in die Datei geschaut, um die erste RPU zu finden.
# Jedes Bild trägt eine eigene RPU, die erste liegt weit innerhalb davon.
RPU_SUCHFENSTER = 32 * 1024 * 1024

RPU_NAL_TYP    = 62     # UNSPEC62 – hier steckt die Dolby-Vision-RPU
RPU_NAL_PREFIX = 25     # 0x19, erstes Byte jeder RPU-Nutzlast

STARTCODE = b"\x00\x00\x01"


class _BitLeser:
    """Liest einzelne Bits aus einem Bytes-Objekt, höchstwertiges Bit zuerst."""

    def __init__(self, daten: bytes):
        self.daten = daten
        self.pos   = 0

    def u(self, anzahl: int) -> int:
        """Liest `anzahl` Bits als vorzeichenlose Zahl."""
        wert = 0
        for _ in range(anzahl):
            byte = self.daten[self.pos >> 3]
            wert = (wert << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return wert

    def ue(self) -> int:
        """Liest eine Exp-Golomb-Zahl ue(v), wie in HEVC/H.264."""
        nullen = 0
        while self.u(1) == 0:
            nullen += 1
            if nullen > 32:
                raise ValueError("ue(v): zu viele fuehrende Nullen")
        return (1 << nullen) - 1 + (self.u(nullen) if nullen else 0)


def _ohne_emulation_prevention(nutzlast: bytes) -> bytes:
    """Entfernt die 0x03-Bytes, die im NAL-Strom Startcode-Muster verhindern."""
    raus   = bytearray()
    i      = 0
    laenge = len(nutzlast)
    while i < laenge:
        if (i + 2 < laenge and nutzlast[i] == 0
                and nutzlast[i + 1] == 0 and nutzlast[i + 2] == 3):
            raus += nutzlast[i:i + 2]
            i += 3
        else:
            raus.append(nutzlast[i])
            i += 1
    return bytes(raus)


def _erste_rpu_nutzlast(hevc_pfad: Path, fenster: int = RPU_SUCHFENSTER):
    """Sucht die erste RPU-NAL im Annex-B-Strom und gibt ihre Nutzlast zurück."""
    try:
        with open(hevc_pfad, "rb") as datei:
            daten = datei.read(fenster)
    except OSError:
        return None

    pos = daten.find(STARTCODE)
    while pos >= 0:
        anfang    = pos + 3                       # direkt hinter dem Startcode
        naechster = daten.find(STARTCODE, anfang)
        if naechster >= 0:
            ende = naechster
            # Ein Vierbyte-Startcode (00 00 00 01) bringt eine Null zu viel mit.
            while ende > anfang and daten[ende - 1] == 0:
                ende -= 1
        else:
            ende = len(daten)
        # Der NAL-Kopf ist zwei Byte, der Typ steckt in Bit 1..6 des ersten.
        if ende - anfang > 2 and ((daten[anfang] >> 1) & 0x3F) == RPU_NAL_TYP:
            return _ohne_emulation_prevention(daten[anfang + 2:ende])
        if naechster < 0:
            return None
        pos = naechster
    return None


def lies_rpu_kopf(hevc_pfad) -> "dict | None":
    """Liest den Kopf der ersten RPU. None, wenn keine lesbare RPU da ist."""
    nutzlast = _erste_rpu_nutzlast(Path(hevc_pfad))
    if not nutzlast:
        return None
    try:
        leser = _BitLeser(nutzlast)
        kopf  = {"rpu_nal_prefix": leser.u(8)}
        if kopf["rpu_nal_prefix"] != RPU_NAL_PREFIX:
            return None
        kopf["rpu_type"]   = leser.u(6)
        kopf["rpu_format"] = leser.u(11)
        if kopf["rpu_type"] != 2:
            return kopf
        kopf["vdr_rpu_profile"]           = leser.u(4)
        kopf["vdr_rpu_level"]             = leser.u(4)
        kopf["vdr_seq_info_present_flag"] = leser.u(1)
        if not kopf["vdr_seq_info_present_flag"]:
            return kopf
        kopf["chroma_resampling_explicit_filter_flag"] = leser.u(1)
        kopf["coefficient_data_type"]                  = leser.u(2)
        if kopf["coefficient_data_type"] == 0:
            kopf["coefficient_log2_denom"] = leser.ue()
        kopf["vdr_rpu_normalized_idc"]   = leser.u(2)
        kopf["bl_video_full_range_flag"] = leser.u(1)
        # Die Bittiefen stehen nur im Kopf, wenn rpu_format Bit 8..10 null ist.
        if kopf["rpu_format"] & 0x700:
            return kopf
        kopf["bl_bit_depth"] = leser.ue() + 8
        kopf["el_bit_depth"] = leser.ue() + 8
        # Neuere dovi_tool-Ausgaben teilen den nächsten Wert in ext_mapping_idc
        # und vdr_bit_depth_minus8 auf; als eine ue(v) gelesen stimmt er.
        kopf["vdr_bit_depth"] = leser.ue() + 8
        kopf["spatial_resampling_filter_flag"] = leser.u(1)
        leser.u(3)                                      # reserved_zero_3bits
        kopf["el_spatial_resampling_filter_flag"] = leser.u(1)
        kopf["disable_residual_flag"]             = leser.u(1)
        return kopf
    except (IndexError, ValueError):
        return None


def rpu_ist_einlagig(hevc_pfad) -> tuple:
    """Sagt, ob die RPU einen Single-Layer-Strom (Profil 8.x) beschreibt.

    Gibt (True|False|None, kopf) zurück. **None heißt "unbekannt", nicht
    "in Ordnung"** – etwa wenn gar keine RPU gefunden wurde. Kriterium ist der
    Kopf: ein Profil-8.1-Strom hat disable_residual_flag 1 und keinen
    EL-Resampling-Filter, ein Profil-7-FEL genau andersherum.
    """
    kopf = lies_rpu_kopf(hevc_pfad)
    if not kopf or "disable_residual_flag" not in kopf:
        return None, kopf
    einlagig = (kopf["disable_residual_flag"] == 1
                and kopf.get("el_spatial_resampling_filter_flag", 0) == 0)
    return einlagig, kopf
