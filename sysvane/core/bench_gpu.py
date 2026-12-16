"""GPU benchmark: renders heavy fragment shaders into an offscreen framebuffer and counts frames.

Rendering off-screen means no V-Sync cap and no window needed. Work is done in short slices on
the UI thread (OpenGL contexts are thread-bound) so the app stays responsive.
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QOffscreenSurface, QOpenGLContext, QSurfaceFormat
from PySide6.QtOpenGL import (QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat, QOpenGLShader,
                              QOpenGLShaderProgram, QOpenGLVertexArrayObject)

GL_TRIANGLES = 0x0004
GL_COLOR_BUFFER_BIT = 0x4000
GL_RENDERER = 0x1F01
GL_VERSION = 0x1F02
GL_VENDOR = 0x1F00

VERTEX = """#version 330 core
out vec2 uv;
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);   // fullscreen triangle
    uv = p;
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

FRACTAL = """#version 330 core
in vec2 uv; out vec4 frag;
uniform float t; uniform vec2 res;
void main() {
    vec2 p = (uv - 0.5) * vec2(res.x / res.y, 1.0);
    float zoom = 1.6 + 0.8 * sin(t * 0.35);
    vec2 c = vec2(-0.7436447860, 0.1318252536) + p * pow(0.35, zoom * 3.0);
    vec2 z = vec2(0.0); float n = 0.0;
    for (int i = 0; i < 600; i++) {
        z = vec2(z.x * z.x - z.y * z.y, 2.0 * z.x * z.y) + c;
        if (dot(z, z) > 256.0) break;
        n += 1.0;
    }
    float s = n - log2(log2(max(dot(z, z), 1.0001))) + 4.0;
    vec3 col = 0.5 + 0.5 * cos(3.0 + s * 0.12 + vec3(0.0, 0.6, 1.0));
    if (n >= 599.0) col = vec3(0.02, 0.03, 0.05);
    frag = vec4(col, 1.0);
}
"""

RAYMARCH = """#version 330 core
in vec2 uv; out vec4 frag;
uniform float t; uniform vec2 res;
float sdBox(vec3 p, vec3 b) { vec3 q = abs(p) - b; return length(max(q, 0.0)) + min(max(q.x, max(q.y, q.z)), 0.0); }
float map(vec3 p) {
    vec3 q = p; q.xz = mod(q.xz + 2.0, 4.0) - 2.0;
    float s = length(q - vec3(0.0, 0.6 + 0.3 * sin(t + p.x), 0.0)) - 0.7;
    float b = sdBox(q - vec3(0.0, -0.4, 0.0), vec3(1.1, 0.25, 1.1)) - 0.05;
    float g = p.y + 0.65;
    return min(min(s, b), g);
}
vec3 normal(vec3 p) { vec2 e = vec2(0.0015, 0.0);
    return normalize(vec3(map(p + e.xyy) - map(p - e.xyy), map(p + e.yxy) - map(p - e.yxy), map(p + e.yyx) - map(p - e.yyx))); }
float shadow(vec3 ro, vec3 rd) { float r = 1.0, d = 0.05;
    for (int i = 0; i < 48; i++) { float h = map(ro + rd * d); r = min(r, 10.0 * h / d); d += clamp(h, 0.02, 0.4); if (h < 0.001 || d > 12.0) break; }
    return clamp(r, 0.0, 1.0); }
void main() {
    vec2 p = (uv - 0.5) * vec2(res.x / res.y, 1.0);
    vec3 ro = vec3(4.0 * sin(t * 0.3), 2.2, 4.0 * cos(t * 0.3) + t);
    vec3 ta = vec3(0.0, 0.0, t);
    vec3 ww = normalize(ta - ro), uu = normalize(cross(ww, vec3(0, 1, 0))), vv = cross(uu, ww);
    vec3 rd = normalize(p.x * uu + p.y * vv + 1.6 * ww);
    float d = 0.0; bool hit = false;
    for (int i = 0; i < 160; i++) { float h = map(ro + rd * d); if (h < 0.0008) { hit = true; break; } d += h; if (d > 40.0) break; }
    vec3 col = vec3(0.55, 0.7, 0.9) - rd.y * 0.3;
    if (hit) {
        vec3 pos = ro + rd * d, n = normal(pos), l = normalize(vec3(0.6, 0.8, -0.4));
        float dif = max(dot(n, l), 0.0) * shadow(pos + n * 0.01, l);
        float occ = 0.0; for (int k = 1; k < 6; k++) { float h = 0.06 * float(k); occ += h - map(pos + n * h); }
        vec3 base = mix(vec3(0.85, 0.4, 0.25), vec3(0.3, 0.6, 0.9), step(0.0, sin(pos.x * 0.8) * sin(pos.z * 0.8)));
        col = base * (0.15 + 0.85 * dif) * clamp(1.0 - 3.0 * occ, 0.2, 1.0);
        col = mix(col, vec3(0.55, 0.7, 0.9), 1.0 - exp(-0.004 * d * d));
    }
    frag = vec4(pow(col, vec3(0.4545)), 1.0);
}
"""

TESTS = [("fractal", "Fractal (shader math)", FRACTAL), ("raymarch", "Ray-marched scene", RAYMARCH)]
RESOLUTIONS = {"1080p": (1920, 1080), "1440p": (2560, 1440), "4K": (3840, 2160)}
SOFTWARE_RENDERERS = ("llvmpipe", "softpipe", "swrast", "microsoft basic render", "gdi generic")


class GpuBenchmark(QObject):
    progress = Signal(dict)     # {'test', 'fraction', 'fps', 'text'}
    finished = Signal(dict)     # {'renderer', 'version', 'width', 'height', 'fps': {test: fps}, 'score', 'previews'}
    failed = Signal(str)

    def __init__(self, resolution: str = "1080p", seconds: float = 6.0, size: tuple[int, int] | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.w, self.h = size or RESOLUTIONS.get(resolution, (1920, 1080))
        self.seconds = seconds
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._slice)
        self._cancel = False

    # ---------------------------------------------------------------- setup
    def start(self) -> None:
        try:
            self._setup()
        except Exception as exc:  # noqa: BLE001
            self._cleanup()
            self.failed.emit(str(exc))
            return
        self.results: dict[str, float] = {}
        self.previews: dict[str, QImage] = {}
        self.test_index = -1
        self._next_test()

    def cancel(self) -> None:
        self._cancel = True

    def _setup(self) -> None:
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        fmt.setSwapInterval(0)
        self.ctx = QOpenGLContext()
        self.ctx.setFormat(fmt)
        if not self.ctx.create():
            raise RuntimeError("Couldn't create an OpenGL 3.3 context. Update your graphics driver.")
        self.surface = QOffscreenSurface()
        self.surface.setFormat(self.ctx.format())
        self.surface.create()
        if not self.ctx.makeCurrent(self.surface):
            raise RuntimeError("Couldn't activate the OpenGL context.")
        got = self.ctx.format()
        if (got.majorVersion(), got.minorVersion()) < (3, 3):
            raise RuntimeError(f"OpenGL {got.majorVersion()}.{got.minorVersion()} found; 3.3 or newer is needed.")
        self.gl = self.ctx.functions()
        self.renderer = str(self.gl.glGetString(GL_RENDERER) or "Unknown GPU")
        self.version = str(self.gl.glGetString(GL_VERSION) or "")
        self.vendor = str(self.gl.glGetString(GL_VENDOR) or "")
        ffmt = QOpenGLFramebufferObjectFormat()
        ffmt.setAttachment(QOpenGLFramebufferObject.NoAttachment)
        self.fbo = QOpenGLFramebufferObject(self.w, self.h, ffmt)
        if not self.fbo.isValid():
            raise RuntimeError("Couldn't create the off-screen framebuffer.")
        self.vao = QOpenGLVertexArrayObject()
        self.vao.create()
        self.programs = {}
        for key, _title, src in TESTS:
            prog = QOpenGLShaderProgram()
            if not prog.addShaderFromSourceCode(QOpenGLShader.Vertex, VERTEX):
                raise RuntimeError("Vertex shader failed: " + prog.log())
            if not prog.addShaderFromSourceCode(QOpenGLShader.Fragment, src):
                raise RuntimeError("Fragment shader failed: " + prog.log())
            if not prog.link():
                raise RuntimeError("Shader link failed: " + prog.log())
            self.programs[key] = prog

    @property
    def is_software(self) -> bool:
        return any(s in self.renderer.lower() for s in SOFTWARE_RENDERERS)

    # ---------------------------------------------------------------- loop
    def _next_test(self) -> None:
        self.test_index += 1
        if self.test_index >= len(TESTS):
            self._finish()
            return
        self.key, self.title, _src = TESTS[self.test_index]
        self.frames = 0
        self.sim_t = 0.0
        self.warm = True
        self.t_start = time.perf_counter()
        self.timer.start(0)

    def _draw(self) -> None:
        prog = self.programs[self.key]
        prog.bind()
        prog.setUniformValue1f("t", self.sim_t)
        prog.setUniformValue("res", float(self.w), float(self.h))
        self.vao.bind()
        self.gl.glDrawArrays(GL_TRIANGLES, 0, 3)
        self.sim_t += 1 / 60

    def _slice(self) -> None:
        if self._cancel:
            self.timer.stop()
            self._cleanup()
            self.failed.emit("Cancelled")
            return
        self.ctx.makeCurrent(self.surface)
        self.fbo.bind()
        self.gl.glViewport(0, 0, self.w, self.h)
        t0 = time.perf_counter()
        while True:                                     # render ~40 ms worth, then yield to the UI
            self._draw()
            self.gl.glFinish()
            if not self.warm:
                self.frames += 1
            now = time.perf_counter()
            if now - t0 > 2.5 and self.frames < 1:
                self.timer.stop()
                self._cleanup()
                self.failed.emit(f"A single frame took over 2.5 s on {self.renderer}. "
                                 "Try a lower resolution, or check that a real GPU driver is active.")
                return
            if now - t0 > 0.04:
                break
        now = time.perf_counter()
        if self.warm and now - self.t_start > 0.6:      # discard shader compile / clock ramp-up
            self.warm = False
            self.t_start = now
            self.frames = 0
            return
        if self.warm:
            return
        elapsed = now - self.t_start
        fps = self.frames / elapsed if elapsed > 0 else 0.0
        frac = (self.test_index + min(elapsed / self.seconds, 1.0)) / len(TESTS)
        self.progress.emit({"test": self.key, "fraction": frac, "fps": fps,
                            "text": f"{self.title}: {fps:,.1f} FPS"})
        if elapsed >= self.seconds:
            self.timer.stop()
            self.results[self.key] = fps
            self.previews[self.key] = self.fbo.toImage().scaledToWidth(480)
            self.fbo.release()
            self._next_test()

    def _finish(self) -> None:
        fps = dict(self.results)
        # score: geometric mean FPS normalised to 1080p pixels, x100
        pixel_scale = (self.w * self.h) / (1920 * 1080)
        score = round(100 * math.sqrt(max(fps["fractal"], 1e-6) * max(fps["raymarch"], 1e-6)) * pixel_scale)
        out = {"renderer": self.renderer, "version": self.version, "vendor": self.vendor,
               "width": self.w, "height": self.h, "fps": fps, "score": score,
               "software": self.is_software, "previews": self.previews}
        self._cleanup()
        self.finished.emit(out)

    def _cleanup(self) -> None:
        try:
            if getattr(self, "ctx", None) is not None and getattr(self, "surface", None) is not None:
                self.ctx.makeCurrent(self.surface)
                for p in getattr(self, "programs", {}).values():
                    p.removeAllShaders()
                if getattr(self, "vao", None) is not None:
                    self.vao.destroy()
                self.fbo = None
                self.ctx.doneCurrent()
        except Exception:
            pass
