from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import InfoBar, SectionTitle, Separator


class SettingsPage(QWidget):
    settings_saved = Signal()
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = None
        self._build_ui()

    def set_settings_service(self, settings) -> None:
        self._settings = settings
        self._load()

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
