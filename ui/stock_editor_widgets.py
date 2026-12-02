from __future__ import annotations

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QVBoxLayout,
)

from ui import theme
from ui.widgets import COMBO_SEARCH_ROLE, make_combo_searchable
from ui.shape_preview_widget import ShapePreviewWidget
from models.consist import StockEntry

# Rows in lists/combos are far too small for a model preview, so engine/wagon
# rows are told apart with a colored swatch icon; the actual textured 3D
# preview lives in ShapePreviewWidget, shown beside the selection.
_KIND_COLOR = {"Engine": theme.ACCENT, "Wagon": theme.WARNING}
_KIND_GLYPH = {"Engine": "⚙", "Wagon": "▭"}
_icon_cache: dict[str, QIcon] = {}


def stock_icon(kind: str) -> QIcon:
    icon = _icon_cache.get(kind)
    if icon is not None:
        return icon

    size = 18
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(_KIND_COLOR[kind]))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(0, 0, size, size, 4, 4)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, _KIND_GLYPH[kind])
    painter.end()

    icon = QIcon(pixmap)
    _icon_cache[kind] = icon
    return icon


def stock_row_text(entry: StockEntry, found: bool = True) -> str:
    text = f"{entry.kind} — {entry.name}  ({entry.folder})"
    if entry.flip:
        text += "   [Flipped]"
    if not found:
        text += "   [BROKEN]"
    return text


class AddStockDialog(QDialog):
    """Small picker for adding a new engine or wagon to a consist being edited.

    Lets the user pick a quantity and where in the consist the new copies
    should land — at the start, at the end, or right after whatever row is
    currently selected in the stock list — instead of always appending to
    the bottom and requiring a manual drag."""

    def __init__(self, kind: str, file_service, has_current: bool, parent=None, previewer=None) -> None:
        super().__init__(parent)
        self._kind = kind  # "Engine" or "Wagon"
        self._result: tuple[str, str, int, str] | None = None

        self.setWindowTitle(f"Add {kind}")
        self.setWindowIcon(stock_icon(kind))
        self.setMinimumWidth(780)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 20, 20, 20)

        layout.addWidget(QLabel(f"Select {kind.lower()} to add (type to search):"))

        available = file_service.list_all_engines() if kind == "Engine" else file_service.list_all_wagons()

        self._combo = QComboBox()
        self._combo.setMinimumWidth(440)
        self._combo.setIconSize(QSize(16, 16))
        self._combo.setEditable(True)
        self._combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        icon = stock_icon(kind)
        for name, folder in available:
            self._combo.addItem(icon, f"{name}  ({folder})", (name, folder))
            self._combo.setItemData(self._combo.count() - 1, name, COMBO_SEARCH_ROLE)
        self._combo.setCurrentIndex(-1)
        self._combo.clearEditText()
        make_combo_searchable(self._combo, search_role=COMBO_SEARCH_ROLE)
        layout.addWidget(self._combo)

        self._preview = ShapePreviewWidget()
        self._preview.set_previewer(previewer)
        layout.addWidget(self._preview)
        self._combo.currentIndexChanged.connect(self._on_combo_changed)

        qty_row = QHBoxLayout()
        qty_row.addWidget(QLabel("Quantity:"))
        self._qty_spin = QSpinBox()
        self._qty_spin.setMinimum(1)
        self._qty_spin.setMaximum(999)
        self._qty_spin.setValue(1)
        qty_row.addWidget(self._qty_spin)
        qty_row.addStretch()
        layout.addLayout(qty_row)

        add_row = QHBoxLayout()
        self._start_btn = QPushButton("Add at Start")
        self._current_btn = QPushButton("Add at Current")
        self._end_btn = QPushButton("Add at End")
        self._end_btn.setObjectName("primary")
        self._start_btn.clicked.connect(lambda: self._on_add("start"))
        self._current_btn.clicked.connect(lambda: self._on_add("current"))
        self._end_btn.clicked.connect(lambda: self._on_add("end"))
        self._current_btn.setEnabled(has_current)
        self._current_btn.setToolTip(
            "" if has_current else "Select a row in the stock list first"
        )
        add_row.addWidget(self._start_btn)
        add_row.addWidget(self._current_btn)
        add_row.addWidget(self._end_btn)
        layout.addLayout(add_row)

        cancel_row = QHBoxLayout()
        cancel_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        cancel_row.addWidget(cancel_btn)
        layout.addLayout(cancel_row)

        if not available:
            layout.addWidget(QLabel(
                f"<span style='color:{theme.WARNING};'>"
                f"No .{'eng' if kind == 'Engine' else 'wag'} files found in TRAINSET</span>"
            ))
            self._start_btn.setEnabled(False)
            self._current_btn.setEnabled(False)
            self._end_btn.setEnabled(False)

    def _on_combo_changed(self, idx: int) -> None:
        data = self._combo.itemData(idx) if idx >= 0 else None
        if data:
            self._preview.show_stock(self._kind, data[0], data[1])
        else:
            self._preview.clear()

    def _on_add(self, position: str) -> None:
        idx = self._combo.currentIndex()
        if idx < 0:
            idx = self._combo.findText(self._combo.currentText(), Qt.MatchFlag.MatchFixedString)
        if idx < 0:
            return
        data = self._combo.itemData(idx)
        if not data:
            return
        name, folder = data
        self._result = (name, folder, self._qty_spin.value(), position)
        self.accept()

    def selected_stock(self) -> tuple[str, str, int, str] | None:
        return self._result
