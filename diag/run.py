"""윈도우 창 크기 조절 깜박임 진단. 사용: run.py 상태,상태 옵션,옵션(예: base,swap0,sync) [변들]
실제 마우스 끌기(SendInput -> WM_SIZING 모달 루프)로 크기를 바꾸며 화면 전체를 BitBlt 로 잡고, 끝난 뒤 거친 크기마다 가만히 둔 화면(기준)을 잡아
각 화면이 최근 크기 중 어느 하나와도 다르면 그 다른 점(검정·흰색·바탕·그 밖)을 센다."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).parent
u = ctypes.WinDLL("user32", use_last_error=True)
g = ctypes.WinDLL("gdi32")
dwm = ctypes.WinDLL("dwmapi")
u.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
for f in ("CreateCompatibleDC", "CreateDIBSection", "SelectObject"):
    getattr(g, f).restype = ctypes.c_void_p
u.GetDC.restype = ctypes.c_void_p
g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
g.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, wintypes.DWORD]
g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
g.BitBlt.argtypes = [ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_void_p] + [ctypes.c_int] * 2 + [wintypes.DWORD]
u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
now = time.perf_counter


class MI(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("mi", MI)]


SW, SH = u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def mouse(flags, x=None, y=None):
    i = INPUT(type=0)
    i.mi.dwFlags = flags
    if x is not None:
        i.mi.dx, i.mi.dy = int((x + 0.5) * 65536 / SW), int((y + 0.5) * 65536 / SH)
        i.mi.dwFlags |= 0x8001
    u.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


class Cap:
    def __init__(self):
        self.sdc = u.GetDC(None)
        self.dc = g.CreateCompatibleDC(self.sdc)
        bi = (ctypes.c_byte * 48)()
        ctypes.memmove(bi, np.array([40, SW, -SH, 1 | (32 << 16), 0, 0, 0, 0, 0, 0], np.int32).tobytes(), 40)
        p = ctypes.c_void_p()
        bmp = g.CreateDIBSection(self.sdc, bi, 0, ctypes.byref(p), None, 0)
        g.SelectObject(self.dc, bmp)
        self.a = np.ctypeslib.as_array(ctypes.cast(p, ctypes.POINTER(ctypes.c_uint8)), (SH, SW, 4))

    def grab(self):
        g.BitBlt(self.dc, 0, 0, SW, SH, self.sdc, 0, 0, 0x00CC0020)
        return self.a[..., :3].copy()


def rect(h):
    r = wintypes.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def vis(h):
    r = wintypes.RECT()
    dwm.DwmGetWindowAttribute(wintypes.HWND(h), 9, ctypes.byref(r), 16)
    return r.left, r.top, r.right, r.bottom


EDGES = {"R": (1, 0), "B": (0, 1), "L": (-1, 0), "T": (0, -1), "BR": (1, 1), "TL": (-1, -1)}


def drag(cap, h, edge, amp=96, step=8, ms=14):
    ex, ey = EDGES[edge]
    x0, y0, x1, y1 = vis(h)
    px = {1: x1 + 1, -1: x0 - 2, 0: (x0 + x1) // 2}[ex]
    py = {1: y1 + 1, -1: y0 + 2, 0: (y0 + y1) // 2}[ey]
    if ey == -1 and ex == 0:
        px = x0 + 300
    r0 = rect(h)
    mouse(1, px, py)
    time.sleep(0.15)
    mouse(2)
    time.sleep(0.15)
    frames, moves, stop = [], [], [False]

    def grab():
        while not stop[0] and len(frames) < 900:
            t = now()
            frames.append((t, cap.grab()))
            d = 0.006 - (now() - t)
            if d > 0:
                time.sleep(d)
    th = threading.Thread(target=grab)
    th.start()
    seq = list(range(0, amp + 1, step)) + list(range(amp - step, -1, -step))
    for v in seq * 4:
        mouse(1, px + ex * v, py + ey * v)
        t = now() + ms / 1000
        while now() < t:
            time.sleep(0.002)
            r = rect(h)
            if not moves or moves[-1][1] != r:
                moves.append((now(), r))
    stop[0] = True
    th.join()
    mouse(4)
    time.sleep(0.2)
    return r0, frames, moves


def refs(cap, h, rects):
    mouse(1, 2, SH - 2)
    out = {}
    for r in rects:
        u.SetWindowPos(h, None, r[0], r[1], r[2] - r[0], r[3] - r[1], 0x0014)
        time.sleep(0.22)
        out[r] = cap.grab()
    return out


def analyse(frames, moves, ref):
    c = dict(frames=len(frames), bad=0, black=0, white=0, erased=0, stale=0, worst=0.0, bad_ms=0.0)
    worst = None
    dbg = []
    ds = {k: v[::2, ::2].astype(np.int16) for k, v in ref.items()}
    for n, (t, f) in enumerate(frames):
        k = max([i for i, m in enumerate(moves) if m[0] <= t + 0.004], default=0)
        cand = {moves[i][1] for i in range(max(0, k - 4), min(len(moves), k + 2))}
        fs = f[::2, ::2].astype(np.int16)
        best = None
        for r in cand:
            d = np.abs(fs - ds[r]).max(2) > 28
            s = d.mean()
            if best is None or s < best[0]:
                best = (s, d, r)
        s, d, r = best
        win_px = max(1, (r[2] - r[0]) * (r[3] - r[1]) / 4)
        share = d.sum() / win_px
        dbg.append(round(float(share), 4))
        if share < 0.004:
            continue
        c["bad"] += 1
        c["bad_ms"] += (frames[n + 1][0] - t) * 1000 if n + 1 < len(frames) else 0
        px = fs[d]
        bl, wh = (px.max(1) < 6).sum() / win_px, (px.min(1) > 249).sum() / win_px
        er = ((np.abs(px - np.array([26, 26, 26])).max(1) < 3).sum()) / win_px
        c["black"] += bl > 0.004
        c["white"] += wh > 0.004
        c["erased"] += er > 0.004
        c["stale"] += share - bl - wh - er > 0.004
        if share > c["worst"]:
            c["worst"] = round(float(share), 3)
            worst = (f, ref[r])
    span = (frames[-1][0] - frames[0][0]) * 1000
    c["bad_pct"] = round(100 * c["bad_ms"] / span, 1)
    c["bad_ms"] = round(c["bad_ms"])
    c["fps_cap"] = round(1000 * len(frames) / span)
    c = {k: int(v) if isinstance(v, np.integer) else v for k, v in c.items()}
    return c, worst, dbg


def main():
    states, variants = sys.argv[1].split(","), sys.argv[2].split(",")
    edges = sys.argv[3].split(",") if len(sys.argv) > 3 else list(EDGES)
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    u.SystemParametersInfoW(0x0025, 1, None, 0)      # 끌 때 창 내용 표시
    u.SystemParametersInfoW(0x0083, 0, None, 0)      # 화면 가장자리에 붙이기(스냅) 미리보기가 화면에 끼지 않게
    comp = ctypes.c_int()
    dwm.DwmIsCompositionEnabled(ctypes.byref(comp))
    print("screen", SW, SH, "dwm", comp.value, flush=True)
    bg = subprocess.Popen([sys.executable, str(HERE / "backdrop.py")])
    time.sleep(2)
    cap = Cap()
    for w, hh in ((SW, SH), (SW, 100), (100, SH), (64, 64)):
        t = now()
        for _ in range(40):
            g.BitBlt(cap.dc, 0, 0, w, hh, cap.sdc, 0, 0, 0x00CC0020)
        print("bitblt", w, hh, round((now() - t) * 25, 1), "ms", flush=True)
    t = now()
    for _ in range(40):
        dwm.DwmFlush()
    print("DwmFlush", round((now() - t) * 25, 1), "ms", flush=True)
    res = []
    for st in states:
        for va in variants:
            js = out / f"log_{st}_{va}.json"
            p = subprocess.Popen([sys.executable, str(HERE / "app.py"), st, va, str(js)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            h = None
            for line in p.stdout:
                print("  app:", line.rstrip(), flush=True)
                if line.startswith("READY"):
                    h = json.loads(line[6:])["hwnd"]
                    break
            if h is None:
                print("FAIL", st, va, p.wait())
                continue
            threading.Thread(target=lambda p=p: [print("  app:", x.rstrip(), flush=True) for x in p.stdout], daemon=True).start()
            Image.fromarray(cap.grab()[..., ::-1]).save(out / f"still_{st}_{va}.png")
            for e in edges:
                r0, frames, moves = drag(cap, h, e)
                t0, t1 = frames[0][0], frames[-1][0]
                p.stdin.write("dump\n")
                p.stdin.flush()
                time.sleep(0.4)
                lg = json.loads(js.read_text())
                ref = refs(cap, h, {m[1] for m in moves})
                c, worst, dbg = analyse(frames, moves, ref)
                u.SetWindowPos(h, None, r0[0], r0[1], r0[2] - r0[0], r0[3] - r0[1], 0x0014)
                time.sleep(0.2)
                comp = lg.pop('comp')
                inn = {k: [x for x in v if t0 <= x <= t1] for k, v in lg.items()}
                lat = []
                for s in inn["wm_size"]:
                    a = [x for x in inn["swap"] if x > s]
                    if a:
                        lat.append((a[0] - s) * 1000)
                gaps = sorted((b - a) * 1000 for a, b in zip(inn["render"], inn["render"][1:]))
                row = dict(comp_med=round(float(np.median(comp)), 1) if comp else None, state=st, opt=va, edge=e, sizes=len({m[1] for m in moves}), **c, n={k: len(v) for k, v in inn.items()},
                           lat_med=round(float(np.median(lat)), 1) if lat else None, lat_max=round(max(lat), 1) if lat else None,
                           gap_p95=round(gaps[int(len(gaps) * .95)], 1) if gaps else None, gap_max=round(gaps[-1], 1) if gaps else None)
                res.append(row)
                print("ROW", json.dumps(row), flush=True)
                if worst is not None:
                    Image.fromarray(np.concatenate(worst, 1)[..., ::-1]).save(out / f"worst_{st}_{va}_{e}.png")
                (out / f"dbg_{st}_{va}_{e}.json").write_text(json.dumps(dbg))
            p.stdin.write("quit\n")
            p.stdin.flush()
            p.wait(20)
    bg.kill()
    (out / f"res_{'_'.join(states)}.json").write_text(json.dumps(res, indent=1))


main()
