"""창 없이 그리기(썸네일·점검). GUI 스레드에서 만들고, 그리기는 한 스레드(어느 것이든)에서만 한다."""
from __future__ import annotations

from PySide6.QtGui import QImage, QOffscreenSurface, QOpenGLContext, QSurfaceFormat

from .camera import Orbit
from .scene import Model
from .textures import decode


class Offscreen:
    def __init__(self):
        f = QSurfaceFormat()
        f.setVersion(4, 1)
        f.setProfile(QSurfaceFormat.CoreProfile)
        self.surface = QOffscreenSurface()        # 플랫폼에 따라 숨은 창이라 GUI 스레드에서만 만들 수 있다
        self.surface.setFormat(f)
        self.surface.create()
        self._fmt, self.ctx, self.r = f, None, None

    def begin(self) -> bool:
        """그릴 스레드에서. GL 을 못 쓰면 False"""
        if self.ctx is None:
            c = QOpenGLContext()
            c.setFormat(self._fmt)
            if not c.create() or not c.makeCurrent(self.surface):
                return False
            self.ctx = c
        elif not self.ctx.makeCurrent(self.surface):
            return False
        if self.r is None:
            from .renderer import Renderer

            self.r = Renderer()
        return True

    def render(self, m: Model, size: int = 256, tex_limit: int = 512, preset: str = "home", height: int = 0, **kw) -> QImage | None:
        """모델 한 장을 정한 시점에서 화면에 꽉 차게. 텍스처까지 다 읽고 그린다."""
        if not self.begin():
            return None
        r = self.r
        r.upload(m)
        for i, im in enumerate(m.meta["images"]):
            if i in r.use:
                got = decode(im, m.arr, tex_limit)
                if got:
                    r.set_image(i, *got)
        if m.meta["anims"]:
            r.set_pose(0, 0.0)
        cam, h = Orbit(), height or size
        cam.set_bounds(*m.meta["bounds"])
        cam.set_preset(preset)
        cam.fit(size / h)
        grid = kw.get("grid")
        a = r.image(cam.view(), cam.proj(size / h, grid[3] if grid else 0.0), size, h, **kw)
        r.clear()
        fmt = QImage.Format_RGBA8888_Premultiplied if kw.get("bg") == "none" else QImage.Format_RGBX8888
        return QImage(a.data, size, h, size * 4, fmt).copy()

    def end(self):
        """그린 스레드에서 정리"""
        if self.ctx is not None:
            if self.r is not None and self.ctx.makeCurrent(self.surface):
                self.r.free()
            self.r = None
            self.ctx.doneCurrent()
            self.ctx = None
