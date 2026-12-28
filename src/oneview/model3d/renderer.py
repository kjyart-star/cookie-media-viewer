"""3D 모델 그리기(OpenGL 4.1 core — 앱의 캔버스와 같은 버전). 부르는 쪽이 GL 컨텍스트를 현재로 만들어 두어야 한다.
화면 위젯·그림 저장·썸네일이 모두 이 Renderer 를 쓴다. 조명은 사진 없이 식으로 만든 방 하나(실행 파일에 넣을 자료가 없다)."""
from __future__ import annotations

import ctypes
import sys

import numpy as np
import OpenGL

if "OpenGL.GL" not in sys.modules:      # 캔버스가 먼저 불러왔으면 이미 꺼져 있다(다시 쓰면 경고가 찍힌다)
    OpenGL.ERROR_CHECKING = False
    OpenGL.ERROR_LOGGING = False
from OpenGL import GL  # noqa: E402

from .scene import LINE, POINT, TEX_SLOTS, TRI, Model  # noqa: E402

MODES = ("material", "clay", "wire")
BACKGROUNDS = {"dark": (0.098, 0.104, 0.118), "mid": (0.29, 0.30, 0.32), "light": (0.85, 0.86, 0.875),
               "none": (0.0, 0.0, 0.0)}      # 투명 바탕(썸네일). 결과의 색은 알파를 곱한 값이다
_SRGB = {"base", "emis"}
_ATTR = (("pos", 3, GL.GL_FLOAT), ("nrm", 3, GL.GL_FLOAT), ("uv0", 2, GL.GL_FLOAT), ("uv1", 2, GL.GL_FLOAT),
         ("col", 4, GL.GL_UNSIGNED_SHORT), ("jnt", 4, GL.GL_UNSIGNED_SHORT), ("wgt", 4, GL.GL_FLOAT))
_WRAP = (GL.GL_REPEAT, GL.GL_CLAMP_TO_EDGE, GL.GL_MIRRORED_REPEAT)
_ANISO = 0x84FE
_MAT = np.dtype([("base", "<f4", 4), ("emis", "<f4", 4), ("pbr", "<f4", 4), ("flag", "<i4", 4), ("ta", "<f4", (7, 4)), ("tb", "<f4", (7, 4)),
                 ("pad", "u1", 224)])          # 512바이트(유니폼 버퍼 정렬 256 의 배수)

VERT = """#version 410 core
layout(location=0) in vec3 aPos;
layout(location=1) in vec3 aNrm;
layout(location=2) in vec2 aUv0;
layout(location=3) in vec2 aUv1;
layout(location=4) in vec4 aCol;
layout(location=5) in uvec4 aJnt;
layout(location=6) in vec4 aWgt;
uniform mat4 uView, uProj;
uniform bool uSkin;
uniform samplerBuffer uPal;   // 관절 행렬(3행씩)
uniform float uPoint;
out vec3 vP, vN;
out vec2 vA, vB;
out vec4 vC;
void main(){
  vec4 p = vec4(aPos, 1.0);
  vec3 n = aNrm;
  if (uSkin) {
    vec4 r0 = vec4(0.0), r1 = vec4(0.0), r2 = vec4(0.0);
    for (int i = 0; i < 4; i++) {
      int b = int(aJnt[i]) * 3;
      r0 += aWgt[i] * texelFetch(uPal, b);
      r1 += aWgt[i] * texelFetch(uPal, b + 1);
      r2 += aWgt[i] * texelFetch(uPal, b + 2);
    }
    p = vec4(dot(r0, p), dot(r1, p), dot(r2, p), 1.0);
    n = vec3(dot(r0.xyz, n), dot(r1.xyz, n), dot(r2.xyz, n));
  }
  vec4 v = uView * p;
  vP = v.xyz; vN = mat3(uView) * n; vA = aUv0; vB = aUv1; vC = aCol;
  gl_Position = uProj * v;
  gl_PointSize = uPoint;
}
"""

FRAG = """#version 410 core
in vec3 vP, vN;
in vec2 vA, vB;
in vec4 vC;
out vec4 o;
layout(std140) uniform Mat {
  vec4 mBase;
  vec4 mEmis;     // rgb, 잘라내기 문턱
  vec4 mPbr;      // 금속, 거칠기, 노멀맵 세기, 가림 세기
  ivec4 mFlag;    // 알파(0 불투명 1 잘라내기 2 비침), 조명 없음, uv 묶음(비트), 노멀맵 있음
  vec4 mTa[7];
  vec4 mTb[7];
};
uniform sampler2D uTex[7];    // 색 거칠기 금속 노멀 발광 가림 투명
uniform int uMode;            // 0 재질 1 클레이 2 선(한 색) 3 깊이(집기) 4 선 밑에 깔리는 면
uniform mat3 uToWorld;
uniform float uLight;
uniform vec4 uColor;
uniform int uShape;           // 0 면 1 선 2 점(동그랗게)
const float PI = 3.14159265;

vec2 uv(int k){
  vec3 u = vec3((mFlag.z >> k & 1) != 0 ? vB : vA, 1.0);
  return vec2(dot(mTa[k].xyz, u), dot(mTb[k].xyz, u));
}
vec3 toSrgb(vec3 c){ c = clamp(c, 0.0, 1.0); return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c)); }

// 밝은 곳만 눌러 담고 나머지 색은 그대로 두는 톤 매핑(Khronos PBR Neutral)
vec3 tone(vec3 c){
  float x = min(c.r, min(c.g, c.b));
  c -= x < 0.08 ? x - 6.25 * x * x : 0.04;
  float p = max(c.r, max(c.g, c.b));
  if (p < 0.76) return c;
  float q = 1.0 - 0.0576 / (p - 0.52);
  c *= q / p;
  return mix(c, vec3(q), 1.0 - 1.0 / (0.15 * (p - q) + 1.0));
}

float window(vec3 d, vec3 l, float r){ float s = mix(0.015, 0.55, r); return smoothstep(0.90 - s, 0.90 + min(s, 0.1), dot(d, l)) * mix(1.0, 0.45, r); }

// 방: 천장은 밝고 바닥은 어둡고, 큰 창 셋. 거칠수록 번진다
vec3 room(vec3 d, float r){
  vec3 c = mix(vec3(0.23, 0.22, 0.21), vec3(0.82, 0.85, 0.90), smoothstep(-mix(0.25, 1.0, r), mix(0.55, 1.0, r), d.y));
  c += 3.2 * window(d, normalize(vec3(-0.75, 0.55, 0.65)), r);
  c += 2.2 * window(d, normalize(vec3(0.85, 0.45, -0.35)), r);
  c += 1.6 * window(d, normalize(vec3(0.1, 0.95, 0.1)), r);
  return c;
}
vec3 fill(vec3 n){
  return mix(vec3(0.21, 0.205, 0.20), vec3(0.50, 0.515, 0.54), n.y * 0.5 + 0.5)
       + 0.17 * max(dot(n, normalize(vec3(-0.75, 0.55, 0.65))), 0.0) + 0.14 * max(dot(n, normalize(vec3(0.85, 0.45, -0.35))), 0.0);
}
vec2 envAb(float r, float nv){
  vec4 q = r * vec4(-1.0, -0.0275, -0.572, 0.022) + vec4(1.0, 0.0425, 1.04, -0.04);
  float a = min(q.x * q.x, exp2(-9.28 * nv)) * q.x + q.y;
  return vec2(-1.04, 1.04) * a + q.zw;
}

vec3 bump(vec3 N, vec2 t, vec3 m){    // 접선 없이 화면 미분으로 노멀맵을 얹는다
  vec3 p1 = dFdx(vP), p2 = dFdy(vP);
  vec2 t1 = dFdx(t), t2 = dFdy(t);
  vec3 a = cross(p2, N), b = cross(N, p1);
  vec3 T = a * t1.x + b * t2.x, B = a * t1.y + b * t2.y;
  float k = max(dot(T, T), dot(B, B));
  if (k < 1e-30) return N;
  k = inversesqrt(k);
  return normalize(T * k * m.x - B * k * m.y + N * m.z);
}

vec3 light(vec3 base, float metal, float rough, vec3 N, vec3 V, float occ){
  vec3 dx = dFdx(N), dy = dFdy(N);
  float a = max(rough * rough, 0.002);
  a = sqrt(min(a * a + min(0.5 * (dot(dx, dx) + dot(dy, dy)), 0.18), 1.0));     // 법선이 급히 바뀌는 곳의 반짝이 점을 누른다
  float nv = max(dot(N, V), 1e-3);
  vec3 F0 = mix(vec3(0.04), base, metal), diff = base * (1.0 - metal);
  vec3 L = normalize(vec3(-0.35, 0.55, 0.80)), H = normalize(L + V);            // 카메라를 따라다니는 주 조명
  float nl = max(dot(N, L), 0.0), nh = max(dot(N, H), 0.0), lh = max(dot(L, H), 0.0);
  float d = nh * nh * (a * a - 1.0) + 1.0;
  float D = a * a / (PI * d * d), k = a * 0.5;
  float G = 0.25 / max((nl * (1.0 - k) + k) * (nv * (1.0 - k) + k), 1e-4);
  vec3 F = F0 + (1.0 - F0) * pow(1.0 - lh, 5.0);
  vec3 c = (diff / PI + D * G * F) * nl * 1.9;
  vec3 Nw = uToWorld * N, R = uToWorld * reflect(-V, N);
  vec2 ab = envAb(sqrt(a), nv);
  c += occ * (diff * fill(Nw) + room(R, sqrt(a)) * (F0 * ab.x + ab.y));
  return c;
}

void main(){
  if (uShape == 2 && length(gl_PointCoord - 0.5) > 0.5) discard;
  if (uMode == 2) { o = uColor; return; }
  vec4 base = mBase * vC;
  if (uMode == 0 || uMode == 3) {
    base *= texture(uTex[0], uv(0));
    base.a *= texture(uTex[6], uv(6)).r;
    if (mFlag.x == 1 && base.a < mEmis.w) discard;
  }
  if (uMode == 3) { o = vec4(-vP.z, 0.0, 0.0, 1.0); return; }
  vec3 V = normalize(-vP);
  vec3 Ng = normalize(cross(dFdx(vP), dFdy(vP)));
  if (dot(Ng, V) < 0.0) Ng = -Ng;
  vec3 N = dot(vN, vN) > 1e-12 ? normalize(vN) : Ng;
  if (dot(N, Ng) < 0.0) N = -N;                       // 뒷면·뒤집힌 면도 보는 쪽 법선으로
  if (uShape != 0) N = V;                             // 선·점에는 면이 없다: 늘 보는 쪽을 향한 것으로
  if (uMode != 0) {
    float nv = clamp(dot(N, V), 0.0, 1.0);
    vec3 c = light(uColor.rgb, 0.0, 0.62, N, V, 1.0) * mix(0.28, 1.0, smoothstep(0.0, 0.55, nv));   // 윤곽을 어둡게 눌러 형태가 읽히게
    o = vec4(toSrgb(tone(c * uLight)), 1.0);
    return;
  }
  vec3 em = mEmis.rgb * texture(uTex[4], uv(4)).rgb;
  float alpha = mFlag.x == 2 ? base.a : 1.0;
  if (mFlag.y != 0) { o = vec4(toSrgb(base.rgb + em), alpha); return; }
  if (mFlag.w != 0) {
    vec3 m = texture(uTex[3], uv(3)).rgb * 2.0 - 1.0;
    N = bump(N, uv(3), vec3(m.xy * mPbr.z, m.z));
    if (dot(N, V) < 0.02) N = normalize(N + V * (0.02 - dot(N, V)));
  }
  float rough = clamp(mPbr.y * texture(uTex[1], uv(1)).g, 0.03, 1.0), metal = clamp(mPbr.x * texture(uTex[2], uv(2)).b, 0.0, 1.0);
  float occ = 1.0 + mPbr.w * (texture(uTex[5], uv(5)).r - 1.0);
  vec3 c = light(base.rgb, metal, rough, N, V, occ) * uLight + em;
  if (mFlag.x == 2) alpha = clamp(alpha + 0.5 * pow(1.0 - max(dot(N, V), 0.0), 4.0) * (1.0 - alpha), 0.0, 1.0);   // 유리 가장자리
  o = vec4(toSrgb(tone(c)), alpha);
}
"""

GRID_VERT = """#version 410 core
uniform mat4 uView, uProj;
uniform vec4 uGrid;           // 가운데 x, 높이, 가운데 z, 반지름
out vec2 vG;
void main(){
  vec2 c = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1 & 1)) * 2.0 - 1.0;
  vG = uGrid.xz + c * uGrid.w;
  gl_Position = uProj * uView * vec4(vG.x, uGrid.y, vG.y, 1.0);
}
"""
GRID_FRAG = """#version 410 core
in vec2 vG;
out vec4 o;
uniform vec4 uGrid;
uniform float uCell;
uniform vec4 uInk;
float lines(vec2 p, vec2 w){ vec2 d = abs(fract(p - 0.5) - 0.5) / w; return (1.0 - min(min(d.x, d.y), 1.0)) * (1.0 - smoothstep(0.3, 0.9, max(w.x, w.y))); }
void main(){
  vec2 p = vG / uCell, w = max(fwidth(p), 1e-6);
  float a = max(0.45 * lines(p, w), lines(p / 10.0, w / 10.0));
  float r = length(vG - uGrid.xz) / uGrid.w;
  vec3 c = uInk.rgb;
  vec2 ax = 1.0 - min(abs(p) / w, 1.0);
  if (ax.y > 0.0) { c = mix(c, vec3(0.86, 0.30, 0.32), ax.y); a = max(a, ax.y); }       // X 축
  if (ax.x > 0.0) { c = mix(c, vec3(0.30, 0.52, 0.90), ax.x); a = max(a, ax.x); }       // Z 축
  a *= uInk.a * (1.0 - smoothstep(0.35, 1.0, r));
  if (a < 0.004) discard;
  o = vec4(c, a);
}
"""


def _link(vs: str, fs: str) -> int:
    def comp(kind, src):
        s = GL.glCreateShader(kind)
        GL.glShaderSource(s, src)
        GL.glCompileShader(s)
        if not GL.glGetShaderiv(s, GL.GL_COMPILE_STATUS):
            raise RuntimeError(GL.glGetShaderInfoLog(s).decode())
        return s

    p, ss = GL.glCreateProgram(), (comp(GL.GL_VERTEX_SHADER, vs), comp(GL.GL_FRAGMENT_SHADER, fs))
    for s in ss:
        GL.glAttachShader(p, s)
    GL.glLinkProgram(p)
    for s in ss:
        GL.glDeleteShader(s)
    if not GL.glGetProgramiv(p, GL.GL_LINK_STATUS):
        raise RuntimeError(GL.glGetProgramInfoLog(p).decode())
    return p


class _Prog:
    def __init__(self, vs: str, fs: str):
        self.id = _link(vs, fs)
        self._loc: dict[str, int] = {}

    def __getitem__(self, name: str) -> int:
        if name not in self._loc:
            self._loc[name] = GL.glGetUniformLocation(self.id, name)
        return self._loc[name]


def _solid(rgba: tuple) -> int:
    t = int(GL.glGenTextures(1))
    GL.glBindTexture(GL.GL_TEXTURE_2D, t)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, 1, 1, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, bytes(rgba))
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAX_LEVEL, 0)
    return t


class Renderer:
    def __init__(self):
        self.prog, self.grid = _Prog(VERT, FRAG), _Prog(GRID_VERT, GRID_FRAG)
        GL.glUniformBlockBinding(self.prog.id, GL.glGetUniformBlockIndex(self.prog.id, "Mat"), 0)
        self.vao, self.empty_vao = (int(v) for v in GL.glGenVertexArrays(2))
        self.white, flat, self.black = _solid((255,) * 4), _solid((128, 128, 255, 255)), _solid((0, 0, 0, 255))
        grey, mid = _solid((150, 150, 150, 255)), _solid((255, 175, 0, 255))
        self.neutral = {s: flat if s == "normal" else self.white for s in TEX_SLOTS}                 # 텍스처가 없는 칸: 값만 쓴다
        self.waiting = self.neutral | {"base": grey, "rough": mid, "metal": self.black, "emis": self.black}      # 있지만 아직(또는 끝내) 못 읽은 칸
        self.samplers: dict[tuple, int] = {}
        self.targets: dict[tuple, tuple] = {}          # 오프스크린 버퍼 (폭, 높이, 표본, 형식) -> 이름들
        self.pal_buf, self.pal_tex = int(GL.glGenBuffers(1)), int(GL.glGenTextures(1))
        self._set_palette(np.eye(3, 4))                # 쓰지 않을 때도 묶어 둔다(비어 있으면 맥 드라이버가 경고를 남긴다)
        self.model: Model | None = None
        self._clear_ids()

    # ================= 올리기 =================
    def _clear_ids(self):
        self.vbo: dict[str, int] = {}
        self.ubo = 0
        self.tex: dict[tuple[int, bool], int] = {}     # (그림 번호, sRGB) -> 텍스처
        self.wip: dict[tuple[int, bool], int] = {}     # 아직 다 올리지 못한 것
        self.use: dict[int, set[bool]] = {}

    def clear(self):
        if self.vbo:
            GL.glDeleteBuffers(len(self.vbo), list(self.vbo.values()))
        if self.ubo:
            GL.glDeleteBuffers(1, [self.ubo])
        for d in (self.tex, self.wip):
            if d:
                GL.glDeleteTextures(list(d.values()))
        self.model = None
        self._clear_ids()

    def upload(self, m: Model):
        self.clear()
        self.model = m
        a = m.arr
        GL.glBindVertexArray(self.vao)
        for k, (name, n, kind) in enumerate(_ATTR):
            if name in a:
                self.vbo[name] = b = int(GL.glGenBuffers(1))
                GL.glBindBuffer(GL.GL_ARRAY_BUFFER, b)
                use = GL.GL_DYNAMIC_DRAW if m.meta["morphs"] and name in ("pos", "nrm") else GL.GL_STATIC_DRAW
                GL.glBufferData(GL.GL_ARRAY_BUFFER, a[name].nbytes, a[name], use)
                if name == "jnt":
                    GL.glVertexAttribIPointer(k, n, kind, 0, ctypes.c_void_p(0))
                else:
                    GL.glVertexAttribPointer(k, n, kind, name == "col", 0, ctypes.c_void_p(0))
                GL.glEnableVertexAttribArray(k)
            else:
                GL.glDisableVertexAttribArray(k)
        for name in ("idx", "edge"):
            if name in a:
                self.vbo[name] = b = int(GL.glGenBuffers(1))
                GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, b)
                GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, a[name].nbytes, a[name], GL.GL_STATIC_DRAW)
        GL.glBindVertexArray(0)
        self._upload_materials()
        if "pal0" in a:
            self._set_palette(a["pal0"])

    def _upload_materials(self):
        mats = self.model.meta["materials"]
        u = np.zeros(max(1, len(mats)), _MAT)
        u["ta"][:] = (1, 0, 0, 0)
        u["tb"][:] = (0, 1, 0, 0)
        for i, m in enumerate(mats):
            bits = 0
            for k, s in enumerate(TEX_SLOTS):
                r = m["tex"].get(s)
                if r:
                    bits |= int(r[1] == 1) << k
                    self.use.setdefault(r[0], set()).add(s in _SRGB)
                    if r[2]:
                        u["ta"][i, k, :3], u["tb"][i, k, :3] = r[2][:3], r[2][3:]
            u["base"][i], u["emis"][i] = m["base"], (*m["emis"], m["cutoff"])
            u["pbr"][i] = m["metal"], m["rough"], m["normal_scale"], m["occ"]
            u["flag"][i] = {"mask": 1, "blend": 2}.get(m["alpha"], 0), m["unlit"], bits, "normal" in m["tex"]
        self.ubo = int(GL.glGenBuffers(1))
        GL.glBindBuffer(GL.GL_UNIFORM_BUFFER, self.ubo)
        GL.glBufferData(GL.GL_UNIFORM_BUFFER, u.nbytes, u, GL.GL_STATIC_DRAW)

    def set_image(self, i: int, w: int, h: int, strips: list[bytes]):
        """푼 텍스처 한 장을 한 번에(썸네일). 화면에서는 put_strip 을 여러 프레임에 나눠 부른다."""
        y = 0
        for s in strips:
            y = self.put_strip(i, w, h, y, s)

    def put_strip(self, i: int, w: int, h: int, y: int, data: bytes) -> int:
        """푼 텍스처의 y 줄부터 한 조각. 다음 줄 번호를 돌려준다. 마지막 조각까지 올라와야 그리기에 쓰인다.
        색 그림과 값 그림으로 같이 쓰이면 두 벌을 만든다."""
        end = y + len(data) // (4 * w)
        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        for srgb in self.use.get(i, ()):
            key = i, srgb
            if y == 0:
                self.wip[key] = int(GL.glGenTextures(1))
            GL.glBindTexture(GL.GL_TEXTURE_2D, self.wip[key])
            if y == 0:
                GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_SRGB8_ALPHA8 if srgb else GL.GL_RGBA8, w, h, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, None)
            GL.glTexSubImage2D(GL.GL_TEXTURE_2D, 0, 0, y, w, end - y, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, data)
            if end >= h:
                GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
                if key in self.tex:
                    GL.glDeleteTextures([self.tex[key]])
                self.tex[key] = self.wip.pop(key)
        return end

    # ================= 자세(애니메이션) =================
    def _set_palette(self, p: np.ndarray):
        p = np.ascontiguousarray(p, np.float32)
        GL.glBindBuffer(GL.GL_TEXTURE_BUFFER, self.pal_buf)
        GL.glBufferData(GL.GL_TEXTURE_BUFFER, p.nbytes, p, GL.GL_STREAM_DRAW)
        GL.glActiveTexture(GL.GL_TEXTURE0 + 7)
        GL.glBindTexture(GL.GL_TEXTURE_BUFFER, self.pal_tex)
        GL.glTexBuffer(GL.GL_TEXTURE_BUFFER, GL.GL_RGBA32F, self.pal_buf)
        GL.glActiveTexture(GL.GL_TEXTURE0)

    def set_pose(self, clip: int, t: float):
        """구워 둔 동작 clip 의 t 초 자세. 이웃한 두 프레임 사이를 섞는다."""
        m = self.model
        if m is None or not 0 <= clip < len(m.meta["anims"]):
            return
        an = m.meta["anims"][clip]
        x = min(max(t / an["duration"], 0.0), 1.0) * (an["frames"] - 1)
        i = min(int(x), an["frames"] - 2)
        pal = m.arr[f"pal{clip}"]
        self._set_palette(pal[i] + (pal[i + 1] - pal[i]) * np.float32(x - i))
        if not m.meta["morphs"] or f"mw{clip}" not in m.arr:
            return
        mw = m.arr[f"mw{clip}"]
        w, at = mw[i] + (mw[i + 1] - mw[i]) * np.float32(x - i), 0
        for k, mo in enumerate(m.meta["morphs"]):
            wk = w[at:at + mo["targets"]]
            at += mo["targets"]
            on = np.flatnonzero(np.abs(wk) > 1e-4)
            for name, delta in (("pos", f"morph{k}"), ("nrm", f"morphn{k}")):
                if delta in m.arr and name in self.vbo:
                    v = m.arr[name][mo["first"]:mo["first"] + mo["count"]]
                    if len(on):
                        v = v + np.tensordot(wk[on], m.arr[delta][on], 1)
                    v = np.ascontiguousarray(v, np.float32)
                    GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo[name])
                    GL.glBufferSubData(GL.GL_ARRAY_BUFFER, mo["first"] * 12, v.nbytes, v)

    # ================= 그리기 =================
    def _sampler(self, key: tuple) -> int:
        s = self.samplers.get(key)
        if s is None:
            s = self.samplers[key] = int(GL.glGenSamplers(1))
            GL.glSamplerParameteri(s, GL.GL_TEXTURE_WRAP_S, _WRAP[key[0] % 3])
            GL.glSamplerParameteri(s, GL.GL_TEXTURE_WRAP_T, _WRAP[key[1] % 3])
            GL.glSamplerParameteri(s, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
            GL.glSamplerParameteri(s, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST if key[2] else GL.GL_LINEAR)
            GL.glSamplerParameterf(s, _ANISO, 8.0)
        return s

    def _bind_material(self, i: int, textured: bool):
        GL.glBindBufferRange(GL.GL_UNIFORM_BUFFER, 0, self.ubo, i * _MAT.itemsize, 288)
        m = self.model.meta["materials"][i]
        (GL.glDisable if m["two_sided"] else GL.glEnable)(GL.GL_CULL_FACE)
        if not textured:
            return
        for k, s in enumerate(TEX_SLOTS):
            r = m["tex"].get(s)
            t = self.neutral[s] if r is None else self.tex.get((r[0], s in _SRGB), self.waiting[s])
            smp = 0 if r is None else self._sampler(tuple(r[3:6]))
            if self._bound[k] != (t, smp):
                self._bound[k] = (t, smp)
                GL.glActiveTexture(GL.GL_TEXTURE0 + k)
                GL.glBindTexture(GL.GL_TEXTURE_2D, t)
                GL.glBindSampler(k, smp)

    def _begin(self, view: np.ndarray, proj: np.ndarray, mode: int, light: float, dpr: float):
        p = self.prog
        GL.glUseProgram(p.id)
        GL.glBindVertexArray(self.vao)
        GL.glVertexAttrib4f(4, 1, 1, 1, 1)             # 정점색이 없으면 흰색
        GL.glUniformMatrix4fv(p["uView"], 1, True, view.astype(np.float32))
        GL.glUniformMatrix4fv(p["uProj"], 1, True, proj.astype(np.float32))
        GL.glUniformMatrix3fv(p["uToWorld"], 1, False, view[:3, :3].astype(np.float32).ravel())      # 전치 = 역
        GL.glUniform1i(p["uSkin"], "jnt" in self.vbo)
        GL.glUniform1i(p["uPal"], 7)
        GL.glUniform1iv(p["uTex"], 7, np.arange(7, dtype=np.int32))
        GL.glUniform1i(p["uMode"], mode)
        GL.glUniform1f(p["uLight"], light)
        GL.glUniform1f(p["uPoint"], 3.0 * dpr)
        GL.glUniform1i(p["uShape"], TRI)
        self._bound = [None] * 7
        GL.glActiveTexture(GL.GL_TEXTURE0 + 7)
        GL.glBindTexture(GL.GL_TEXTURE_BUFFER, self.pal_tex)

    def _parts(self, parts: list, textured: bool):
        GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self.vbo["idx"])
        last, shape = None, TRI
        for mat, first, count, kind, *_c in parts:
            if last != mat:
                self._bind_material(mat, textured)
                last = mat
            if kind != shape:
                GL.glUniform1i(self.prog["uShape"], kind)
                shape = kind
            GL.glDrawElements({TRI: GL.GL_TRIANGLES, LINE: GL.GL_LINES, POINT: GL.GL_POINTS}[kind], count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(first * 4))

    def draw(self, view: np.ndarray, proj: np.ndarray, w: int, h: int, *, mode: str = "material", grid: tuple | None = None, bg: str = "dark",
             light: float = 1.0, dpr: float = 1.0):
        """지금 묶인 프레임버퍼에 그린다. grid = (가운데 x, 높이, 가운데 z, 반지름, 칸 크기) 또는 None"""
        GL.glViewport(0, 0, w, h)
        for cap in (GL.GL_BLEND, GL.GL_SCISSOR_TEST, GL.GL_CULL_FACE, GL.GL_STENCIL_TEST, GL.GL_POLYGON_OFFSET_FILL):
            GL.glDisable(cap)
        for cap in (GL.GL_DEPTH_TEST, GL.GL_MULTISAMPLE, GL.GL_PROGRAM_POINT_SIZE):
            GL.glEnable(cap)
        GL.glDepthMask(True)
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glColorMask(True, True, True, True)
        GL.glClearColor(*BACKGROUNDS[bg], float(bg != "none"))
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        m = self.model
        parts = m.meta["parts"] if m is not None and "idx" in self.vbo else []
        solid = [p for p in parts if mode != "material" or m.meta["materials"][p[0]]["alpha"] != "blend"]
        glass = [p for p in parts if mode == "material" and m.meta["materials"][p[0]]["alpha"] == "blend"]
        if solid:
            self._begin(view, proj, {"material": 0, "clay": 1, "wire": 4}[mode], light, dpr)
            GL.glUniform4f(self.prog["uColor"], *((0.47, 0.455, 0.43, 1) if mode == "clay" else (0.115, 0.125, 0.145, 1)))
            if mode == "wire":
                GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
                GL.glPolygonOffset(1.0, 1.0)
            self._parts(solid, mode == "material")
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)
            GL.glDisable(GL.GL_CULL_FACE)
            if mode == "wire":
                self._wire(solid)
        if grid is not None:
            self._draw_grid(view, proj, grid, bg)
        if glass:
            GL.glEnable(GL.GL_BLEND)
            GL.glBlendFuncSeparate(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA, GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
            GL.glDepthMask(False)
            self._begin(view, proj, 0, light, dpr)
            self._parts(sorted(glass, key=lambda p: float(view[2, :3] @ p[4:7])), True)       # 먼 것부터
            GL.glDepthMask(True)
            GL.glDisable(GL.GL_BLEND)
        for k in range(7):
            GL.glBindSampler(k, 0)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glBindVertexArray(0)

    def _wire(self, parts: list):
        GL.glUniform1i(self.prog["uMode"], 2)
        GL.glUniform1i(self.prog["uShape"], LINE)
        GL.glUniform4f(self.prog["uColor"], 0.70, 0.76, 0.84, 1.0)
        if "edge" in self.vbo:                            # 원래 면 테두리
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, self.vbo["edge"])
            GL.glDrawElements(GL.GL_LINES, len(self.model.arr["edge"]), GL.GL_UNSIGNED_INT, ctypes.c_void_p(0))
        else:
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_LINE)
            for _m, first, count, kind, *_c in parts:
                if kind == TRI:
                    GL.glDrawElements(GL.GL_TRIANGLES, count, GL.GL_UNSIGNED_INT, ctypes.c_void_p(first * 4))
            GL.glPolygonMode(GL.GL_FRONT_AND_BACK, GL.GL_FILL)

    def _draw_grid(self, view, proj, grid: tuple, bg: str):
        g = self.grid
        GL.glUseProgram(g.id)
        GL.glBindVertexArray(self.empty_vao)
        GL.glUniformMatrix4fv(g["uView"], 1, True, view.astype(np.float32))
        GL.glUniformMatrix4fv(g["uProj"], 1, True, proj.astype(np.float32))
        GL.glUniform4f(g["uGrid"], *grid[:4])
        GL.glUniform1f(g["uCell"], grid[4])
        GL.glUniform4f(g["uInk"], *((0.20, 0.22, 0.25, 0.75) if bg == "light" else (0.62, 0.66, 0.72, 0.55)))
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFuncSeparate(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA, GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glDepthMask(False)
        GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
        GL.glDepthMask(True)
        GL.glDisable(GL.GL_BLEND)

    # ================= 오프스크린 =================
    def _target(self, w: int, h: int, samples: int, fmt: int) -> int:
        """쓰고 난 버퍼는 마지막 하나씩만 둔다(창 크기마다 쌓이지 않게)"""
        key = (w, h, samples, fmt)
        t = self.targets.get(key)
        if t is None:
            for k in [k for k in self.targets if k[2:] == key[2:]]:
                f, rb = self.targets.pop(k)
                GL.glDeleteFramebuffers(1, [f])
                GL.glDeleteRenderbuffers(2, rb)
            f, rb = int(GL.glGenFramebuffers(1)), [int(x) for x in GL.glGenRenderbuffers(2)]
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, f)
            for r, form, at in ((rb[0], fmt, GL.GL_COLOR_ATTACHMENT0), (rb[1], GL.GL_DEPTH_COMPONENT24, GL.GL_DEPTH_ATTACHMENT)):
                GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, r)
                GL.glRenderbufferStorageMultisample(GL.GL_RENDERBUFFER, samples, form, w, h)
                GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, at, GL.GL_RENDERBUFFER, r)
            if GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER) != GL.GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError("프레임버퍼를 만들지 못함")
            t = self.targets[key] = (f, rb)
        return t[0]

    def image(self, view: np.ndarray, proj: np.ndarray, w: int, h: int, **kw) -> np.ndarray:
        """그림으로 뽑기: (h, w, 4) RGBA 위에서 아래로. 프레임버퍼 묶음은 부르는 쪽이 되돌린다."""
        ms, plain = self._target(w, h, 4, GL.GL_RGBA8), self._target(w, h, 0, GL.GL_RGBA8)
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, ms)
        self.draw(view, proj, w, h, **kw)
        GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, ms)
        GL.glBindFramebuffer(GL.GL_DRAW_FRAMEBUFFER, plain)
        GL.glBlitFramebuffer(0, 0, w, h, 0, 0, w, h, GL.GL_COLOR_BUFFER_BIT, GL.GL_NEAREST)
        GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, plain)
        GL.glPixelStorei(GL.GL_PACK_ALIGNMENT, 4)
        px = GL.glReadPixels(0, 0, w, h, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE)
        return np.frombuffer(px, np.uint8).reshape(h, w, 4)[::-1].copy()

    def pick(self, view: np.ndarray, proj: np.ndarray, x: float, y: float, w: float, h: float) -> np.ndarray | None:
        """화면 (x, y) 아래 표면의 월드 좌표. 그 한 점만 1x1 로 다시 그려 깊이를 읽는다(움직이는 중인 자세도 맞는다)."""
        if self.model is None or "idx" not in self.vbo:
            return None
        nx, ny = 2 * x / w - 1, 1 - 2 * y / h
        zoom = np.array([[w, 0, 0, -w * nx], [0, h, 0, -h * ny], [0, 0, 1, 0], [0, 0, 0, 1.0]])
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self._target(1, 1, 0, GL.GL_R32F))
        GL.glViewport(0, 0, 1, 1)
        for cap in (GL.GL_BLEND, GL.GL_SCISSOR_TEST):
            GL.glDisable(cap)
        GL.glEnable(GL.GL_DEPTH_TEST)
        GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
        GL.glDepthMask(True)
        GL.glClearColor(0, 0, 0, 0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        self._begin(view, zoom @ proj, 3, 1.0, 3.0)
        self._parts(self.model.meta["parts"], True)
        for k in range(7):
            GL.glBindSampler(k, 0)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glBindVertexArray(0)
        d = float(np.asarray(GL.glReadPixels(0, 0, 1, 1, GL.GL_RED, GL.GL_FLOAT)).ravel()[0])
        if d <= 0:
            return None
        p = np.array([nx * d / proj[0, 0], ny * d / proj[1, 1], -d])
        return view[:3, :3].T @ (p - view[:3, 3])

    def free(self):
        self.clear()
        for f, rb in self.targets.values():
            GL.glDeleteFramebuffers(1, [f])
            GL.glDeleteRenderbuffers(2, rb)
        self.targets.clear()
        if self.samplers:
            GL.glDeleteSamplers(len(self.samplers), list(self.samplers.values()))
            self.samplers.clear()
        GL.glDeleteBuffers(1, [self.pal_buf])
        GL.glDeleteTextures(sorted({self.pal_tex, self.white, self.black, *self.neutral.values(), *self.waiting.values()}))
        GL.glDeleteVertexArrays(2, [self.vao, self.empty_vao])
        for p in (self.prog, self.grid):
            GL.glDeleteProgram(p.id)


def floor_grid(lo, hi) -> tuple:
    """바닥 격자: 물체 맨 아래에 놓고, 칸은 물체 크기에 맞는 10 의 거듭제곱"""
    size = max(float(np.max(np.asarray(hi) - np.asarray(lo))), 1e-6)
    cell = 10.0 ** np.floor(np.log10(size / 2))
    c = (np.asarray(lo) + np.asarray(hi)) / 2
    return float(c[0]), float(lo[1]) - size * 1e-3, float(c[2]), size * 4, float(cell)
