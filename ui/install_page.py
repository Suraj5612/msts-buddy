from __future__ import annotations
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui import theme
from ui.widgets import BusyOverlay, Card, InfoBar, LogPanel, ProgressPanel, SectionTitle, Worker

ARCHIVE_SUFFIXES = (".zip", ".rar", ".7z")
AUTO_DETECT_LABEL = "Auto-detect from .act file"

RESULT_STYLES = {
    "installed": ("✓  Installed", theme.SUCCESS),
    "skipped":   ("⚠  Skipped",   theme.WARNING),
    "failed":    ("✗  Failed",    theme.ERROR),
}


def _format_size(size: float) -> str:
    for unit in ("bytes", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class DropZone(QFrame):
    """Archive picker. Shows a drop target while empty (click or drag a file),
    and the chosen file's details once one is selected."""

    files_dropped = Signal(list)
    browse_requested = Signal()
    cleared = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("dropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(190)
        self._has_file = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)
        lay.addStretch()

        self._icon = self._label(lay, f"font-size: 34px; color: {theme.ACCENT_HOVER};")
        self._title = self._label(lay, f"font-size: 15px; font-weight: 600; color: {theme.TEXT};")
        self._detail = self._label(lay, f"font-size: 12px; color: {theme.TEXT_MUTED};")
        lay.addSpacing(8)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self._browse_btn = QPushButton()
        self._browse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._browse_btn.clicked.connect(self.browse_requested)
        self._remove_btn = QPushButton("Remove")
        self._remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._remove_btn.clicked.connect(self.cleared)
        buttons.addWidget(self._browse_btn)
        buttons.addWidget(self._remove_btn)
        buttons.addStretch()
        lay.addLayout(buttons)
        lay.addStretch()

        self.show_empty()

    def _label(self, layout: QVBoxLayout, style: str) -> QLabel:
        lbl = QLabel()
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(style)
        layout.addWidget(lbl)
        return lbl

    def show_empty(self) -> None:
        self._has_file = False
        self._icon.setText("⬇")
        self._title.setText("Drag and drop your archive here")
        self._detail.setText("Supports .zip, .rar and .7z")
        self._browse_btn.setText("Browse files…")
        self._remove_btn.hide()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("")
        self._apply_style()

    def show_file(self, path: Path) -> None:
        self._has_file = True
        try:
            size = _format_size(path.stat().st_size)
        except OSError:
            size = "size unknown"
        self._icon.setText("📦")
        self._title.setText(path.name)
        self._detail.setText(f"{path.suffix.lstrip('.').upper()} archive  ·  {size}")
        self._browse_btn.setText("Change file…")
        self._remove_btn.show()
        self.unsetCursor()
        self.setToolTip(str(path))
        self._apply_style()

    def _apply_style(self, hover: bool = False) -> None:
        if hover:
            border, background = f"2px dashed {theme.ACCENT_HOVER}", theme.SELECTION
        elif self._has_file:
            border, background = f"2px solid {theme.ACCENT}", theme.BG
        else:
            border, background = f"2px dashed {theme.BORDER}", theme.BG
        self.setStyleSheet(f"""
            QFrame#dropZone {{
                background-color: {background};
                border: {border};
                border-radius: 10px;
            }}
            QFrame#dropZone:hover {{ border-color: {theme.ACCENT_HOVER}; }}
            QLabel {{ background: transparent; border: none; }}
        """)

    def mouseReleaseEvent(self, event) -> None:
        if (not self._has_file and event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.browse_requested.emit()
        super().mouseReleaseEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._apply_style(hover=True)

    def dragLeaveEvent(self, event) -> None:
        self._apply_style()

    def dropEvent(self, event: QDropEvent) -> None:
        self._apply_style()
        event.acceptProposedAction()
        paths = [u.toLocalFile() for u in event.mimeData().urls()]
        self.files_dropped.emit(paths)


class InstallPage(QWidget):
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._installer = None
        self._fs = None
        self._worker: Worker | None = None
        self._archive_path: str = ""
        self._busy = False
        self._build_ui()
        self._overlay = BusyOverlay(self)
        self._show_idle_results()
        self._update_controls()

    def set_installer(self, installer) -> None:
        self._installer = installer
        self._update_controls()

    def set_file_service(self, fs) -> None:
        self._fs = fs
        self._populate_routes()
        self._update_controls()

    # ── Layout ────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(32, 24, 32, 24)
        root.setSpacing(12)

        root.addWidget(SectionTitle(
            "Install Activity",
            "Add an activity to your MSTS installation from a ZIP, RAR or 7Z archive",
        ))

        columns = QHBoxLayout()
        columns.setSpacing(16)

        steps = QVBoxLayout()
        steps.setSpacing(14)
        steps.addWidget(self._build_archive_card(), 1)
        steps.addWidget(self._build_route_card())
        steps.addWidget(self._build_action_card())

        columns.addLayout(steps, 2)
        columns.addWidget(self._build_results_card(), 3)
        root.addLayout(columns, 1)

    def _build_archive_card(self) -> Card:
        card = Card("1.  Choose an archive")
        self._drop = DropZone()
        self._drop.files_dropped.connect(self._on_files_dropped)
        self._drop.browse_requested.connect(self._browse)
        self._drop.cleared.connect(self._clear_archive)
        card.body.addWidget(self._drop, 1)
        return card

    def _build_route_card(self) -> Card:
        card = Card("2.  Pick the target route")
        row = QHBoxLayout()
        row.setSpacing(8)
        self._route_combo = QComboBox()
        self._route_combo.addItem(AUTO_DETECT_LABEL, None)
        self._route_combo.setMinimumHeight(34)
        self._refresh_routes_btn = QPushButton("⟳  Refresh")
        self._refresh_routes_btn.setMinimumHeight(34)
        self._refresh_routes_btn.setToolTip("Reload the route list from disk")
        self._refresh_routes_btn.clicked.connect(self._populate_routes)
        row.addWidget(self._route_combo, 1)
        row.addWidget(self._refresh_routes_btn)
        card.body.addLayout(row)
        card.body.addWidget(self._hint(
            "Auto-detect reads the route from the activity file. "
            "Choose a route yourself if the archive has no .act file."
        ))
        return card

    def _build_action_card(self) -> Card:
        card = Card("3.  Install")
        self._install_btn = QPushButton("Install Activity")
        self._install_btn.setObjectName("primary")
        self._install_btn.setMinimumHeight(42)
        self._install_btn.clicked.connect(self._run_install)
        card.body.addWidget(self._install_btn)
        self._progress = ProgressPanel()
        card.body.addWidget(self._progress)
        self._action_hint = self._hint("")
        card.body.addWidget(self._action_hint)
        return card

    def _build_results_card(self) -> Card:
        card = Card("Installation results")

        self._log_btn = QPushButton("Show log")
        self._log_btn.setCheckable(True)
        self._log_btn.toggled.connect(self._toggle_log)
        card.header.addWidget(self._log_btn)

        self._banner = InfoBar("")
        card.body.addWidget(self._banner)

        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Status", "File", "Destination"])
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(34)
        table.setShowGrid(False)
        # Keep both ends of a long path readable: route name and sub-folder.
        table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        table.setWordWrap(False)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 112)
        self._results = table
        card.body.addWidget(table, 1)

        self._empty_label = QLabel()
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 13px;")
        card.body.addWidget(self._empty_label, 1)

        self._log = LogPanel()
        self._log.hide()
        card.body.addWidget(self._log)
        return card

    def _hint(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(f"color: {theme.TEXT_MUTED}; font-size: 11px;")
        return lbl

    def _toggle_log(self, visible: bool) -> None:
        self._log.setVisible(visible)
        self._log_btn.setText("Hide log" if visible else "Show log")

    # ── State ─────────────────────────────────────────────────────────────

    def _update_controls(self) -> None:
        configured = self._installer is not None and self._fs is not None
        ready = configured and bool(self._archive_path) and not self._busy
        self._install_btn.setEnabled(ready)
        self._install_btn.setText("Installing…" if self._busy else "Install Activity")
        for widget in (self._drop, self._route_combo, self._refresh_routes_btn):
            widget.setEnabled(not self._busy)

        if not configured:
            hint = "Set your MSTS folder in Settings before installing."
        elif not self._archive_path:
            hint = "Choose an archive to enable installing."
        else:
            hint = "Any file that would be overwritten is backed up first."
        self._action_hint.setText(hint)

    def _show_idle_results(self, message: str = "") -> None:
        self._results.setRowCount(0)
        self._results.hide()
        self._banner.hide()
        self._empty_label.setText(
            message or "Nothing installed yet.\nInstalled files will be listed here."
        )
        self._empty_label.show()

    def _populate_routes(self) -> None:
        current = self._route_combo.currentData()
        self._route_combo.clear()
        self._route_combo.addItem(AUTO_DETECT_LABEL, None)
        if self._fs:
            for route in self._fs.get_routes():
                self._route_combo.addItem(route.name, route.name)
        # Restore previous selection if still present
        if current:
            idx = self._route_combo.findData(current)
            if idx >= 0:
                self._route_combo.setCurrentIndex(idx)

    # ── Archive selection ─────────────────────────────────────────────────

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Archive", "",
            "Archives (*.zip *.rar *.7z);;All Files (*)"
        )
        if path:
            self._set_archive(path)

    def _on_files_dropped(self, paths: list[str]) -> None:
        archives = [p for p in paths if Path(p).suffix.lower() in ARCHIVE_SUFFIXES]
        if not archives:
            self._show_banner("That file type isn't supported. Drop a .zip, .rar or .7z archive.",
                              "warning")
            return
        self._set_archive(archives[0])
        if len(archives) > 1:
            self.status_message.emit(
                f"One archive at a time — selected {Path(archives[0]).name}")

    def _set_archive(self, path: str) -> None:
        self._archive_path = path
        self._drop.show_file(Path(path))
        self._progress.reset()
        self._show_idle_results("Ready to install.\nInstalled files will be listed here.")
        self._update_controls()

    def _clear_archive(self) -> None:
        self._archive_path = ""
        self._drop.show_empty()
        self._progress.reset()
        self._show_idle_results()
        self._update_controls()

    # ── Install ───────────────────────────────────────────────────────────

    def _run_install(self) -> None:
        if not self._installer or not self._archive_path or self._busy:
            return
        self._busy = True
        self._update_controls()
        self._progress.reset()
        self._log.clear()
        self._show_idle_results("Installing…")

        route = self._route_combo.currentData()  # None → auto-detect
        archive = self._archive_path

        def do_install(progress=None):
            return self._installer.install(
                archive,
                route_name=route or "",
                progress=progress,
            )

        name = Path(archive).name
        self._overlay.start(f"Installing {name}…\nExtracting archive — large ones take a while")
        self._worker = Worker(do_install)
        self._worker.progress.connect(self._on_progress)
        self._worker.succeeded.connect(self._on_done)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_progress(self, pct: int, message: str) -> None:
        self._progress.update(pct, message)
        self._log.append_entry("INFO", message)
        # RAR / 7z report nothing while extracting: keep the moving bar until
        # real progress arrives.
        if pct > 5:
            self._overlay.set_progress(pct, f"Installing… {pct}%\n{message}")

    def _on_done(self, result) -> None:
        self._busy = False
        self._overlay.stop()
        self._update_controls()

        rows = [("installed", Path(f).name, self._relative_folder(f), f)
                for f in result.installed_files]
        rows += [("failed", err, "", err) for err in result.errors]
        rows += [("skipped", name, "No known destination", name)
                 for name in result.skipped_files]
        self._fill_results(rows)

        if result.success:
            count = len(result.installed_files)
            message = f"Installed {count} file{'s' if count != 1 else ''}"
            if result.route_name:
                message += f" to route '{result.route_name}'"
            problems = len(result.errors) + len(result.skipped_files)
            if problems:
                message += f" — {problems} not installed, see the list below"
            self._show_banner(message, "warning" if problems else "success")
            self._progress.update(100, "Finished")
        else:
            message = result.message or "Installation failed"
            self._show_banner(message, "error")
            self._progress.update(0, "Not installed")
            self._log.append_entry("ERROR", message)

        self.status_message.emit(result.message)

    def _on_error(self, msg: str) -> None:
        self._busy = False
        self._overlay.stop()
        self._update_controls()
        self._show_idle_results("Nothing was reported as installed.\nOpen the log for details.")
        self._show_banner(f"Installation failed: {msg}", "error")
        self._log.append_entry("ERROR", msg)
        self._progress.update(0, "Not installed")
        self.status_message.emit(f"Error: {msg}")

    def _show_banner(self, message: str, level: str) -> None:
        self._banner.set_message(message, level)
        self._banner.show()

    def _relative_folder(self, file_path: str) -> str:
        folder = Path(file_path).parent
        try:
            return str(folder.relative_to(self._fs.root))
        except (AttributeError, ValueError):
            return str(folder)

    def _fill_results(self, rows: list[tuple[str, str, str, str]]) -> None:
        self._results.setRowCount(len(rows))
        for row, (kind, name, destination, tooltip) in enumerate(rows):
            label, color = RESULT_STYLES[kind]
            status = QTableWidgetItem(label)
            status.setForeground(QColor(color))
            self._results.setItem(row, 0, status)
            for col, text in ((1, name), (2, destination)):
                item = QTableWidgetItem(text)
                item.setToolTip(tooltip)
                self._results.setItem(row, col, item)
        self._results.setVisible(bool(rows))
        self._empty_label.setText("No files were installed.")
        self._empty_label.setVisible(not rows)

    def append_log(self, level: str, message: str) -> None:
        self._log.append_entry(level, message)
