"""GL 합성 화면. 슬롯마다 원본 해상도 FBO(RGBA16F)에 mpv 가 그리고, 셰이더가 레이아웃대로 합성한다."""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass

import OpenGL

OpenGL.ERROR_CHECKING = False
OpenGL.ERROR_LOGGING = False
from OpenGL import GL  # noqa: E402
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QImage, QOpenGLContext  # noqa: E402
from PySide6.QtOpenGLWidgets import QOpenGLWidget  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from .player import DEFAULT_FPS, Player  # noqa: E402

MAX_SLOTS = 4
GL_RGBA16F = 0x881A
GL_HALF_FLOAT = 0x140B
GL_RGBA8 = 0x8058
# FBO 해상도 단계(원본 대비). 화면에 보이는 크기를 덮는 가장 작은 단계를 쓰고, 100% 이상이면 원본(GL 한계 안)
FBO_LEVELS = (0.125, 0.25, 0.5, 1.0)
MAX_ZOOM_SCALE = 64.0  # 6400%
MIN_ZOOM = 0.05
NEAREST_FROM = 4.0  # 400% 이상은 최근접
GAP = 2  # 셀 사이 간격(장치 픽셀)
BG = 0.10

LAYOUTS = {
    "single": "단일", "side": "좌우", "stack": "상하", "quad": "2x2",
    "wipe": "와이프", "diff": "차이", "overlay": "겹치기",
}
# 화면비 강제(칸 안에서 그림을 늘이거나 줄여 이 비율로 봄)와 화면 자르기(가운데를 이 비율로 잘라 봄)
ASPECTS = {"source": None, "16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1.0, "21:9": 21 / 9, "9:16": 9 / 16}
CROPS = {"none": None, "16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1.0, "2.35:1": 2.35, "9:16": 9 / 16}
CHANNELS = {"rgb": 0, "r": 1, "g": 2, "b": 3, "a": 4, "luma": 5}
CHANNEL_NAMES = {"rgb": "RGB", "r": "R", "g": "G", "b": "B", "a": "A", "luma": "휘도"}

VERT = """#version 410 core
uniform vec4 uRect;
uniform vec2 uWin;
out vec2 vPx;
void main(){
  vec2 c = vec2(float(gl_VertexID & 1), float((gl_VertexID >> 1) & 1));
  vec2 p = mix(uRect.xy, uRect.zw, c);
  vPx = p;
  gl_Position = vec4(p.x / uWin.x * 2.0 - 1.0, 1.0 - p.y / uWin.y * 2.0, 0.0, 1.0);
}
"""

FRAG = """#version 410 core
in vec2 vPx;
out vec4 o;
uniform sampler2D uTexA;
uniform sampler2D uTexB;
uniform int uMode;      // 0 단일, 1 와이프, 2 차이
uniform int uHasA;
uniform int uHasB;
uniform vec4 uCell;     // x, y, w, h (px, y 아래로)
uniform vec2 uSizeA;    // 회전 반영한 표시 방향 크기
uniform vec2 uSizeB;
uniform vec3 uViewA;    // zoom, 화면 이동 x, y (장치 픽셀, 셀 중심 기준)
uniform vec3 uViewB;
uniform vec4 uCropA;    // 자르기: 표시 영역 안의 (x0, y0, w, h) 0~1
uniform vec4 uCropB;
uniform int uRot;       // 0..3 (시계 방향 90도 단위)
uniform int uFlipH;
uniform int uFlipV;
uniform int uChannel;
uniform float uExp;
uniform float uGamma;
uniform float uGain;
uniform float uWipe;    // 분할선 위치(px)
uniform int uWipeVert;  // 1: 세로선(좌우 분할)
uniform float uLine;    // 분할선 두께(px)
uniform float uBgv;     // 영상 바깥(레터박스) 밝기

vec3 toLin(vec3 c){ c = max(c, 0.0); return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c)); }
vec3 toSrgb(vec3 c){ c = max(c, 0.0); return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c)); }

vec4 proc(vec4 c){
  vec3 rgb = c.rgb;
  if (uChannel == 1) rgb = vec3(c.r);
  else if (uChannel == 2) rgb = vec3(c.g);
  else if (uChannel == 3) rgb = vec3(c.b);
  else if (uChannel == 4) rgb = vec3(c.a);
  else if (uChannel == 5) rgb = vec3(dot(c.rgb, vec3(0.2126, 0.7152, 0.0722)));
  if (uExp != 0.0) rgb = toSrgb(toLin(rgb) * exp2(uExp));
  if (uGamma != 1.0) rgb = pow(max(rgb, 0.0), vec3(1.0 / uGamma));
  return vec4(rgb, 1.0);
}

// 화면 위치 -> 슬롯 텍스처 좌표. inside=false 면 영상 밖.
vec2 mapUv(vec2 px, vec2 osz, vec3 view, vec4 crop, out bool inside){
  vec2 cs = uCell.zw;
  float s = min(cs.x / osz.x, cs.y / osz.y) * view.x;
  vec2 q = px - (uCell.xy + cs * 0.5) - view.yz;
  vec2 d = vec2(0.5) + q / (s * osz);
  inside = all(greaterThanEqual(d, vec2(0.0))) && all(lessThanEqual(d, vec2(1.0)));
  d = crop.xy + d * crop.zw;
  if (uFlipH != 0) d.x = 1.0 - d.x;
  if (uFlipV != 0) d.y = 1.0 - d.y;
  vec2 u = d;
  if (uRot == 1) u = vec2(d.y, 1.0 - d.x);
  else if (uRot == 2) u = vec2(1.0 - d.x, 1.0 - d.y);
  else if (uRot == 3) u = vec2(1.0 - d.y, d.x);
  return u;
}

void main(){
  vec4 bg = vec4(vec3(uBgv), 1.0);
  bool inA = false, inB = false;
  vec4 a = bg, b = bg;
  if (uHasA != 0) { vec2 u = mapUv(vPx, uSizeA, uViewA, uCropA, inA); if (inA) a = proc(texture(uTexA, u)); }
  if (uMode != 0 && uHasB != 0) { vec2 u = mapUv(vPx, uSizeB, uViewB, uCropB, inB); if (inB) b = proc(texture(uTexB, u)); }
  if (uMode == 0) { o = a; return; }
  if (uMode == 1) {
    float coord = uWipeVert != 0 ? vPx.x : vPx.y;
    o = coord < uWipe ? a : b;
    if (abs(coord - uWipe) < uLine * 0.5) o = vec4(0.95, 0.95, 0.95, 1.0);
    return;
  }
  if (inA && inB) o = vec4(abs(a.rgb - b.rgb) * uGain, 1.0);
  else if (inA) o = vec4(a.rgb * 0.3, 1.0);   // 한쪽에만 있는 영역: 그 소스를 어둡게
  else if (inB) o = vec4(b.rgb * 0.3, 1.0);
  else o = bg;
}
"""


@dataclass
class View:
    zoom: float = 1.0  # 칸 맞춤(contain) 대비 배율. 슬롯마다 맞춤 배율은 다르지만 배율은 공통
    cx: float = 0.0    # 화면 이동(장치 픽셀, 칸 중심 기준). 소스 해상도와 무관한 화면 좌표
    cy: float = 0.0


class _Slot:
    def __init__(self, player: Player):
        self.player = player
        self.fbo = 0
        self.tex = 0
        self.w = 0   # FBO 크기(화면용·GL 한계 안)
        self.h = 0
        self.ow = 0  # 원본 표시 해상도
        self.oh = 0
        self.fmt = 0  # FBO 내부 포맷(GL_RGBA16F / GL_RGBA8)
        self.dirty = True
        self.wait = 0  # 새 프레임 신호는 왔는데 크기를 아직 모를 때 다시 보는 횟수
        self.filter_nearest: bool | None = None
        self.aspect_name = "source"   # 화면비 강제(ASPECTS 키)
        self.crop_name = "none"       # 화면 자르기(CROPS 키)


class Canvas(QOpenGLWidget):
    viewChanged = Signal()
    layoutChanged = Signal(str)
    slotsChanged = Signal()
    doubleClicked = Signal()
    pixelHovered = Signal(object)  # pixel_at() 결과 dict 또는 None
    activeSlotChanged = Signal(int)  # 선택(보이는) 슬롯이 바뀜
    slotPressed = Signal(int)        # 왼쪽 버튼으로 슬롯 위를 눌렀음(선택 슬롯 지정용)
    _frame = Signal()
    colorChanged = Signal()          # 채널·노출·감마가 바뀜(표시·버튼 강조 갱신용)
    wipeChanged = Signal()           # 와이프 분할선 위치·방향이 바뀜(겹쳐 그리는 표시가 같이 따라가도록)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._slots: list[_Slot | None] = [None] * MAX_SLOTS
        self._pending_loads: list[tuple] = []
        self._layout = "single"
        self._active = 0
        self._views = [View() for _ in range(MAX_SLOTS)]
        self._sync_view = True
        self._rot = 0
        self._flip_h = False
        self._flip_v = False
        self._channel = "rgb"
        self._exposure = 0.0
        self._gamma = 1.0
        self._gain = 1.0
        self._bg = BG   # 영상 바깥 색(전체 화면에서는 0 = 완전한 검정)
        self._wipe = 0.5
        self._wipe_vertical = True
        self._drag = None  # ("pan", slot, rect) | ("wipe",) | ("move", 누른 위치)
        self._last = QPointF()
        self._ready = False
        self.gl_limit = 16384  # min(GL_MAX_TEXTURE_SIZE, GL_MAX_RENDERBUFFER_SIZE) — initializeGL 에서 읽는다
        self.frames_painted = 0
        self._prog = 0
        self._vao = 0
        self._loc: dict[str, int] = {}
        self._frame.connect(self.update)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(False)  # 끌어다 놓기는 메인 창이 받는다
        # 파형 클릭·끌기(메인 창이 연결): wave_hit(위치) -> (슬롯, 파형 사각형) | None, wave_seek(슬롯, 0~1)
        self.wave_hit = None
        self.wave_seek = None
        self.wheel_volume = None  # callable(dy) -> bool: 휠을 음량으로 쓰면 True(메인 창이 연결). Ctrl+휠 = 항상 확대
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    # ================= GL 초기화 =================
    def initializeGL(self):
        import locale
        locale.setlocale(locale.LC_NUMERIC, "C")
        # 여기서 예외가 밖으로 나가면 PySide 6.12 가 이 클래스 paintGL 함수의 참조 수를 깨뜨려, 나중에(새 창 등) 접근 위반으로 죽는다.
        try:
            self._prog = self._link(VERT, FRAG)
            self._vao = GL.glGenVertexArrays(1)
        except Exception as e:  # noqa: BLE001  (GL 4.1 이 안 되는 컴퓨터: 화면만 비고 앱은 계속 돈다)
            print(f"GL 초기화 실패: {e}", file=sys.stderr)
            return
        try:
            self.gl_limit = int(min(GL.glGetIntegerv(GL.GL_MAX_TEXTURE_SIZE), GL.glGetIntegerv(GL.GL_MAX_RENDERBUFFER_SIZE)))
        except Exception:  # noqa: BLE001
            pass
        self._loc = {}
        self._ready = True
        for args in self._pending_loads:
            self.load(*args)
        self._pending_loads.clear()

    def _link(self, vs_src, fs_src):
        def comp(kind, src):
            sh = GL.glCreateShader(kind)
            GL.glShaderSource(sh, src)
            GL.glCompileShader(sh)
            if not GL.glGetShaderiv(sh, GL.GL_COMPILE_STATUS):
                raise RuntimeError(GL.glGetShaderInfoLog(sh).decode())
            return sh
        p = GL.glCreateProgram()
        GL.glAttachShader(p, comp(GL.GL_VERTEX_SHADER, vs_src))
        GL.glAttachShader(p, comp(GL.GL_FRAGMENT_SHADER, fs_src))
        GL.glLinkProgram(p)
        if not GL.glGetProgramiv(p, GL.GL_LINK_STATUS):
            raise RuntimeError(GL.glGetProgramInfoLog(p).decode())
        return p

    def _u(self, name):
        loc = self._loc.get(name)
        if loc is None:
            loc = self._loc[name] = GL.glGetUniformLocation(self._prog, name)
        return loc

    # ================= 슬롯 =================
    def players(self) -> list[Player | None]:
        """슬롯 4개의 Player (없으면 None)"""
        return [s.player if s else None for s in self._slots]

    def player(self, i: int) -> Player | None:
        return self._slots[i].player if self._slots[i] else None

    @property
    def slot_count(self) -> int:
        return max((i + 1 for i, s in enumerate(self._slots) if s), default=0)

    def load(self, slot: int, source, fps: float = DEFAULT_FPS):
        """slot(0~3)에 파일 경로 또는 media.Sequence 를 불러온다. 창이 뜨기 전 호출은 보류된다."""
        if not self._ready:
            self._pending_loads.append((slot, source, fps))
            return
        self.makeCurrent()
        try:
            if self._slots[slot] is None:
                p = Player(on_update=self._frame.emit)
                p.create_render(self._get_proc_address)
                self._slots[slot] = _Slot(p)
            s = self._slots[slot]
            s.player.load(source, fps)
            s.dirty = True
            s.aspect_name, s.crop_name = "source", "none"
        finally:
            self.doneCurrent()
        self.slotsChanged.emit()
        self.update()

    def clear(self, slot: int):
        s = self._slots[slot]
        if not s:
            return
        self.makeCurrent()
        self._free_slot(s)
        self._slots[slot] = None
        self.doneCurrent()
        self.slotsChanged.emit()
        self.update()

    @staticmethod
    def _get_proc_address(name):
        c = QOpenGLContext.currentContext()
        a = c.getProcAddress(name) if c else None
        return int(a) if a else 0

    def _free_slot(self, s: _Slot):
        s.player.free()
        if s.fbo:
            GL.glDeleteFramebuffers(1, [s.fbo])
            GL.glDeleteTextures([s.tex])

    def shutdown(self):
        """종료 전에 mpv·GL 자원 해제"""
        if not self._ready:
            return
        self.makeCurrent()
        for i, s in enumerate(self._slots):
            if s:
                self._free_slot(s)
                self._slots[i] = None
        self.doneCurrent()

    def _alloc(self, s: _Slot, w: int, h: int, fmt: int):
        if not s.fbo:
            s.fbo = int(GL.glGenFramebuffers(1))
            s.tex = int(GL.glGenTextures(1))
        GL.glBindTexture(GL.GL_TEXTURE_2D, s.tex)
        if fmt == GL_RGBA16F:
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL_RGBA16F, w, h, 0, GL.GL_RGBA, GL_HALF_FLOAT, None)
        else:
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL_RGBA8, w, h, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, None)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
        s.filter_nearest = None
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, s.fbo)
        GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_TEXTURE_2D, s.tex, 0)
        s.w, s.h, s.fmt = w, h, fmt

    def _want_scale(self, i: int, ow: int, oh: int) -> float:
        """슬롯 i 가 화면에서 원본 대비 얼마나 크게 보이는지(보이는 칸 중 최대). 안 보이면 0."""
        rw, rh = (oh, ow) if self._rot % 2 else (ow, oh)
        best = 0.0
        for a, b, rect in self._cells():
            if i in (a, b):
                best = max(best, min(rect[2] / rw, rect[3] / rh) * self._views[i].zoom)
        return best

    def _fbo_size(self, i: int, ow: int, oh: int) -> tuple[int, int]:
        want = self._want_scale(i, ow, oh)
        lvl = next((l for l in FBO_LEVELS if l >= want - 1e-6), 1.0)
        w, h = max(1, round(ow * lvl)), max(1, round(oh * lvl))
        k = min(1.0, self.gl_limit / max(w, h))  # GL 한계 안으로(종횡비 유지)
        if k < 1.0:
            w, h = max(1, int(w * k)), max(1, int(h * k))
        return w, h

    def _sub_fbo_size(self, i: int, ow: int, oh: int) -> tuple[int, int] | None:
        """자막은 mpv 가 FBO 크기로 그린다: 작은 영상을 키워 볼 때는 FBO 도 화면 크기(최대 세로 1080)로 올려 글자가 뭉개지지
        않게 한다. 직접 확대(맞춤보다 크게)하면 픽셀을 보려는 것이라 원본 크기 그대로."""
        want = self._want_scale(i, ow, oh)
        if want <= 1.0 or oh >= 1080 or self._views[i].zoom > 1.001:
            return None
        k = min(math.ceil(want * 4) / 4, 1080 / oh, self.gl_limit / max(ow, oh))
        return (round(ow * k), round(oh * k)) if k > 1.0 else None

    def _update_slot(self, i: int, s: _Slot):
        newf = s.player.take_update()
        if newf:
            s.dirty = True
            s.wait = 0
        size = s.player.size
        if size == (0, 0):
            # 새 프레임 신호를 받았으면 그림이 없는 FBO 로라도 render 를 불러 준다(VO 가 render 를 200ms 기다리지 않게).
            # 크기(캐시)가 곧 도착하므로 dirty 는 두고 잠시 뒤 다시 본다.
            if newf and s.fbo and s.w:
                s.player.render(s.fbo, s.w, s.h, s.fmt)
            if s.dirty and s.player.source is not None and s.wait < 40:
                s.wait += 1
                QTimer.singleShot(10, self.update)
            # 영상이 없는 소스(오디오)를 새로 열면 이전 그림이 남지 않게 한다
            if s.w and s.player.audio_only:
                s.w = s.h = s.ow = s.oh = 0
            return
        if max(size) > self.gl_limit and s.player.cap_size(self.gl_limit):
            return  # 줄여 읽도록 필터를 걸었다. 다음 프레임부터 새 크기로
        size = s.player.native_size
        fmt = GL_RGBA16F if s.player.high_depth else GL_RGBA8
        w, h = self._fbo_size(i, *size)
        if s.player.sub_shown:
            w, h = self._sub_fbo_size(i, *size) or (w, h)
        if (w, h, fmt) != (s.w, s.h, s.fmt):
            self._alloc(s, w, h, fmt)
            s.dirty = True
        s.ow, s.oh = size
        if s.dirty:
            s.player.render(s.fbo, s.w, s.h, s.fmt)
            s.dirty = False

    # ---- 해상도 정보(상태줄용) ----
    def source_size(self, i: int) -> tuple[int, int]:
        """슬롯 i 의 원본 표시 해상도(회전 전). 없으면 (0, 0)"""
        s = self._slots[i] if 0 <= i < MAX_SLOTS else None
        return (s.ow, s.oh) if s else (0, 0)

    def display_size(self, i: int) -> tuple[int, int]:
        """슬롯 i 를 실제로 렌더하는 FBO 크기. 화면에 작게 보이거나 GL 한계(gl_limit)를 넘으면 원본보다 작다."""
        s = self._slots[i] if 0 <= i < MAX_SLOTS else None
        return (s.w, s.h) if s else (0, 0)

    def is_reduced(self, i: int) -> bool:
        """원본보다 작게 렌더 중인가. 100% 이상 확대하면 False(GL 한계에 걸린 경우만 계속 True)"""
        return self.display_size(i)[0] < self.source_size(i)[0] or self.display_size(i)[1] < self.source_size(i)[1]

    def is_limited(self, i: int) -> bool:
        """원본이 GL 한계(gl_limit)를 넘어 100% 에서도 줄여 보이는가 — UI 가 「축소 표시」를 알릴 때"""
        ow, oh = self.source_size(i)
        return max(ow, oh) > self.gl_limit

    # ================= 레이아웃 =================
    @property
    def layout(self) -> str:
        return self._layout

    def set_layout(self, name: str):
        if name not in LAYOUTS:
            raise ValueError(name)
        self._layout = name
        self.layoutChanged.emit(name)
        self.viewChanged.emit()
        self.update()

    @property
    def active_slot(self) -> int:
        return self._active

    def set_active_slot(self, i: int):
        i = max(0, min(MAX_SLOTS - 1, i))
        changed = i != self._active
        self._active = i
        self.update()
        if changed:
            self.activeSlotChanged.emit(i)

    def swap_slots(self, i: int, j: int):
        """슬롯 i 와 j 의 내용을 맞바꾼다. mpv 를 다시 불러오지 않고 슬롯 매핑(Player·FBO·확대 상태)만 바꾼다."""
        if i == j or not (0 <= i < MAX_SLOTS and 0 <= j < MAX_SLOTS):
            return
        self._slots[i], self._slots[j] = self._slots[j], self._slots[i]
        self._views[i], self._views[j] = self._views[j], self._views[i]
        for s in (self._slots[i], self._slots[j]):
            if s:
                s.dirty = True
        self.slotsChanged.emit()
        self.viewChanged.emit()
        self.update()

    def aspect_name(self, slot: int | None = None) -> str:
        s = self._slots[self._active if slot is None else slot]
        return s.aspect_name if s else "source"

    def crop_name(self, slot: int | None = None) -> str:
        s = self._slots[self._active if slot is None else slot]
        return s.crop_name if s else "none"

    def set_aspect(self, name: str, slot: int | None = None):
        """선택 슬롯의 화면비 강제(source 면 원본 그대로). 보이는 크기가 바뀌니 맞춤으로 다시 잡는다."""
        if name not in ASPECTS:
            raise ValueError(name)
        s = self._slots[self._active if slot is None else slot]
        if s:
            s.aspect_name = name
            self.fit()

    def set_crop(self, name: str, slot: int | None = None):
        """선택 슬롯의 화면 자르기(none 이면 없음). 가운데를 그 비율로 잘라 본다."""
        if name not in CROPS:
            raise ValueError(name)
        s = self._slots[self._active if slot is None else slot]
        if s:
            s.crop_name = name
            self.fit()

    def toggle_ab(self):
        """겹치기: 슬롯 0 과 1 중 화면에 보이는 쪽을 전환"""
        self.set_active_slot(1 if self._active == 0 else 0)

    def set_wipe(self, pos: float | None = None, vertical: bool | None = None):
        """와이프 분할선 위치(0~1)·방향(vertical=True 면 세로선, 좌우로 나뉨)"""
        before = (self._wipe, self._wipe_vertical)
        if pos is not None:
            self._wipe = min(1.0, max(0.0, pos))
        if vertical is not None:
            self._wipe_vertical = vertical
        if (self._wipe, self._wipe_vertical) != before:
            self.wipeChanged.emit()
        self.update()

    @property
    def wipe_pos(self) -> float:
        return self._wipe

    @property
    def wipe_vertical(self) -> bool:
        return self._wipe_vertical

    def cell_rects(self) -> list[tuple[int, int, QRectF]]:
        """[(슬롯, 두 번째 슬롯 또는 -1, 위젯 좌표 사각형)] — 슬롯 라벨·테두리용"""
        d = self._dpr()
        return [(a, b, QRectF(x / d, y / d, w / d, h / d)) for a, b, (x, y, w, h) in self._cells()]

    def source_rects(self) -> dict[int, tuple[float, float, float, float]]:
        """화면에 그려지는 각 소스의 사각형 {슬롯: (x, y, w, h)} 장치 픽셀(칸 맞춤·확대·이동 반영, 자르기 전)"""
        out = {}
        for a, b, rect in self._cells():
            for i in (a, b):
                s = self._ready_slot(i)
                if not s:
                    continue
                v = self._views[i]
                ow, oh = self._osize(s)
                sc = self._fit(s, rect) * v.zoom
                w, h = sc * ow, sc * oh
                out[i] = (rect[0] + rect[2] / 2 + v.cx - w / 2, rect[1] + rect[3] / 2 + v.cy - h / 2, w, h)
        return out

    def slot_at(self, pos: QPointF) -> int | None:
        """위젯 좌표 아래의 슬롯. 와이프는 분할선 기준으로 0/1, 차이는 0."""
        hit = self._hit(QPointF(pos.x() * self._dpr(), pos.y() * self._dpr()))
        if not hit:
            return None
        if self._layout == "wipe":
            v = pos.x() / max(1, self.width()) if self._wipe_vertical else pos.y() / max(1, self.height())
            return 0 if v < self._wipe else 1
        return hit[0]

    def focusNextPrevChild(self, _next):
        return False  # Tab 은 겹치기 A/B 전환용 단축키로 쓴다

    def toggle_wipe_orientation(self):
        self.set_wipe(vertical=not self._wipe_vertical)

    def set_letterbox_black(self, on: bool):
        """영상 바깥 빈 공간 색: 전체 화면이면 완전한 검정, 아니면 기본 어두운 회색"""
        self._bg = 0.0 if on else BG
        self.update()

    def set_diff_gain(self, gain: float):
        self._gain = max(0.0, gain)
        self.update()

    def _dpr(self) -> float:
        return self.devicePixelRatio()

    def _cells(self) -> list[tuple[int, int, tuple[float, float, float, float]]]:
        """[(셀의 슬롯, 두 번째 슬롯(와이프·차이, 없으면 -1), (x, y, w, h))] 장치 픽셀"""
        W, H = self.width() * self._dpr(), self.height() * self._dpr()
        g = GAP * self._dpr() / 2
        lay = self._layout
        if lay in ("single", "overlay"):
            return [(self._active, -1, (0, 0, W, H))]
        if lay == "side":
            return [(0, -1, (0, 0, W / 2 - g, H)), (1, -1, (W / 2 + g, 0, W / 2 - g, H))]
        if lay == "stack":
            return [(0, -1, (0, 0, W, H / 2 - g)), (1, -1, (0, H / 2 + g, W, H / 2 - g))]
        if lay == "quad":
            w, h = W / 2 - g, H / 2 - g
            return [(0, -1, (0, 0, w, h)), (1, -1, (W / 2 + g, 0, w, h)),
                    (2, -1, (0, H / 2 + g, w, h)), (3, -1, (W / 2 + g, H / 2 + g, w, h))]
        return [(0, 1, (0, 0, W, H))]  # wipe, diff

    # ================= 변환 =================
    def _disp_full(self, s: _Slot) -> tuple[float, float]:
        """회전·화면비 강제를 반영한 표시 크기(자르기 전)"""
        rw, rh = (s.oh, s.ow) if self._rot % 2 else (s.ow, s.oh)
        a = ASPECTS.get(s.aspect_name)
        return (rh * a, float(rh)) if a else (float(rw), float(rh))

    def _crop_rect(self, s: _Slot) -> tuple[float, float, float, float]:
        """자르기 영역(표시 크기 기준 0~1): 가운데에서 지정한 비율로"""
        r = CROPS.get(s.crop_name)
        if not r:
            return 0.0, 0.0, 1.0, 1.0
        rw, rh = self._disp_full(s)
        a = rw / rh
        cw, ch = (r / a, 1.0) if r < a else (1.0, a / r)
        return (1 - cw) / 2, (1 - ch) / 2, cw, ch

    def _osize(self, s: _Slot) -> tuple[float, float]:
        """화면에 실제로 보이는 크기(회전·화면비·자르기 반영)"""
        rw, rh = self._disp_full(s)
        _x, _y, cw, ch = self._crop_rect(s)
        return rw * cw, rh * ch

    def _fit(self, s: _Slot, rect) -> float:
        ow, oh = self._osize(s)
        return min(rect[2] / ow, rect[3] / oh)

    def _ready_slot(self, i: int) -> _Slot | None:
        s = self._slots[i] if 0 <= i < MAX_SLOTS else None
        return s if s and s.w and s.h else None

    def _ref(self):
        """기준 슬롯과 그 셀: 선택(활성) 슬롯이 보이면 그것, 아니면 보이는 셀 중 준비된 첫 슬롯"""
        cells = self._cells()
        for a, b, rect in cells:
            if self._active in (a, b) and self._ready_slot(self._active):
                return self._active, self._ready_slot(self._active), rect
        for a, b, rect in cells:
            for i in (a, b):
                s = self._ready_slot(i)
                if s:
                    return i, s, rect
        return None

    def _targets(self, slot: int) -> list[int]:
        return list(range(MAX_SLOTS)) if self._sync_view else [slot]

    def _set_view(self, slot: int, v: View):
        for i in self._targets(slot):
            self._views[i] = View(v.zoom, v.cx, v.cy)

    def _clamp(self, v: View, slot: int) -> View:
        """화면 이동 한계: 확대된 소스가 칸 밖으로 다 빠지지 않게. 동기 중이면 보이는 모든 소스 중 가장 큰 여유."""
        lim_x = lim_y = 0.0
        for a, b, rect in self._cells():
            for i in (a, b):
                s = self._ready_slot(i)
                if not s or (not self._sync_view and i != slot):
                    continue
                ow, oh = self._osize(s)
                sc = self._fit(s, rect) * v.zoom
                lim_x = max(lim_x, (sc * ow - rect[2]) / 2)
                lim_y = max(lim_y, (sc * oh - rect[3]) / 2)
        return View(v.zoom, min(lim_x, max(-lim_x, v.cx)), min(lim_y, max(-lim_y, v.cy)))

    @property
    def sync_view(self) -> bool:
        return self._sync_view

    def set_sync_view(self, on: bool):
        """확대·이동 동기. 켤 때 기준 슬롯의 뷰로 모두 맞춘다."""
        self._sync_view = bool(on)
        if on:
            r = self._ref()
            if r:
                self._set_view(r[0], self._views[r[0]])
        self.viewChanged.emit()
        self.update()

    def fit(self):
        """화면 맞춤"""
        for i in range(MAX_SLOTS):
            self._views[i] = View()
        self.viewChanged.emit()
        self.update()

    def actual_size(self):
        """100%: 기준 슬롯의 영상 1픽셀 = 화면 1픽셀"""
        self.set_zoom_percent(100.0)

    @property
    def zoom_percent(self) -> float:
        r = self._ref()
        if not r:
            return 100.0
        a, s, rect = r
        return self._fit(s, rect) * self._views[a].zoom * 100.0

    def set_zoom_percent(self, percent: float):
        r = self._ref()
        if not r:
            return
        a, s, rect = r
        fit = self._fit(s, rect)
        v = self._views[a]
        zoom = min(MAX_ZOOM_SCALE / fit, max(MIN_ZOOM, percent / 100.0 / fit))
        k = zoom / v.zoom
        self._set_view(a, self._clamp(View(zoom, v.cx * k, v.cy * k), a))
        self.viewChanged.emit()
        self.update()

    def zoom_by(self, factor: float, anchor: QPointF | None = None):
        """anchor(위젯 좌표, 논리 픽셀) 아래의 점을 고정한 채 확대·축소. None 이면 화면 중심."""
        cells = self._cells()
        if anchor is None:
            anchor = QPointF(self.width() / 2, self.height() / 2)
        p = QPointF(anchor.x() * self._dpr(), anchor.y() * self._dpr())
        hit = self._hit(p, cells)
        if hit is None:
            return
        a, rect = hit
        s = self._ready_slot(a)
        if not s:
            return
        v = self._views[a]
        fit = self._fit(s, rect)
        zoom = min(MAX_ZOOM_SCALE / fit, max(MIN_ZOOM, v.zoom * factor))
        k = zoom / v.zoom
        qx = p.x() - (rect[0] + rect[2] / 2)
        qy = p.y() - (rect[1] + rect[3] / 2)
        cx = qx - (qx - v.cx) * k  # 커서 아래 화면 점 고정
        cy = qy - (qy - v.cy) * k
        self._set_view(a, self._clamp(View(zoom, cx, cy), a))
        self.viewChanged.emit()
        self.update()

    def pan_by(self, dx: float, dy: float, anchor: QPointF | None = None):
        """장치 픽셀 단위로 영상을 (dx, dy) 만큼 끌기. anchor 로 기준 셀 선택."""
        cells = self._cells()
        d = self._dpr()
        p = QPointF(anchor.x() * d, anchor.y() * d) if anchor is not None else QPointF(cells[0][2][0] + 1, cells[0][2][1] + 1)
        hit = self._hit(p, cells)
        if hit is None:
            return
        self._pan_slot(hit[0], hit[1], dx, dy)

    def _pan_slot(self, a: int, rect, dx: float, dy: float):
        s = self._ready_slot(a)
        if not s:
            return
        v = self._views[a]
        self._set_view(a, self._clamp(View(v.zoom, v.cx + dx, v.cy + dy), a))
        self.viewChanged.emit()
        self.update()

    def _hit(self, p: QPointF, cells=None):
        """장치 픽셀 좌표 -> (슬롯, 셀 rect). 와이프·차이는 슬롯 0 의 셀."""
        for a, _b, rect in cells or self._cells():
            if rect[0] <= p.x() <= rect[0] + rect[2] and rect[1] <= p.y() <= rect[1] + rect[3]:
                return a, rect
        return None

    # ---- 회전·뒤집기 ----
    @property
    def rotation(self) -> int:
        return self._rot * 90

    def rotate(self, quarter_turns: int = 1):
        """시계 방향 90도 단위 회전 (음수면 반시계)"""
        self._rot = (self._rot + quarter_turns) % 4
        self.fit()

    def set_rotation(self, degrees: int):
        self._rot = (degrees // 90) % 4
        self.fit()

    def flip_horizontal(self):
        self._flip_h = not self._flip_h
        self.update()

    def flip_vertical(self):
        self._flip_v = not self._flip_v
        self.update()

    @property
    def flips(self) -> tuple[bool, bool]:
        return self._flip_h, self._flip_v

    # ---- 색 ----
    @property
    def channel(self) -> str:
        return self._channel

    def set_channel(self, name: str):
        if name not in CHANNELS:
            raise ValueError(name)
        self._channel = name
        self.update()
        self.colorChanged.emit()

    def cycle_channel(self):
        keys = list(CHANNELS)
        self.set_channel(keys[(keys.index(self._channel) + 1) % len(keys)])

    def set_exposure(self, stops: float):
        self._exposure = float(stops)
        self.update()
        self.colorChanged.emit()

    def set_gamma(self, gamma: float):
        self._gamma = max(0.1, float(gamma))
        self.update()
        self.colorChanged.emit()

    def reset_color(self):
        self._channel, self._exposure, self._gamma = "rgb", 0.0, 1.0
        self.update()
        self.colorChanged.emit()

    @property
    def color_modified(self) -> bool:
        """원본과 다르게 보이게 하는 색 설정이 있는가"""
        return self._channel != "rgb" or self._exposure != 0.0 or self._gamma != 1.0

    @property
    def exposure(self) -> float:
        return self._exposure

    @property
    def gamma(self) -> float:
        return self._gamma

    # ================= 원본 프레임 =================
    def grab_frame(self, i: int) -> QImage | None:
        """슬롯 i 의 지금 프레임을 원본 해상도로. 확대·회전 단축키·색 설정 없이, 파일의 회전 정보·픽셀 비율은 반영. 없으면 None"""
        s = self._ready_slot(i)
        if not s:
            return None
        self.makeCurrent()
        try:
            self._update_slot(i, s)     # 아직 안 그린 새 프레임이 있으면 화면용부터
        finally:
            self.doneCurrent()
        return self.grab_player(s.player, s)

    def grab_player(self, p: Player, slot: _Slot | None = None) -> QImage | None:
        w, h = p.size
        if not w or not h:
            return None
        params = p.m.video_params or {}
        if params.get("rotate", 0) % 180 == 90:   # dwidth·dheight 는 돌리기 전 크기
            w, h = h, w
        alpha = bool(params.get("alpha"))
        if slot is not None and p.size == (slot.ow, slot.oh):
            fmt = slot.fmt
        else:
            fmt = GL_RGBA16F if p.high_depth else GL_RGBA8
        k = min(1.0, self.gl_limit / max(w, h))
        w, h = max(1, int(w * k)), max(1, int(h * k))
        self.makeCurrent()
        tmp = background = None
        subs = p.sub_shown      # 캡처는 원본 프레임만: 자막이 떠 있으면 읽을 때만 끄고 새로 그린다
        try:
            if subs:
                p._mpv["sub-visibility"] = False
            if alpha:   # 화면은 투명한 곳에 바둑판을 깔아 그린다 -> 읽을 때만 끄고 알파를 남긴다(결과는 미리 곱한 알파)
                background = p._mpv["background"]
                p._mpv["background"] = "none"
            if not subs and not alpha and slot is not None and (slot.w, slot.h) == (w, h) and not slot.dirty:
                fbo = slot.fbo      # 화면이 이미 원본 크기면 보이는 그림 그대로
            else:
                tmp = _Slot(p)
                self._alloc(tmp, w, h, fmt)
                p.render(tmp.fbo, w, h, fmt)
                fbo = tmp.fbo
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, fbo)
            data = bytes(GL.glReadPixels(0, 0, w, h, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE))  # 첫 줄 = 그림 위쪽
        finally:
            if background is not None:
                p._mpv["background"] = background
            if subs:
                p._mpv["sub-visibility"] = True
            if tmp is not None and tmp.fbo:
                GL.glDeleteFramebuffers(1, [tmp.fbo])
                GL.glDeleteTextures([tmp.tex])
            self.doneCurrent()
        if slot is not None and tmp is not None:    # 위 render 가 새 프레임을 가져갔을 수 있으니 화면도 다시 그린다
            slot.dirty = True
            self.update()
        img = QImage(data, w, h, w * 4, QImage.Format_RGBA8888_Premultiplied if alpha else QImage.Format_RGBA8888)
        opaque = data[3::4].count(255) == w * h
        return img.convertToFormat(QImage.Format_RGB888) if opaque else img.copy()

    def open_player(self, source) -> Player:
        """화면에 안 붙는 임시 재생기(원본 프레임 한 장 읽기용). 다 쓰면 close_player."""
        self.makeCurrent()
        try:
            p = Player()
            p.create_render(self._get_proc_address)
        finally:
            self.doneCurrent()
        p.load(source)
        return p

    def close_player(self, p: Player):
        self.makeCurrent()
        try:
            p.free()
        finally:
            self.doneCurrent()

    # ================= 픽셀 값 =================
    def pixel_at(self, pos: QPointF) -> dict | None:
        """위젯 좌표(논리 픽셀)의 영상 픽셀. {'slot','x','y','size':(w,h),'rgba':(0~1 float 4개)} 또는 None.
        와이프는 분할선 기준으로 어느 슬롯인지 정한다. 값은 mpv 가 FBO 에 그린 표시용(sRGB) 값."""
        d = self._dpr()
        p = QPointF(pos.x() * d, pos.y() * d)
        hit = self._hit(p)
        if hit is None:
            return None
        a, rect = hit
        slot = a
        if self._layout == "wipe":  # 보이는 쪽(분할선 기준)
            coord = p.x() if self._wipe_vertical else p.y()
            total = self.width() * d if self._wipe_vertical else self.height() * d
            if coord >= self._wipe * total:
                slot = 1
        elif self._layout in ("diff", "overlay") and self._ready_slot(self._active):
            slot = self._active  # 겹치는 레이아웃은 선택 슬롯 기준
        s = self._ready_slot(slot)
        if not s:
            return None
        v = self._views[slot]
        ow, oh = self._osize(s)
        sc = self._fit(s, rect) * v.zoom
        dx = 0.5 + (p.x() - (rect[0] + rect[2] / 2) - v.cx) / (sc * ow)
        dy = 0.5 + (p.y() - (rect[1] + rect[3] / 2) - v.cy) / (sc * oh)
        if not (0 <= dx <= 1 and 0 <= dy <= 1):
            return None
        x0, y0, cw, ch = self._crop_rect(s)
        dx, dy = x0 + dx * cw, y0 + dy * ch
        if self._flip_h:
            dx = 1 - dx
        if self._flip_v:
            dy = 1 - dy
        u, w = {0: (dx, dy), 1: (dy, 1 - dx), 2: (1 - dx, 1 - dy), 3: (1 - dy, dx)}[self._rot]
        ox, oy = min(s.ow - 1, int(u * s.ow)), min(s.oh - 1, int(w * s.oh))  # 원본 좌표
        ix, iy = min(s.w - 1, int(u * s.w)), min(s.h - 1, int(w * s.h))      # FBO 좌표(축소 중이면 다름)
        self.makeCurrent()
        try:
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, s.fbo)
            px = GL.glReadPixels(ix, iy, 1, 1, GL.GL_RGBA, GL.GL_FLOAT)
        finally:
            self.doneCurrent()
        rgba = tuple(float(x) for x in px.reshape(-1)[:4])
        return {"slot": slot, "x": ox, "y": oy, "size": (s.ow, s.oh), "rgba": rgba}

    # ================= 그리기 =================
    def paintGL(self):
        if not self._ready:
            return
        self.frames_painted += 1
        dpr = self._dpr()
        W, H = max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))
        for i, s in enumerate(self._slots):
            if s:
                self._update_slot(i, s)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.defaultFramebufferObject())
        GL.glViewport(0, 0, W, H)
        for cap in (GL.GL_DEPTH_TEST, GL.GL_BLEND, GL.GL_SCISSOR_TEST, GL.GL_CULL_FACE):
            GL.glDisable(cap)
        GL.glColorMask(True, True, True, True)
        GL.glClearColor(self._bg, self._bg, self._bg, 1.0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        GL.glUseProgram(self._prog)
        GL.glBindVertexArray(self._vao)
        GL.glUniform2f(self._u("uWin"), W, H)
        GL.glUniform1i(self._u("uTexA"), 0)
        GL.glUniform1i(self._u("uTexB"), 1)
        GL.glUniform1i(self._u("uRot"), self._rot)
        GL.glUniform1i(self._u("uFlipH"), int(self._flip_h))
        GL.glUniform1i(self._u("uFlipV"), int(self._flip_v))
        GL.glUniform1i(self._u("uChannel"), CHANNELS[self._channel])
        GL.glUniform1f(self._u("uExp"), self._exposure)
        GL.glUniform1f(self._u("uGamma"), self._gamma)
        GL.glUniform1f(self._u("uGain"), self._gain)
        GL.glUniform1f(self._u("uBgv"), self._bg)
        GL.glUniform1f(self._u("uLine"), 2.0 * dpr)
        mode = {"wipe": 1, "diff": 2}.get(self._layout, 0)
        GL.glUniform1i(self._u("uMode"), mode)
        GL.glUniform1i(self._u("uWipeVert"), int(self._wipe_vertical))
        GL.glUniform1f(self._u("uWipe"), self._wipe * (W if self._wipe_vertical else H))

        for a, b, rect in self._cells():
            sa, sb = self._ready_slot(a), self._ready_slot(b)
            if not sa and not sb:
                continue
            self._draw_cell(rect, a, b, sa, sb, mode)
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

    def _bind(self, unit: int, s: _Slot | None, view: View, rect):
        GL.glActiveTexture(GL.GL_TEXTURE0 + unit)
        if not s:
            GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
            return
        GL.glBindTexture(GL.GL_TEXTURE_2D, s.tex)
        near = self._fit(s, rect) * view.zoom >= NEAREST_FROM and s.w <= s.ow   # 자막용으로 키운 그림은 부드럽게
        if s.filter_nearest != near:
            f = GL.GL_NEAREST if near else GL.GL_LINEAR
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, f)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, f)
            s.filter_nearest = near

    def _draw_cell(self, rect, a, b, sa, sb, mode):
        x, y, w, h = rect
        GL.glUniform4f(self._u("uRect"), x, y, x + w, y + h)
        GL.glUniform4f(self._u("uCell"), x, y, w, h)
        va = self._views[a]
        vb = self._views[b] if b >= 0 else va
        self._bind(0, sa or sb, va, rect)  # 비어 있는 쪽도 유효한 텍스처를 묶어 둔다(미사용)
        self._bind(1, sb or sa, vb, rect)
        GL.glUniform1i(self._u("uHasA"), int(sa is not None))
        GL.glUniform1i(self._u("uHasB"), int(sb is not None))
        if sa:
            GL.glUniform2f(self._u("uSizeA"), *self._osize(sa))
        if sb:
            GL.glUniform2f(self._u("uSizeB"), *self._osize(sb))
        GL.glUniform4f(self._u("uCropA"), *(self._crop_rect(sa) if sa else (0.0, 0.0, 1.0, 1.0)))
        GL.glUniform4f(self._u("uCropB"), *(self._crop_rect(sb) if sb else (0.0, 0.0, 1.0, 1.0)))
        GL.glUniform3f(self._u("uViewA"), va.zoom, va.cx, va.cy)
        GL.glUniform3f(self._u("uViewB"), vb.zoom, vb.cx, vb.cy)
        GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)

    # ================= 마우스 =================
    def _wipe_hit(self, pos: QPointF) -> bool:
        if self._layout != "wipe":
            return False
        d = self._dpr()
        if self._wipe_vertical:
            return abs(pos.x() * d - self._wipe * self.width() * d) <= 8 * d
        return abs(pos.y() * d - self._wipe * self.height() * d) <= 8 * d

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy and self.wheel_volume is not None and not (e.modifiers() & Qt.ControlModifier) and self.wheel_volume(dy):
            return
        if dy:
            self.zoom_by(1.15 ** (dy / 120.0), e.position())

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self._last = e.position()
        sl = self.slot_at(e.position())
        if sl is not None:
            self.slotPressed.emit(sl)
        if self._wipe_hit(e.position()):
            self._drag = ("wipe",)
            return
        wave = self.wave_hit(e.position()) if self.wave_hit is not None else None
        if wave:
            self._drag = ("wave", *wave)
            self._seek_wave(e.position())
            return
        d = self._dpr()
        hit = self._hit(QPointF(e.position().x() * d, e.position().y() * d))
        if hit:
            if self._can_pan(hit[0]) or self._window_fixed():
                self._drag = ("pan", hit[0], hit[1])
            else:
                self._drag = ("move", e.position())  # 맞춤 상태 끌기 = 창 이동(문턱을 넘으면)

    def _can_pan(self, a: int) -> bool:
        """확대되어 그림이 칸보다 커서 끌어 옮길 여유가 있는가"""
        c = self._clamp(View(self._views[a].zoom, 1e9, 1e9), a)
        return c.cx > 0.5 or c.cy > 0.5

    def _window_fixed(self) -> bool:
        return bool(self.window().windowState() & (Qt.WindowFullScreen | Qt.WindowMaximized))

    def _start_window_move(self):
        h = self.window().windowHandle()
        if h is not None:
            h.startSystemMove()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._drag and (e.buttons() & Qt.LeftButton):
            if self._drag[0] == "move":
                if (pos - self._drag[1]).manhattanLength() >= QApplication.startDragDistance():
                    self._drag = None
                    self._start_window_move()
                return
            if self._drag[0] == "wave":
                self._seek_wave(pos)
            elif self._drag[0] == "wipe":
                tot = self.width() if self._wipe_vertical else self.height()
                self.set_wipe((pos.x() if self._wipe_vertical else pos.y()) / tot)
            else:
                d = self._dpr()
                self._pan_slot(self._drag[1], self._drag[2], (pos.x() - self._last.x()) * d,
                               (pos.y() - self._last.y()) * d)
            self._last = pos
            return
        if self._wipe_hit(pos):
            self.setCursor(Qt.SplitHCursor if self._wipe_vertical else Qt.SplitVCursor)
        else:
            self.unsetCursor()
        self.pixelHovered.emit(self.pixel_at(pos))

    def _seek_wave(self, pos: QPointF):
        _kind, slot, r = self._drag
        self.wave_seek(slot, min(1.0, max(0.0, (pos.x() - r.left()) / r.width())))

    def mouseReleaseEvent(self, e):
        self._drag = None

    def mouseDoubleClickEvent(self, e):
        self.doubleClicked.emit()

    def leaveEvent(self, e):
        self.pixelHovered.emit(None)
