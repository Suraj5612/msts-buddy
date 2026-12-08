"""Interactive TSRE-style 3D view of one engine/wagon, drawn on the GPU.

Orbit camera around the model:
    left-drag            rotate (yaw / pitch)
    right- or mid-drag   pan
    wheel                zoom
    double-click         reset to the default 3/4 view

Uses only Qt's own OpenGL wrappers (no PyOpenGL). Shaders are GLSL 1.10 so
they run on the default compatibility context of old GPUs too. If the context
or the shaders fail, `gl_failed` is emitted and the owner falls back to the
static CPU-rendered picture."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QImage, QMatrix4x4, QSurfaceFormat, QVector3D
from PySide6.QtOpenGL import QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram, QOpenGLTexture
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QLabel

from core.shape_scene import FLOATS_PER_VERTEX, GpuScene

# GL enums (Qt's Python bindings don't export them)
GL_TRIANGLES = 0x0004
GL_FLOAT = 0x1406
GL_DEPTH_TEST = 0x0B71
GL_MULTISAMPLE = 0x809D
GL_COLOR_BUFFER_BIT = 0x4000
GL_DEPTH_BUFFER_BIT = 0x0100

DEFAULT_YAW, DEFAULT_PITCH = -35.0, 12.0     # same framing as the static hero render
FOV_DEG = 35.0
BG = (0x0a / 255, 0x0d / 255, 0x12 / 255)

_VERT = """
attribute vec3 a_pos;
attribute vec2 a_uv;
attribute vec3 a_normal;
uniform mat4 u_mvp;
varying vec2 v_uv;
varying vec3 v_normal;
void main() {
    v_uv = a_uv;
    v_normal = a_normal;
    gl_Position = u_mvp * vec4(a_pos, 1.0);
}
"""

_FRAG = """
uniform sampler2D u_tex;
uniform bool u_textured;
uniform bool u_alpha_test;
uniform vec3 u_light;
varying vec2 v_uv;
varying vec3 v_normal;
void main() {
    vec4 c = u_textured ? texture2D(u_tex, v_uv) : vec4(0.745, 0.745, 0.745, 1.0);
    if (u_alpha_test && c.a < 0.5) discard;
    float lambert = abs(dot(normalize(v_normal), u_light));
    gl_FragColor = vec4(c.rgb * (0.55 + 0.45 * lambert), 1.0);
}
"""


def _basis(yaw_deg: float, pitch_deg: float):
    """Camera vectors in MSTS shape space (same convention as core.shape_renderer)."""
    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    to_cam = np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)])
    f = -to_cam
    right = np.cross([0.0, 1.0, 0.0], f)
    right /= np.linalg.norm(right)
    up = np.cross(f, right)
    return to_cam, right, up, f


class ShapeGLView(QOpenGLWidget):
    gl_failed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        fmt = QSurfaceFormat()
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.setMinimumSize(200, 120)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self._ok = False
        self._program: QOpenGLShaderProgram | None = None
        self._vbo: QOpenGLBuffer | None = None
        self._textures: list[QOpenGLTexture | None] = []
        self._scene: GpuScene | None = None
        self._pending: GpuScene | None = None

        self._center = np.zeros(3)
        self._radius = 1.0
        self._corners = np.zeros((8, 3))
        self._reset_camera()
        self._drag_pos: QPoint | None = None
        self._drag_button = Qt.MouseButton.NoButton

        self._hint = QLabel("Drag: rotate · Right-drag: pan · Wheel: zoom · Double-click: reset", self)
        self._hint.setStyleSheet("color:rgba(255,255,255,110); background:transparent; font-size:10px;")
        self._hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._hint.adjustSize()

    # ── public API ───────────────────────────────────────────────────────

    def set_scene(self, scene: GpuScene | None) -> None:
        """Show a new model (GL upload happens on the next paint)."""
        self._pending = scene
        if scene is not None:
            self._center = np.array(scene.center, dtype=np.float64)
            self._radius = max(scene.radius, 0.1)
            lo, hi = np.array(scene.bbox_min), np.array(scene.bbox_max)
            self._corners = np.array([[(lo, hi)[i >> k & 1][k] for k in range(3)] for i in range(8)])
        self.update()

    def reset_view(self) -> None:
        self._reset_camera()
        self.update()

    # ── camera ───────────────────────────────────────────────────────────

    def _reset_camera(self) -> None:
        self._yaw, self._pitch = DEFAULT_YAW, DEFAULT_PITCH
        self._target = self._center.copy()
        # closest distance at which all 8 bbox corners fit in the frustum
        aspect = max(self.width(), 1) / max(self.height(), 1)
        tan_v = math.tan(math.radians(FOV_DEG) / 2)
        tan_h = tan_v * aspect
        _, right, up, f = _basis(self._yaw, self._pitch)
        rel = self._corners - self._target
        need = np.maximum(np.abs(rel @ right) / tan_h, np.abs(rel @ up) / tan_v) - rel @ f
        self._dist = max(float(need.max()) * 1.08, self._radius * 0.1)

    def _matrices(self) -> tuple[QMatrix4x4, np.ndarray]:
        to_cam, right, up, f = _basis(self._yaw, self._pitch)
        eye = self._target + to_cam * self._dist
        # MSTS is left-handed: flip Z into GL's right-handed space
        flip = np.array([1.0, 1.0, -1.0])
        e, t = eye * flip, self._target * flip
        proj = QMatrix4x4()
        near = max(self._dist * 0.01, 0.01)
        far = self._dist + self._radius * 4 + 10
        proj.perspective(FOV_DEG, max(self.width(), 1) / max(self.height(), 1), near, far)
        view = QMatrix4x4()
        view.lookAt(QVector3D(*e), QVector3D(*t), QVector3D(0, 1, 0))
        model = QMatrix4x4()
        model.scale(1.0, 1.0, -1.0)
        light = -f * 0.9 - right * 0.3 + up * 0.5
        light /= np.linalg.norm(light)
        return proj * view * model, light

    # ── GL lifecycle ─────────────────────────────────────────────────────

    def initializeGL(self) -> None:  # noqa: N802
        ctx = self.context()
        if ctx is None or not ctx.isValid():
            self.gl_failed.emit("No OpenGL context")
            return
        ctx.aboutToBeDestroyed.connect(self._release_gl)
        prog = QOpenGLShaderProgram(self)
        ok = prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERT) and \
            prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAG)
        if ok:
            prog.bindAttributeLocation("a_pos", 0)
            prog.bindAttributeLocation("a_uv", 1)
            prog.bindAttributeLocation("a_normal", 2)
            ok = prog.link()
        if not ok:
            self.gl_failed.emit(f"OpenGL shader error: {prog.log().strip()}")
            return
        self._program = prog
        self._ok = True
        gl = ctx.functions()
        gl.glClearColor(BG[0], BG[1], BG[2], 1.0)
        gl.glEnable(GL_DEPTH_TEST)

    def resizeGL(self, w: int, h: int) -> None:  # noqa: N802
        self._hint.move(8, h - self._hint.height() - 6)

    def paintGL(self) -> None:  # noqa: N802
        gl = self.context().functions()
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        if not self._ok:
            return
        if self._pending is not None:
            self._upload(self._pending)
            self._pending = None
        scene = self._scene
        if scene is None or self._vbo is None:
            return
        gl.glEnable(GL_DEPTH_TEST)
        gl.glEnable(GL_MULTISAMPLE)

        mvp, light = self._matrices()
        prog = self._program
        prog.bind()
        prog.setUniformValue("u_mvp", mvp)
        prog.setUniformValue("u_light", QVector3D(*light))
        prog.setUniformValue1i("u_tex", 0)

        self._vbo.bind()
        stride = FLOATS_PER_VERTEX * 4
        for loc, offset, size in ((0, 0, 3), (1, 12, 2), (2, 20, 3)):
            prog.enableAttributeArray(loc)
            prog.setAttributeBuffer(loc, GL_FLOAT, offset, size, stride)

        for b in scene.batches:
            tex = self._textures[b.slot] if 0 <= b.slot < len(self._textures) else None
            if tex is not None:
                tex.bind(0)
            prog.setUniformValue1i("u_textured", 1 if tex is not None else 0)
            prog.setUniformValue1i("u_alpha_test", 1 if b.alpha_test else 0)
            gl.glDrawArrays(GL_TRIANGLES, b.first, b.count)

        for loc in (0, 1, 2):
            prog.disableAttributeArray(loc)
        self._vbo.release()
        prog.release()

    def _upload(self, scene: GpuScene) -> None:
        self._free_scene()
        vbo = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        vbo.create()
        vbo.bind()
        data = scene.vertices.tobytes()
        vbo.allocate(data, len(data))
        vbo.release()
        self._vbo = vbo
        self._textures = []
        for tex in scene.textures:
            if tex is None:
                self._textures.append(None)
                continue
            rgba = np.ascontiguousarray(tex.rgba)
            img = QImage(rgba.data, tex.width, tex.height, tex.width * 4, QImage.Format.Format_RGBA8888)
            t = QOpenGLTexture(img.copy(), QOpenGLTexture.MipMapGeneration.GenerateMipMaps)
            t.setMinificationFilter(QOpenGLTexture.Filter.LinearMipMapLinear)
            t.setMagnificationFilter(QOpenGLTexture.Filter.Linear)
            t.setWrapMode(QOpenGLTexture.WrapMode.Repeat)
            self._textures.append(t)
        self._scene = scene
        self._reset_camera()          # widget size is valid here

    def _free_scene(self) -> None:
        for t in self._textures:
            if t is not None:
                t.destroy()
        self._textures = []
        if self._vbo is not None:
            self._vbo.destroy()
            self._vbo = None
        self._scene = None

    def _release_gl(self) -> None:
        self.makeCurrent()
        self._free_scene()
        self._program = None
        self._ok = False
        self.doneCurrent()

    # ── mouse ────────────────────────────────────────────────────────────

    def mousePressEvent(self, e) -> None:  # noqa: N802
        self._drag_pos = e.position().toPoint()
        self._drag_button = e.button()
        self.setCursor(Qt.CursorShape.ClosedHandCursor if e.button() == Qt.MouseButton.LeftButton
                       else Qt.CursorShape.SizeAllCursor)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        self._drag_pos = None
        self._drag_button = Qt.MouseButton.NoButton
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._drag_pos is None:
            return
        pos = e.position().toPoint()
        dx, dy = pos.x() - self._drag_pos.x(), pos.y() - self._drag_pos.y()
        self._drag_pos = pos
        if self._drag_button == Qt.MouseButton.LeftButton:
            self._yaw = (self._yaw + dx * 0.4) % 360.0
            self._pitch = max(-89.0, min(89.0, self._pitch + dy * 0.4))
        else:
            _, right, up, _ = _basis(self._yaw, self._pitch)
            per_px = 2 * self._dist * math.tan(math.radians(FOV_DEG) / 2) / max(self.height(), 1)
            self._target = self._target - right * dx * per_px + up * dy * per_px
        self.update()

    def wheelEvent(self, e) -> None:  # noqa: N802
        steps = e.angleDelta().y() / 120.0
        self._dist = max(self._radius * 0.05, min(self._radius * 12, self._dist * (0.85 ** steps)))
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        self.reset_view()
