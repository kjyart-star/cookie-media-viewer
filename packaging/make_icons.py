"""쿠키미디어 뷰어 아이콘 생성. 사용: python packaging/make_icons.py <mac|win|png> <출력 폴더>
mac -> CookieMediaViewer.icns(iconutil 필요), win -> CookieMediaViewer.ico, png -> 1024px 미리보기. Pillow 필요.
그림: 시안 A — 초콜릿 바탕 위의 한 입 베어 문 쿠키(초콜릿 칩) + 음각 재생 기호.
원본 그리기 코드: packaging/icon_candidates/make_candidates.py 의 make_A (4배 슈퍼샘플링 후 축소)."""
import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

S = 1024
K = 4
W = S * K
CX = CY = S / 2
NAME = "CookieMediaViewer"


def hexc(h, a=255):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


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
    m = Image.radial_gradient("L").resize((int(2 * r * K), int(2 * r * K)))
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


def finish(body_fill, content_fn, sheen=0.20) -> Image.Image:
    """본체(그림자·그라데이션·하이라이트·테두리) + content_fn(본체 위에 그리는 함수)."""
    canvas = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    bm = body_mask()
    canvas = drop_shadow(canvas, bm, 18, 20, 0.50, (20, 8, 4))
    canvas = drop_shadow(canvas, bm, 6, 6, 0.30, (20, 8, 4))
    canvas = paint(canvas, body_fill, bm)
    sh = vgrad((255, 255, 255, int(255 * sheen)), (255, 255, 255, 0), 100, 560)
    canvas = paint(canvas, sh, bm)
    canvas = content_fn(canvas, bm)
    top = ImageChops.multiply(ImageChops.subtract(bm, ImageChops.offset(bm, 0, 5 * K)), bm)
    bot = ImageChops.subtract(bm, ImageChops.offset(bm, 0, -5 * K))
    canvas = paint(canvas, solid((255, 255, 255, 70)), top)
    canvas = paint(canvas, solid((0, 0, 0, 60)), bot)
    return canvas.resize((S, S), Image.LANCZOS)


def make_icon() -> Image.Image:
    """시안 A: 한 입 베어 문 쿠키 + 음각 재생 (make_candidates.py make_A 와 동일한 그림)."""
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
        cookie = cookie.filter(ImageFilter.GaussianBlur(9 * K)).point(lambda v: 255 if v > 128 else 0)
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

    return finish(body, content, sheen=0.10)


def main() -> None:
    kind, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    im = make_icon()
    if kind == "png":
        im.save(out / f"{NAME}.png")
    elif kind == "win":
        im.save(out / f"{NAME}.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    else:
        iconset = out / f"{NAME}.iconset"
        iconset.mkdir(exist_ok=True)
        for s in (16, 32, 128, 256, 512):
            im.resize((s, s), Image.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
            im.resize((s * 2, s * 2), Image.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out / f"{NAME}.icns")], check=True)


main()
