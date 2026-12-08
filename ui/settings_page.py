from __future__ import annotations
import threading
import time
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import InfoBar, SectionTitle, Separator, Worker


class SettingsPage(QWidget):
    settings_saved = Signal()
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = None
        self._cache_builder = None
        self._disk_cache = None
        self._mesh_cache = None
        self._cache_worker: Worker | None = None
        self._cache_running = False       # set before the thread actually starts
        self._cache_cancel = threading.Event()
        self._build_ui()
        QApplication.instance().aboutToQuit.connect(self._stop_cache_build_on_exit)

    def set_settings_service(self, settings) -> None:
        self._settings = settings
        self._load()

    def set_cache_builder(self, builder, disk_cache, mesh_cache=None) -> None:
        self._cache_builder = builder
        self._disk_cache = disk_cache
        self._mesh_cache = mesh_cache
        self._refresh_cache_stats()
        self._update_cache_buttons()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 480, 28)
        root.setSpacing(20)

        root.addWidget(SectionTitle("Settings", "Configure your MSTS/Open Rails installation path and preferences"))
        root.addWidget(Separator())

        # ── MSTS root path ────────────────────────────────────────────────
        msts_group = QGroupBox("MSTS / Open Rails Installation")
        form = QFormLayout(msts_group)
        form.setSpacing(12)
        form.setContentsMargins(16, 20, 16, 16)

        path_row = QHBoxLayout()
        self._path_edit = QLineEdit()
        self._path_edit.setPlaceholderText("e.g. C:\\Program Files (x86)\\Microsoft Games\\Train Simulator")
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self._path_edit, 1)
        path_row.addWidget(browse_btn)
        form.addRow("Root folder:", path_row)

        self._validate_lbl = QLabel("")
        self._validate_lbl.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        form.addRow("", self._validate_lbl)
        root.addWidget(msts_group)

        # ── Behaviour ─────────────────────────────────────────────────────
        pref_group = QGroupBox("Behaviour")
        pref_form = QFormLayout(pref_group)
        pref_form.setSpacing(12)
        pref_form.setContentsMargins(16, 20, 16, 16)

        self._auto_backup_cb = QCheckBox("Always create a backup before destructive operations")
        self._auto_backup_cb.setChecked(True)
        pref_form.addRow("", self._auto_backup_cb)
        root.addWidget(pref_group)

        # ── Preview cache ─────────────────────────────────────────────────
        cache_group = QGroupBox("Preview Cache")
        cache_lay = QVBoxLayout(cache_group)
        cache_lay.setSpacing(10)
        cache_lay.setContentsMargins(16, 20, 16, 16)
        blurb = QLabel(
            "Pre-render every engine and wagon in TRAINSET so stock previews and the "
            "consist view open instantly. It runs in the background, can be stopped at "
            "any time, and picks up where it left off. Previews you view are cached "
            "automatically even if you never run this."
        )
        blurb.setWordWrap(True)
        blurb.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        cache_lay.addWidget(blurb)

        self._cache_stats_lbl = QLabel("")
        cache_lay.addWidget(self._cache_stats_lbl)

        self._cache_bar = QProgressBar()
        self._cache_bar.setRange(0, 1000)
        self._cache_bar.setTextVisible(False)
        self._cache_bar.setVisible(False)
        cache_lay.addWidget(self._cache_bar)
        self._cache_status_lbl = QLabel("")
        self._cache_status_lbl.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 12px;")
        self._cache_status_lbl.setWordWrap(True)
        cache_lay.addWidget(self._cache_status_lbl)

        cache_btns = QHBoxLayout()
        self._cache_build_btn = QPushButton("Build Full Preview Cache")
        self._cache_build_btn.setObjectName("primary")
        self._cache_stop_btn = QPushButton("Stop")
        self._cache_clear_btn = QPushButton("Clear Cache")
        self._cache_build_btn.clicked.connect(self._start_cache_build)
        self._cache_stop_btn.clicked.connect(self._stop_cache_build)
        self._cache_clear_btn.clicked.connect(self._clear_cache)
        cache_btns.addWidget(self._cache_build_btn)
        cache_btns.addWidget(self._cache_stop_btn)
        cache_btns.addStretch()
        cache_btns.addWidget(self._cache_clear_btn)
        cache_lay.addLayout(cache_btns)
        root.addWidget(cache_group)

        # ── Save button ───────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        self._save_btn = QPushButton("Save Settings")
        self._save_btn.setObjectName("primary")
        self._save_btn.setFixedWidth(160)
        self._save_btn.clicked.connect(self._save)
        btn_row.addStretch()
        btn_row.addWidget(self._save_btn)
        root.addLayout(btn_row)

        root.addStretch()

        self._info_bar: InfoBar | None = None

    # ── Preview cache ──────────────────────────────────────────────────────

    def _building(self) -> bool:
        return self._cache_running

    def _update_cache_buttons(self) -> None:
        ready = self._cache_builder is not None
        building = self._building()
        self._cache_build_btn.setEnabled(ready and not building)
        stopping = building and self._cache_cancel.is_set()
        self._cache_stop_btn.setEnabled(building and not stopping)
        self._cache_stop_btn.setText("Stopping…" if stopping else "Stop")
        self._cache_clear_btn.setEnabled(ready and not building)

    def _refresh_cache_stats(self) -> None:
        if not self._disk_cache:
            self._cache_stats_lbl.setText("Set your MSTS folder above to enable the preview cache.")
            return
        count, size = self._disk_cache.stats()
        models, msize = self._mesh_cache.stats() if self._mesh_cache else (0, 0)
        self._cache_stats_lbl.setText(
            f"Cached pictures: <b>{count:,}</b> &nbsp;·&nbsp; saved 3D models: <b>{models:,}</b>"
            f" &nbsp;·&nbsp; disk used: <b>{(size + msize) / (1024 * 1024):.1f} MB</b>")

    @staticmethod
    def _fmt_eta(seconds: float) -> str:
        seconds = int(seconds)
        h, rem = divmod(seconds, 3600)
        m, s = divmod(rem, 60)
        return f"{h}h {m:02d}m" if h else (f"{m}m {s:02d}s" if m else f"{s}s")

    def _start_cache_build(self) -> None:
        if not self._cache_builder or self._building():
            return
        self._cache_cancel.clear()
        self._cache_running = True
        started = time.time()
        builder, cancel = self._cache_builder, self._cache_cancel
        base_done = {"n": None}

        def job(progress=None):
            def report(done: int, total: int, label: str) -> None:
                if base_done["n"] is None:
                    base_done["n"] = done
                new = done - base_done["n"]          # items actually processed this run
                rate = new / max(time.time() - started, 1e-6)
                eta = (total - done) / rate if rate > 0 and new >= 5 else None
                text = f"{done:,} / {total:,}  ·  {label}" + (f"  ·  about {self._fmt_eta(eta)} left" if eta else "")
                progress(int(1000 * done / max(total, 1)), text)
            return builder.run(report, cancel)

        self._cache_bar.setVisible(True)
        self._cache_bar.setValue(0)
        self._cache_worker = Worker(job)
        self._cache_worker.progress.connect(self._on_cache_progress)
        self._cache_worker.succeeded.connect(self._on_cache_done)
        self._cache_worker.error.connect(self._on_cache_error)
        self._update_cache_buttons()
        self._cache_status_lbl.setText("Scanning TRAINSET…")
        self._cache_worker.start()

    def _stop_cache_build(self) -> None:
        """One click is enough: stopping waits only for previews already being
        drawn, so say so and stop accepting more clicks."""
        if not self._building() or self._cache_cancel.is_set():
            return
        self._cache_cancel.set()
        self._cache_stop_btn.setEnabled(False)
        self._cache_stop_btn.setText("Stopping…")
        self._cache_status_lbl.setText(
            "Stopping… finishing the previews already in progress (a few seconds).")

    def _on_cache_progress(self, value: int, text: str) -> None:
        self._cache_bar.setValue(value)
        if self._cache_cancel.is_set():
            return                       # keep the "Stopping…" message
        self._cache_status_lbl.setText(text)
        if value % 20 == 0:
            self._refresh_cache_stats()

    def _on_cache_done(self, summary) -> None:
        self._cache_running = False
        c = summary.counts
        parts = [f"{c['rendered']:,} rendered", f"{c['cached']:,} already cached"]
        for key, label in (("no_shape", "missing shape file"), ("placeholder", "AI placeholder"),
                           ("too_large", "too large"), ("error", "failed")):
            if c[key]:
                parts.append(f"{c[key]:,} {label}")
        head = "Stopped — progress is saved. " if summary.cancelled else "Finished. "
        self._cache_status_lbl.setText(head + ", ".join(parts) + ".")
        self._cache_bar.setVisible(summary.cancelled)
        self._refresh_cache_stats()
        self._update_cache_buttons()
        self.status_message.emit("Preview cache " + ("stopped" if summary.cancelled else "build finished"))

    def _on_cache_error(self, message: str) -> None:
        self._cache_running = False
        self._cache_status_lbl.setText(f"Cache build failed: {message}")
        self._cache_bar.setVisible(False)
        self._update_cache_buttons()

    def _clear_cache(self) -> None:
        if not self._disk_cache:
            return
        if QMessageBox.question(
            self, "Clear preview cache",
            "Delete all cached preview pictures and saved 3D models? They will be "
            "rebuilt as needed (or by Build Full Preview Cache).",
        ) != QMessageBox.StandardButton.Yes:
            return
        removed = self._disk_cache.clear()
        models = self._mesh_cache.clear() if self._mesh_cache else 0
        self._cache_status_lbl.setText(f"Removed {removed:,} cached pictures and {models:,} saved 3D models.")
        self._refresh_cache_stats()

    def _stop_cache_build_on_exit(self) -> None:
        """Never leave the worker processes running (or a QThread alive) at quit."""
        self._cache_cancel.set()
        if self._cache_worker is not None and self._cache_worker.isRunning():
            self._cache_worker.wait(60000)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select MSTS Root Folder")
        if d:
            self._path_edit.setText(d)
            self._validate_path(d)

    def _validate_path(self, path: str) -> bool:
        p = Path(path)
        required = ["ROUTES", "TRAINS", "GLOBAL"]
        missing = [r for r in required if not (p / r).exists()]
        if missing:
            self._validate_lbl.setText(f"Warning: missing folders: {', '.join(missing)}")
            self._validate_lbl.setStyleSheet(f"color: {theme.WARNING}; font-size: 12px;")
            return False
        self._validate_lbl.setText("Valid MSTS installation detected")
        self._validate_lbl.setStyleSheet(f"color: {theme.SUCCESS}; font-size: 12px;")
        return True

    def _load(self) -> None:
        if not self._settings:
            return
        self._path_edit.setText(self._settings.get_msts_root())
        self._auto_backup_cb.setChecked(self._settings.get_auto_backup())
        if self._settings.get_msts_root():
            self._validate_path(self._settings.get_msts_root())

    def _save(self) -> None:
        if not self._settings:
            return
        path = self._path_edit.text().strip()
        self._settings.set_msts_root(path)
        self._settings.set("auto_backup", self._auto_backup_cb.isChecked())

        if self._info_bar:
            self._info_bar.setParent(None)  # type: ignore
        bar = InfoBar("Settings saved successfully.", "success")
        layout = self.layout()
        layout.insertWidget(layout.count() - 2, bar)
        self._info_bar = bar

        self.status_message.emit("Settings saved")
        self.settings_saved.emit()
