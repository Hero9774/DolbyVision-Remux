#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Filme_verkleinern_GUI.py
========================

Grafische Oberfläche für Filme_verkleinern.py – im Stil des DV Remux Tools.

Die GUI ruft das Kommandozeilen-Script als Unterprozess auf; die gesamte
Logik bleibt in Filme_verkleinern.py. Zusätzlich gibt es einen Plan-Editor:
plan.csv wird direkt in der Tabelle bearbeitet (MACHEN/AKTION umschalten),
der Umweg über Excel entfällt. Ein Klick auf eine Spaltenüberschrift sortiert
die Anzeige (2. Klick dreht die Richtung, 3. Klick stellt die Plan-Reihenfolge
wieder her); gespeichert wird plan.csv immer in ihrer ursprünglichen Reihenfolge.

Start:  python Filme_verkleinern_GUI.py
"""

import csv
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, filedialog, scrolledtext, messagebox
from pathlib import Path

ORDNER   = Path(__file__).resolve().parent
SCRIPT   = ORDNER / "Filme_verkleinern.py"
PLAN     = ORDNER / "plan.csv"
LOGDATEI = ORDNER / "log.txt"
CONFIG   = ORDNER / "gui_config.json"

JA_WOERTER = {"ja", "j", "yes", "y", "x", "1", "true", "wahr"}

ENCODER_WERTE = ["hevc_amf", "av1_amf", "libx265"]
STUFEN = {
    "3 – abwägen (Standard)": "3",
    "1 – nur Ton":            "1",
    "2 – Ton + Video":        "2",
}


def config_laden():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def config_speichern(daten):
    try:
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(daten, f, indent=2, ensure_ascii=False)
    except OSError:
        pass


class App(tk.Tk):

    BG      = "#0d1117"
    PANEL   = "#161b22"
    PANEL2  = "#1c2128"
    BORDER  = "#30363d"
    ACCENT  = "#58a6ff"
    ACCENT2 = "#f78166"
    GREEN   = "#3fb950"
    YELLOW  = "#d29922"
    RED     = "#f85149"
    MUTED   = "#8b949e"
    TEXT    = "#e6edf3"

    def __init__(self):
        super().__init__()
        self.title("Filme verkleinern  •  GUI")
        self.geometry("1120x860")
        self.minsize(900, 660)
        self.configure(bg=self.BG)

        self.läuft       = False
        self.prozess     = None
        self.log_queue   = queue.Queue()
        self.plan_zeilen = []            # Zeilen-Dicts aus plan.csv
        self.plan_spalten = []
        self.letzter_modus = ""
        self.sort_spalte    = None       # aktive Sortierspalte im Plan-Editor
        self.sort_umgekehrt = False
        cfg = config_laden()

        self.var_quelle    = tk.StringVar(value=cfg.get("quelle", r"Y:\Shared Movies"))
        self.var_ziel      = tk.StringVar(value=cfg.get("ziel",   r"Y:\_slim"))
        self.var_sicherung = tk.StringVar(value=cfg.get("sicherung", ""))
        self.var_sich_an   = tk.BooleanVar(value=cfg.get("sicherung_an", False))
        self.var_encoder   = tk.StringVar(value=cfg.get("encoder", "hevc_amf"))
        stufe = str(cfg.get("stufe", "3"))
        self.var_stufe     = tk.StringVar(value=next(
            (k for k, v in STUFEN.items() if v == stufe), list(STUFEN)[0]))
        self.var_ab_groesse    = tk.StringVar(value=str(cfg.get("ab_groesse", "0")))
        self.var_min_ersparnis = tk.StringVar(value=str(cfg.get("min_ersparnis", "300")))
        self.var_filter    = tk.StringVar(value=cfg.get("filter", ""))
        self.var_limit     = tk.StringVar(value=str(cfg.get("limit", "0")))
        self.var_arbeit    = tk.StringVar(value=cfg.get("arbeitsordner", r"E:\temp"))
        self.var_arbeit_an = tk.BooleanVar(value=cfg.get("arbeitsordner_an", False))
        self.var_hwaccel   = tk.BooleanVar(value=cfg.get("hwaccel", False))
        self.var_dv_hdr10  = tk.BooleanVar(value=cfg.get("dv_zu_hdr10", False))
        self.var_testlauf  = tk.BooleanVar(value=cfg.get("testlauf", False))
        self.var_autoscroll = tk.BooleanVar(value=True)

        self._stil()
        self._gui()
        self._plan_laden(still=True)
        self.protocol("WM_DELETE_WINDOW", self._schliessen)
        self._poll()

    # ─── Stile ───────────────────────────────────────────────────────────────
    def _stil(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        bg, panel, panel2, border = self.BG, self.PANEL, self.PANEL2, self.BORDER
        text, muted, acc, acc2 = self.TEXT, self.MUTED, self.ACCENT, self.ACCENT2

        s.configure("TFrame",        background=bg)
        s.configure("Panel.TFrame",  background=panel)
        s.configure("Panel2.TFrame", background=panel2)

        s.configure("TLabel",        background=bg,    foreground=text,  font=("Consolas", 10))
        s.configure("Muted.TLabel",  background=panel, foreground=muted, font=("Consolas", 9))
        s.configure("MutedBG.TLabel",background=bg,    foreground=muted, font=("Consolas", 9))

        s.configure("TEntry", fieldbackground=panel, foreground=text,
                    bordercolor=border, relief="flat",
                    insertcolor=text, font=("Consolas", 9))

        s.configure("TCheckbutton", background=panel, foreground=text, font=("Consolas", 9))
        s.map("TCheckbutton",
              background=[("active", panel)],
              foreground=[("active", acc)])

        s.configure("TCombobox", fieldbackground=panel, background=panel2,
                    foreground=text, bordercolor=border, arrowcolor=text,
                    font=("Consolas", 9))
        s.map("TCombobox", fieldbackground=[("readonly", panel)],
              foreground=[("readonly", text)])

        # Start-Buttons: Planen (blau), Ausführen (orange), Zurück (grün)
        for name, bg_col in [("Run", acc), ("SimRun", acc2), ("Back", self.GREEN)]:
            s.configure(f"{name}.TButton",
                        background=bg_col, foreground="#0d1117",
                        font=("Consolas", 11, "bold"),
                        borderwidth=0, relief="flat", padding=(16, 7))
        s.map("Run.TButton",    background=[("active", "#1f6feb"), ("disabled", border)],
                                foreground=[("disabled", muted)])
        s.map("SimRun.TButton", background=[("active", "#c0392b"), ("disabled", border)],
                                foreground=[("disabled", muted)])
        s.map("Back.TButton",   background=[("active", "#2ea043"), ("disabled", border)],
                                foreground=[("disabled", muted)])

        s.configure("Stop.TButton", background=panel2, foreground=self.RED,
                    font=("Consolas", 11, "bold"), borderwidth=1, relief="flat",
                    padding=(16, 7))
        s.map("Stop.TButton", background=[("active", "#3a1010"), ("disabled", panel)],
                              foreground=[("disabled", muted)])

        s.configure("Browse.TButton", background=border, foreground=text,
                    font=("Consolas", 9), borderwidth=0, relief="flat", padding=(7, 3))
        s.map("Browse.TButton", background=[("active", "#3a3d50")])

        s.configure("Log.TButton", background=panel2, foreground=muted,
                    font=("Consolas", 9), borderwidth=0, relief="flat", padding=(10, 5))
        s.map("Log.TButton", background=[("active", "#2d333b")],
                             foreground=[("active", acc)])

        s.configure("Close.TButton", background=panel2, foreground=self.RED,
                    font=("Consolas", 13, "bold"), borderwidth=0, relief="flat",
                    padding=(8, 2))
        s.map("Close.TButton", background=[("active", "#3a1010")])

        s.configure("Main.Horizontal.TProgressbar",
                    troughcolor=panel, background=acc,
                    bordercolor=panel, thickness=8)

        # Plan-Tabelle
        s.configure("Treeview", background=panel, fieldbackground=panel,
                    foreground=text, bordercolor=border,
                    font=("Consolas", 9), rowheight=21)
        s.configure("Treeview.Heading", background=panel2, foreground=muted,
                    font=("Consolas", 9, "bold"), relief="flat")
        s.map("Treeview", background=[("selected", "#1f6feb")],
                          foreground=[("selected", "#ffffff")])
        s.map("Treeview.Heading", background=[("active", panel2)])

        s.configure("TNotebook", background=bg, borderwidth=0)
        s.configure("TNotebook.Tab", background=panel, foreground=muted,
                    font=("Consolas", 10), padding=(14, 5))
        s.map("TNotebook.Tab",
              background=[("selected", panel2)],
              foreground=[("selected", acc)])

    # ─── GUI aufbauen ─────────────────────────────────────────────────────────
    def _gui(self):
        titel = ttk.Frame(self)
        titel.pack(fill="x", padx=20, pady=(16, 4))
        ttk.Button(titel, text="✕", style="Close.TButton",
                   command=self._schliessen).pack(side="right", padx=(4, 0))
        tk.Label(titel, text="Filme", fg=self.ACCENT2, bg=self.BG,
                 font=("Consolas", 16, "bold")).pack(side="left")
        tk.Label(titel, text=" verkleinern", fg=self.TEXT, bg=self.BG,
                 font=("Consolas", 16, "bold")).pack(side="left")
        tk.Label(titel, text="  Ton entrümpeln + Video neu kodieren + zurückschieben",
                 fg=self.MUTED, bg=self.BG,
                 font=("Consolas", 9)).pack(side="left", pady=4)
        tk.Frame(self, bg=self.BORDER, height=1).pack(fill="x", padx=20, pady=(2, 10))

        # ── Pfade + Optionen ─────────────────────────────────────────────
        panel = ttk.Frame(self, style="Panel.TFrame")
        panel.pack(fill="x", padx=20, pady=(0, 8))
        panel.columnconfigure(1, weight=1)

        def pfad_zeile(zeile, label, var, pady=(9, 0)):
            ttk.Label(panel, text=label, style="Muted.TLabel").grid(
                row=zeile, column=0, padx=(12, 8), pady=pady, sticky="w")
            ttk.Entry(panel, textvariable=var).grid(
                row=zeile, column=1, padx=(0, 6), pady=pady, sticky="ew", ipady=4)
            def waehle():
                p = filedialog.askdirectory(title=label, initialdir=var.get() or "/")
                if p:
                    var.set(p)
            ttk.Button(panel, text="📂", style="Browse.TButton",
                       command=waehle, width=4).grid(
                row=zeile, column=2, padx=(0, 12), pady=pady)

        pfad_zeile(0, "Filme (Quelle)", self.var_quelle)
        pfad_zeile(1, "Neu (Ziel)",     self.var_ziel)

        # Sicherung: Checkbox + Pfad in einer Zeile
        sich = ttk.Frame(panel, style="Panel.TFrame")
        sich.grid(row=2, column=0, columnspan=3, sticky="ew", padx=12, pady=(9, 0))
        sich.columnconfigure(1, weight=1)
        ttk.Checkbutton(sich, text="Originale sichern statt löschen →",
                        variable=self.var_sich_an).grid(row=0, column=0, padx=(0, 8))
        ttk.Entry(sich, textvariable=self.var_sicherung).grid(
            row=0, column=1, sticky="ew", padx=(0, 6), ipady=4)
        def waehle_sicherung():
            p = filedialog.askdirectory(title="Sicherungsordner",
                                        initialdir=self.var_sicherung.get() or "/")
            if p:
                self.var_sicherung.set(p)
                self.var_sich_an.set(True)
        ttk.Button(sich, text="📂", style="Browse.TButton",
                   command=waehle_sicherung, width=4).grid(row=0, column=2)

        # Arbeitsordner: Checkbox + Pfad. An = jeder Film wird zuerst dorthin
        # kopiert und lokal bearbeitet, damit der Server frei bleibt.
        arb = ttk.Frame(panel, style="Panel.TFrame")
        arb.grid(row=3, column=0, columnspan=3, sticky="ew", padx=12, pady=(6, 0))
        arb.columnconfigure(1, weight=1)
        ttk.Checkbutton(arb, text="Lokal arbeiten, Server entlasten →",
                        variable=self.var_arbeit_an).grid(row=0, column=0, padx=(0, 8))
        ttk.Entry(arb, textvariable=self.var_arbeit).grid(
            row=0, column=1, sticky="ew", padx=(0, 6), ipady=4)
        def waehle_arbeit():
            p = filedialog.askdirectory(title="Arbeitsordner",
                                        initialdir=self.var_arbeit.get() or "/")
            if p:
                self.var_arbeit.set(p)
                self.var_arbeit_an.set(True)
        ttk.Button(arb, text="📂", style="Browse.TButton",
                   command=waehle_arbeit, width=4).grid(row=0, column=2)

        # Options-Zeile 1: Encoder, Stufe, hwaccel, Testlauf
        opt1 = ttk.Frame(panel, style="Panel.TFrame")
        opt1.grid(row=4, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 0))
        ttk.Label(opt1, text="Encoder", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Combobox(opt1, textvariable=self.var_encoder, values=ENCODER_WERTE,
                     state="readonly", width=10, font=("Consolas", 9)).pack(side="left")
        ttk.Label(opt1, text="   Stufe", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Combobox(opt1, textvariable=self.var_stufe, values=list(STUFEN),
                     state="readonly", width=22, font=("Consolas", 9)).pack(side="left")
        ttk.Checkbutton(opt1, text="GPU auch beim Dekodieren",
                        variable=self.var_hwaccel).pack(side="left", padx=(16, 0))
        ttk.Checkbutton(opt1, text="Testlauf (nur Befehle zeigen)",
                        variable=self.var_testlauf).pack(side="left", padx=(16, 0))
        # Wirkt nur beim Planen: DV-Dateien bekommen dann AKTION "hdr10"
        ttk.Checkbutton(opt1, text="Dolby Vision → HDR10 (beim Planen)",
                        variable=self.var_dv_hdr10).pack(side="left", padx=(16, 0))

        # Options-Zeile 2: ab-Größe, min-Ersparnis, Filter, Limit
        opt2 = ttk.Frame(panel, style="Panel.TFrame")
        opt2.grid(row=5, column=0, columnspan=3, sticky="w", padx=12, pady=(6, 10))
        ttk.Label(opt2, text="ab Größe (GB)", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(opt2, textvariable=self.var_ab_groesse, width=6).pack(side="left", ipady=3)
        ttk.Label(opt2, text="   min. Ersparnis (MB)", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(opt2, textvariable=self.var_min_ersparnis, width=6).pack(side="left", ipady=3)
        ttk.Label(opt2, text="   Filter", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(opt2, textvariable=self.var_filter, width=22).pack(side="left", ipady=3)
        ttk.Label(opt2, text="   Limit (0=alle)", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(opt2, textvariable=self.var_limit, width=5).pack(side="left", ipady=3)

        # ── Start-Buttons ────────────────────────────────────────────────
        knoepfe = ttk.Frame(self)
        knoepfe.pack(fill="x", padx=20, pady=(0, 8))
        self.btn_planen = ttk.Button(knoepfe, text="📋 Planen",
                                     style="Run.TButton",
                                     command=lambda: self._starte("planen"))
        self.btn_planen.pack(side="left", padx=(0, 8))
        self.btn_run = ttk.Button(knoepfe, text="▶ Ausführen",
                                  style="SimRun.TButton",
                                  command=lambda: self._starte("ausfuehren"))
        self.btn_run.pack(side="left", padx=(0, 8))
        self.btn_zv = ttk.Button(knoepfe, text="⏪ Zurück (Vorschau)",
                                 style="Back.TButton",
                                 command=lambda: self._starte("zurueck_vorschau"))
        self.btn_zv.pack(side="left", padx=(0, 8))
        self.btn_zr = ttk.Button(knoepfe, text="⏪ Zurückschieben",
                                 style="Back.TButton",
                                 command=lambda: self._starte("zurueck"))
        self.btn_zr.pack(side="left", padx=(0, 8))
        self.btn_stopp = ttk.Button(knoepfe, text="⏹ Stopp", style="Stop.TButton",
                                    command=self._stoppen, state="disabled")
        self.btn_stopp.pack(side="left")

        # ── Status + Fortschritt ─────────────────────────────────────────
        status = ttk.Frame(self, style="Panel2.TFrame")
        status.pack(fill="x", padx=20, pady=(0, 8))
        self.lbl_task = tk.Label(status, text="Bereit.", bg=self.PANEL2,
                                 fg=self.ACCENT, font=("Consolas", 10, "bold"),
                                 anchor="w")
        self.lbl_task.pack(fill="x", padx=12, pady=(7, 0))
        self.lbl_stat = tk.Label(status, text="", bg=self.PANEL2, fg=self.MUTED,
                                 font=("Consolas", 9), anchor="w")
        self.lbl_stat.pack(fill="x", padx=12, pady=(0, 4))
        self.progress = ttk.Progressbar(status, style="Main.Horizontal.TProgressbar",
                                        maximum=100)
        self.progress.pack(fill="x", padx=12, pady=(0, 8))

        # ── Notebook: Plan-Editor + Log ──────────────────────────────────
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=20, pady=(0, 8))

        # -- Tab Plan --
        tab_plan = ttk.Frame(self.nb, style="Panel.TFrame")
        self.nb.add(tab_plan, text=" Plan ")

        plan_btns = ttk.Frame(tab_plan, style="Panel.TFrame")
        plan_btns.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Button(plan_btns, text="MACHEN ja/nein  (Doppelklick/Leertaste)",
                   style="Log.TButton",
                   command=self._machen_umschalten).pack(side="left", padx=(0, 6))
        ttk.Button(plan_btns, text="AKTION ton/ton+video/hdr10  (Rechtsklick)",
                   style="Log.TButton",
                   command=self._aktion_umschalten).pack(side="left", padx=(0, 6))
        ttk.Button(plan_btns, text="💾 Plan speichern", style="Log.TButton",
                   command=self._plan_speichern).pack(side="left", padx=(0, 6))
        ttk.Button(plan_btns, text="🔄 Neu laden", style="Log.TButton",
                   command=self._plan_laden).pack(side="left", padx=(0, 6))
        self.lbl_plan = tk.Label(plan_btns, text="", bg=self.PANEL, fg=self.MUTED,
                                 font=("Consolas", 9))
        self.lbl_plan.pack(side="right", padx=6)

        self.PLAN_ANZEIGE = ["NR", "MACHEN", "AKTION", "SPART_GB", "GROESSE_GB",
                             "NEU_GB", "AUFLOESUNG", "HDR", "PROFIL", "WARNUNG",
                             "DATEI"]
        breiten = {"NR": 40, "MACHEN": 60, "AKTION": 80, "SPART_GB": 70,
                   "GROESSE_GB": 80, "NEU_GB": 65, "AUFLOESUNG": 80, "HDR": 85, "PROFIL": 60,
                   "WARNUNG": 200, "DATEI": 420}
        wrapper = ttk.Frame(tab_plan, style="Panel.TFrame")
        wrapper.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.tree = ttk.Treeview(wrapper, columns=self.PLAN_ANZEIGE,
                                 show="headings", selectmode="extended")
        # Der Sortierpfeil verlängert den Kopftext – zu schmale Spalten würden ihn
        # abschneiden, die Sortierung wäre dann unsichtbar. Breite deshalb messen,
        # nicht raten (Consolas-Breite hängt an der DPI-Skalierung des Systems).
        kopf_font = tkfont.Font(
            font=ttk.Style(self).lookup("Treeview.Heading", "font")
            or ("Consolas", 9, "bold"))
        for sp in self.PLAN_ANZEIGE:
            self.tree.heading(sp, text=sp,
                              command=lambda s=sp: self._sortiere(s, umschalten=True))
            noetig = max(kopf_font.measure(sp + m)
                         for m in (self.SORT_AUF, self.SORT_AB)) + 14
            self.tree.column(sp, width=max(breiten[sp], noetig), minwidth=noetig,
                             anchor="w", stretch=(sp == "DATEI"))
        vsb = ttk.Scrollbar(wrapper, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(wrapper, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        wrapper.rowconfigure(0, weight=1)
        wrapper.columnconfigure(0, weight=1)

        self.tree.tag_configure("ja",   foreground=self.GREEN)
        self.tree.tag_configure("nein", foreground=self.MUTED)
        self.tree.bind("<Double-1>", lambda e: self._machen_umschalten())
        self.tree.bind("<space>",    lambda e: self._machen_umschalten())
        self.tree.bind("<Button-3>", self._rechtsklick_aktion)

        # -- Tab Log --
        tab_log = ttk.Frame(self.nb, style="Panel.TFrame")
        self.nb.add(tab_log, text=" Log ")
        log_btns = ttk.Frame(tab_log, style="Panel.TFrame")
        log_btns.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Button(log_btns, text="🧹 Leeren", style="Log.TButton",
                   command=lambda: self.log.delete("1.0", "end")).pack(side="left", padx=(0, 6))
        ttk.Button(log_btns, text="📄 log.txt öffnen", style="Log.TButton",
                   command=lambda: self._oeffnen(LOGDATEI)).pack(side="left", padx=(0, 6))
        ttk.Button(log_btns, text="📊 plan.csv öffnen", style="Log.TButton",
                   command=lambda: self._oeffnen(PLAN)).pack(side="left", padx=(0, 6))
        self.btn_autoscroll = ttk.Button(
            log_btns, text="🟢 Autoscroll", style="Log.TButton",
            command=self._autoscroll_umschalten)
        self.btn_autoscroll.pack(side="right")

        self.log = scrolledtext.ScrolledText(
            tab_log, bg=self.PANEL, fg=self.TEXT, insertbackground=self.TEXT,
            font=("Consolas", 9), relief="flat", wrap="none",
            state="normal", borderwidth=0)
        self.log.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.log.tag_configure("ok",   foreground=self.GREEN)
        self.log.tag_configure("err",  foreground=self.RED)
        self.log.tag_configure("warn", foreground=self.YELLOW)
        self.log.tag_configure("sim",  foreground=self.ACCENT2)
        self.log.tag_configure("head", foreground=self.ACCENT)
        self.log.tag_configure("mut",  foreground=self.MUTED)

    # ─── Plan-Editor ─────────────────────────────────────────────────────────
    def _plan_laden(self, still=False):
        self.tree.delete(*self.tree.get_children())
        self.plan_zeilen = []
        if not PLAN.exists():
            if not still:
                messagebox.showinfo("Plan", f"{PLAN.name} nicht gefunden – "
                                    "erst »Planen« laufen lassen.")
            self._plan_summe()
            return
        try:
            with open(PLAN, newline="", encoding="utf-8-sig") as f:
                leser = csv.DictReader(f, delimiter=";")
                self.plan_spalten = leser.fieldnames or []
                self.plan_zeilen = list(leser)
        except OSError as e:
            messagebox.showerror("Plan", f"plan.csv nicht lesbar:\n{e}")
            return
        for i, z in enumerate(self.plan_zeilen):
            machen = (z.get("MACHEN") or "").strip().lower()
            tag = "ja" if machen in JA_WOERTER else "nein"
            self.tree.insert("", "end", iid=str(i), tags=(tag,),
                             values=[z.get(sp, "") for sp in self.PLAN_ANZEIGE])
        self._sortiere(self.sort_spalte)      # aktive Sortierung beibehalten
        self._plan_summe()

    # ─── Sortierung (nur Anzeige, plan.csv behält seine Reihenfolge) ─────────
    NUM_SPALTEN = {"NR", "SPART_GB", "GROESSE_GB", "NEU_GB", "VIDEO_MBIT",
                   "ZIEL_MBIT", "AUFLOESUNG", "TONSPUREN"}
    SORT_AUF = " ▲"
    SORT_AB  = " ▼"

    def _sortier_schluessel(self, zeile, spalte):
        """Leere Felder landen immer am Ende, Zahlen werden als Zahlen sortiert."""
        roh = (zeile.get(spalte) or "").strip()
        if spalte in self.NUM_SPALTEN:
            treffer = re.search(r"-?\d+(?:[.,]\d+)?", roh)
            if not treffer:
                return (1, 0.0)
            return (0, float(treffer.group().replace(",", ".")))
        return (0, roh.casefold()) if roh else (1, "")

    def _sortiere(self, spalte, umschalten=False):
        """umschalten=True: Klick auf die Kopfzeile (Richtung kippt).
        umschalten=False: bestehende Sortierung erneut anwenden."""
        if umschalten:
            if spalte == self.sort_spalte:
                if self.sort_umgekehrt:      # 3. Klick: zurück zur Plan-Reihenfolge
                    self._sortierung_aufheben()
                    return
                self.sort_umgekehrt = True
            else:
                self.sort_spalte, self.sort_umgekehrt = spalte, False
        elif spalte is None:
            self._kopfzeilen_aktualisieren()
            return

        # Zwei Durchgänge: erst der Wert (mit Richtung), dann stabil nach dem
        # Leer-Marker. Ein einzelnes sorted() würde den Marker mitdrehen und
        # leere Felder bei absteigender Sortierung nach oben holen.
        schl = [self._sortier_schluessel(z, self.sort_spalte)
                for z in self.plan_zeilen]
        reihenfolge = sorted(range(len(schl)), key=lambda i: schl[i][1],
                             reverse=self.sort_umgekehrt)
        reihenfolge.sort(key=lambda i: schl[i][0])
        for pos, i in enumerate(reihenfolge):
            self.tree.move(str(i), "", pos)
        self._kopfzeilen_aktualisieren()

    def _sortierung_aufheben(self):
        self.sort_spalte, self.sort_umgekehrt = None, False
        for i in range(len(self.plan_zeilen)):
            self.tree.move(str(i), "", i)
        self._kopfzeilen_aktualisieren()

    def _kopfzeilen_aktualisieren(self):
        for sp in self.PLAN_ANZEIGE:
            marke = ""
            if sp == self.sort_spalte:
                marke = self.SORT_AB if self.sort_umgekehrt else self.SORT_AUF
            self.tree.heading(sp, text=sp + marke)

    def _plan_summe(self):
        ja = [z for z in self.plan_zeilen
              if (z.get("MACHEN") or "").strip().lower() in JA_WOERTER]
        spart = 0.0
        for z in ja:
            try:
                spart += float((z.get("SPART_GB") or "0").replace(",", "."))
            except ValueError:
                pass
        self.lbl_plan.configure(
            text=f"{len(self.plan_zeilen)} Filme  •  {len(ja)}× ja  "
                 f"•  spart ≈ {spart:,.0f} GB")

    def _sel_indices(self):
        return [int(iid) for iid in self.tree.selection()]

    def _zeile_neu_zeichnen(self, i):
        z = self.plan_zeilen[i]
        machen = (z.get("MACHEN") or "").strip().lower()
        tag = "ja" if machen in JA_WOERTER else "nein"
        self.tree.item(str(i), tags=(tag,),
                       values=[z.get(sp, "") for sp in self.PLAN_ANZEIGE])

    def _machen_umschalten(self):
        for i in self._sel_indices():
            alt = (self.plan_zeilen[i].get("MACHEN") or "").strip().lower()
            self.plan_zeilen[i]["MACHEN"] = "nein" if alt in JA_WOERTER else "ja"
            self._zeile_neu_zeichnen(i)
        self._plan_summe()

    def _aktion_umschalten(self):
        for i in self._sel_indices():
            zeile = self.plan_zeilen[i]
            alt = (zeile.get("AKTION") or "ton").strip().lower()
            # hdr10 gibt es nur fuer Dolby-Vision-Dateien
            reihe = ["ton", "ton+video"]
            if (zeile.get("HDR") or "") == "DolbyVision":
                reihe.append("hdr10")
            pos = reihe.index(alt) if alt in reihe else -1
            zeile["AKTION"] = reihe[(pos + 1) % len(reihe)]
            self._ersparnis_nachziehen(zeile)
            self._zeile_neu_zeichnen(i)
        self._plan_summe()

    # Ersparnis je AKTION, wie Filme_verkleinern.py sie beim Planen ablegt
    SPART_JE_AKTION = {"ton": "SPART_TON", "ton+video": "SPART_VIDEO",
                       "hdr10": "SPART_HDR10"}

    def _ersparnis_nachziehen(self, zeile):
        """SPART_GB und NEU_GB passend zur gewählten AKTION setzen.
        Ältere Pläne ohne die SPART_*-Spalten bleiben unverändert."""
        roh = (zeile.get(self.SPART_JE_AKTION.get(zeile.get("AKTION"), "")) or "").strip()
        if not roh:
            return
        try:
            spart = float(roh.replace(",", "."))
            groesse = float((zeile.get("GROESSE_GB") or "").replace(",", "."))
        except ValueError:
            return
        zeile["SPART_GB"] = f"{spart:.2f}".replace(".", ",")
        zeile["NEU_GB"] = f"{groesse - spart:.2f}".replace(".", ",")

    def _rechtsklick_aktion(self, event):
        iid = self.tree.identify_row(event.y)
        if iid:
            if iid not in self.tree.selection():
                self.tree.selection_set(iid)
            self._aktion_umschalten()

    def _plan_speichern(self):
        if not self.plan_zeilen:
            return
        try:
            with open(PLAN, "w", newline="", encoding="utf-8-sig") as f:
                schreiber = csv.DictWriter(f, fieldnames=self.plan_spalten,
                                           delimiter=";")
                schreiber.writeheader()
                schreiber.writerows(self.plan_zeilen)
            self._log_zeile(f"Plan gespeichert: {PLAN.name}", "ok")
        except OSError as e:
            messagebox.showerror("Plan", f"Speichern fehlgeschlagen:\n{e}")

    # ─── Prozess starten / stoppen ───────────────────────────────────────────
    def _starte(self, modus):
        if self.läuft:
            return
        if modus in ("ausfuehren",) and self.plan_zeilen:
            # Ungespeicherte Plan-Änderungen wären sonst wirkungslos
            self._plan_speichern()
        if modus == "zurueck" and not self.var_testlauf.get():
            sich = self.var_sich_an.get() and self.var_sicherung.get().strip()
            frage = ("Fertige Dateien werden an die Originalstelle verschoben.\n\n"
                     + ("Die Originale werden dabei GESICHERT nach:\n"
                        + self.var_sicherung.get() if sich else
                        "Die Originale werden dabei GELÖSCHT!")
                     + "\n\nWirklich zurückschieben?")
            if not messagebox.askyesno("Zurückschieben", frage,
                                       icon="warning", default="no"):
                return

        befehl = [sys.executable, "-u", str(SCRIPT),
                  "--quelle", self.var_quelle.get().strip(),
                  "--ziel",   self.var_ziel.get().strip(),
                  "--encoder", self.var_encoder.get(),
                  "--stufe",  STUFEN.get(self.var_stufe.get(), "3")]
        for wert, flag in [(self.var_ab_groesse, "--ab-groesse"),
                           (self.var_min_ersparnis, "--min-ersparnis")]:
            w = wert.get().strip().replace(",", ".")
            if w:
                befehl += [flag, w]
        if self.var_filter.get().strip():
            befehl += ["--filter", self.var_filter.get().strip()]
        limit = self.var_limit.get().strip()
        if limit and limit != "0":
            befehl += ["--limit", limit]
        if self.var_hwaccel.get():
            befehl.append("--hwaccel")
        if modus == "planen" and self.var_dv_hdr10.get():
            befehl.append("--dv-zu-hdr10")
        if self.var_arbeit_an.get() and self.var_arbeit.get().strip():
            befehl += ["--arbeitsordner", self.var_arbeit.get().strip()]

        if modus == "ausfuehren":
            befehl.append("--run")
            if self.var_testlauf.get():
                befehl.append("--testlauf")
        elif modus == "zurueck_vorschau":
            befehl.append("--zurueck")
        elif modus == "zurueck":
            befehl += ["--zurueck", "--run"]
        if modus in ("zurueck_vorschau", "zurueck") and self.var_sich_an.get() \
                and self.var_sicherung.get().strip():
            befehl += ["--sicherung", self.var_sicherung.get().strip()]

        self.letzter_modus = modus
        self.läuft = True
        self._buttons(False)
        self.progress.configure(value=0)
        self.lbl_task.configure(text={"planen": "Analysiere Bibliothek …",
                                      "ausfuehren": "Arbeite Plan ab …",
                                      "zurueck_vorschau": "Vorschau Zurückschieben …",
                                      "zurueck": "Schiebe zurück …"}[modus])
        self.nb.select(1)                        # Log-Tab nach vorn
        self._log_zeile("> " + " ".join(
            f'"{t}"' if " " in t else t for t in befehl), "mut")

        si = None
        if sys.platform == "win32":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        umgebung = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        try:
            self.prozess = subprocess.Popen(
                befehl, cwd=str(ORDNER),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8", errors="replace",
                startupinfo=si, env=umgebung)
        except OSError as e:
            self._log_zeile(f"FEHLER beim Start: {e}", "err")
            self.läuft = False
            self._buttons(True)
            return
        threading.Thread(target=self._lese_ausgabe, daemon=True).start()

    def _lese_ausgabe(self):
        try:
            for zeile in self.prozess.stdout:
                self.log_queue.put(("zeile", zeile.rstrip("\r\n")))
        except (OSError, ValueError):
            pass
        rc = self.prozess.wait()
        self.log_queue.put(("ende", rc))

    def _stoppen(self):
        if not (self.läuft and self.prozess):
            return
        self._log_zeile("Stopp angefordert – Prozess wird beendet …", "warn")
        # /T beendet auch das laufende ffmpeg-Kind, nicht nur das Python-Script
        subprocess.run(["taskkill", "/PID", str(self.prozess.pid), "/T", "/F"],
                       capture_output=True)

    def _buttons(self, frei):
        zustand = "normal" if frei else "disabled"
        for b in (self.btn_planen, self.btn_run, self.btn_zv, self.btn_zr):
            b.configure(state=zustand)
        self.btn_stopp.configure(state="disabled" if frei else "normal")

    # ─── Log + Poll ──────────────────────────────────────────────────────────
    RE_SCHRITT = re.compile(r"^\[(\d+)/(\d+)\]\s*(.*)")
    RE_SCAN    = re.compile(r"^\s*\.\.\.\s*(\d+)/(\d+)")

    def _log_zeile(self, text, tag=None):
        self.log.insert("end", text + "\n", tag or ())
        if self.var_autoscroll.get():
            self.log.see("end")

    def _autoscroll_umschalten(self):
        self.var_autoscroll.set(not self.var_autoscroll.get())
        prefix = "🟢" if self.var_autoscroll.get() else "⚫"
        self.btn_autoscroll.configure(text=f"{prefix} Autoscroll")

    def _einsortieren(self, zeile):
        """Eine Ausgabezeile des Scripts einfärben und ggf. Status setzen."""
        # ffmpeg -stats: nur Statuszeile aktualisieren, Log nicht fluten
        if zeile.startswith("frame=") or ("size=" in zeile and "time=" in zeile):
            self.lbl_stat.configure(text=zeile.strip())
            return
        m = self.RE_SCHRITT.match(zeile)
        if m:
            aktuell, gesamt = int(m.group(1)), int(m.group(2))
            self.progress.configure(value=aktuell * 100 / max(gesamt, 1))
            self.lbl_task.configure(text=f"[{aktuell}/{gesamt}] {m.group(3)}")
            self._log_zeile(zeile, "head")
            return
        m = self.RE_SCAN.match(zeile)
        if m:
            self.progress.configure(
                value=int(m.group(1)) * 100 / max(int(m.group(2)), 1))
        strip = zeile.strip()
        if "FEHLER" in zeile or "ACHTUNG" in zeile:
            tag = "err"
        elif "Achtung" in zeile or "Warnung" in zeile or "UEBERSPRUNGEN" in zeile \
                or "uebersprungen" in strip.lower():
            tag = "warn"
        elif strip.startswith(("fertig", "zurueckgeschoben")) \
                or strip.startswith(("Fertig", "Zurueckgeschoben", "ERSPARNIS")) \
                or "gespart" in strip:
            tag = "ok"
        elif "SIMULATION" in zeile or "TESTLAUF" in zeile or "Vorschau" in zeile \
                or strip.startswith("wuerde"):
            tag = "sim"
        elif strip.startswith(("#", "=")):
            tag = "mut"
        else:
            tag = None
        self._log_zeile(zeile, tag)

    def _poll(self):
        try:
            for _ in range(500):
                art, wert = self.log_queue.get_nowait()
                if art == "zeile":
                    self._einsortieren(wert)
                elif art == "ende":
                    self.läuft = False
                    self.prozess = None
                    self._buttons(True)
                    self.lbl_stat.configure(text="")
                    if wert == 0:
                        self.progress.configure(value=100)
                        self.lbl_task.configure(text="Fertig.")
                        self._log_zeile("— Lauf beendet —", "ok")
                    else:
                        self.lbl_task.configure(text=f"Beendet (Code {wert}).")
                        self._log_zeile(f"— Lauf beendet (Code {wert}) —", "warn")
                    if self.letzter_modus == "planen":
                        self._plan_laden(still=True)
                        self.nb.select(0)        # Plan-Tab zeigen
        except queue.Empty:
            pass
        self.after(80, self._poll)

    # ─── Diverses ────────────────────────────────────────────────────────────
    def _oeffnen(self, pfad):
        if pfad.exists():
            os.startfile(str(pfad))              # Windows-Standardprogramm
        else:
            messagebox.showinfo("Öffnen", f"{pfad.name} existiert noch nicht.")

    def _config_dict(self):
        return {
            "quelle":        self.var_quelle.get(),
            "ziel":          self.var_ziel.get(),
            "sicherung":     self.var_sicherung.get(),
            "sicherung_an":  self.var_sich_an.get(),
            "encoder":       self.var_encoder.get(),
            "stufe":         STUFEN.get(self.var_stufe.get(), "3"),
            "ab_groesse":    self.var_ab_groesse.get(),
            "min_ersparnis": self.var_min_ersparnis.get(),
            "filter":        self.var_filter.get(),
            "limit":         self.var_limit.get(),
            "arbeitsordner":    self.var_arbeit.get(),
            "arbeitsordner_an": self.var_arbeit_an.get(),
            "hwaccel":       self.var_hwaccel.get(),
            "dv_zu_hdr10":   self.var_dv_hdr10.get(),
            "testlauf":      self.var_testlauf.get(),
        }

    def _schliessen(self):
        if self.läuft:
            if not messagebox.askyesno(
                    "Beenden", "Es läuft noch ein Vorgang.\n"
                    "Prozess abbrechen und Fenster schließen?",
                    icon="warning", default="no"):
                return
            self._stoppen()
        config_speichern(self._config_dict())
        self.destroy()


if __name__ == "__main__":
    if not SCRIPT.exists():
        sys.exit(f"FEHLER: {SCRIPT} nicht gefunden - GUI und Script "
                 "muessen im selben Ordner liegen.")
    App().mainloop()
