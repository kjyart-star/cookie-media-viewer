"""쿠키미디어 뷰어 아이콘 생성. 사용: python packaging/make_icons.py <mac|win|png> <출력 폴더>
mac -> CookieMediaViewer.icns(iconutil 필요), win -> CookieMediaViewer.ico, png -> 1024px 미리보기. Pillow 필요.
그림: 어두운 둥근 사각형 위의 쿠키(황금빛 원 + 초콜릿 칩) 한가운데에 재생 삼각형."""
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
NAME = "CookieMediaViewer"
CHIPS = [(300, 330, 58), (700, 300, 56), (790, 560, 56), (640, 780, 56), (250, 640, 54), (500, 215, 46)]


def base() -> Image.Image:
    k = 4  # 4배로 그린 뒤 줄여 가장자리를 매끈하게
    im = Image.new("RGBA", (S * k, S * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def R(*v):
        return [c * k for c in v]

    d.rounded_rectangle(R(40, 40, S - 40, S - 40), radius=210 * k, fill=(30, 26, 24, 255))
    d.ellipse(R(130, 130, S - 130, S - 130), fill=(176, 108, 40, 255))           # 쿠키 테두리(진한 색)
    d.ellipse(R(150, 150, S - 150, S - 150), fill=(232, 165, 72, 255))           # 쿠키 면
    for x, y, r in CHIPS:
        d.ellipse(R(x - r, y - r, x + r, y + r), fill=(84, 48, 28, 255))
    d.ellipse(R(S // 2 - 190, S // 2 - 190, S // 2 + 190, S // 2 + 190), fill=(30, 26, 24, 255))   # 재생 원판
    d.polygon([(c * k) for xy in [(440, 360), (440, 664), (700, 512)] for c in xy], fill=(255, 255, 255, 255))
    return im.resize((S, S), Image.LANCZOS)


def main() -> None:
    kind, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    im = base()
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
