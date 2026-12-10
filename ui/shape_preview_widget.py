from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QGridLayout, QLabel, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from core.shape_previewer import HERO_H, HERO_W, ShapePreview, ShapePreviewer
from core.shape_scene import GpuScene
from ui import theme
from ui.preview_jobs import PreviewJobs
from ui.shape_gl_view import ShapeGLView

PREVIEW_BG = "#0a0d12"      # near-black, like TSRE's 3D view

_INFO_ORDER = ["Name", "File Name", "Dir Name", "Shape", "Type", "Size", "Mass"]


def array_to_pixmap(img: np.ndarray, background: str | None = PREVIEW_BG) -> QPixmap:
    """RGBA uint8 array → QPixmap, composited onto `background` (None keeps alpha)."""
    h, w = img.shape[:2]
    qimg = QImage(np.ascontiguousarray(img).data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    if background is None:
        return QPixmap.fromImage(qimg.copy())
    out = QPixmap(w, h)
    out.fill(QColor(background))
    p = QPainter(out)
    p.drawImage(0, 0, qimg)
    p.end()
    return out


class ShapePreviewWidget(QWidget):
    # set False after the first OpenGL failure so every widget falls back to
    # the static CPU render for the rest of the session
    gl_enabled = True

    """TSRE-style stock preview: a large dark 3D view of one engine/wagon with
    its Name / File / Dir / Shape / Type / Size / Mass underneath.

    `show_stock(kind, name, folder)` returns immediately; rendering runs on the
    shared preview thread pool. A cached static picture (if any) is shown at
    once, then replaced by an interactive GPU 3D view (rotate / pan / zoom)
    when the model has loaded. Without OpenGL it falls back to the static
    draft + final CPU render. Results for a superseded selection are discarded."""

    def __init__(self, parent: QWidget | None = None, show_info: bool = True,
                 fill: bool = False) -> None:
        """fill=True: the view grows to fill all the space it is given (the
        consist editors, where it sits in a resizable splitter); otherwise its
        height follows its width at the render's aspect ratio."""
        super().__init__(parent)
        self._fill = fill
        self._previewer: ShapePreviewer | None = None
        self._gen = 0
        self._pending: tuple[str, str, str] | None = None
        self._pixmap: QPixmap | None = None
        self._jobs = PreviewJobs.shared()
        self._jobs.partial.connect(self._on_partial)
        self._jobs.done.connect(self._on_done)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(100)   # skip renders while arrow-keying through rows
        self._debounce.timeout.connect(self._start_pending)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._stack = QStackedWidget()
        if fill:
            self._stack.setMinimumSize(200, 150)
            self._stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        else:
            self._stack.setMinimumWidth(320)
            self._stack.setFixedHeight(180)
            self._stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._image = QLabel()
        self._image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image.setWordWrap(True)
        self._image.setStyleSheet(
            f"background:{PREVIEW_BG}; border:1px solid {theme.BORDER}; border-radius:4px;"
            f"color:{theme.TEXT_MUTED}; padding:12px;"
        )
        self._stack.addWidget(self._image)
        self._gl: ShapeGLView | None = None
        if ShapePreviewWidget.gl_enabled:
            self._gl = ShapeGLView()
            self._gl.gl_failed.connect(self._on_gl_failed)
            self._stack.addWidget(self._gl)
        layout.addWidget(self._stack, 1 if fill else 0)

        self._grid_host = QWidget()
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(2, 0, 2, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(2)
        self._grid.setColumnStretch(1, 1)
        self._grid.setColumnStretch(3, 1)
        self._values: dict[str, QLabel] = {}
        self._keys: dict[str, QLabel] = {}
        for i, key in enumerate(_INFO_ORDER):
            row, col = divmod(i, 2)
            k = QLabel(f"{key}:")
            k.setStyleSheet(f"color:{theme.TEXT_MUTED}; font-size:11px;")
            v = QLabel("")
            v.setStyleSheet(f"color:{theme.TEXT}; font-size:11px;")
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.setMinimumWidth(10)
            v.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self._grid.addWidget(k, row, col * 2)
            self._grid.addWidget(v, row, col * 2 + 1)
            self._keys[key], self._values[key] = k, v
        layout.addWidget(self._grid_host)
        self._grid_host.setVisible(show_info)
        self._show_info = show_info

        self._note = QLabel("")
        self._note.setWordWrap(True)
        self._note.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self._note)
        self.clear()

    def set_previewer(self, previewer: ShapePreviewer | None) -> None:
        self._previewer = previewer
        self.clear()

    # ── public API ───────────────────────────────────────────────────────

    def clear(self, text: str = "Select an engine or wagon to preview") -> None:
        self._gen += 1
        self._pending = None
        self._debounce.stop()
        self._pixmap = None
        self._show_label()
        self._image.setPixmap(QPixmap())
        self._image.setText(text)
        self._set_info({})
        self._note.setText("")

    def show_stock(self, kind: str, name: str, folder: str) -> None:
        if not self._previewer:
            self.clear("Set your MSTS folder in Settings to enable previews")
            return
        self._gen += 1
        self._note.setText("")
        self._show_label()
        cached = self._previewer.peek_memory(kind, name, folder)
        if cached is not None and not self._use_gl():
            self._debounce.stop()
            self._pending = None
            self._set_info(self._previewer.info(kind, name, folder))
            self._show_preview(cached)
            return
        if cached is not None:              # instant picture while the 3D model loads
            self._show_preview(cached)
        else:
            self._pixmap = None
            self._image.setPixmap(QPixmap())
            self._image.setText("Loading 3D view…" if self._use_gl() else "Rendering preview…")
        self._set_info({"Name": name, "Dir Name": folder})
        self._pending = (kind, name, folder)
        self._debounce.start()

    # ── internals ────────────────────────────────────────────────────────

    def _token(self) -> tuple:
        return ("hero", id(self), self._gen)

    def _start_pending(self) -> None:
        if not self._pending or not self._previewer:
            return
        kind, name, folder = self._pending
        previewer = self._previewer
        gen = self._gen
        wanted = lambda: self._gen == gen     # False once something else is selected

        if self._use_gl():
            def gl_job(emit):
                emit(("info", previewer.info(kind, name, folder)))
                return previewer.load_scene(kind, name, folder)

            self._jobs.submit(self._token(), gl_job, priority=10, wanted=wanted)
            return

        def job(emit):
            emit(("info", previewer.info(kind, name, folder)))
            return previewer.render(kind, name, folder, on_draft=lambda d: emit(("draft", d)))

        self._jobs.submit(self._token(), job, priority=10, wanted=wanted)

    def _mine(self, token) -> bool:
        return isinstance(token, tuple) and len(token) == 3 and token[0] == "hero" \
            and token[1] == id(self) and token[2] == self._gen

    def _on_partial(self, token, payload) -> None:
        if not self._mine(token):
            return
        what, value = payload
        if what == "info":
            self._set_info(value)
        elif what == "draft":
            self._show_preview(value)

    def _on_done(self, token, result, error) -> None:
        if not self._mine(token):
            return
        if error:
            self._pixmap = None
            self._image.setPixmap(QPixmap())
            self._show_label()
            self._image.setText(f"No preview available\n\n{error}")
            return
        if isinstance(result, GpuScene):
            if self._gl is None:            # GL failed while the model was loading
                self._pending_retry()
                return
            self._gl.set_scene(result)
            self._stack.setCurrentWidget(self._gl)
            self._show_missing(result.missing_textures)
            return
        self._show_preview(result)

    # ── GPU / fallback ───────────────────────────────────────────────────

    def _use_gl(self) -> bool:
        return self._gl is not None and ShapePreviewWidget.gl_enabled

    def _show_label(self) -> None:
        self._stack.setCurrentWidget(self._image)
        if self._gl is not None:
            self._gl.set_scene(None)

    def _on_gl_failed(self, reason: str) -> None:
        ShapePreviewWidget.gl_enabled = False
        gl, self._gl = self._gl, None
        if gl is not None:
            self._stack.removeWidget(gl)
            gl.deleteLater()
        self._stack.setCurrentWidget(self._image)
        if self._previewer is not None:
            self._previewer._logger.warning(f"3D preview disabled, using static pictures: {reason}")
        self._pending_retry()

    def _pending_retry(self) -> None:
        """Re-request the current selection through the static render path."""
        if self._pending:
            self._gen += 1
            self._start_pending()

    def _set_info(self, info: dict[str, str]) -> None:
        for key in _INFO_ORDER:
            value = info.get(key, "")
            self._values[key].setText(value)
            self._values[key].setToolTip(value)
            self._keys[key].setVisible(bool(value))
            self._values[key].setVisible(bool(value))

    def _show_preview(self, preview: ShapePreview) -> None:
        self._pixmap = array_to_pixmap(preview.image)
        self._image.setText("")
        self._fit_pixmap()
        self._show_missing(preview.missing_textures)

    def _show_missing(self, missing: list[str]) -> None:
        if missing:
            self._note.setText(
                f"<span style='color:{theme.WARNING};font-size:11px;'>Missing texture: "
                f"{', '.join(missing)}</span>")

    def _fit_pixmap(self) -> None:
        if self._pixmap is None:
            return
        w = max(self._image.width() - 2, 1)
        if self._fill:
            h = max(self._image.height() - 2, 1)
            self._image.setPixmap(self._pixmap.scaled(
                w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            return
        self._image.setPixmap(self._pixmap.scaledToWidth(w, Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._fill:
            # keep the image area at the render's aspect ratio so nothing gets cropped
            self._stack.setFixedHeight(max(180, int(self._stack.width() * HERO_H / HERO_W)))
        self._fit_pixmap()
