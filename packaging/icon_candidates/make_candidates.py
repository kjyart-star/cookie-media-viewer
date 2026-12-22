"""쿠키미디어 뷰어 아이콘 시안 3종 (A/B/C) + 비교 시트. 시안 전용 — 앱/기존 아이콘에는 영향 없음.
사용: uv run --with pillow python packaging/icon_candidates/make_candidates.py
출력: A.png B.png C.png (1024) , sheet.png (1024·128·32px, 어두운/밝은 배경)
규격: 1024 캔버스, 824 크기 squircle 본체, 4배 슈퍼샘플링 후 축소."""
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).parent
S = 1024
K = 4
W = S * K
CX = CY = S / 2


# ---------- 기본 도구 (좌표는 1024 기준, 내부에서 K배) ----------
def hexc(h, a=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def lerp(c1, c2, t):
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


def vgrad(top, bottom, y0=0.0, y1=S):
    """세로 그라데이션(전체 캔버스). y0~y1 구간에서 top->bottom."""
    g = Image.linear_gradient("L").resize((W, max(1, int((y1 - y0) * K))))
    full = Image.new("L", (W, W), 0)
    full.paste(Image.new("L", (W, int(y0 * K)), 0), (0, 0))
    full.paste(g, (0, int(y0 * K)))
    full.paste(Image.new("L", (W, W - int(y1 * K)), 255), (0, int(y1 * K)))
    return Image.composite(Image.new("RGBA", (W, W), bottom), Image.new("RGBA", (W, W), top), full)


def radial(cx, cy, r, color, alpha):
    """중심이 color(alpha), 바깥은 투명한 부드러운 빛."""
    m = Image.radial_gradient("L").resize((int(2 * r * K), int(2 * r * K)))   # 중심 0, 바깥 255
    m = m.point(lambda v: int((255 - v) * alpha))
    layer = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    solid = Image.new("RGBA", m.size, color[:3] + (255,))
    solid.putalpha(m)
    layer.paste(solid, (int((cx - r) * K), int((cy - r) * K)), solid)
    return layer


def superellipse(half, n=5.0, steps=720):
    pts = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        c, s = math.cos(t), math.sin(t)
        x = half * math.copysign(abs(c) ** (2 / n), c)
        y = half * math.copysign(abs(s) ** (2 / n), s)
        pts.append(((CX + x) * K, (CY + y) * K))
    return pts


def body_mask():
    m = Image.new("L", (W, W), 0)
    ImageDraw.Draw(m).polygon(superellipse(412), fill=255)
    return m


def mask_circle(cx, cy, r):
    m = Image.new("L", (W, W), 0)
    ImageDraw.Draw(m).ellipse([(cx - r) * K, (cy - r) * K, (cx + r) * K, (cy + r) * K], fill=255)
    return m


def mask_rrect(x0, y0, x1, y1, rad):
    m = Image.new("L", (W, W), 0)
    ImageDraw.Draw(m).rounded_rectangle([x0 * K, y0 * K, x1 * K, y1 * K], radius=rad * K, fill=255)
    return m


def mask_tri(pts, rad):
    """모서리를 둥글린 삼각형 마스크 (내접 삼각형을 줄인 뒤 rad 만큼 부풀림)."""
    (ax, ay), (bx, by), (cx, cy) = pts
    la = math.dist((bx, by), (cx, cy))
    lb = math.dist((ax, ay), (cx, cy))
    lc = math.dist((ax, ay), (bx, by))
    p = la + lb + lc
    ix = (la * ax + lb * bx + lc * cx) / p
    iy = (la * ay + lb * by + lc * cy) / p
    area = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
    inr = 2 * area / p
    f = (inr - rad) / inr
    q = [((ix + (x - ix) * f) * K, (iy + (y - iy) * f) * K) for x, y in pts]
    m = Image.new("L", (W, W), 0)
    d = ImageDraw.Draw(m)
    d.polygon(q, fill=255)
    d.line(q + [q[0], q[1]], fill=255, width=int(2 * rad * K), joint="curve")
    for x, y in q:
        d.ellipse([x - rad * K, y - rad * K, x + rad * K, y + rad * K], fill=255)
    return m


def mask_ring_c(cx, cy, r, th, gap_deg):
    """오른쪽이 열린 C 링 (끝은 둥글게). gap_deg: 열린 각도 전체 폭."""
    m = Image.new("L", (W, W), 0)
    d = ImageDraw.Draw(m)
    a0, a1 = gap_deg / 2, 360 - gap_deg / 2
    bb = [(cx - r - th / 2) * K, (cy - r - th / 2) * K, (cx + r + th / 2) * K, (cy + r + th / 2) * K]
    d.arc(bb, a0, a1, fill=255, width=int(th * K))
    for a in (a0, a1):
        x = cx + r * math.cos(math.radians(a))
        y = cy + r * math.sin(math.radians(a))
        d.ellipse([(x - th / 2) * K, (y - th / 2) * K, (x + th / 2) * K, (y + th / 2) * K], fill=255)
    return m


def union(*ms):
    out = ms[0]
    for m in ms[1:]:
        out = ImageChops.lighter(out, m)
    return out


def paint(base, fill_img, mask):
    """fill_img(RGBA 전체 크기)를 mask 모양으로 base 위에 합성."""
    layer = fill_img.copy()
    a = ImageChops.multiply(layer.getchannel("A"), mask)
    layer.putalpha(a)
    return Image.alpha_composite(base, layer)


def solid(color):
    return Image.new("RGBA", (W, W), color)


def drop_shadow(base, mask, dy, blur, alpha, color=(0, 0, 0)):
    m = mask.filter(ImageFilter.GaussianBlur(blur * K))
    m = ImageChops.offset(m, 0, int(dy * K)).point(lambda v: int(v * alpha))
    sh = Image.new("RGBA", (W, W), color + (255,))
    sh.putalpha(m)
    return Image.alpha_composite(base, sh)


def erase(layer, mask):
    a = ImageChops.subtract(layer.getchannel("A"), mask)
    layer = layer.copy()
    layer.putalpha(a)
    return layer


def finish(body_fill, content_fn, name, sheen=0.20):
    """본체(그림자·그라데이션·하이라이트·테두리) + content_fn(본체 위에 그리는 함수)."""
    canvas = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    bm = body_mask()
    canvas = drop_shadow(canvas, bm, 18, 20, 0.50, (20, 8, 4))
    canvas = drop_shadow(canvas, bm, 6, 6, 0.30, (20, 8, 4))
    canvas = paint(canvas, body_fill, bm)
    # 위쪽 부드러운 광택
    sh = vgrad((255, 255, 255, int(255 * sheen)), (255, 255, 255, 0), 100, 560)
    canvas = paint(canvas, sh, bm)
    canvas = content_fn(canvas, bm)
    # 가장자리: 위쪽 안쪽 밝은 선, 아래쪽 안쪽 어두운 선
    top = ImageChops.subtract(bm, ImageChops.offset(bm, 0, 5 * K))
    top = ImageChops.multiply(top, bm)
    bot = ImageChops.subtract(bm, ImageChops.offset(bm, 0, -5 * K))
    canvas = paint(canvas, solid((255, 255, 255, 70)), top)
    canvas = paint(canvas, solid((0, 0, 0, 60)), bot)
    im = canvas.resize((S, S), Image.LANCZOS)
    im.save(OUT / f"{name}.png")
    return im


# ---------- 시안 A: 한 입 베어 문 쿠키 + 음각 재생 ----------
def make_A():
    body = vgrad(hexc("#4A2B1E"), hexc("#1C100B"), 100, 924)

    def content(c, bm):
        c = Image.alpha_composite(c, paint(Image.new("RGBA", (W, W), (0, 0, 0, 0)),
                                           radial(430, 330, 520, hexc("#9A5A32"), 0.55), bm))
        R = 312
        cookie = mask_circle(CX, CY + 6, R)
        # 한 입: 큰 원 + 양옆 작은 이빨 자국
        ang = math.radians(-42)
        bx, by = CX + 345 * math.cos(ang), CY + 6 + 345 * math.sin(ang)
        bite = mask_circle(bx, by, 112)
        for da, rr, dist in ((-31, 60, 290), (30, 56, 294)):
            a = ang + math.radians(da)
            bite = union(bite, mask_circle(CX + dist * math.cos(a), CY + 6 + dist * math.sin(a), rr))
        cookie = ImageChops.subtract(cookie, bite)
        cookie = cookie.filter(ImageFilter.GaussianBlur(9 * K)).point(lambda v: 255 if v > 128 else 0)  # 뾰족한 모서리 둥글림
        tri = mask_tri([(432, 366), (432, 662), (692, 514)], 30)
        c = drop_shadow(c, cookie, 16, 14, 0.55, (10, 4, 2))
        fill = vgrad(hexc("#F8D58E"), hexc("#D98F3E"), 200, 830)
        c = paint(c, fill, cookie)
        # 가장자리 구운 테두리 느낌(아래쪽 어둡게)
        edge = ImageChops.subtract(cookie, ImageChops.offset(cookie, 0, -10 * K))
        c = paint(c, solid((150, 80, 30, 110)), ImageChops.multiply(edge, cookie))
        # 초콜릿 칩
        chips = Image.new("L", (W, W), 0)
        cd = ImageDraw.Draw(chips)
        for x, y, rx, ry in ((322, 372, 36, 30), (356, 690, 32, 28), (690, 716, 38, 32), (600, 232, 28, 24)):
            cd.ellipse([(x - rx) * K, (y - ry) * K, (x + rx) * K, (y + ry) * K], fill=255)
        c = paint(c, vgrad(hexc("#7A4326"), hexc("#4A2716"), 200, 760), ImageChops.multiply(chips, cookie))
        # 재생 삼각형 음각 (본체 색이 비쳐 보임)
        inset = paint(Image.new("RGBA", (W, W), (0, 0, 0, 0)), vgrad(hexc("#3A2116"), hexc("#241510"), 360, 670), tri)
        c = paint(c, solid((255, 220, 160, 90)), ImageChops.subtract(ImageChops.offset(tri, 0, 5 * K), tri))
        c = Image.alpha_composite(c, inset)
        return c

    return finish(body, content, "A", sheen=0.10)


# ---------- 시안 B: 겹친 두 화면(비교) + 재생 ----------
def make_B():
    body = vgrad(hexc("#FBEBCB"), hexc("#E2B97C"), 100, 924)

    def content(c, bm):
        back = mask_rrect(214, 214, 654, 604, 62)
        front = mask_rrect(370, 420, 810, 810, 62)
        c = drop_shadow(c, back, 10, 10, 0.30, (90, 50, 20))
        c = paint(c, vgrad(hexc("#E39A4A"), hexc("#B8661F"), 214, 604), back)
        c = paint(c, solid((255, 235, 190, 90)), ImageChops.subtract(back, ImageChops.offset(back, 0, -6 * K)))
        c = drop_shadow(c, front, 18, 18, 0.55, (50, 22, 8))
        c = paint(c, vgrad(hexc("#5A3322"), hexc("#2A160E"), 420, 810), front)
        c = paint(c, solid((255, 255, 255, 40)), ImageChops.subtract(front, ImageChops.offset(front, 0, -6 * K)))
        tri = mask_tri([(542, 520), (542, 710), (688, 615)], 22)
        c = paint(c, vgrad(hexc("#FFF3D6"), hexc("#F2C97F"), 520, 710), tri)
        return c

    return finish(body, content, "B", sheen=0.35)


# ---------- 시안 C: 모노그램 C(쿠키 한 입) + 재생 ----------
def make_C():
    body = vgrad(hexc("#E8743A"), hexc("#A8391C"), 100, 924)

    def content(c, bm):
        ring = mask_ring_c(CX - 20, CY, 240, 118, 70)
        tri = mask_tri([(430, 384), (430, 640), (662, 512)], 26)
        cream = vgrad(hexc("#FFF4DC"), hexc("#F7D9A0"), 250, 780)
        both = union(ring, tri)
        c = drop_shadow(c, both, 14, 14, 0.45, (80, 20, 6))
        c = paint(c, cream, both)
        return c

    return finish(body, content, "C", sheen=0.28)


# ---------- 비교 시트 ----------
def font(size):
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def sheet(ims):
    pad = 50
    cell = 512  # 1024 시안은 시트에서 512 로 표시(절반)
    colw = cell + pad
    rowh = cell + 60 + 128 + pad * 2
    width = len(ims) * colw + pad
    sh = Image.new("RGB", (width, rowh * 2 + 0), (0, 0, 0))
    themes = [((24, 24, 28), (235, 235, 235)), ((244, 241, 236), (40, 40, 40))]
    f = font(26)
    for r, (bg, fg) in enumerate(themes):
        d = ImageDraw.Draw(sh)
        d.rectangle([0, r * rowh, width, (r + 1) * rowh], fill=bg)
        for i, (name, im) in enumerate(zip("ABC", ims)):
            x = pad + i * colw
            y = r * rowh + pad
            big = im.resize((cell, cell), Image.LANCZOS)
            sh.paste(big, (x, y), big)
            d.text((x, y + cell + 4), f"{name}  1024 (shown 512)", fill=fg, font=f)
            y2 = y + cell + 60
            small = im.resize((128, 128), Image.LANCZOS)
            sh.paste(small, (x, y2), small)
            d.text((x + 140, y2 + 50), "128", fill=fg, font=f)
            tiny = im.resize((32, 32), Image.LANCZOS)
            sh.paste(tiny, (x + 220, y2 + 48), tiny)
            sixteen = im.resize((16, 16), Image.LANCZOS)
            sh.paste(sixteen, (x + 270, y2 + 56), sixteen)
            d.text((x + 300, y2 + 50), "32 / 16", fill=fg, font=f)
    sh.save(OUT / "sheet.png")


if __name__ == "__main__":
    ims = [make_A(), make_B(), make_C()]
    sheet(ims)
    print("done")
