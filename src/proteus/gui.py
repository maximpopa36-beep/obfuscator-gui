"""Tkinter desktop GUI for Proteus.

The GUI is deliberately a thin client over the same ``Config`` and
``ObfuscationPipeline`` objects used by the CLI.  It never re-implements
obfuscation logic; it only edits configuration, runs a build in a worker thread,
and mirrors the pipeline log into a text pane.

Tkinter ships with CPython, so the GUI adds no dependencies.  A display is of
course required; ``proteus gui`` reports a clear error on headless machines.
"""

from __future__ import annotations

import csv
import difflib
import json
import logging
import os
import queue
import secrets
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Mapping

from .core.config import Config, ValidationConfig
from .core.errors import ConfigError, ProteusError
from .core.mapping import compare_mappings, mapping_entries
from .core.modes import ModePreset, get_mode, mode_names
from .core.pipeline import ObfuscationPipeline
from .core.registry import PluginDescription, default_registry
from .i18n import LANGUAGES, get_language, set_language, tr, translate_widgets

PASS_ORDER = ("flatten", "rename", "opaque", "strings")
PASS_LABELS = {
    "flatten": "Control-flow flattening (conservative)",
    "rename": "Identifier renaming",
    "opaque": "Opaque predicates / dead code",
    "strings": "String encryption (chunked, polymorphic)",
}
RECENT_LIMIT = 10
HISTORY_LIMIT = 30
PROFILE_VERSION = 1

BG = "#eef2f7"
CARD = "#ffffff"
TEXT = "#172033"
MUTED = "#667085"
ACCENT = "#2563eb"
ACCENT_ACTIVE = "#1d4ed8"
BORDER = "#d7dee8"


class _QueueHandler(logging.Handler):
    """Send log records to the Tk event loop without touching Tk off-thread."""

    def __init__(self, sink: queue.Queue[tuple[Any, ...]]) -> None:
        super().__init__()
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.sink.put(("log", record.levelno, self.format(record)))
        except Exception:  # pragma: no cover - logging must never crash a build
            self.handleError(record)


class ProteusGUI:
    def __init__(self, root: tk.Tk, *, language: str | None = None) -> None:
        self.root = root
        self.root.title("Proteus — obfuscation pipeline")
        self.root.geometry("1180x760")
        self.root.minsize(940, 620)

        self.registry = default_registry()
        self.descriptions: dict[str, PluginDescription] = {
            item.language: item for item in self.registry.describe()
        }
        self._queue: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._running = False
        self._active_config: Config | None = None
        self._widgets_to_lock: list[tk.Widget] = []
        self._previews: dict[str, tuple[Path, str]] = {}
        self._last_mapping_path: Path | None = None
        self._active_state: dict[str, Any] | None = None
        self._state_path = Path.home() / ".proteus" / "gui.json"
        self._state = self._load_state()
        self._ui_language = set_language(
            language or str(self._state.get("ui_language", "en"))
        )
        self._status_key = "Idle"

        self._create_variables()
        self._build_ui()
        translate_widgets(self.root)
        self.root.title(tr("Proteus — obfuscation pipeline"))
        self._apply_mode(get_mode(self.mode_var.get()))
        self._refresh_profiles()
        self._refresh_recent()
        last = self._state.get("last")
        if isinstance(last, Mapping):
            try:
                self._apply_state(last)
            except (KeyError, TypeError, ValueError):
                pass
        self._update_language_info()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._append_log(tr("Ready. Choose an input directory, a language, and a mode."))

    # ------------------------------------------------------------------ state

    def _create_variables(self) -> None:
        self.config_var = tk.StringVar()
        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.language_var = tk.StringVar(value="python")
        self.mode_var = tk.StringVar(value="balanced")
        self.seed_var = tk.StringVar()
        self.mapping_var = tk.StringVar()

        self.pass_vars = {name: tk.BooleanVar(value=False) for name in PASS_ORDER}

        self.rename_locals_var = tk.BooleanVar(value=True)
        self.rename_parameters_var = tk.BooleanVar(value=True)
        self.rename_members_var = tk.BooleanVar(value=False)
        self.rename_classes_var = tk.BooleanVar(value=False)
        self.rename_module_symbols_var = tk.BooleanVar(value=False)
        self.rename_module_variables_var = tk.BooleanVar(value=False)
        self.rename_skip_dynamic_var = tk.BooleanVar(value=True)
        self.rename_preserve_var = tk.StringVar(value="main, self, cls")
        self.rename_patterns_var = tk.StringVar(value="__*__")

        self.strings_min_length_var = tk.StringVar(value="1")
        self.strings_codec_var = tk.StringVar(value="hmac")
        self.strings_chunk_size_var = tk.StringVar(value="16")
        self.strings_variants_var = tk.StringVar(value="3")
        self.opaque_probability_var = tk.StringVar(value="0.25")
        self.flatten_min_statements_var = tk.StringVar(value="3")

        self.validation_compile_var = tk.BooleanVar(value=True)
        self.validation_command_var = tk.StringVar()
        self.validation_timeout_var = tk.StringVar(value="120")
        self.overwrite_var = tk.BooleanVar(value=True)
        self.fail_fast_var = tk.BooleanVar(value=True)

        self.status_var = tk.StringVar(value=tr("Idle"))
        self.language_info_var = tk.StringVar()
        self.profile_var = tk.StringVar()
        self.recent_var = tk.StringVar()
        self.preview_var = tk.StringVar()
        self.preview_diff_var = tk.BooleanVar(value=True)

    # --------------------------------------------------------------------- UI

    def _configure_theme(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:  # pragma: no cover - depends on the Tk build
            pass
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure(
            "Card.TLabel", background=CARD, foreground=TEXT, font=("Segoe UI", 10)
        )
        style.configure(
            "Field.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9)
        )
        style.configure(
            "Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9)
        )
        style.configure(
            "Subtitle.TLabel",
            background=BG,
            foreground=MUTED,
            font=("Segoe UI", 9),
        )
        style.configure(
            "Section.TLabel",
            background=CARD,
            foreground=TEXT,
            font=("Segoe UI Semibold", 11),
        )
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            padding=(14, 9),
            borderwidth=0,
            focusthickness=0,
            font=("Segoe UI Semibold", 10),
        )
        style.map(
            "Accent.TButton",
            background=[("active", ACCENT_ACTIVE), ("disabled", "#94a3b8")],
            foreground=[("disabled", "#f8fafc")],
        )
        style.configure(
            "Ghost.TButton",
            background=CARD,
            foreground=TEXT,
            padding=(9, 6),
            borderwidth=1,
        )
        style.map("Ghost.TButton", background=[("active", "#eef2f7")])
        style.configure("TButton", padding=(10, 6), font=("Segoe UI", 9))
        style.configure("TEntry", padding=5)
        style.configure("TCombobox", padding=4)
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            padding=(16, 8),
            background="#e4e9f0",
            foreground=MUTED,
            font=("Segoe UI", 9),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", CARD)],
            foreground=[("selected", ACCENT)],
        )
        style.configure("TLabelframe", background=BG, bordercolor=BORDER)
        style.configure(
            "TLabelframe.Label",
            background=BG,
            foreground=TEXT,
            font=("Segoe UI Semibold", 10),
        )

    def _build_ui(self) -> None:
        self._configure_theme()
        self.root.configure(background=BG)
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=18, pady=16)

        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", pady=(0, 12))
        tk.Label(
            header, text="Proteus", bg=BG, fg=TEXT, font=("Segoe UI Semibold", 22)
        ).pack(side="left")
        tk.Label(
            header,
            text="source obfuscation pipeline",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 10),
        ).pack(side="left", padx=(8, 0), pady=(9, 0))
        self.status_label = tk.Label(
            header, textvariable=self.status_var, bg=BG, fg=MUTED, font=("Segoe UI", 10)
        )
        self.status_label.pack(side="right", pady=(9, 0))
        self.ui_language_var = tk.StringVar(
            value=LANGUAGES.get(get_language(), LANGUAGES["en"])
        )
        self.ui_language_combo = ttk.Combobox(
            header,
            textvariable=self.ui_language_var,
            values=list(LANGUAGES.values()),
            state="readonly",
            width=10,
        )
        self.ui_language_combo.pack(side="right", padx=(0, 14), pady=(5, 0))
        self.ui_language_combo.bind(
            "<<ComboboxSelected>>", self._on_ui_language_change
        )

        paned = ttk.Panedwindow(outer, orient="horizontal")
        paned.pack(fill="both", expand=True)
        sidebar = ttk.Frame(paned, width=360)
        workspace = ttk.Frame(paned)
        paned.add(sidebar, weight=0)
        paned.add(workspace, weight=1)
        self._build_sidebar(sidebar)
        self._build_workspace(workspace)

    def _build_sidebar(self, parent: ttk.Frame) -> None:
        canvas = tk.Canvas(parent, bg=BG, highlightthickness=0, width=360)
        scroll = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        inner = tk.Frame(canvas, bg=BG)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(window, width=event.width),
        )

        def scroll_wheel(event: tk.Event[Any]) -> None:
            canvas.yview_scroll(int(-event.delta / 120), "units")

        def bind_wheel(_event: tk.Event[Any]) -> None:
            canvas.bind_all("<MouseWheel>", scroll_wheel)

        def unbind_wheel(_event: tk.Event[Any]) -> None:
            canvas.unbind_all("<MouseWheel>")

        canvas.bind("<Enter>", bind_wheel)
        canvas.bind("<Leave>", unbind_wheel)

        project = self._card(inner, "Project")
        self._field_entry(
            project,
            "Input file or directory",
            self.input_var,
            [("Folder", self._browse_input_dir), ("File", self._browse_input_file)],
        )
        self._field_entry(
            project,
            "Output directory",
            self.output_var,
            [("Browse", self._browse_output)],
        )
        language_combo = self._field_combo(
            project,
            "Language",
            self.language_var,
            sorted(self.descriptions) or ["python"],
        )
        language_combo.bind("<<ComboboxSelected>>", self._update_language_info)
        self.language_info_label = ttk.Label(
            project,
            textvariable=self.language_info_var,
            style="Muted.TLabel",
            wraplength=300,
        )
        self.language_info_label.pack(anchor="w", pady=(0, 8))

        self.mode_combo = self._field_combo(
            project, "Mode", self.mode_var, list(mode_names())
        )
        self.mode_combo.bind("<<ComboboxSelected>>", self._on_mode_change)
        self.mode_help = ttk.Label(
            project, text="", style="Muted.TLabel", wraplength=300
        )
        self.mode_help.pack(anchor="w", pady=(0, 2))

        build = self._card(inner, "Build")
        self._field_entry(
            build, "Seed", self.seed_var, [("Generate", self._generate_seed)]
        )
        self._field_entry(
            build,
            "Mapping file",
            self.mapping_var,
            [("Browse", self._browse_mapping), ("View", self._show_mapping)],
        )
        self.run_button = ttk.Button(
            build, text="Run build", style="Accent.TButton", command=self._run_clicked
        )
        self.run_button.pack(fill="x", pady=(4, 6))
        self.dry_run_button = ttk.Button(
            build, text="Dry run", style="Ghost.TButton", command=self._dry_run_clicked
        )
        self.dry_run_button.pack(fill="x")
        ttk.Button(
            build,
            text="Open output folder",
            style="Ghost.TButton",
            command=self._open_output,
        ).pack(fill="x", pady=(6, 0))
        self._widgets_to_lock.extend([self.run_button, self.dry_run_button])

        ttk.Label(
            inner,
            text=(
                "The seed and mapping are build secrets. "
                "Do not publish them with the output."
            ),
            style="Subtitle.TLabel",
            wraplength=320,
            justify="left",
        ).pack(anchor="w", padx=2, pady=(2, 12))

    def _build_workspace(self, parent: ttk.Frame) -> None:
        notebook = ttk.Notebook(parent)
        notebook.pack(fill="both", expand=True)
        preview_tab = ttk.Frame(notebook, padding=10)
        log_tab = ttk.Frame(notebook, padding=10)
        history_tab = ttk.Frame(notebook, padding=10)
        settings_tab = ttk.Frame(notebook, padding=10)
        notebook.add(preview_tab, text="Preview")
        notebook.add(log_tab, text="Log")
        notebook.add(history_tab, text="History")
        notebook.add(settings_tab, text="Settings")
        self.right_notebook = notebook
        self.preview_tab = preview_tab
        self.history_tab = history_tab
        self._build_preview(preview_tab)
        self._build_log(log_tab)
        self._build_history(history_tab)
        self._build_settings(settings_tab)

    def _build_settings(self, parent: ttk.Frame) -> None:
        notebook = ttk.Notebook(parent)
        notebook.pack(fill="both", expand=True)
        project = ttk.Frame(notebook, padding=14)
        passes = ttk.Frame(notebook, padding=14)
        options = ttk.Frame(notebook, padding=14)
        validation = ttk.Frame(notebook, padding=14)
        notebook.add(project, text="Config & profiles")
        notebook.add(passes, text="Passes")
        notebook.add(options, text="Options")
        notebook.add(validation, text="Validation")
        self._build_settings_project_tab(project)
        self._build_passes_tab(passes)
        self._build_options_tab(options)
        self._build_validation_tab(validation)

    def _card(self, parent: tk.Widget, title: str) -> ttk.Frame:
        outer = tk.Frame(
            parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        outer.pack(fill="x", pady=(0, 12))
        body = ttk.Frame(outer, style="Card.TFrame", padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=title, style="Section.TLabel").pack(
            anchor="w", pady=(0, 10)
        )
        return body

    def _field_entry(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        buttons: list[tuple[str, Any]],
    ) -> ttk.Frame:
        ttk.Label(parent, text=label, style="Field.TLabel").pack(anchor="w")
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill="x", pady=(4, 10))
        ttk.Entry(row, textvariable=variable).pack(
            side="left", fill="x", expand=True
        )
        for text, command in buttons:
            ttk.Button(
                row, text=text, style="Ghost.TButton", command=command
            ).pack(side="left", padx=(4, 0))
        return row

    def _field_combo(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        values: list[str],
    ) -> ttk.Combobox:
        ttk.Label(parent, text=label, style="Field.TLabel").pack(anchor="w")
        combo = ttk.Combobox(
            parent, textvariable=variable, values=values, state="readonly"
        )
        combo.pack(fill="x", pady=(4, 10))
        return combo

    def _build_settings_project_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(1, weight=1)

        ttk.Label(
            tab,
            text="Configuration file",
            font=("Segoe UI Semibold", 11),
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        ttk.Label(tab, text="Path").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.config_var).grid(
            row=1, column=1, sticky="ew", padx=6, pady=4
        )
        config_buttons = ttk.Frame(tab)
        config_buttons.grid(row=1, column=2, sticky="w")
        load_button = ttk.Button(
            config_buttons, text="Load", command=self._load_config
        )
        load_button.pack(side="left")
        save_button = ttk.Button(
            config_buttons, text="Save", command=self._save_config
        )
        save_button.pack(side="left", padx=(4, 0))
        self._widgets_to_lock.extend([load_button, save_button])

        ttk.Label(tab, text="Recent config").grid(row=2, column=0, sticky="w", pady=4)
        self.recent_combo = ttk.Combobox(
            tab, textvariable=self.recent_var, state="readonly"
        )
        self.recent_combo.grid(
            row=2, column=1, columnspan=2, sticky="ew", padx=6, pady=4
        )
        self.recent_combo.bind("<<ComboboxSelected>>", self._open_recent_config)

        ttk.Separator(tab).grid(row=3, column=0, columnspan=3, sticky="ew", pady=12)

        ttk.Label(
            tab, text="Profiles", font=("Segoe UI Semibold", 11)
        ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(0, 6))
        ttk.Label(tab, text="Profile").grid(row=5, column=0, sticky="w", pady=4)
        self.profile_combo = ttk.Combobox(
            tab, textvariable=self.profile_var, state="readonly"
        )
        self.profile_combo.grid(
            row=5, column=1, columnspan=2, sticky="ew", padx=6, pady=4
        )
        profile_buttons = ttk.Frame(tab)
        profile_buttons.grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(6, 0)
        )
        ttk.Button(profile_buttons, text="Apply", command=self._apply_profile).pack(
            side="left"
        )
        ttk.Button(
            profile_buttons, text="Save as...", command=self._save_profile
        ).pack(side="left", padx=(4, 0))
        ttk.Button(
            profile_buttons, text="Delete", command=self._delete_profile
        ).pack(side="left", padx=(4, 0))

        ttk.Label(
            tab,
            text=(
                "Profiles store the current form settings in ~/.proteus/gui.json. "
                "They do not contain generated output or the mapping table."
            ),
            foreground=MUTED,
            wraplength=620,
        ).grid(row=7, column=0, columnspan=3, sticky="w", pady=(14, 0))

    def _build_passes_tab(self, tab: ttk.Frame) -> None:
        ttk.Label(
            tab,
            text="Passes run in a safe canonical order: flatten → rename → opaque → strings.",
            wraplength=560,
        ).pack(anchor="w", pady=(0, 10))
        for name in PASS_ORDER:
            check = ttk.Checkbutton(
                tab, text=f"{PASS_LABELS[name]}  [{name}]", variable=self.pass_vars[name]
            )
            check.pack(anchor="w", pady=4)
            self._widgets_to_lock.append(check)
        ttk.Label(
            tab,
            text="The plugin rejects any pass it does not implement before writing files.",
            foreground="#555555",
            wraplength=560,
        ).pack(anchor="w", pady=(14, 0))

    def _build_options_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(1, weight=1)

        rename_box = ttk.LabelFrame(tab, text="Rename", padding=10)
        rename_box.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        rename_box.columnconfigure(1, weight=1)
        ttk.Checkbutton(
            rename_box, text="Rename locals and parameters", variable=self.rename_locals_var
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            rename_box,
            text="Rename module functions/classes (closed world)",
            variable=self.rename_module_symbols_var,
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            rename_box,
            text="Rename module variables (highest risk)",
            variable=self.rename_module_variables_var,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            rename_box,
            text="Skip modules using eval/exec/globals/locals/vars",
            variable=self.rename_skip_dynamic_var,
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            rename_box,
            text="Rename private fields/methods (Java, C#)",
            variable=self.rename_members_var,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            rename_box,
            text="Rename parameters (C#)",
            variable=self.rename_parameters_var,
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            rename_box,
            text="Rename classes (Java, closed world)",
            variable=self.rename_classes_var,
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=2)

        ttk.Label(rename_box, text="Preserve names").grid(row=7, column=0, sticky="w", pady=4)
        ttk.Entry(rename_box, textvariable=self.rename_preserve_var).grid(
            row=7, column=1, sticky="ew", padx=(6, 0), pady=4
        )
        ttk.Label(rename_box, text="Preserve patterns").grid(
            row=8, column=0, sticky="w", pady=4
        )
        ttk.Entry(rename_box, textvariable=self.rename_patterns_var).grid(
            row=8, column=1, sticky="ew", padx=(6, 0), pady=4
        )
        ttk.Label(
            rename_box, text="Comma-separated.  Patterns use shell globs.", foreground="#555555"
        ).grid(row=9, column=0, columnspan=2, sticky="w")

        strings_box = ttk.LabelFrame(tab, text="Strings", padding=10)
        strings_box.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        strings_box.columnconfigure(1, weight=1)
        ttk.Label(strings_box, text="Minimum length").grid(row=0, column=0, sticky="w")
        ttk.Entry(strings_box, textvariable=self.strings_min_length_var, width=10).grid(
            row=0, column=1, sticky="w", padx=(6, 0)
        )
        ttk.Label(strings_box, text="Codec").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Combobox(
            strings_box,
            textvariable=self.strings_codec_var,
            values=("hmac", "xor"),
            state="readonly",
            width=10,
        ).grid(row=1, column=1, sticky="w", padx=(6, 0), pady=(6, 0))
        ttk.Label(strings_box, text="Chunk size (bytes, 0 = off)").grid(
            row=2, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(strings_box, textvariable=self.strings_chunk_size_var, width=10).grid(
            row=2, column=1, sticky="w", padx=(6, 0), pady=(6, 0)
        )
        ttk.Label(strings_box, text="Decoder variants").grid(
            row=3, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Entry(strings_box, textvariable=self.strings_variants_var, width=10).grid(
            row=3, column=1, sticky="w", padx=(6, 0), pady=(6, 0)
        )
        ttk.Label(
            strings_box,
            text=(
                "hmac: HMAC-SHA256 stream cipher (default).  xor: legacy XOR + "
                "Base64.  Both are reversible; neither replaces real encryption."
            ),
            foreground="#555555",
            wraplength=560,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(
            strings_box,
            text=(
                "Strings are split into encrypted chunks and decoded by one of "
                "several polymorphic runtime decoders.  Chunking and variants "
                "raise analysis cost but do not make a local secret unobtainable."
            ),
            foreground="#555555",
            wraplength=560,
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

        opaque_box = ttk.LabelFrame(tab, text="Opaque predicates", padding=10)
        opaque_box.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        opaque_box.columnconfigure(1, weight=1)
        ttk.Label(opaque_box, text="Probability (0..1)").grid(row=0, column=0, sticky="w")
        ttk.Entry(opaque_box, textvariable=self.opaque_probability_var, width=10).grid(
            row=0, column=1, sticky="w", padx=(6, 0)
        )

        flatten_box = ttk.LabelFrame(tab, text="Flattening", padding=10)
        flatten_box.grid(row=3, column=0, sticky="ew")
        flatten_box.columnconfigure(1, weight=1)
        ttk.Label(flatten_box, text="Minimum statements").grid(row=0, column=0, sticky="w")
        ttk.Entry(flatten_box, textvariable=self.flatten_min_statements_var, width=10).grid(
            row=0, column=1, sticky="w", padx=(6, 0)
        )

    def _build_validation_tab(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(1, weight=1)
        ttk.Checkbutton(
            tab,
            text="Re-parse / compile generated files",
            variable=self.validation_compile_var,
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(
            tab, text="Overwrite existing output", variable=self.overwrite_var
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(
            tab, text="Stop after the first file error", variable=self.fail_fast_var
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=4)

        ttk.Label(tab, text="Validation command").grid(row=3, column=0, sticky="w", pady=(12, 4))
        ttk.Entry(tab, textvariable=self.validation_command_var).grid(
            row=3, column=1, sticky="ew", padx=6, pady=(12, 4)
        )
        ttk.Label(tab, text="Timeout (seconds)").grid(row=4, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.validation_timeout_var, width=10).grid(
            row=4, column=1, sticky="w", padx=6, pady=4
        )
        ttk.Label(
            tab,
            text=(
                "The command runs with the output directory as cwd and shell=True. "
                "Only run configuration files you trust."
            ),
            foreground="#555555",
            wraplength=560,
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(12, 0))

    def _build_log(self, parent: ttk.Frame) -> None:
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill="x", pady=(0, 8))

        ttk.Button(
            toolbar, text="Clear log", style="Ghost.TButton", command=self._clear_log
        ).pack(side="left")
        ttk.Button(
            toolbar, text="Mapping viewer", style="Ghost.TButton",
            command=self._show_mapping,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            toolbar, text="Plugins", style="Ghost.TButton", command=self._show_plugins
        ).pack(side="right")

        frame = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        frame.pack(fill="both", expand=True)
        self.log_text = tk.Text(
            frame,
            wrap="word",
            state="disabled",
            font=("Consolas", 9),
            background="#101418",
            foreground="#d6dde6",
            insertbackground="#d6dde6",
            borderwidth=0,
            padx=10,
            pady=8,
        )
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.log_text.tag_configure("warning", foreground="#e5b567")
        self.log_text.tag_configure("error", foreground="#ff7b72")
        self.log_text.tag_configure("success", foreground="#7ee787")

    def _build_history(self, parent: ttk.Frame) -> None:
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill="x", pady=(0, 8))
        ttk.Button(
            toolbar,
            text="Load settings",
            style="Ghost.TButton",
            command=self._history_load,
        ).pack(side="left")
        ttk.Button(
            toolbar,
            text="Open output",
            style="Ghost.TButton",
            command=self._history_open_output,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            toolbar,
            text="View mapping",
            style="Ghost.TButton",
            command=self._history_view_mapping,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            toolbar,
            text="Compare with previous build",
            style="Ghost.TButton",
            command=self._history_compare,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            toolbar,
            text="Clear history",
            style="Ghost.TButton",
            command=self._history_clear,
        ).pack(side="right")

        columns = ("time", "language", "mode", "status", "files", "output")
        headings = {
            "time": "When",
            "language": "Language",
            "mode": "Mode",
            "status": "Status",
            "files": "Files",
            "output": "Output",
        }
        widths = {
            "time": 130,
            "language": 90,
            "mode": 100,
            "status": 90,
            "files": 55,
            "output": 280,
        }
        frame = tk.Frame(
            parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="browse")
        for column in columns:
            tree.heading(column, text=headings[column])
            tree.column(
                column,
                width=widths[column],
                stretch=column == "output",
            )
        tree.tag_configure("failed", foreground="#b00020")
        tree.tag_configure("dry", foreground="#7a4b00")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        tree.bind("<Double-1>", lambda _event: self._history_load())
        self.history_tree = tree

        ttk.Label(
            parent,
            text=(
                "History stores build settings and paths only (no generated code). "
                "Load settings restores the exact form state of a past build."
            ),
            style="Subtitle.TLabel",
            wraplength=620,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))
        self._refresh_history()

    def _refresh_history(self) -> None:
        if not hasattr(self, "history_tree"):
            return
        tree = self.history_tree
        tree.delete(*tree.get_children())
        history = self._state.get("history", [])
        if not isinstance(history, list):
            return
        for index, entry in enumerate(history):
            if not isinstance(entry, Mapping):
                continue
            status = str(entry.get("status", "ok"))
            if entry.get("dry_run"):
                tag = "dry"
                label = tr("dry run")
            elif status == "failed":
                tag = "failed"
                label = tr("failed")
            else:
                tag = ""
                label = tr("ok")
            files = entry.get("files")
            files_label = (
                tr("{files} file(s)", files=files) if isinstance(files, int) else "-"
            )
            tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    entry.get("time", ""),
                    entry.get("language", ""),
                    entry.get("mode", "") or tr("custom"),
                    label,
                    files_label,
                    entry.get("output", ""),
                ),
                tags=(tag,) if tag else (),
            )

    def _history_entry(self) -> Mapping[str, Any] | None:
        if not hasattr(self, "history_tree"):
            return None
        selection = self.history_tree.selection()
        if not selection:
            messagebox.showinfo(
                tr("Build history"), tr("Select a build in the history list first.")
            )
            return None
        history = self._state.get("history", [])
        try:
            entry = history[int(selection[0])]
        except (IndexError, TypeError, ValueError):
            return None
        return entry if isinstance(entry, Mapping) else None

    def _history_load(self) -> None:
        entry = self._history_entry()
        if entry is None:
            return
        state = entry.get("state")
        if not isinstance(state, Mapping):
            messagebox.showinfo(
                tr("Build history"), tr("This history entry has no saved settings.")
            )
            return
        try:
            self._apply_state(state)
        except (KeyError, TypeError, ValueError) as exc:
            messagebox.showerror(tr("Cannot load build settings"), str(exc))
            return
        self._update_language_info()
        self._append_log(
            tr(
                "Loaded build settings from {time}.",
                time=entry.get("time", "history"),
            )
        )

    def _history_open_output(self) -> None:
        entry = self._history_entry()
        if entry is None:
            return
        raw = entry.get("output")
        if not isinstance(raw, str) or not raw:
            return
        path = Path(raw).expanduser()
        if not path.is_dir():
            messagebox.showinfo(
                tr("Output folder"),
                tr(
                    "The output directory from this build no longer exists:\n{path}",
                    path=path,
                ),
            )
            return
        _open_in_file_manager(path)

    def _history_view_mapping(self) -> None:
        entry = self._history_entry()
        if entry is None:
            return
        raw = entry.get("mapping")
        if not isinstance(raw, str) or not raw:
            messagebox.showinfo(
                tr("Mapping viewer"), tr("This build did not write a mapping file.")
            )
            return
        path = Path(raw).expanduser()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, Mapping):
                raise ValueError(tr("the mapping file must contain a JSON object"))
            entries = mapping_entries(payload)
        except FileNotFoundError:
            messagebox.showinfo(
                tr("Mapping viewer"),
                tr("Mapping file not found:\n{path}", path=path),
            )
            return
        except (OSError, ValueError, ProteusError) as exc:
            messagebox.showerror(tr("Cannot read mapping"), str(exc))
            return
        _MappingWindow(self.root, path, entries, payload)

    def _history_compare(self) -> None:
        history = self._state.get("history", [])
        if not isinstance(history, list):
            return
        selection = (
            self.history_tree.selection() if hasattr(self, "history_tree") else ()
        )
        start = 0
        if selection:
            try:
                start = int(selection[0])
            except (TypeError, ValueError):
                start = 0
        after = self._mapping_history_entry(history, start)
        before = self._mapping_history_entry(history, start + 1)
        if after is None:
            messagebox.showinfo(
                tr("Build history"), tr("This build has no mapping file.")
            )
            return
        if before is None:
            messagebox.showinfo(
                tr("Build history"),
                tr("There is no previous build with a mapping file."),
            )
            return
        after_path = Path(str(after.get("mapping"))).expanduser()
        before_path = Path(str(before.get("mapping"))).expanduser()
        try:
            before_payload = json.loads(before_path.read_text(encoding="utf-8"))
            after_payload = json.loads(after_path.read_text(encoding="utf-8"))
            if not isinstance(before_payload, Mapping) or not isinstance(
                after_payload, Mapping
            ):
                raise ValueError(tr("The mapping file must contain a JSON object."))
            comparison = compare_mappings(before_payload, after_payload)
        except FileNotFoundError as exc:
            messagebox.showinfo(tr("Mapping viewer"), str(exc))
            return
        except (OSError, ValueError, ProteusError) as exc:
            messagebox.showerror(tr("Cannot compare mappings"), str(exc))
            return
        _MappingCompareWindow(self.root, before_path, after_path, comparison)

    @staticmethod
    def _mapping_history_entry(
        history: list[Any], start: int
    ) -> Mapping[str, Any] | None:
        for index in range(start, len(history)):
            entry = history[index]
            if not isinstance(entry, Mapping):
                continue
            mapping = entry.get("mapping")
            if isinstance(mapping, str) and mapping:
                return entry
        return None

    def _history_clear(self) -> None:
        if not self._state.get("history"):
            return
        if not messagebox.askyesno(
            tr("Build history"), tr("Remove all build history entries?")
        ):
            return
        self._state["history"] = []
        self._save_state()
        self._refresh_history()

    def _record_history(
        self, result: Any, config: Config | None, status: str
    ) -> None:
        entry = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "language": result.language if result is not None else (
                config.language if config else ""
            ),
            "mode": config.mode if config else None,
            "passes": list(config.passes) if config else [],
            "dry_run": bool(result.dry_run) if result is not None else False,
            "status": status,
            "files": len(result.files) if result is not None else 0,
            "errors": len(result.errors) if result is not None else 0,
            "seed": result.seed if result is not None else "",
            "output": str(config.output) if config else "",
            "mapping": (
                str(result.mapping_path)
                if result is not None and result.mapping_path is not None
                else (str(config.mapping) if config and config.mapping else "")
            ),
            "state": self._active_state or self._form_state(),
        }
        history = self._state.get("history")
        if not isinstance(history, list):
            history = []
        history.insert(0, entry)
        self._state["history"] = history[:HISTORY_LIMIT]
        self._save_state()
        self._refresh_history()

    def _build_preview(self, parent: ttk.Frame) -> None:
        toolbar = ttk.Frame(parent)
        toolbar.pack(fill="x", pady=(0, 6))
        ttk.Label(toolbar, text="File").pack(side="left")
        self.preview_combo = ttk.Combobox(
            toolbar, textvariable=self.preview_var, state="readonly", width=30
        )
        self.preview_combo.pack(side="left", padx=(6, 6))
        self.preview_combo.bind("<<ComboboxSelected>>", self._show_preview)
        ttk.Checkbutton(
            toolbar,
            text="Diff vs source",
            variable=self.preview_diff_var,
            command=self._show_preview,
        ).pack(side="left")
        ttk.Button(toolbar, text="Copy", command=self._copy_preview).pack(side="right")

        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        self.preview_text = tk.Text(
            frame,
            wrap="none",
            state="disabled",
            font=("Consolas", 9),
            background="#f6f8fa",
            foreground="#1f2328",
        )
        yscroll = ttk.Scrollbar(frame, orient="vertical", command=self.preview_text.yview)
        xscroll = ttk.Scrollbar(frame, orient="horizontal", command=self.preview_text.xview)
        self.preview_text.configure(
            yscrollcommand=yscroll.set, xscrollcommand=xscroll.set
        )
        self.preview_text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.preview_text.tag_configure("add", foreground="#116329", background="#e6ffec")
        self.preview_text.tag_configure("del", foreground="#82071e", background="#ffebe9")
        self.preview_text.tag_configure("hunk", foreground="#0550ae")
        self.preview_text.tag_configure("meta", foreground="#57606a")
        self._set_preview_text(
            tr("Run a build or a dry run to see generated code and a diff.")
        )

    # --------------------------------------------------------------- state

    def _load_state(self) -> dict[str, Any]:
        default_language = os.environ.get("PROTEUS_LANG", "en").strip().lower()
        if default_language not in LANGUAGES:
            default_language = "en"
        default: dict[str, Any] = {
            "version": PROFILE_VERSION,
            "profiles": {},
            "recent": [],
            "history": [],
            "last": None,
            "ui_language": default_language,
        }
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default
        if not isinstance(raw, Mapping):
            return default
        profiles_raw = raw.get("profiles")
        profiles = (
            {
                str(name): dict(value)
                for name, value in profiles_raw.items()
                if isinstance(value, Mapping)
            }
            if isinstance(profiles_raw, Mapping)
            else {}
        )
        recent_raw = raw.get("recent")
        recent = (
            [str(item) for item in recent_raw if isinstance(item, str)]
            if isinstance(recent_raw, list)
            else []
        )
        history_raw = raw.get("history")
        history = (
            [dict(item) for item in history_raw if isinstance(item, Mapping)]
            if isinstance(history_raw, list)
            else []
        )
        last = raw.get("last")
        return {
            "version": PROFILE_VERSION,
            "profiles": profiles,
            "recent": recent[:RECENT_LIMIT],
            "history": history[:HISTORY_LIMIT],
            "last": dict(last) if isinstance(last, Mapping) else None,
            "ui_language": (
                str(raw.get("ui_language"))
                if str(raw.get("ui_language")) in LANGUAGES
                else default_language
            ),
        }

    def _save_state(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._state_path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(self._state, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            temporary.replace(self._state_path)
        except OSError as exc:
            logging.getLogger("proteus").warning("cannot save GUI state: %s", exc)

    def _form_state(self) -> dict[str, Any]:
        return {
            "config": self.config_var.get(),
            "input": self.input_var.get(),
            "output": self.output_var.get(),
            "language": self.language_var.get(),
            "mode": self.mode_var.get(),
            "seed": self.seed_var.get(),
            "mapping": self.mapping_var.get(),
            "passes": [name for name in PASS_ORDER if self.pass_vars[name].get()],
            "rename": {
                "locals": self.rename_locals_var.get(),
                "parameters": self.rename_parameters_var.get(),
                "members": self.rename_members_var.get(),
                "classes": self.rename_classes_var.get(),
                "module_symbols": self.rename_module_symbols_var.get(),
                "module_variables": self.rename_module_variables_var.get(),
                "skip_dynamic_modules": self.rename_skip_dynamic_var.get(),
                "preserve": _split(self.rename_preserve_var.get()),
                "preserve_patterns": _split(self.rename_patterns_var.get()),
            },
            "strings": {
                "min_length": self.strings_min_length_var.get(),
                "codec": self.strings_codec_var.get(),
                "chunk_size": self.strings_chunk_size_var.get(),
                "decoder_variants": self.strings_variants_var.get(),
            },
            "opaque": {"probability": self.opaque_probability_var.get()},
            "flatten": {"min_statements": self.flatten_min_statements_var.get()},
            "validation": {
                "compile": self.validation_compile_var.get(),
                "command": self.validation_command_var.get(),
                "timeout": self.validation_timeout_var.get(),
            },
            "overwrite": self.overwrite_var.get(),
            "fail_fast": self.fail_fast_var.get(),
        }

    def _apply_state(self, state: Mapping[str, Any]) -> None:
        for key, var in (
            ("config", self.config_var),
            ("input", self.input_var),
            ("output", self.output_var),
            ("language", self.language_var),
            ("mode", self.mode_var),
            ("seed", self.seed_var),
            ("mapping", self.mapping_var),
        ):
            value = state.get(key)
            if isinstance(value, str):
                var.set(value)

        passes = state.get("passes")
        if isinstance(passes, list):
            for name, var in self.pass_vars.items():
                var.set(name in passes)

        rename = _table(state, "rename")
        _set_bool(rename, "locals", self.rename_locals_var)
        _set_bool(rename, "parameters", self.rename_parameters_var)
        _set_bool(rename, "members", self.rename_members_var)
        classes = rename.get("classes")
        if isinstance(classes, str):
            self.rename_classes_var.set(classes in ("package", "all"))
        else:
            _set_bool(rename, "classes", self.rename_classes_var)
        _set_bool(rename, "module_symbols", self.rename_module_symbols_var)
        _set_bool(rename, "module_variables", self.rename_module_variables_var)
        _set_bool(rename, "skip_dynamic_modules", self.rename_skip_dynamic_var)
        if isinstance(rename.get("preserve"), (list, tuple)):
            self.rename_preserve_var.set(_join(rename["preserve"]))
        if isinstance(rename.get("preserve_patterns"), (list, tuple)):
            self.rename_patterns_var.set(_join(rename["preserve_patterns"]))

        strings = _table(state, "strings")
        if "min_length" in strings:
            self.strings_min_length_var.set(str(strings["min_length"]))
        codec = strings.get("codec")
        if isinstance(codec, str) and codec in ("hmac", "xor"):
            self.strings_codec_var.set(codec)
        if "chunk_size" in strings:
            self.strings_chunk_size_var.set(str(strings["chunk_size"]))
        if "decoder_variants" in strings:
            self.strings_variants_var.set(str(strings["decoder_variants"]))

        opaque = _table(state, "opaque")
        if "probability" in opaque:
            self.opaque_probability_var.set(str(opaque["probability"]))
        flatten = _table(state, "flatten")
        if "min_statements" in flatten:
            self.flatten_min_statements_var.set(str(flatten["min_statements"]))

        validation = _table(state, "validation")
        _set_bool(validation, "compile", self.validation_compile_var)
        if isinstance(validation.get("command"), str):
            self.validation_command_var.set(validation["command"])
        if "timeout" in validation:
            self.validation_timeout_var.set(str(validation["timeout"]))
        _set_bool(state, "overwrite", self.overwrite_var)
        _set_bool(state, "fail_fast", self.fail_fast_var)

        try:
            preset = get_mode(self.mode_var.get())
        except ProteusError:
            pass
        else:
            self.mode_help.configure(
                text=(
                    f"{tr(preset.title)} — {tr(preset.description)}\n"
                    + tr("Risk: {risk}", risk=tr(preset.risk))
                )
            )
        self._refresh_dynamic_labels()

    def _refresh_profiles(self) -> None:
        profiles = self._state.get("profiles", {})
        names = sorted(profiles) if isinstance(profiles, Mapping) else []
        if hasattr(self, "profile_combo"):
            self.profile_combo.configure(values=names)
        if self.profile_var.get() not in names:
            self.profile_var.set(names[0] if names else "")

    def _refresh_recent(self) -> None:
        recent = [p for p in self._state.get("recent", []) if isinstance(p, str)]
        if hasattr(self, "recent_combo"):
            self.recent_combo.configure(values=recent)
        if self.recent_var.get() not in recent:
            self.recent_var.set(recent[0] if recent else "")

    def _remember_config(self, path: str) -> None:
        recent = [p for p in self._state.get("recent", []) if isinstance(p, str)]
        value = str(path)
        recent = [value] + [item for item in recent if item != value]
        self._state["recent"] = recent[:RECENT_LIMIT]
        self._save_state()
        self._refresh_recent()

    def _save_profile(self) -> None:
        name = simpledialog.askstring(
            tr("Save profile"), tr("Profile name:"), parent=self.root
        )
        if not name or not name.strip():
            return
        name = name.strip()
        profiles = self._state.get("profiles")
        if not isinstance(profiles, dict):
            profiles = {}
            self._state["profiles"] = profiles
        profiles[name] = self._form_state()
        self._save_state()
        self.profile_var.set(name)
        self._refresh_profiles()
        self._append_log(tr("Saved profile: {name}", name=name))

    def _apply_profile(self) -> None:
        name = self.profile_var.get()
        profiles = self._state.get("profiles", {})
        state = profiles.get(name) if isinstance(profiles, Mapping) else None
        if not isinstance(state, Mapping):
            messagebox.showinfo(tr("Profiles"), tr("No profile selected."))
            return
        self._apply_state(state)
        self._update_language_info()
        self._append_log(tr("Applied profile: {name}", name=name))

    def _delete_profile(self) -> None:
        name = self.profile_var.get()
        profiles = self._state.get("profiles", {})
        if not isinstance(profiles, dict) or name not in profiles:
            return
        if not messagebox.askyesno(
            tr("Delete profile"), tr("Delete profile {name}?", name=name)
        ):
            return
        del profiles[name]
        self._save_state()
        self._refresh_profiles()
        self._append_log(tr("Deleted profile: {name}", name=name))

    def _on_close(self) -> None:
        try:
            self._state["last"] = self._form_state()
            self._save_state()
        finally:
            self.root.destroy()

    # --------------------------------------------------------------- language

    def _on_ui_language_change(self, _event: tk.Event[Any] | None = None) -> None:
        display = self.ui_language_var.get()
        code = next(
            (key for key, label in LANGUAGES.items() if label == display), "en"
        )
        self._ui_language = set_language(code)
        self._state["ui_language"] = self._ui_language
        self._save_state()
        self.root.title(tr("Proteus — obfuscation pipeline"))
        translate_widgets(self.root)
        self._refresh_dynamic_labels()
        self._refresh_history()
        if hasattr(self, "preview_combo") and not self._previews:
            self._set_preview_text(
                tr("No previews were produced for this build.")
            )

    def _refresh_dynamic_labels(self) -> None:
        try:
            preset = get_mode(self.mode_var.get())
        except ProteusError:
            pass
        else:
            self.mode_help.configure(
                text=(
                    f"{tr(preset.title)} — {tr(preset.description)}\n"
                    + tr("Risk: {risk}", risk=tr(preset.risk))
                )
            )
        self._update_language_info()
        self._set_status(self._status_key)

    def _set_status(self, key: str) -> None:
        self._status_key = key
        self.status_var.set(tr(key))

    # ------------------------------------------------------------- preview

    def _set_preview_text(self, text: str) -> None:
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        self.preview_text.insert("1.0", text)
        self.preview_text.configure(state="disabled")

    def _refresh_preview_choices(self) -> None:
        names = sorted(self._previews)
        self.preview_combo.configure(values=names)
        if not names:
            self.preview_var.set("")
            self._set_preview_text(tr("No previews were produced for this build."))
            return
        if self.preview_var.get() not in names:
            self.preview_var.set(names[0])
        self._show_preview()

    def _collect_previews(self, result: Any, config: Config | None) -> None:
        self._previews = {}
        if config is None:
            self._refresh_preview_choices()
            return
        root = config.input if config.input.is_dir() else config.input.parent
        for file_result in result.files:
            preview = getattr(file_result, "preview", None)
            if not preview:
                continue
            try:
                name = file_result.source.relative_to(root).as_posix()
            except ValueError:
                name = file_result.source.name
            self._previews[name] = (file_result.source, preview)
        self._refresh_preview_choices()
        if self._previews:
            self.right_notebook.select(self.preview_tab)

    def _show_preview(self, _event: tk.Event[Any] | None = None) -> None:
        item = self._previews.get(self.preview_var.get())
        if item is None:
            return
        source_path, preview = item
        if not self.preview_diff_var.get():
            self._set_preview_text(preview)
            return
        try:
            original = source_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self._set_preview_text(
            tr("Cannot read {path}: {exc}", path=source_path, exc=exc)
        )
            return
        name = self.preview_var.get()
        diff = list(
            difflib.unified_diff(
                original.splitlines(),
                preview.splitlines(),
                fromfile=f"original/{name}",
                tofile=f"obfuscated/{name}",
                lineterm="",
            )
        )
        self._render_diff(diff)

    def _render_diff(self, lines: list[str]) -> None:
        self.preview_text.configure(state="normal")
        self.preview_text.delete("1.0", "end")
        if not lines:
            self.preview_text.insert("1.0", "No textual changes.")
        for line in lines:
            if line.startswith("+++") or line.startswith("---"):
                tag = "meta"
            elif line.startswith("@@"):
                tag = "hunk"
            elif line.startswith("+"):
                tag = "add"
            elif line.startswith("-"):
                tag = "del"
            else:
                tag = ""
            self.preview_text.insert("end", line + "\n", tag)
        self.preview_text.configure(state="disabled")

    def _copy_preview(self) -> None:
        text = self.preview_text.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._append_log(tr("Copied preview to the clipboard."))

    # ------------------------------------------------------------------ modes

    def _on_mode_change(self, _event: tk.Event[Any] | None = None) -> None:
        try:
            preset = get_mode(self.mode_var.get())
        except ProteusError:
            return
        self._apply_mode(preset)

    def _apply_mode(self, preset: ModePreset) -> None:
        self.mode_var.set(preset.name)
        for name, var in self.pass_vars.items():
            var.set(name in preset.passes)

        options = preset.options
        rename = options.get("rename", {})
        self.rename_locals_var.set(bool(rename.get("locals", True)))
        self.rename_module_symbols_var.set(bool(rename.get("module_symbols", False)))
        self.rename_module_variables_var.set(bool(rename.get("module_variables", False)))
        self.rename_skip_dynamic_var.set(bool(rename.get("skip_dynamic_modules", True)))
        self.rename_preserve_var.set(", ".join(rename.get("preserve", [])))
        self.rename_patterns_var.set(", ".join(rename.get("preserve_patterns", [])))

        strings_options = options.get("strings", {})
        self.strings_min_length_var.set(str(strings_options.get("min_length", 1)))
        self.strings_codec_var.set(str(strings_options.get("codec", "hmac")))
        self.strings_chunk_size_var.set(str(strings_options.get("chunk_size", 16)))
        self.strings_variants_var.set(
            str(strings_options.get("decoder_variants", 3))
        )
        self.opaque_probability_var.set(
            str(options.get("opaque", {}).get("probability", 0.25))
        )
        self.flatten_min_statements_var.set(
            str(options.get("flatten", {}).get("min_statements", 3))
        )
        self.mode_help.configure(
            text=(
                f"{tr(preset.title)} — {tr(preset.description)}\n"
                + tr("Risk: {risk}", risk=tr(preset.risk))
            )
        )

    def _update_language_info(self, _event: tk.Event[Any] | None = None) -> None:
        language = self.language_var.get()
        info = self.descriptions.get(language)
        if info is None:
            self.language_info_var.set(
                tr("Unknown language {language}.", language=repr(language))
            )
            self.language_info_label.configure(foreground="#b00020")
            return
        if not info.supported:
            reason = tr(info.reason) if info.reason else tr("no backend")
            self.language_info_var.set(
                tr(
                    "{display}: not supported — {reason}",
                    display=tr(info.display_name),
                    reason=reason,
                )
            )
            self.language_info_label.configure(foreground="#b00020")
            return
        self.language_info_var.set(
            tr(
                "{display} — extensions {extensions}; passes: {passes}",
                display=tr(info.display_name),
                extensions=", ".join(info.extensions),
                passes=", ".join(info.capabilities),
            )
        )
        self.language_info_label.configure(foreground="#2e7d32")

    # --------------------------------------------------------------- form I/O

    def _generate_seed(self) -> None:
        self.seed_var.set(secrets.token_hex(16))

    def _browse_input_dir(self) -> None:
        directory = filedialog.askdirectory(title=tr("Select input directory"))
        if directory:
            self.input_var.set(directory)

    def _browse_input_file(self) -> None:
        filename = filedialog.askopenfilename(title=tr("Select input file"))
        if filename:
            self.input_var.set(filename)

    def _browse_output(self) -> None:
        directory = filedialog.askdirectory(title=tr("Select output directory"))
        if directory:
            self.output_var.set(directory)

    def _browse_mapping(self) -> None:
        filename = filedialog.asksaveasfilename(
            title=tr("Select mapping file"),
            defaultextension=".json",
            filetypes=[(tr("JSON mapping"), "*.json"), (tr("All files"), "*.*")],
        )
        if filename:
            self.mapping_var.set(filename)

    def _mapping_source(self) -> Path | None:
        raw = self.mapping_var.get().strip()
        if raw:
            return Path(raw).expanduser()
        return self._last_mapping_path

    def _show_mapping(self) -> None:
        path = self._mapping_source()
        if path is None:
            messagebox.showinfo(
                tr("Mapping viewer"),
                tr("There is no mapping yet. Run a build or choose a mapping file."),
            )
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, Mapping):
                raise ValueError(tr("the mapping file must contain a JSON object"))
            entries = mapping_entries(payload)
        except FileNotFoundError:
            messagebox.showinfo(
                tr("Mapping viewer"),
                tr("Mapping file not found:\n{path}", path=path),
            )
            return
        except (OSError, ValueError, ProteusError) as exc:
            messagebox.showerror(tr("Cannot read mapping"), str(exc))
            return
        _MappingWindow(self.root, path, entries, payload)

    def _open_output(self) -> None:
        raw = self.output_var.get().strip()
        if not raw:
            messagebox.showinfo(tr("Output folder"), tr("Choose an output directory first."))
            return
        path = Path(raw).expanduser()
        if not path.is_dir():
            messagebox.showinfo(
                tr("Output folder"),
                tr(
                    "The output directory does not exist yet:\n{path}\n\n"
                    "Run a build to create it.",
                    path=path,
                ),
            )
            return
        try:
            _open_in_file_manager(path)
        except OSError as exc:
            messagebox.showerror(tr("Cannot open folder"), str(exc))

    def _load_config(self) -> None:
        filename = filedialog.askopenfilename(
            title=tr("Open Proteus config"),
            filetypes=[(tr("TOML config"), "*.toml"), (tr("All files"), "*.*")],
        )
        if not filename:
            return
        self._load_config_path(Path(filename))

    def _load_config_path(self, path: Path) -> None:
        try:
            config = Config.load(path)
        except (ProteusError, OSError) as exc:
            messagebox.showerror(tr("Cannot load config"), str(exc))
            return
        self._config_to_form(config)
        self._remember_config(str(config.config_path or path))
        self._append_log(
            tr("Loaded config: {path}", path=config.config_path or path)
        )

    def _open_recent_config(self, _event: tk.Event[Any] | None = None) -> None:
        path = self.recent_var.get().strip()
        if path:
            self._load_config_path(Path(path))

    def _config_to_form(self, config: Config) -> None:
        self.config_var.set(str(config.config_path or ""))
        self.input_var.set(str(config.input))
        self.output_var.set(str(config.output))
        self.language_var.set(config.language)
        self.mode_var.set(config.mode or "balanced")
        self.seed_var.set(config.seed or "")
        self.mapping_var.set(str(config.mapping) if config.mapping else "")

        for name, var in self.pass_vars.items():
            var.set(name in config.passes)

        rename = _table(config.plugin_options, "rename")
        self.rename_locals_var.set(bool(rename.get("locals", True)))
        parameters = rename.get("parameters", True)
        if isinstance(parameters, str):
            self.rename_parameters_var.set(parameters.strip().lower() == "true")
        else:
            self.rename_parameters_var.set(bool(parameters))
        members = rename.get("members", False)
        if isinstance(members, str):
            self.rename_members_var.set(
                members.strip().lower() not in ("", "none", "false")
            )
        else:
            self.rename_members_var.set(bool(members))
        classes = rename.get("classes", "none")
        if isinstance(classes, str):
            self.rename_classes_var.set(classes.strip().lower() in ("package", "all"))
        else:
            self.rename_classes_var.set(bool(classes))
        self.rename_module_symbols_var.set(bool(rename.get("module_symbols", False)))
        self.rename_module_variables_var.set(bool(rename.get("module_variables", False)))
        self.rename_skip_dynamic_var.set(bool(rename.get("skip_dynamic_modules", True)))
        self.rename_preserve_var.set(_join(rename.get("preserve", ())))
        self.rename_patterns_var.set(_join(rename.get("preserve_patterns", ())))

        strings = _table(config.plugin_options, "strings")
        self.strings_min_length_var.set(str(strings.get("min_length", 1)))
        codec = strings.get("codec", "hmac")
        self.strings_codec_var.set(codec if codec in ("hmac", "xor") else "hmac")
        self.strings_chunk_size_var.set(str(strings.get("chunk_size", 16)))
        self.strings_variants_var.set(str(strings.get("decoder_variants", 3)))

        opaque = _table(config.plugin_options, "opaque")
        self.opaque_probability_var.set(str(opaque.get("probability", 0.25)))

        flatten = _table(config.plugin_options, "flatten")
        self.flatten_min_statements_var.set(str(flatten.get("min_statements", 3)))

        self.validation_compile_var.set(config.validation.compile)
        self.validation_command_var.set(config.validation.command or "")
        self.validation_timeout_var.set(str(config.validation.timeout))
        self.overwrite_var.set(config.overwrite)
        self.fail_fast_var.set(config.fail_fast)

        self._update_language_info()
        self._refresh_dynamic_labels()

    def _form_to_config(self) -> Config:
        input_raw = self.input_var.get().strip()
        output_raw = self.output_var.get().strip()
        if not input_raw:
            raise ConfigError(tr("choose an input file or directory"))
        if not output_raw:
            raise ConfigError(tr("choose an output directory"))

        input_path = Path(input_raw).expanduser().resolve()
        output_path = Path(output_raw).expanduser().resolve()
        if not input_path.exists():
            raise ConfigError(
                tr("input path does not exist: {path}", path=input_path)
            )

        language = self.language_var.get().strip()
        if not language:
            raise ConfigError(tr("choose a language"))

        passes = tuple(name for name in PASS_ORDER if self.pass_vars[name].get())
        if not passes:
            raise ConfigError(tr("select at least one pass"))
        description = self.descriptions.get(language)
        if description is not None:
            passes = tuple(
                name for name in passes if name in description.capabilities
            )
            if not passes:
                raise ConfigError(
                    tr(
                        "{language} supports only: {passes}; adjust the pass selection",
                        language=language,
                        passes=", ".join(sorted(description.capabilities)),
                    )
                )

        mapping_raw = self.mapping_var.get().strip()
        mapping = Path(mapping_raw).expanduser().resolve() if mapping_raw else None
        seed = self.seed_var.get().strip() or None
        config_raw = self.config_var.get().strip()
        config_path = Path(config_raw).expanduser().resolve() if config_raw else None

        preserve = _split(self.rename_preserve_var.get())
        preserve_patterns = _split(self.rename_patterns_var.get())
        python_options = {
            "rename": {
                "locals": self.rename_locals_var.get(),
                "module_symbols": self.rename_module_symbols_var.get(),
                "module_variables": self.rename_module_variables_var.get(),
                "skip_dynamic_modules": self.rename_skip_dynamic_var.get(),
                "preserve": preserve,
                "preserve_patterns": preserve_patterns,
            },
            "strings": {
                "min_length": _int_value(
                    self.strings_min_length_var.get(),
                    "strings.min_length",
                    minimum=0,
                ),
                "codec": self.strings_codec_var.get(),
                "chunk_size": _int_value(
                    self.strings_chunk_size_var.get(),
                    "strings.chunk_size",
                    minimum=0,
                ),
                "decoder_variants": _int_value(
                    self.strings_variants_var.get(),
                    "strings.decoder_variants",
                    minimum=1,
                    maximum=8,
                ),
            },
            "opaque": {
                "probability": _float_value(
                    self.opaque_probability_var.get(),
                    "opaque.probability",
                    minimum=0.0,
                    maximum=1.0,
                )
            },
            "flatten": {
                "min_statements": _int_value(
                    self.flatten_min_statements_var.get(),
                    "flatten.min_statements",
                    minimum=1,
                )
            },
        }

        strings_min_length = python_options["strings"]["min_length"]
        opaque_probability = python_options["opaque"]["probability"]
        flatten_min = python_options["flatten"]["min_statements"]
        if language == "java":
            plugin_options = {
                "rename": {
                    "members": (
                        "private" if self.rename_members_var.get() else "none"
                    ),
                    "locals": self.rename_locals_var.get(),
                    "classes": (
                        "package" if self.rename_classes_var.get() else "none"
                    ),
                    "preserve": preserve,
                }
            }
        elif language == "csharp":
            plugin_options = {
                "rename": {
                    "locals": self.rename_locals_var.get(),
                    "parameters": self.rename_parameters_var.get(),
                    "members": self.rename_members_var.get(),
                    "preserve": preserve,
                }
            }
        elif language == "javascript":
            plugin_options = {
                "rename": {
                    "preserve": preserve,
                    "preserve_patterns": preserve_patterns,
                },
                "strings": {
                    "min_length": strings_min_length,
                    "chunk_size": python_options["strings"]["chunk_size"],
                    "decoder_variants": python_options["strings"]["decoder_variants"],
                },
                "opaque": {"probability": opaque_probability},
                "flatten": {"min_statements": flatten_min},
            }
        else:
            plugin_options = python_options

        timeout = _float_value(
            self.validation_timeout_var.get(), "validation.timeout", minimum=0.001
        )
        command = self.validation_command_var.get().strip() or None

        return Config(
            input=input_path,
            output=output_path,
            language=language,
            mode=self.mode_var.get().strip() or None,
            passes=passes,
            seed=seed,
            mapping=mapping,
            overwrite=self.overwrite_var.get(),
            fail_fast=self.fail_fast_var.get(),
            plugin_options=plugin_options,
            validation=ValidationConfig(
                compile=self.validation_compile_var.get(),
                command=command,
                timeout=timeout,
            ),
            config_path=config_path,
        )

    def _save_config(self) -> None:
        try:
            config = self._form_to_config()
        except (ProteusError, OSError) as exc:
            messagebox.showerror(tr("Invalid configuration"), str(exc))
            return

        path = self.config_var.get().strip()
        if not path:
            path = filedialog.asksaveasfilename(
                title=tr("Save Proteus config"),
                defaultextension=".toml",
                filetypes=[(tr("TOML config"), "*.toml"), (tr("All files"), "*.*")],
            )
            if not path:
                return
        try:
            target = config.save(path)
        except (ProteusError, OSError) as exc:
            messagebox.showerror(tr("Cannot save config"), str(exc))
            return
        self.config_var.set(str(target))
        self._remember_config(str(target))
        self._append_log(tr("Saved config: {path}", path=target))

    # ----------------------------------------------------------------- builds

    def _run_clicked(self) -> None:
        self._start_build(dry_run=False)

    def _dry_run_clicked(self) -> None:
        self._start_build(dry_run=True)

    def _start_build(self, *, dry_run: bool) -> None:
        if self._running:
            return
        try:
            config = self._form_to_config()
        except (ProteusError, OSError) as exc:
            messagebox.showerror(tr("Invalid configuration"), str(exc))
            return
        if dry_run:
            config = config.with_overrides(dry_run=True)
        config = config.with_overrides(collect_previews=True)

        self._active_config = config
        self._active_state = self._form_state()
        self._running = True
        self._set_running(True)
        self._set_status("Running dry run..." if dry_run else "Running build...")
        self.status_label.configure(foreground="#7a4b00")
        self._append_log("=" * 72)
        self._append_log(
            tr(
                "Dry run: {language} | mode={mode} | passes={passes}"
                if dry_run
                else "Build: {language} | mode={mode} | passes={passes}",
                language=config.language,
                mode=config.mode or tr("custom"),
                passes=", ".join(config.passes),
            )
        )

        sink: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self._queue = sink
        handler = _QueueHandler(sink)
        handler.setFormatter(logging.Formatter("%(levelname)-7s %(message)s"))
        logger = logging.getLogger("proteus")
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)

        def worker() -> None:
            try:
                result = ObfuscationPipeline(config).run()
                sink.put(("done", result))
            except Exception as exc:  # noqa: BLE001 - reported to the user
                sink.put(("error", traceback.format_exc(), str(exc)))
            finally:
                logger.removeHandler(handler)

        threading.Thread(target=worker, name="proteus-build", daemon=True).start()
        self.root.after(100, self._poll_queue)

    def _poll_queue(self) -> None:
        try:
            while True:
                item = self._queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    _, level, message = item
                    self._append_log(message, level=level)
                elif kind == "done":
                    self._handle_done(item[1])
                elif kind == "error":
                    self._handle_error(item[1], item[2])
        except queue.Empty:
            pass

        if self._running:
            self.root.after(120, self._poll_queue)

    def _handle_done(self, result: Any) -> None:
        self._running = False
        self._set_running(False)
        config = self._active_config
        self._collect_previews(result, config)
        self._record_history(
            result, config, "failed" if result.errors else "ok"
        )
        if result.mapping_path is not None:
            self._last_mapping_path = Path(result.mapping_path)
            if not self.mapping_var.get().strip():
                self.mapping_var.set(str(result.mapping_path))

        if result.errors:
            self._set_status("Finished with errors")
            self.status_label.configure(foreground="#b00020")
            self._append_log(
                tr(
                    "Finished with {count} file error(s).",
                    count=len(result.errors),
                ),
                level=logging.ERROR,
            )
            for path, message in result.errors:
                self._append_log(f"  {path}: {message}", level=logging.ERROR)
            messagebox.showwarning(
                tr("Build finished with errors"),
                tr(
                    "{count} file(s) failed. See the log for details.",
                    count=len(result.errors),
                ),
            )
            return

        self._set_status("Dry run complete" if result.dry_run else "Build complete")
        self.status_label.configure(foreground="#2e7d32")
        self._append_log(
            tr(
                "Done: {count} file(s); seed {seed}.",
                count=len(result.files),
                seed=result.seed,
            ),
            level=logging.INFO,
        )
        if result.dry_run:
            self._append_log(tr("Dry run: no files were written."))
        else:
            self._append_log(
                tr(
                    "Output: {output}; mapping: {mapping}.",
                    output=config.output if config else "<unknown>",
                    mapping=result.mapping_path or "<in-memory>",
                )
            )
        messagebox.showinfo(
            "Proteus",
            tr(
                "Dry run complete: {count} file(s)."
                if result.dry_run
                else "Build complete: {count} file(s).",
                count=len(result.files),
            ),
        )

    def _handle_error(self, details: str, message: str) -> None:
        self._running = False
        self._set_running(False)
        self._record_history(None, self._active_config, "failed")
        self._set_status("Build failed")
        self.status_label.configure(foreground="#b00020")
        self._append_log(details.rstrip(), level=logging.ERROR)
        messagebox.showerror(
            tr("Build failed"), message or tr("See the log for details.")
        )

    def _set_running(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        for widget in (self.run_button, self.dry_run_button):
            widget.configure(state=state)
        for widget in self._widgets_to_lock:
            try:
                widget.configure(state=state)
            except tk.TclError:  # pragma: no cover - widget destroyed
                pass

    def _show_plugins(self) -> None:
        lines = []
        for item in sorted(self.descriptions.values(), key=lambda entry: entry.language):
            status = tr("ready") if item.supported else tr("not supported")
            lines.append(f"{item.language}: {tr(item.display_name)} [{status}]")
            lines.append(f"  {tr('extensions')}: {', '.join(item.extensions)}")
            lines.append(
                f"  {tr('passes')}: {', '.join(item.capabilities) or '-'}"
            )
            if item.reason:
                lines.append(f"  {tr('reason')}: {tr(item.reason)}")
        messagebox.showinfo(tr("Language plugins"), "\n".join(lines))

    # --------------------------------------------------------------------- log

    def _append_log(self, message: str, *, level: int = logging.INFO) -> None:
        tag = "error" if level >= logging.ERROR else "warning" if level >= logging.WARNING else ""
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n", tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")


class _MappingWindow:
    """Read-only viewer for a persisted mapping, with JSON/CSV export."""

    _COLUMNS = ("language", "namespace", "kind", "original", "generated")
    _HEADINGS = {
        "language": "Language",
        "kind": "Kind",
        "namespace": "Namespace",
        "original": "Original",
        "generated": "Generated",
    }
    _WIDTHS = {
        "language": 90,
        "kind": 90,
        "namespace": 260,
        "original": 200,
        "generated": 200,
    }

    def __init__(
        self,
        parent: tk.Misc,
        path: Path,
        entries: list[tuple[str, str, str, str, str]],
        payload: Mapping[str, Any] | None = None,
    ) -> None:
        self._path = path
        self._entries = list(entries)
        if payload is None:
            payload = {
                "names": {
                    "\x1f".join(row[:4]): row[4] for row in self._entries
                }
            }
        self._payload = payload
        self._filter = tk.StringVar()

        self.window = tk.Toplevel(parent)
        self.window.title(tr("Mapping — {name}", name=path.name))
        self.window.geometry("980x600")
        self.window.minsize(640, 400)
        self.window.configure(background=BG)

        header = tk.Frame(self.window, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 8))
        tk.Label(
            header,
            text="Identifier mapping",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 15),
        ).pack(side="left")
        tk.Label(
            header,
            text=str(path),
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(10, 0), pady=(4, 0))

        toolbar = ttk.Frame(self.window)
        toolbar.pack(fill="x", padx=16, pady=(0, 8))
        ttk.Label(toolbar, text="Filter").pack(side="left")
        search = ttk.Entry(toolbar, textvariable=self._filter)
        search.pack(side="left", fill="x", expand=True, padx=(6, 8))
        search.bind("<KeyRelease>", lambda _event: self._populate())
        ttk.Button(
            toolbar, text="Export JSON", style="Ghost.TButton",
            command=self._export_json,
        ).pack(side="left")
        ttk.Button(
            toolbar, text="Export CSV", style="Ghost.TButton",
            command=self._export_csv,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            toolbar, text="Compare…", style="Ghost.TButton",
            command=self._compare,
        ).pack(side="left", padx=(6, 0))

        body = tk.Frame(
            self.window, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        body.pack(fill="both", expand=True, padx=16)
        self._tree = ttk.Treeview(
            body, columns=self._COLUMNS, show="headings", selectmode="browse"
        )
        for column in self._COLUMNS:
            self._tree.heading(column, text=self._HEADINGS[column])
            self._tree.column(column, width=self._WIDTHS[column], stretch=True)
        scroll = ttk.Scrollbar(body, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._tree.bind("<Control-c>", lambda _event: self._copy_selection())

        footer = ttk.Frame(self.window)
        footer.pack(fill="x", padx=16, pady=(8, 14))
        self._count = tk.StringVar()
        ttk.Label(
            footer, textvariable=self._count, style="Subtitle.TLabel"
        ).pack(side="left")
        ttk.Button(
            footer, text="Copy generated", style="Ghost.TButton",
            command=self._copy_selection,
        ).pack(side="right")
        ttk.Button(
            footer, text="Close", style="Ghost.TButton", command=self.window.destroy
        ).pack(side="right", padx=(0, 6))

        self._populate()
        translate_widgets(self.window)

    # ------------------------------------------------------------------ rows

    def _populate(self) -> None:
        needle = self._filter.get().strip().lower()
        rows = [
            row
            for row in self._entries
            if not needle or any(needle in value.lower() for value in row)
        ]
        self._tree.delete(*self._tree.get_children())
        for row in rows:
            self._tree.insert("", "end", values=row)
        self._count.set(
            tr(
                "{rows} of {total} identifier(s)",
                rows=len(rows),
                total=len(self._entries),
            )
            if needle
            else tr("{total} identifier(s)", total=len(self._entries))
        )

    def _copy_selection(self) -> str:
        selection = self._tree.selection()
        if not selection:
            return "break"
        values = self._tree.item(selection[0], "values")
        if len(values) >= 5:
            self.window.clipboard_clear()
            self.window.clipboard_append(str(values[4]))
        return "break"

    # --------------------------------------------------------------- compare

    def _compare(self) -> None:
        filename = filedialog.askopenfilename(
            parent=self.window,
            title=tr("Compare with another mapping"),
            filetypes=[(tr("JSON mapping"), "*.json"), (tr("All files"), "*.*")],
        )
        if not filename:
            return
        other = Path(filename)
        try:
            payload = json.loads(other.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            messagebox.showerror(
                tr("Cannot read mapping"), str(exc), parent=self.window
            )
            return
        if not isinstance(payload, Mapping):
            messagebox.showerror(
                tr("Cannot read mapping"),
                tr("The mapping file must contain a JSON object."),
                parent=self.window,
            )
            return
        try:
            comparison = compare_mappings(self._payload, payload)
        except ProteusError as exc:
            messagebox.showerror(
                tr("Cannot compare mappings"), str(exc), parent=self.window
            )
            return
        _MappingCompareWindow(self.window, self._path, other, comparison)

    # ---------------------------------------------------------------- exports

    def _export_json(self) -> None:
        filename = filedialog.asksaveasfilename(
            parent=self.window,
            title=tr("Export mapping as JSON"),
            defaultextension=".json",
            initialfile=f"{self._path.stem}.entries.json",
            filetypes=[(tr("JSON"), "*.json"), (tr("All files"), "*.*")],
        )
        if not filename:
            return
        payload = {
            "source": str(self._path),
            "entries": [
                {
                    "language": row[0],
                    "namespace": row[1],
                    "kind": row[2],
                    "original": row[3],
                    "generated": row[4],
                }
                for row in self._entries
            ],
        }
        try:
            Path(filename).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            messagebox.showerror(
                tr("Cannot export mapping"), str(exc), parent=self.window
            )
            return
        messagebox.showinfo(
            tr("Mapping exported"),
            tr(
                "Saved {count} entries to\n{path}",
                count=len(self._entries),
                path=filename,
            ),
            parent=self.window,
        )

    def _export_csv(self) -> None:
        filename = filedialog.asksaveasfilename(
            parent=self.window,
            title=tr("Export mapping as CSV"),
            defaultextension=".csv",
            initialfile=f"{self._path.stem}.entries.csv",
            filetypes=[(tr("CSV"), "*.csv"), (tr("All files"), "*.*")],
        )
        if not filename:
            return
        try:
            # utf-8-sig keeps Excel from mangling non-ASCII identifiers.
            with open(filename, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["language", "namespace", "kind", "original", "generated"])
                writer.writerows(self._entries)
        except OSError as exc:
            messagebox.showerror(
                tr("Cannot export mapping"), str(exc), parent=self.window
            )
            return
        messagebox.showinfo(
            tr("Mapping exported"),
            tr(
                "Saved {count} entries to\n{path}",
                count=len(self._entries),
                path=filename,
            ),
            parent=self.window,
        )


class _MappingCompareWindow:
    """Side-by-side comparison of two mapping files."""

    _COLUMNS = ("status", "language", "namespace", "kind", "original", "before", "after")
    _HEADINGS = {
        "status": "Status",
        "language": "Language",
        "kind": "Kind",
        "namespace": "Namespace",
        "original": "Original",
        "before": "Before",
        "after": "After",
    }
    _WIDTHS = {
        "status": 80,
        "language": 85,
        "kind": 95,
        "namespace": 230,
        "original": 170,
        "before": 170,
        "after": 170,
    }

    def __init__(
        self,
        parent: tk.Misc,
        before_path: Path,
        after_path: Path,
        comparison,
    ) -> None:
        self._before_path = before_path
        self._after_path = after_path
        self._comparison = comparison
        self._changes = list(comparison.changes)
        self._filter = tk.StringVar()
        self._show_only_changes = tk.BooleanVar(value=True)

        self.window = tk.Toplevel(parent)
        self.window.title(tr("Mapping comparison"))
        self.window.geometry("1180x640")
        self.window.minsize(760, 420)
        self.window.configure(background=BG)

        header = tk.Frame(self.window, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 4))
        tk.Label(
            header,
            text="Mapping comparison",
            bg=BG,
            fg=TEXT,
            font=("Segoe UI Semibold", 15),
        ).pack(side="left")
        tk.Label(
            header,
            text=f"{before_path.name} → {after_path.name}",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(10, 0), pady=(4, 0))

        counts = comparison.counts()
        hints = []
        if comparison.before_seed != comparison.after_seed:
            hints.append(tr("seeds differ"))
        summary = tr(
            "{added} added · {removed} removed · {changed} changed · {same} unchanged",
            added=counts["added"],
            removed=counts["removed"],
            changed=counts["changed"],
            same=counts["same"],
        )
        tk.Label(
            self.window,
            text=summary + (f"  ({', '.join(hints)})" if hints else ""),
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w", padx=18, pady=(0, 8))

        toolbar = ttk.Frame(self.window)
        toolbar.pack(fill="x", padx=16, pady=(0, 8))
        ttk.Label(toolbar, text="Filter").pack(side="left")
        search = ttk.Entry(toolbar, textvariable=self._filter)
        search.pack(side="left", fill="x", expand=True, padx=(6, 8))
        search.bind("<KeyRelease>", lambda _event: self._populate())
        ttk.Checkbutton(
            toolbar,
            text="Only changes",
            variable=self._show_only_changes,
            command=self._populate,
        ).pack(side="left")
        ttk.Button(
            toolbar,
            text="Export CSV",
            style="Ghost.TButton",
            command=self._export_csv,
        ).pack(side="left", padx=(8, 0))

        body = tk.Frame(
            self.window, bg=CARD, highlightbackground=BORDER, highlightthickness=1
        )
        body.pack(fill="both", expand=True, padx=16)
        self._tree = ttk.Treeview(
            body, columns=self._COLUMNS, show="headings", selectmode="browse"
        )
        for column in self._COLUMNS:
            self._tree.heading(column, text=self._HEADINGS[column])
            self._tree.column(column, width=self._WIDTHS[column], stretch=True)
        self._tree.tag_configure("added", foreground="#1a7f37")
        self._tree.tag_configure("removed", foreground="#b00020")
        self._tree.tag_configure("changed", foreground="#9a6700")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        footer = ttk.Frame(self.window)
        footer.pack(fill="x", padx=16, pady=(8, 14))
        self._count = tk.StringVar()
        ttk.Label(
            footer, textvariable=self._count, style="Subtitle.TLabel"
        ).pack(side="left")
        ttk.Button(
            footer, text="Close", style="Ghost.TButton", command=self.window.destroy
        ).pack(side="right")

        self._populate()
        translate_widgets(self.window)

    def _populate(self) -> None:
        needle = self._filter.get().strip().lower()
        changes = self._changes
        if self._show_only_changes.get():
            changes = [change for change in changes if change.status != "same"]
        rows = [
            change
            for change in changes
            if not needle
            or any(
                needle in value.lower()
                for value in (
                    change.language,
                    change.namespace,
                    change.kind,
                    change.original,
                    change.before or "",
                    change.after or "",
                )
            )
        ]
        self._tree.delete(*self._tree.get_children())
        for change in rows:
            self._tree.insert(
                "",
                "end",
                values=(
                    tr(change.status),
                    change.language,
                    change.kind,
                    change.namespace,
                    change.original,
                    change.before or "",
                    change.after or "",
                ),
                tags=(change.status,) if change.status != "same" else (),
            )
        self._count.set(
            tr(
                "{rows} of {total} identifier(s)",
                rows=len(rows),
                total=len(self._changes),
            )
            if len(rows) != len(self._changes)
            else tr("{total} identifier(s)", total=len(self._changes))
        )

    def _export_csv(self) -> None:
        filename = filedialog.asksaveasfilename(
            parent=self.window,
            title=tr("Export comparison as CSV"),
            defaultextension=".csv",
            initialfile=f"{self._before_path.stem}.vs.{self._after_path.stem}.csv",
            filetypes=[(tr("CSV"), "*.csv"), (tr("All files"), "*.*")],
        )
        if not filename:
            return
        try:
            with open(filename, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "status",
                        "language",
                        "namespace",
                        "kind",
                        "original",
                        "before",
                        "after",
                    ]
                )
                for change in self._changes:
                    writer.writerow(
                        [
                            change.status,
                            change.language,
                            change.namespace,
                            change.kind,
                            change.original,
                            change.before or "",
                            change.after or "",
                        ]
                    )
        except OSError as exc:
            messagebox.showerror(
                tr("Cannot export comparison"), str(exc), parent=self.window
            )
            return
        messagebox.showinfo(
            tr("Comparison exported"),
            tr(
                "Saved {count} entries to\n{path}",
                count=len(self._changes),
                path=filename,
            ),
            parent=self.window,
        )


# --------------------------------------------------------------------- helpers


def _open_in_file_manager(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _table(options: Any, name: str) -> dict[str, Any]:
    value = options.get(name, {}) if isinstance(options, Mapping) else {}
    return dict(value) if isinstance(value, Mapping) else {}


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _join(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return str(value)


def _set_bool(
    table: Mapping[str, Any], key: str, variable: tk.BooleanVar
) -> None:
    value = table.get(key)
    if isinstance(value, bool):
        variable.set(value)


def _int_value(
    raw: str, label: str, *, minimum: int, maximum: int | None = None
) -> int:
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(tr("{label} must be an integer", label=label)) from exc
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            raise ConfigError(
                tr("{label} must be >= {minimum}", label=label, minimum=minimum)
            )
        raise ConfigError(
            tr(
                "{label} must be between {minimum} and {maximum}",
                label=label,
                minimum=minimum,
                maximum=maximum,
            )
        )
    return value


def _float_value(
    raw: str, label: str, *, minimum: float, maximum: float | None = None
) -> float:
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ConfigError(tr("{label} must be a number", label=label)) from exc
    if value < minimum or (maximum is not None and value > maximum):
        if maximum is None:
            raise ConfigError(
                tr("{label} must be >= {minimum}", label=label, minimum=minimum)
            )
        raise ConfigError(
            tr(
                "{label} must be between {minimum} and {maximum}",
                label=label,
                minimum=minimum,
                maximum=maximum,
            )
        )
    return value


def main(language: str | None = None) -> int:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(
            tr(
                "Proteus GUI needs a graphical display and a Tk-enabled Python: "
                "{error}",
                error=exc,
            ),
            file=sys.stderr,
        )
        return 1
    ProteusGUI(root, language=language)
    root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
