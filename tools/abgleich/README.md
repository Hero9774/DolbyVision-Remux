# tools/

Dieser Ordner enthält optionale Drittanbieter-Tools.

## dovi_tool (optional)

Wird benötigt für die automatische Konvertierung von **Dolby Vision Profil 5 → Profil 8**
(behebt den Blaustich-Fehler auf Geräten ohne nativen DV-Decoder).

**Download:** https://github.com/quietvoid/dovi_tool/releases

**Installation:** `dovi_tool.exe` (Windows) in diesen Ordner (`tools/`) ablegen.

Das Hauptscript erkennt automatisch ob dovi_tool vorhanden ist und zeigt den Status in der GUI an.

## abgleich/neuremux_abgleich.py

Alte MP4s gegen die gesicherten Original-MKVs (`old MKV`) prüfen und – Stufe 2 –
anhand der erzeugten CSV neu remuxen und auf dem Server austauschen. Details im
Docstring des Skripts; Berichte, Arbeitsliste und GUI-Einstellungen bleiben per
`abgleich/.gitignore` aus dem Repo.

    python tools/abgleich/neuremux_abgleich.py                       (GUI)
    python tools/abgleich/neuremux_abgleich.py --cli                 (nur pruefen)
    python tools/abgleich/neuremux_abgleich.py --austausch           (Plan)
    python tools/abgleich/neuremux_abgleich.py --austausch --echt    (austauschen)
