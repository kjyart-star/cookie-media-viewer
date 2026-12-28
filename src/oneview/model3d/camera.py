"""물체 둘레를 도는 카메라(순수 계산). 세로축은 늘 Y — 좌우 끌기는 세로축 회전, 상하 끌기는 위아래 각도."""
from __future__ import annotations

import math

import numpy as np

PRESETS = {"home": (30.0, 12.0),        # 처음 시점: 정면에서 조금 돌아 살짝 위에서(얼굴이 가려지지 않게)
           "iso": (45.0, 35.264), "front": (0.0, 0.0), "back": (180.0, 0.0), "left": (-90.0, 0.0), "right": (90.0, 0.0),
           "top": (0.0, 90.0), "bottom": (0.0, -90.0)}
TURN = math.radians(0.4)       # 끌기 1픽셀에 도는 각도


class Orbit:
    def __init__(self):
        self.yaw, self.pitch = (math.radians(v) for v in PRESETS["home"])
        self.dist = 3.0
        self.pivot = np.zeros(3)
        self.fov = math.radians(35)
        self.lo, self.hi = np.full(3, -0.5), np.full(3, 0.5)

    # ---- 상태 ----
    def state(self) -> tuple:
        return self.yaw, self.pitch, self.dist, self.pivot.copy()

    def set_state(self, s: tuple):
        self.yaw, self.pitch, self.dist, self.pivot = s[0], s[1], s[2], np.array(s[3], np.float64)

    def set_bounds(self, lo, hi):
        self.lo, self.hi = np.array(lo, np.float64), np.array(hi, np.float64)

    @property
    def center(self) -> np.ndarray:
        return (self.lo + self.hi) / 2

    @property
    def radius(self) -> float:
        return max(float(np.linalg.norm(self.hi - self.lo)) / 2, 1e-6)

    def basis(self) -> np.ndarray:
        """월드 -> 시점 회전(행: 오른쪽, 위, 뒤)"""
        sy, cy, sp, cp = math.sin(self.yaw), math.cos(self.yaw), math.sin(self.pitch), math.cos(self.pitch)
        return np.array([[cy, 0, -sy], [-sy * sp, cp, -cy * sp], [sy * cp, sp, cy * cp]])

    def view(self) -> np.ndarray:
        r = self.basis()
        m = np.eye(4)
        m[:3, :3] = r
        m[:3, 3] = -r @ self.pivot - np.array([0, 0, self.dist])
        return m

    def proj(self, aspect: float, reach: float = 0.0) -> np.ndarray:
        """reach: 물체 말고도 보여야 하는 범위(바닥 격자)의 반지름"""
        r = max(self.radius, reach)
        depth = -(self.basis()[2] @ (self.center - self.pivot)) + self.dist        # 물체 중심까지의 깊이
        far = max(depth + r * 1.1, self.dist * 2)
        near = max(depth - r * 1.1, self.dist * 0.02, far * 1e-5)
        f = 1 / math.tan(self.fov / 2)
        return np.array([[f / aspect, 0, 0, 0], [0, f, 0, 0], [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)], [0, 0, -1, 0]])

    # ---- 움직이기 ----
    def rotate(self, dx: float, dy: float):
        self.yaw = (self.yaw - dx * TURN) % (2 * math.pi)
        self.pitch = min(math.pi / 2, max(-math.pi / 2, self.pitch + dy * TURN))

    def _unit(self, h: float) -> float:
        """회전 중심 깊이에서 화면 1픽셀의 길이"""
        return 2 * self.dist * math.tan(self.fov / 2) / max(h, 1)

    def pan(self, dx: float, dy: float, h: float):
        r, u = self.basis(), self._unit(h)
        self.pivot = self.pivot - r[0] * dx * u + r[1] * dy * u

    def plane_point(self, x: float, y: float, w: float, h: float) -> np.ndarray:
        """화면 (x, y) 아래, 회전 중심 깊이의 점"""
        r, u = self.basis(), self._unit(h)
        return self.pivot + r[0] * (x - w / 2) * u - r[1] * (y - h / 2) * u

    def zoom(self, factor: float, x: float, y: float, w: float, h: float):
        """factor > 1 이면 다가간다. 커서 아래 점은 화면에서 제자리에 있다."""
        p = self.plane_point(x, y, w, h)
        d = min(self.radius * 60, max(self.radius * 0.004, self.dist / factor))
        self.pivot = p + (self.pivot - p) * (d / self.dist)
        self.dist = d

    def fitted(self, aspect: float, margin: float = 1.15, tall: float = 1.0) -> float:
        """지금 방향에서 물체가 화면에 꽉 차는 거리. tall: 높이 가운데 쓸 수 있는 비율"""
        c = np.array([[x, y, z] for x in (self.lo[0], self.hi[0]) for y in (self.lo[1], self.hi[1]) for z in (self.lo[2], self.hi[2])]) - self.center
        v = c @ self.basis().T
        t = math.tan(self.fov / 2)
        return max(float((v[:, 2] + margin * np.maximum(np.abs(v[:, 0]) / (t * aspect), np.abs(v[:, 1]) / (t * tall))).max()), self.radius * 0.01, 1e-6)

    def framed(self, w: float, h: float, top: float = 0.0, bottom: float = 0.0) -> tuple[float, np.ndarray]:
        """화면 w×h 에서 위 top·아래 bottom 픽셀(얹은 것이 가리는 곳)을 뺀 자리 가운데에 물체가 들어오는 (거리, 회전 중심)"""
        h = max(h, 1)
        d = self.fitted(max(w, 1) / h, 1.1, max(h - top - bottom, h * 0.3) / h)
        unit = 2 * d * math.tan(self.fov / 2) / h
        return d, self.center + self.basis()[1] * (top - bottom) / 2 * unit

    def fit(self, aspect: float):
        self.pivot = self.center.copy()
        self.dist = self.fitted(aspect)

    def set_preset(self, name: str):
        self.yaw, self.pitch = (math.radians(v) for v in PRESETS[name])

    def preset(self) -> str | None:
        """지금 방향과 같은 시점 이름. 없으면 None(자유 시점)"""
        for k, (y, p) in PRESETS.items():
            dy = (self.yaw - math.radians(y) + math.pi) % (2 * math.pi) - math.pi
            if abs(dy) < 1e-3 and abs(self.pitch - math.radians(p)) < 1e-3:
                return k
        return None
