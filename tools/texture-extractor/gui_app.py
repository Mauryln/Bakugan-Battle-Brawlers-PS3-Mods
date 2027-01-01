#!/usr/bin/env python3
"""Modern Tkinter GUI for the Bakugan: Battle Brawlers texture extractor.

Uses only the standard library, tkinter and the sibling extractor module
(bakugan_texture_extractor), which provides the actual extraction logic.
"""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import threading
import queue
from pathlib import Path

try:
    from . import bakugan_texture_extractor as core
except Exception:
    try:
        import bakugan_texture_extractor as core
    except Exception:
        core = None


# --------------------------------------------------------------- palette / const
BG = "#eef2f8"
CARD = "#ffffff"
NAVY = "#12233d"
CHIP = "#1f3a5e"
TEXT = "#17263c"
MUTED = "#5a6b82"
BORDER = "#d7e0ec"
ACCENT = "#f47a1f"
ACCENT_HOVER = "#dd6810"
TEAL = "#0e9f9a"
TEAL_HOVER = "#0b8682"
DANGER = "#e5484d"
DANGER_HOVER = "#cc3a3f"
OK_BG = "#dcf5e3"
OK_FG = "#17663a"
WARN_BG = "#fdf0d4"
WARN_FG = "#8a5a00"
LOG_BG = "#0f1c30"
LOG_FG = "#d6e2f3"
CARD_HOVER = ACCENT


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _work_area():
    """Return the primary monitor work area (left, top, right, bottom) on Windows."""
    if sys.platform != "win32":
        return None
    try:
        class _Rect(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        rect = _Rect()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            if rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


def _open_path(path) -> bool:
    p = str(path)
    try:
        if hasattr(os, "startfile"):
            os.startfile(p)  # type: ignore[attr-defined]
            return True
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, p])
        return True
    except Exception:
        return False


def _looks_like_game_dir(path) -> bool:
    try:
        p = Path(path).expanduser()
        if p.is_file():
            p = p.parent
        candidates = [
            p,
            p / "PS3_GAME" / "USRDIR",
            p / "USRDIR",
            p / "game",
            p / "game" / "PS3_GAME" / "USRDIR",
        ]
        return any((c / "D00.BIN").is_file() and (c / "D00.ARC").is_file() for c in candidates)
    except OSError:
        return False


def _icon_file():
    fn = getattr(core, "asset_path", None)
    if callable(fn):
        try:
            p = Path(fn("assets/icon.ico"))
            if p.is_file():
                return p
        except Exception:
            pass
    bases = [Path(__file__).resolve().parent]
    try:
        bases.append(Path(sys.executable).resolve().parent)
    except Exception:
        pass
    for base in bases:
        p = base / "assets" / "icon.ico"
        if p.is_file():
            return p
    return None


def _folder_name(group: dict) -> str:
    folder = str(group.get("folder") or "").strip()
    if folder:
        return folder
    slug = re.sub(r"[^a-z0-9]+", "_", str(group.get("label", "")).lower()).strip("_")
    return slug or str(group.get("id", "item"))


def _normalize_groups():
    raw = getattr(core, "GROUPS", None) or []
    groups = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        gid = str(item.get("id", f"group{idx + 1}"))
        label = str(item.get("label") or gid.replace("_", " ").title())
        section = str(item.get("section", "2d")).lower()
        desc = str(item.get("description", "") or "")
        folder = str(item.get("folder", "") or "")
        groups.append({"id": gid, "label": label, "section": section,
                       "description": desc, "folder": folder})
    return groups


class _App:
    def __init__(self, root, initial_game=None, initial_out=None):
        import tkinter as tk
        import tkinter.font as tkfont
        from tkinter import filedialog, messagebox, ttk

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = root

        self.font_family = self._pick_font(root, tkfont)
        self.stateful = []
        self.extract_btns = {}
        self.tab_buttons = {}
        self.section_frames = {}
        self.group_vars = {"2d": {}, "3d": {}}
        self.group_count_labels = {}
        self.active_section = "all"
        self.running = False
        self.closing = False
        self.cancel_event = threading.Event()
        self.worker = None
        self.msg_queue = queue.Queue()
        self.progress_state = {"done": 0, "total": 0, "written": 0, "name": ""}
        self.progress_mode = "determinate"
        self.last_out_dir = None
        self.preview_tree = None
        self.preview_root_id = None
        self._after_id = None

        self.groups_all = _normalize_groups()
        self.groups_2d = [g for g in self.groups_all if g["section"] == "2d"]
        self.groups_3d = [g for g in self.groups_all if g["section"] == "3d"]

        self.game_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Ready.")

        self._init_vars(initial_game, initial_out)
        self._configure_window()
        self._apply_styles()
        self._build_ui()

        self.game_var.trace_add("write", self._on_game_changed)
        self.out_var.trace_add("write", self._on_out_changed)
        self._refresh_pill()
        self._refresh_preview_root()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Destroy>", self._on_root_destroy, add="+")
        self._schedule_poll()

    # ------------------------------------------------------------ setup helpers
    def _pick_font(self, root, tkfont) -> str:
        try:
            families = set(tkfont.families(root))
        except Exception:
            families = set()
        for fam in ("Segoe UI", "Segoe UI Variable", "Noto Sans", "DejaVu Sans", "Arial"):
            if fam in families:
                return fam
        return "Segoe UI"

    def _default_out(self) -> Path:
        fn = getattr(core, "default_output_dir", None)
        if callable(fn):
            try:
                return Path(fn())
            except Exception:
                pass
        return Path.home() / "BakuganTextureExtractor"

    def _custom_dir(self) -> Path:
        fn = getattr(core, "custom_textures_dir", None)
        if callable(fn):
            try:
                return Path(fn())
            except Exception:
                pass
        return Path.home() / "custom_textures"

    def _init_vars(self, initial_game, initial_out) -> None:
        detected = initial_game
        if detected is None:
            fn = getattr(core, "detect_game_dir", None)
            if callable(fn):
                try:
                    detected = fn()
                except Exception:
                    detected = None
        self.game_var.set(str(detected) if detected else "")
        if initial_out:
            self.out_var.set(str(initial_out))
        else:
            self.out_var.set(str(self._default_out()))

    def _configure_window(self) -> None:
        root = self.root
        root.title("Bakugan Texture Extractor")

        # DPI-aware sizing: Tk reports logical DPI through fpixels("1i"), so at
        # 125% Windows scaling the base 1000x800 window grows to 1250x1000
        # physical pixels and keeps the same amount of content visible.
        try:
            scale = float(root.winfo_fpixels("1i")) / 96.0
        except Exception:
            scale = 1.0
        scale = max(1.0, min(2.0, scale))
        wa = _work_area()
        if wa is not None:
            left, top, right, bottom = wa
            avail_w = max(1, right - left)
            avail_h = max(1, bottom - top)
        else:
            left = top = 0
            try:
                avail_w = max(1, int(root.winfo_screenwidth()))
                avail_h = max(1, int(root.winfo_screenheight()))
            except Exception:
                avail_w, avail_h = 1920, 1080
        min_w = int(round(900 * scale))
        min_h = int(round(640 * scale))
        w = min(int(round(1000 * scale)), avail_w - 120)
        h = min(int(round(800 * scale)), avail_h - 140)
        w = max(min_w, w)
        h = max(min_h, h)
        if avail_w > 200:
            w = min(w, avail_w)
        if avail_h > 200:
            h = min(h, avail_h)
        x = left + max(0, (avail_w - w) // 2)
        y = top + max(0, (avail_h - h) // 2)
        root.geometry(f"{w}x{h}+{x}+{y}")
        root.minsize(min_w, min_h)
        try:
            root.configure(bg=BG)
        except Exception:
            pass
        ico = _icon_file()
        if ico is not None:
            try:
                root.iconbitmap(default=str(ico))
            except Exception:
                try:
                    root.iconbitmap(str(ico))
                except Exception:
                    pass

    def _valid_game_dir(self, value: str) -> bool:
        try:
            p = Path(value).expanduser()
        except Exception:
            return False
        fn = getattr(core, "_as_usrdir", None)
        if callable(fn):
            try:
                return fn(p) is not None
            except Exception:
                pass
        return _looks_like_game_dir(p)

    # ------------------------------------------------------------------- styles
    def _apply_styles(self) -> None:
        ttk = self.ttk
        F = self.font_family
        s = ttk.Style(self.root)
        try:
            s.theme_use("clam")
        except Exception:
            pass

        s.configure(".", background=BG, foreground=TEXT, font=(F, 10))
        s.configure("TFrame", background=BG)
        s.configure("Header.TFrame", background=NAVY)
        s.configure("Card.TFrame", background=CARD)

        s.configure("TLabel", background=BG, foreground=TEXT, font=(F, 10))
        s.configure("HeaderTitle.TLabel", background=NAVY, foreground="#ffffff", font=(F, 17, "bold"))
        s.configure("HeaderSub.TLabel", background=NAVY, foreground="#a8bcd9", font=(F, 9))
        s.configure("Badge.TLabel", background=CHIP, foreground="#ffbe7d", font=(F, 8, "bold"), padding=(8, 3))
        s.configure("BadgeVer.TLabel", background=NAVY, foreground="#8ea4c4", font=(F, 8))
        s.configure("FieldLabel.TLabel", background=CARD, foreground=TEXT, font=(F, 10, "bold"))
        s.configure("CardTitle.TLabel", background=CARD, foreground=NAVY, font=(F, 12, "bold"))
        s.configure("CardDesc.TLabel", background=CARD, foreground=MUTED, font=(F, 10))
        s.configure("Count.TLabel", background=CARD, foreground=MUTED, font=(F, 9))
        s.configure("MiniHead.TLabel", background=CARD, foreground=NAVY, font=(F, 9, "bold"))
        s.configure("Note.TLabel", background=BG, foreground=MUTED, font=(F, 9))
        s.configure("Status.TLabel", background=BG, foreground=TEXT, font=(F, 10))
        s.configure("PillOk.TLabel", background=OK_BG, foreground=OK_FG, font=(F, 9, "bold"), padding=(10, 3))
        s.configure("PillWarn.TLabel", background=WARN_BG, foreground=WARN_FG, font=(F, 9, "bold"), padding=(10, 3))

        # Buttons
        s.configure("TButton", font=(F, 9), padding=(10, 5), background="#e6ecf5",
                    foreground=NAVY, bordercolor=BORDER, lightcolor="#e6ecf5",
                    darkcolor=BORDER, focuscolor="#e6ecf5", relief="flat", borderwidth=1)
        s.map("TButton",
              background=[("disabled", "#eef1f7"), ("pressed", "#cfdaea"), ("active", "#d6e0ee")],
              foreground=[("disabled", "#9aa9bd")],
              bordercolor=[("disabled", BORDER)],
              lightcolor=[("disabled", "#eef1f7"), ("active", "#d6e0ee")],
              darkcolor=[("disabled", BORDER), ("active", "#d6e0ee")])

        s.configure("Primary.TButton", font=(F, 11, "bold"), padding=(22, 9),
                    background=ACCENT, foreground="#ffffff", bordercolor=ACCENT,
                    lightcolor=ACCENT, darkcolor=ACCENT, focuscolor=ACCENT)
        s.map("Primary.TButton",
              background=[("disabled", "#f3c6a4"), ("pressed", ACCENT_HOVER), ("active", ACCENT_HOVER)],
              foreground=[("disabled", "#fff7f0")],
              bordercolor=[("disabled", "#f3c6a4"), ("active", ACCENT_HOVER)],
              lightcolor=[("disabled", "#f3c6a4"), ("active", ACCENT_HOVER)],
              darkcolor=[("disabled", "#f3c6a4"), ("active", ACCENT_HOVER)])

        s.configure("Teal.TButton", font=(F, 9), padding=(12, 6), background=TEAL,
                    foreground="#ffffff", bordercolor=TEAL, lightcolor=TEAL,
                    darkcolor=TEAL, focuscolor=TEAL)
        s.map("Teal.TButton",
              background=[("disabled", "#b7dedc"), ("pressed", TEAL_HOVER), ("active", TEAL_HOVER)],
              foreground=[("disabled", "#f2fbfa")],
              bordercolor=[("disabled", "#b7dedc"), ("active", TEAL_HOVER)],
              lightcolor=[("disabled", "#b7dedc"), ("active", TEAL_HOVER)],
              darkcolor=[("disabled", "#b7dedc"), ("active", TEAL_HOVER)])

        s.configure("Cancel.TButton", font=(F, 9), padding=(12, 6), background=DANGER,
                    foreground="#ffffff", bordercolor=DANGER, lightcolor=DANGER,
                    darkcolor=DANGER, focuscolor=DANGER)
        s.map("Cancel.TButton",
              background=[("disabled", "#eef1f7"), ("pressed", DANGER_HOVER), ("active", DANGER_HOVER)],
              foreground=[("disabled", "#9aa9bd")],
              bordercolor=[("disabled", BORDER), ("active", DANGER_HOVER)],
              lightcolor=[("disabled", "#eef1f7"), ("active", DANGER_HOVER)],
              darkcolor=[("disabled", BORDER), ("active", DANGER_HOVER)])

        # Tabs
        s.configure("Tab.TButton", font=(F, 10, "bold"), padding=(20, 8),
                    background="#e2e9f3", foreground=MUTED, bordercolor="#d3dce9",
                    lightcolor="#e2e9f3", darkcolor="#d3dce9", focuscolor="#e2e9f3")
        s.map("Tab.TButton",
              background=[("disabled", "#e9eef6"), ("active", "#d3deec")],
              foreground=[("disabled", "#a7b4c6")])
        s.configure("TabActive.TButton", font=(F, 10, "bold"), padding=(20, 8),
                    background=NAVY, foreground="#ffffff", bordercolor=NAVY,
                    lightcolor=NAVY, darkcolor=NAVY, focuscolor=NAVY)
        s.map("TabActive.TButton",
              background=[("disabled", "#5d6f88"), ("active", NAVY)],
              foreground=[("disabled", "#dfe6f0")],
              bordercolor=[("disabled", "#5d6f88")],
              lightcolor=[("disabled", "#5d6f88")],
              darkcolor=[("disabled", "#5d6f88")])

        # Entry
        s.configure("TEntry", fieldbackground="#ffffff", foreground=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    padding=(8, 4), insertcolor=TEXT)
        s.map("TEntry",
              bordercolor=[("focus", ACCENT)],
              lightcolor=[("focus", ACCENT)],
              darkcolor=[("focus", ACCENT)])

        # Progressbar
        s.configure("Accent.Horizontal.TProgressbar", troughcolor="#dbe3ee",
                    bordercolor="#dbe3ee", background=TEAL, lightcolor=TEAL,
                    darkcolor=TEAL, thickness=10)

        # Checkbutton used inside group cards
        s.configure("Card.TCheckbutton", background=CARD, foreground=NAVY,
                    font=(F, 10, "bold"), focuscolor=CARD, padding=(0, 0))
        s.map("Card.TCheckbutton",
              background=[("active", CARD)],
              foreground=[("disabled", MUTED)],
              indicatorcolor=[("selected", ACCENT), ("!selected", "#ffffff")])

        # Scrollbars
        s.configure("Vertical.TScrollbar", background="#cfd9e7", troughcolor=CARD,
                    bordercolor=CARD, arrowcolor=MUTED, lightcolor="#cfd9e7",
                    darkcolor="#cfd9e7", gripcount=0, arrowsize=12)
        s.map("Vertical.TScrollbar", background=[("active", "#b8c6da")])
        s.configure("Log.Vertical.TScrollbar", background="#26374f", troughcolor=LOG_BG,
                    bordercolor=LOG_BG, arrowcolor="#8fa3bd", lightcolor="#26374f",
                    darkcolor="#26374f", gripcount=0, arrowsize=12)
        s.map("Log.Vertical.TScrollbar", background=[("active", "#36496a")])

        # Treeview
        s.configure("Folder.Treeview", background=CARD, fieldbackground=CARD,
                    foreground=TEXT, rowheight=24, font=(F, 9), borderwidth=0, relief="flat")
        s.map("Folder.Treeview",
              background=[("selected", "#e7f0fb")],
              foreground=[("selected", TEXT)])
        try:
            s.layout("Folder.Treeview", [("Folder.Treeview.treearea", {"sticky": "nswe"})])
        except Exception:
            pass

    # ------------------------------------------------------------------ layout
    def _build_ui(self) -> None:
        self._build_header()
        self._build_setup()
        self._build_tabs()
        self._build_footer()
        self._build_sections()
        self._set_log("Ready. Pick a section and press Extract.", "dim")

    def _build_header(self) -> None:
        ttk = self.ttk
        header = ttk.Frame(self.root, style="Header.TFrame", padding=(22, 10))
        header.pack(fill="x")
        left = ttk.Frame(header, style="Header.TFrame")
        left.pack(side="left", fill="x", expand=True)
        ttk.Label(left, text="Bakugan Texture Extractor", style="HeaderTitle.TLabel").pack(anchor="w")
        ttk.Label(left, text="Extract game textures as PNG with exact RSX hashes",
                  style="HeaderSub.TLabel").pack(anchor="w")
        right = ttk.Frame(header, style="Header.TFrame")
        right.pack(side="right", anchor="n")
        ttk.Label(right, text="PAL + NTSC-U", style="Badge.TLabel").pack(side="left")
        version = str(getattr(core, "VERSION", "") or "")
        if version:
            ttk.Label(right, text=f"v{version}", style="BadgeVer.TLabel").pack(side="left", padx=(10, 0))

    def _build_setup(self) -> None:
        ttk = self.ttk
        card = ttk.Frame(self.root, style="Card.TFrame", padding=(18, 10))
        card.pack(fill="x", padx=20, pady=(10, 4))
        card.columnconfigure(1, weight=1)

        ttk.Label(card, text="Game folder", style="FieldLabel.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12))
        self.game_entry = ttk.Entry(card, textvariable=self.game_var)
        self.game_entry.grid(row=0, column=1, sticky="ew")
        browse_game = ttk.Button(card, text="Browse...", command=self._browse_game)
        browse_game.grid(row=0, column=2, sticky="e", padx=(10, 0))
        self.stateful.append(browse_game)

        self.pill = ttk.Label(card, text="", style="PillWarn.TLabel")
        self.pill.grid(row=1, column=1, columnspan=2, sticky="w", pady=(4, 0))

        ttk.Label(card, text="Output folder", style="FieldLabel.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=(8, 0))
        self.out_entry = ttk.Entry(card, textvariable=self.out_var)
        self.out_entry.grid(row=2, column=1, sticky="ew", pady=(8, 0))
        btns = ttk.Frame(card, style="Card.TFrame")
        btns.grid(row=2, column=2, sticky="e", padx=(10, 0), pady=(8, 0))
        browse_out = ttk.Button(btns, text="Browse...", command=self._browse_out)
        browse_out.pack(side="left")
        open_top = ttk.Button(btns, text="Open", command=self._open_output)
        open_top.pack(side="left", padx=(6, 0))
        self.stateful.append(browse_out)

    def _build_tabs(self) -> None:
        ttk = self.ttk
        bar = ttk.Frame(self.root, style="TFrame", padding=(20, 4, 20, 0))
        bar.pack(fill="x")
        for key, text in (("all", "Extract Everything"),
                          ("2d", "Extract 2D Elements"),
                          ("3d", "Extract 3D Elements")):
            btn = ttk.Button(bar, text=text, style="Tab.TButton",
                             command=lambda k=key: self._select_section(k))
            btn.pack(side="left", padx=(0, 8))
            self.tab_buttons[key] = btn
            self.stateful.append(btn)

    def _build_footer(self) -> None:
        tk = self.tk
        ttk = self.ttk
        footer = ttk.Frame(self.root, style="TFrame", padding=(20, 4, 20, 10))
        footer.pack(side="bottom", fill="x")

        self.progress = ttk.Progressbar(footer, style="Accent.Horizontal.TProgressbar",
                                        mode="determinate", maximum=1000)
        self.progress.pack(fill="x", pady=(0, 5))

        status_row = ttk.Frame(footer, style="TFrame")
        status_row.pack(fill="x")
        ttk.Label(status_row, textvariable=self.status_var, style="Status.TLabel").pack(side="left")
        self.cancel_btn = ttk.Button(status_row, text="Cancel", style="Cancel.TButton",
                                     command=self._cancel, state="disabled")
        self.cancel_btn.pack(side="right")

        actions = ttk.Frame(footer, style="TFrame")
        actions.pack(fill="x", pady=(6, 0))
        self.open_out_btn = ttk.Button(actions, text="Open Output Folder", command=self._open_output)
        self.open_out_btn.pack(side="left")
        self.install_btn = ttk.Button(actions, text="Install PNG(s) to custom_textures...",
                                      style="Teal.TButton", command=self._install_pngs)
        self.install_btn.pack(side="left", padx=(8, 0))
        self.open_custom_btn = ttk.Button(actions, text="Open custom_textures", command=self._open_custom)
        self.open_custom_btn.pack(side="left", padx=(8, 0))

        ttk.Label(footer,
                  text="Tip: edit a PNG (keep its size), then install it flat as <hash>.png into mods\\custom_textures.",
                  style="Note.TLabel").pack(anchor="w", pady=(4, 0))

        log_frame = tk.Frame(footer, bg=LOG_BG, highlightthickness=0)
        log_frame.pack(fill="x", pady=(4, 0))
        self.log_box = tk.Text(log_frame, height=3, bg=LOG_BG, fg=LOG_FG,
                               insertbackground=LOG_FG, relief="flat", bd=0,
                               padx=8, pady=5, wrap="word",
                               font=("Consolas", 9), state="disabled")
        log_sb = ttk.Scrollbar(log_frame, orient="vertical",
                               command=self.log_box.yview, style="Log.Vertical.TScrollbar")
        self.log_box.configure(yscrollcommand=log_sb.set)
        log_sb.pack(side="right", fill="y")
        self.log_box.pack(side="left", fill="both", expand=True)
        self.log_box.tag_configure("ok", foreground="#8fe3a5")
        self.log_box.tag_configure("err", foreground="#ff9d9d")
        self.log_box.tag_configure("head", foreground="#8cc8ff")
        self.log_box.tag_configure("dim", foreground="#8fa3bd")

    def _build_sections(self) -> None:
        ttk = self.ttk
        container = ttk.Frame(self.root, style="TFrame", padding=(20, 6, 20, 6))
        container.pack(fill="both", expand=True)
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)
        self._build_section(container, "all")
        self._build_section(container, "2d")
        self._build_section(container, "3d")
        self._select_section("all")

    def _build_section(self, container, key) -> None:
        ttk = self.ttk
        frame = ttk.Frame(container, style="Card.TFrame", padding=(20, 12))
        frame.grid(row=0, column=0, sticky="nsew")
        self.section_frames[key] = frame
        if key == "all":
            self._populate_everything(frame)
        elif key == "2d":
            self._populate_groups(
                frame, "2d", "Extract 2D Elements",
                "Pick the 2D elements you want: UI screens, HUD, menu art, cards, fonts, recolored "
                "extra attribute portraits and more. Each one is saved as PNG in its own folder, "
                "named with the exact RSX hash the game uses.",
                "Extract 2D Elements")
        else:
            self._populate_groups(
                frame, "3d", "Extract 3D Elements",
                "Pick the 3D elements you want: Bakugan models, playable characters, battlefields, "
                "recolored extra attribute Bakugan and more. Textures are saved as PNG in their own "
                "folder, named with the exact RSX hash the game uses.",
                "Extract 3D Elements")

    def _populate_everything(self, frame) -> None:
        tk = self.tk
        ttk = self.ttk
        # The whole section lives in a scrollable canvas so it can never be
        # clipped on short screens; on normal screens it stretches to fill.
        canvas = tk.Canvas(frame, bg=CARD, highlightthickness=0, bd=0)
        vsb = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas, style="Card.TFrame")
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        ttk.Label(inner, text="Extract Everything", style="CardTitle.TLabel").pack(anchor="w")
        desc_lbl = ttk.Label(
            inner,
            text="One click extracts every texture from your game into friendly folders: 2D elements "
                 "(UI, cards, fonts...) and 3D elements (Bakugan, playable characters, battlefields...), "
                 "including runtime extra attribute variants such as Aquos Dragonoid. "
                 "Every PNG is named with the exact RSX hash the game looks up.",
            style="CardDesc.TLabel", justify="left", wraplength=760)
        desc_lbl.pack(anchor="w", fill="x", pady=(2, 5))
        ttk.Label(inner, text="Your output folder will look like this:", style="MiniHead.TLabel").pack(
            anchor="w", pady=(0, 3))

        # Pack the action row before the expanding preview so it can never be
        # squeezed off when the available height is small.
        bottom = ttk.Frame(inner, style="Card.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(6, 0))
        btn = ttk.Button(bottom, text="Extract Everything", style="Primary.TButton",
                         command=lambda: self._start_extract("all"))
        btn.pack(side="left")
        self.extract_btns["all"] = btn
        self.stateful.append(btn)
        ttk.Label(bottom, text="Runs in the background. You can cancel at any time.",
                  style="Count.TLabel").pack(side="right")

        preview = ttk.Frame(inner, style="Card.TFrame")
        preview.pack(fill="both", expand=True)
        self.preview_tree = ttk.Treeview(preview, style="Folder.Treeview", show="tree",
                                         selectmode="none", height=6)
        pvsb = ttk.Scrollbar(preview, orient="vertical", command=self.preview_tree.yview)
        self.preview_tree.configure(yscrollcommand=pvsb.set)
        pvsb.pack(side="right", fill="y")
        self.preview_tree.pack(side="left", fill="both", expand=True)
        self.preview_tree.tag_configure("bold", font=(self.font_family, 9, "bold"))
        self.preview_tree.tag_configure("sub", font=(self.font_family, 9), foreground=MUTED)
        self._fill_preview()

        layout = {"w": 0, "h": 0, "wrap": 0}

        def sync(_event=None):
            cw = canvas.winfo_width()
            ch = canvas.winfo_height()
            if cw <= 1:
                cw = max(520, inner.winfo_reqwidth())
            if ch <= 1:
                ch = inner.winfo_reqheight()
            target_h = max(ch, inner.winfo_reqheight())
            if abs(cw - layout["w"]) > 1 or abs(target_h - layout["h"]) > 1:
                layout["w"] = cw
                layout["h"] = target_h
                canvas.itemconfigure(win_id, width=cw, height=target_h)
            wrap = max(280, cw - 8)
            if abs(wrap - layout["wrap"]) > 2:
                layout["wrap"] = wrap
                desc_lbl.configure(wraplength=wrap)
            box = canvas.bbox("all")
            if box:
                canvas.configure(scrollregion=box)

        canvas.bind("<Configure>", sync)
        inner.bind("<Configure>", sync)

        def on_wheel(event):
            delta = getattr(event, "delta", 0) or 0
            if not delta:
                return
            try:
                under = self.root.winfo_containing(self.root.winfo_pointerx(),
                                                   self.root.winfo_pointery())
            except Exception:
                under = None
            if under is self.preview_tree:
                return
            canvas.yview_scroll(int(-delta / 120) or (-1 if delta > 0 else 1), "units")

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", on_wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

    def _fill_preview(self) -> None:
        tree = self.preview_tree
        if tree is None:
            return
        try:
            tree.delete(*tree.get_children())
        except Exception:
            pass
        name = self._out_display_name()
        root_id = tree.insert("", "end", text=f"{name}/", open=True, tags=("bold",))
        self.preview_root_id = root_id
        has_sections = False
        for section_key, section_title in (("2d", "2D Elements"), ("3d", "3D Elements")):
            groups = self.groups_2d if section_key == "2d" else self.groups_3d
            if not groups:
                continue
            has_sections = True
            sec_id = tree.insert(root_id, "end", text=f"{section_title}/", open=True, tags=("bold",))
            for g in groups:
                tree.insert(sec_id, "end",
                            text=f"{g['label']}  ->  {_folder_name(g)}/", tags=("sub",))
        if not has_sections:
            tree.insert(root_id, "end", text="(no groups defined)", tags=("sub",))
        tree.insert(root_id, "end", text="manifest.tsv  (list of every extracted PNG)", tags=("sub",))

    def _out_display_name(self) -> str:
        raw = (self.out_var.get() or "").strip()
        if not raw:
            return "Output folder"
        try:
            p = Path(raw)
            return p.name or str(p)
        except Exception:
            return raw

    def _populate_groups(self, frame, key, title, desc, action_text) -> None:
        tk = self.tk
        ttk = self.ttk
        ttk.Label(frame, text=title, style="CardTitle.TLabel").pack(anchor="w")
        desc_lbl = ttk.Label(frame, text=desc, style="CardDesc.TLabel", wraplength=760, justify="left")
        desc_lbl.pack(anchor="w", fill="x", pady=(2, 6))

        def _resize_desc(event):
            w = max(280, event.width - 8)
            if abs(w - int(desc_lbl.cget("wraplength") or 0)) > 2:
                desc_lbl.configure(wraplength=w)

        frame.bind("<Configure>", _resize_desc)

        bar = ttk.Frame(frame, style="Card.TFrame")
        bar.pack(fill="x", pady=(0, 8))
        sel_btn = ttk.Button(bar, text="Select All", command=lambda: self._select_all(key, True))
        sel_btn.pack(side="left")
        clr_btn = ttk.Button(bar, text="Clear", command=lambda: self._select_all(key, False))
        clr_btn.pack(side="left", padx=(8, 0))
        count_lbl = ttk.Label(bar, text="", style="Count.TLabel")
        count_lbl.pack(side="right")
        self.group_count_labels[key] = count_lbl
        self.stateful.extend([sel_btn, clr_btn])

        # Action row is packed before the expanding card area so it stays
        # visible even when the window is short.
        bottom = ttk.Frame(frame, style="Card.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(6, 0))
        btn = ttk.Button(bottom, text=action_text, style="Primary.TButton",
                         command=lambda: self._start_extract(key))
        btn.pack(side="left")
        self.extract_btns[key] = btn
        self.stateful.append(btn)
        ttk.Label(bottom, text="Runs in the background. You can cancel at any time.",
                  style="Count.TLabel").pack(side="right")

        area = ttk.Frame(frame, style="Card.TFrame")
        area.pack(fill="both", expand=True)
        canvas = tk.Canvas(area, bg=CARD, highlightthickness=0, bd=0)
        vsb = ttk.Scrollbar(area, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas, style="Card.TFrame")
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        groups = self.groups_2d if key == "2d" else self.groups_3d
        cards = []
        vars_map = self.group_vars[key]
        for g in groups:
            gid = g["id"]
            var = tk.BooleanVar(value=True)
            vars_map[gid] = var
            card = tk.Frame(inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
            cb = ttk.Checkbutton(card, text=g["label"], variable=var, style="Card.TCheckbutton",
                                 command=lambda k=key: self._refresh_count(k))
            has_desc = bool(g.get("description"))
            cb.pack(anchor="w", fill="x", padx=10, pady=(7, 2 if has_desc else 7))
            desc_label = None
            if has_desc:
                desc_label = ttk.Label(card, text=g["description"], style="CardDesc.TLabel",
                                       justify="left", wraplength=300)
                desc_label.pack(anchor="w", padx=(30, 12), pady=(0, 8))
                desc_label.bind("<Button-1>", lambda e, v=var, k=key: self._toggle_var(v, k))
                desc_label.bind("<Enter>", lambda e, c=card: self._card_hover(c, True))
            card.bind("<Button-1>", lambda e, v=var, k=key: self._toggle_var(v, k))
            card.bind("<Enter>", lambda e, c=card: self._card_hover(c, True))
            card.bind("<Leave>", lambda e, c=card: self._card_leave(c))
            cards.append({"frame": card, "desc": desc_label, "group": g})

        if not groups:
            ttk.Label(inner, text="No groups are defined for this section yet.",
                      style="CardDesc.TLabel").grid(row=0, column=0, sticky="w", padx=8, pady=8)

        state = {"cols": 0}

        def reflow(width):
            if width <= 0:
                width = 760
            cols = max(1, min(4, width // 350))
            if cols == state["cols"]:
                return
            state["cols"] = cols
            for i in range(6):
                inner.columnconfigure(i, weight=1 if i < cols else 0)
            col_w = max(200, (width - 12 * cols) // cols)
            for idx, item in enumerate(cards):
                item["frame"].grid(row=idx // cols, column=idx % cols, sticky="nsew", padx=5, pady=5)
                if item["desc"] is not None:
                    item["desc"].configure(wraplength=max(180, col_w - 52))

        def on_canvas_configure(event):
            canvas.itemconfigure(win_id, width=event.width)
            reflow(event.width)

        def on_inner_configure(event):
            box = canvas.bbox("all")
            if box:
                canvas.configure(scrollregion=box)

        canvas.bind("<Configure>", on_canvas_configure)
        inner.bind("<Configure>", on_inner_configure)

        def on_wheel(event):
            delta = getattr(event, "delta", 0) or 0
            if delta:
                canvas.yview_scroll(int(-delta / 120) or (-1 if delta > 0 else 1), "units")

        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", on_wheel))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        self._refresh_count(key)

    # ------------------------------------------------------- group/card actions
    def _refresh_count(self, key) -> None:
        groups = self.groups_2d if key == "2d" else self.groups_3d
        vs = self.group_vars[key]
        n = 0
        for g in groups:
            var = vs.get(g["id"])
            if var is not None and var.get():
                n += 1
        label = self.group_count_labels.get(key)
        if label is not None:
            label.configure(text=f"{n} of {len(groups)} selected")

    def _select_all(self, key, value: bool) -> None:
        for var in self.group_vars[key].values():
            var.set(value)
        self._refresh_count(key)

    def _toggle_var(self, var, key) -> None:
        var.set(not var.get())
        self._refresh_count(key)

    def _card_hover(self, card, on: bool) -> None:
        try:
            card.configure(highlightbackground=CARD_HOVER if on else BORDER)
        except Exception:
            pass

    def _card_leave(self, card) -> None:
        try:
            self.root.after(25, lambda: self._card_hover_update(card))
        except Exception:
            pass

    def _card_hover_update(self, card) -> None:
        try:
            w = self.root.winfo_containing(self.root.winfo_pointerx(), self.root.winfo_pointery())
        except Exception:
            w = None
        inside = False
        node = w
        while node is not None:
            if node == card:
                inside = True
                break
            node = getattr(node, "master", None)
        self._card_hover(card, inside)

    # ------------------------------------------------------------- folder rows
    def _browse_game(self) -> None:
        start = self.game_var.get().strip() or str(Path.home())
        try:
            chosen = self.filedialog.askdirectory(parent=self.root, initialdir=start,
                                                  title="Select your Bakugan game folder")
        except Exception:
            chosen = self.filedialog.askdirectory(title="Select your Bakugan game folder")
        if chosen:
            self.game_var.set(chosen)

    def _browse_out(self) -> None:
        start = self.out_var.get().strip() or str(Path.home())
        if not Path(start).exists():
            start = str(Path.home())
        try:
            chosen = self.filedialog.askdirectory(parent=self.root, initialdir=start,
                                                  title="Select output folder")
        except Exception:
            chosen = self.filedialog.askdirectory(title="Select output folder")
        if chosen:
            self.out_var.set(chosen)

    def _on_game_changed(self, *_args) -> None:
        self._refresh_pill()

    def _on_out_changed(self, *_args) -> None:
        self._refresh_preview_root()

    def _refresh_pill(self) -> None:
        pill = getattr(self, "pill", None)
        if pill is None:
            return
        value = (self.game_var.get() or "").strip()
        ok = bool(value) and self._valid_game_dir(value)
        if ok:
            pill.configure(text="Game folder detected", style="PillOk.TLabel")
        else:
            pill.configure(text="Game folder not found - choose your game folder", style="PillWarn.TLabel")

    def _refresh_preview_root(self) -> None:
        tree = getattr(self, "preview_tree", None)
        rid = getattr(self, "preview_root_id", None)
        if tree is None or rid is None:
            return
        try:
            tree.item(rid, text=f"{self._out_display_name()}/")
        except Exception:
            pass

    # ------------------------------------------------------------------ tabs
    def _select_section(self, key: str) -> None:
        if self.running:
            return
        if key not in self.section_frames:
            return
        self.active_section = key
        for k, btn in self.tab_buttons.items():
            btn.configure(style="TabActive.TButton" if k == key else "Tab.TButton")
        try:
            self.section_frames[key].tkraise()
        except Exception:
            pass

    # ------------------------------------------------------------------ logging
    def _log(self, line: str, tag=None) -> None:
        box = getattr(self, "log_box", None)
        if box is None:
            return
        try:
            box.configure(state="normal")
            box.insert("end", line + "\n", (tag,) if tag else ())
            box.see("end")
            box.configure(state="disabled")
        except Exception:
            pass

    def _set_log(self, line: str, tag=None) -> None:
        box = getattr(self, "log_box", None)
        if box is None:
            return
        try:
            box.configure(state="normal")
            box.delete("1.0", "end")
            self._log(line, tag)
        except Exception:
            pass

    # --------------------------------------------------------------- extraction
    def _set_controls(self, enabled: bool) -> None:
        st = "normal" if enabled else "disabled"
        for widget in self.stateful:
            try:
                widget.configure(state=st)
            except Exception:
                pass
        try:
            self.cancel_btn.configure(state="disabled" if enabled else "normal")
        except Exception:
            pass

    def _reset_progress(self) -> None:
        try:
            self.progress.stop()
            self.progress.configure(mode="determinate", maximum=1000, value=0)
        except Exception:
            pass
        self.progress_mode = "determinate"

    def _start_extract(self, mode: str) -> None:
        if self.running:
            return
        mb = self.messagebox
        game = (self.game_var.get() or "").strip()
        out = (self.out_var.get() or "").strip()
        if not game:
            mb.showwarning(parent=self.root, title="Game folder missing",
                           message="Choose your Bakugan game folder first (the folder that contains D00.BIN and D00.ARC).")
            return
        if not self._valid_game_dir(game):
            mb.showerror(parent=self.root, title="Game folder not found",
                         message=f"Could not find D00.BIN and D00.ARC in or under:\n\n{game}\n\n"
                                 "Choose your game folder or PS3_GAME\\USRDIR.")
            return
        if not out:
            out = str(self._default_out())
            self.out_var.set(out)
        out_path = Path(out).expanduser()
        try:
            out_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            mb.showerror(parent=self.root, title="Output folder problem",
                         message=f"Could not create the output folder:\n\n{out_path}\n\n{exc}")
            return

        groups = None
        if mode in ("2d", "3d"):
            vs = self.group_vars[mode]
            groups = [g["id"] for g in (self.groups_2d if mode == "2d" else self.groups_3d)
                      if vs.get(g["id"]) is not None and vs[g["id"]].get()]
            if not groups:
                mb.showwarning(parent=self.root, title="Nothing selected",
                               message="Select at least one item to extract, or use Extract Everything.")
                return

        fn = getattr(core, "extract_selection", None)
        if not callable(fn):
            mb.showerror(parent=self.root, title="Extractor not ready",
                         message="The extractor module does not provide extract_selection yet.")
            return

        self.running = True
        self.cancel_event = threading.Event()
        self.progress_state.update({"done": 0, "total": 0, "written": 0, "name": ""})
        self._set_controls(False)
        self._reset_progress()
        self.status_var.set("Scanning...")
        what = {"all": "everything", "2d": "2D elements", "3d": "3D elements"}.get(mode, mode)
        self._set_log(f"Starting extraction ({what})...", "head")

        game_path = Path(game).expanduser()
        self.worker = threading.Thread(
            target=self._worker,
            args=(game_path, out_path, mode),
            kwargs={"groups": groups, "progress": self._progress_cb, "cancel": self.cancel_event},
            daemon=True,
        )
        self.worker.start()

    def _worker(self, game_dir, out_dir, mode, groups=None, progress=None, cancel=None) -> None:
        try:
            stats = core.extract_selection(game_dir, out_dir, mode, groups=groups,
                                           progress=progress, cancel=cancel)
            if not isinstance(stats, dict):
                stats = {}
            self.msg_queue.put(("done", stats))
        except Exception as exc:  # noqa: BLE001
            self.msg_queue.put(("error", f"{type(exc).__name__}: {exc}"))

    def _progress_cb(self, done_entries, total_entries, written, current_name) -> None:
        st = self.progress_state
        st["done"] = done_entries
        st["total"] = total_entries
        st["written"] = written
        st["name"] = str(current_name or "")

    def _schedule_poll(self) -> None:
        try:
            self._after_id = self.root.after(90, self._poll)
        except Exception:
            self._after_id = None

    def _cancel_after(self) -> None:
        aid = self._after_id
        self._after_id = None
        if aid:
            try:
                self.root.after_cancel(aid)
            except Exception:
                pass

    def _on_root_destroy(self, event) -> None:
        if event.widget is self.root:
            self._cancel_after()

    def _poll(self) -> None:
        self._after_id = None
        if self.closing and not (self.worker is not None and self.worker.is_alive()):
            try:
                self.root.destroy()
            except Exception:
                pass
            return
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "done":
                    self._finish(payload)
                elif kind == "error":
                    self._fail(payload)
        except queue.Empty:
            pass
        if self.running:
            self._update_progress()
        self._schedule_poll()

    def _update_progress(self) -> None:
        st = self.progress_state
        total = st["total"]
        name = st["name"]
        if len(name) > 42:
            name = "..." + name[-39:]
        try:
            if total and total > 0:
                if self.progress_mode != "determinate":
                    self.progress.stop()
                    self.progress.configure(mode="determinate", maximum=1000)
                    self.progress_mode = "determinate"
                done = max(0, min(total, st["done"]))
                self.progress.configure(value=done * 1000.0 / total)
                self.status_var.set(f"Scanning... {done}/{total} entries | {st['written']} PNGs | {name}")
            else:
                if self.progress_mode != "indeterminate":
                    self.progress.configure(mode="indeterminate")
                    self.progress.start(12)
                    self.progress_mode = "indeterminate"
                if name:
                    self.status_var.set(f"Scanning... {st['written']} PNGs | {name}")
                else:
                    self.status_var.set(f"Scanning... {st['written']} PNGs")
        except Exception:
            pass

    def _cancel(self) -> None:
        if not self.running:
            return
        self.cancel_event.set()
        try:
            self.cancel_btn.configure(state="disabled")
        except Exception:
            pass
        self.status_var.set("Cancelling... finishing the current file")

    def _finish(self, stats: dict) -> None:
        self.running = False
        canceled = bool(stats.get("canceled"))
        try:
            if self.progress_mode == "indeterminate":
                self.progress.stop()
            self.progress.configure(mode="determinate", maximum=1000)
            if not canceled:
                self.progress.configure(value=1000)
        except Exception:
            pass
        self.progress_mode = "determinate"
        self._set_controls(True)
        if self.closing:
            try:
                self.root.destroy()
            except Exception:
                pass
            return

        written = int(stats.get("written", 0) or 0)
        try:
            elapsed = float(stats.get("elapsed", 0.0) or 0.0)
        except (TypeError, ValueError):
            elapsed = 0.0
        out_dir = str(stats.get("out_dir", "") or self.out_var.get().strip())
        manifest = str(stats.get("manifest_path", "") or "")
        duplicates = int(stats.get("duplicates", 0) or 0)
        decode_failed = int(stats.get("decode_failed", 0) or 0)
        errors = list(stats.get("errors", []) or [])
        group_counts = stats.get("group_counts", {}) or {}
        entries_scanned = stats.get("entries_scanned", 0)
        gtfs_found = stats.get("gtfs_found", 0)
        self.last_out_dir = out_dir or self.last_out_dir

        if canceled:
            self.status_var.set(f"Cancelled: {written} textures written in {elapsed:.1f}s")
        else:
            self.status_var.set(f"Done: {written} textures in {elapsed:.1f}s")

        head = "Extraction cancelled" if canceled else "Extraction complete"
        verb = "cancelled" if canceled else "complete"
        self._log(f"Extraction {verb}: {written} PNG(s) in {elapsed:.1f}s", "head" if canceled else "ok")
        if out_dir:
            self._log(f"Output: {out_dir}", "dim")
        if manifest:
            self._log(f"Manifest: {manifest}", "dim")
        self._log(f"Scanned entries: {entries_scanned}  GTF found: {gtfs_found}  "
                  f"Duplicates skipped: {duplicates}  Decode failed: {decode_failed}", "dim")
        labels = {g["id"]: g["label"] for g in self.groups_all}
        if isinstance(group_counts, dict) and group_counts:
            self._log("Per group:", "dim")
            def _key(kv):
                val = kv[1] if isinstance(kv[1], (int, float)) else 0
                return (-val, str(kv[0]))
            for gid, cnt in sorted(group_counts.items(), key=_key):
                self._log(f"  {labels.get(gid, gid)}: {cnt}")
        if errors:
            self._log(f"Warnings ({len(errors)}):", "err")
            for line in errors[:10]:
                self._log(f"  {line}", "err")
            if len(errors) > 10:
                self._log(f"  ... and {len(errors) - 10} more", "err")
        self._log("Ready.", "dim")

        lines = []
        if canceled:
            lines.append(f"Extraction was cancelled. {written} PNG file(s) were written before stopping.")
        else:
            lines.append(f"Extracted {written} PNG file(s) in {elapsed:.1f} s.")
        lines.append("")
        lines.append("Output folder:")
        lines.append(out_dir or "(none)")
        if manifest:
            lines.append("")
            lines.append("Manifest (list of every PNG):")
            lines.append(manifest)
        if duplicates or decode_failed:
            lines.append("")
            lines.append(f"Skipped duplicates: {duplicates}    Decode failed: {decode_failed}")
        if errors:
            lines.append(f"Warnings: {len(errors)} (see the log below)")
        title = "Extraction cancelled" if canceled else head
        try:
            self.messagebox.showinfo(parent=self.root, title=title, message="\n".join(lines))
        except Exception:
            pass

    def _fail(self, error_text: str) -> None:
        self.running = False
        try:
            if self.progress_mode == "indeterminate":
                self.progress.stop()
            self.progress.configure(mode="determinate", maximum=1000)
        except Exception:
            pass
        self.progress_mode = "determinate"
        self._set_controls(True)
        if self.closing:
            try:
                self.root.destroy()
            except Exception:
                pass
            return
        self.status_var.set("Extraction failed. See the log for details.")
        self._log(f"Error: {error_text}", "err")
        self._log("Ready.", "dim")
        try:
            self.messagebox.showerror(
                parent=self.root, title="Extraction failed",
                message=f"Something went wrong while extracting:\n\n{error_text}\n\n"
                        "Check the selected folders and try again.")
        except Exception:
            pass

    # ------------------------------------------------------------------ actions
    def _open_output(self) -> None:
        out = self.last_out_dir or (self.out_var.get() or "").strip() or str(self._default_out())
        p = Path(out).expanduser()
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.messagebox.showwarning(parent=self.root, title="Output folder",
                                        message=f"Could not open the output folder:\n\n{p}\n\n{exc}")
            return
        if not _open_path(p):
            self.messagebox.showinfo(parent=self.root, title="Output folder",
                                     message=f"Open this folder manually:\n\n{p}")

    def _open_custom(self) -> None:
        dest = self._custom_dir()
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.messagebox.showwarning(parent=self.root, title="custom_textures folder",
                                        message=f"Could not open the custom_textures folder:\n\n{dest}\n\n{exc}")
            return
        if not _open_path(dest):
            self.messagebox.showinfo(parent=self.root, title="custom_textures folder",
                                     message=f"Open this folder manually:\n\n{dest}")

    def _install_pngs(self) -> None:
        mb = self.messagebox
        try:
            paths = self.filedialog.askopenfilenames(
                parent=self.root, title="Select edited PNG file(s) to install",
                filetypes=[("PNG images", "*.png"), ("All files", "*.*")])
        except Exception:
            paths = self.filedialog.askopenfilenames(
                title="Select edited PNG file(s) to install",
                filetypes=[("PNG images", "*.png"), ("All files", "*.*")])
        if not paths:
            return
        dest = self._custom_dir()
        existing = []
        chosen = []
        for raw in paths:
            p = Path(raw)
            m = re.match(r"^[0-9A-Fa-f]{16}", p.name)
            if m and (dest / f"{m.group(0).lower()}.png").exists():
                existing.append(p)
            chosen.append(p)
        if existing:
            names = "\n".join(p.name for p in existing[:8])
            if len(existing) > 8:
                names += f"\n... and {len(existing) - 8} more"
            overwrite = mb.askyesno(
                parent=self.root, title="Overwrite existing textures?",
                message=f"{len(existing)} file(s) already exist in custom_textures:\n\n{names}\n\nOverwrite them?")
            if not overwrite:
                skip = {str(p) for p in existing}
                chosen = [p for p in chosen if str(p) not in skip]
                if not chosen:
                    self._log("Install cancelled: nothing to copy.", "dim")
                    self.status_var.set("Install cancelled.")
                    return
        fn = getattr(core, "copy_to_custom_textures", None)
        if not callable(fn):
            mb.showerror(parent=self.root, title="Installer not ready",
                         message="The extractor module does not provide copy_to_custom_textures.")
            return
        try:
            dest_path, copied, errors = fn([str(p) for p in chosen])
        except Exception as exc:  # noqa: BLE001
            mb.showerror(parent=self.root, title="Install failed",
                         message=f"Could not copy the PNG file(s):\n\n{exc}")
            return
        dest_path = Path(dest_path)
        copied = list(copied or [])
        errors = list(errors or [])
        tag = "ok" if (copied and not errors) else ("err" if (errors and not copied) else None)
        self._log(f"Installed {len(copied)} PNG(s) into {dest_path}", tag)
        for line in errors[:10]:
            self._log(f"  {line}", "err")
        if copied and not errors:
            self.status_var.set(f"Installed {len(copied)} PNG(s) into custom_textures.")
            mb.showinfo(parent=self.root, title="Textures installed",
                        message=f"Installed {len(copied)} PNG file(s) to:\n\n{dest_path}\n\n"
                                "Restart the game to see the change.")
        elif copied and errors:
            self.status_var.set(f"Installed {len(copied)} PNG(s) with {len(errors)} warning(s).")
            mb.showwarning(parent=self.root, title="Installed with warnings",
                           message=f"Installed {len(copied)} PNG file(s) to:\n\n{dest_path}\n\n"
                                   "Some files could not be installed:\n" + "\n".join(errors[:6]))
        else:
            self.status_var.set("Nothing was installed.")
            body = "\n".join(errors[:8]) if errors else "The selection was empty."
            mb.showwarning(parent=self.root, title="Nothing installed",
                           message=f"No files were installed:\n\n{body}")

    # -------------------------------------------------------------------- close
    def _on_close(self) -> None:
        if self.running and not self.closing:
            self.closing = True
            self.cancel_event.set()
            self.status_var.set("Cancelling... closing when the worker stops")
            try:
                self.cancel_btn.configure(state="disabled")
            except Exception:
                pass
            return
        try:
            self.root.destroy()
        except Exception:
            pass


def run_gui(initial_game=None, initial_out=None) -> int:
    _enable_dpi_awareness()
    try:
        import tkinter as tk
    except ImportError as exc:
        print(f"Tkinter is not available: {exc}")
        return 1
    try:
        root = tk.Tk()
    except Exception as exc:
        print(f"Could not start the GUI: {exc}")
        return 1
    _App(root, initial_game=initial_game, initial_out=initial_out)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(run_gui())
