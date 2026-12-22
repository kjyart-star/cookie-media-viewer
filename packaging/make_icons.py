"""단순한 아이콘 생성. 사용: python packaging/make_icons.py <mac|win> <출력 폴더>
mac -> OneView.icns(iconutil 필요), win -> OneView.ico. Pillow 필요."""
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024


def base() -> Image.Image:
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((40, 40, S - 40, S - 40), radius=210, fill=(24, 28, 38, 255))
    # 좌우 비교 분할: 왼쪽 밝은 절반, 가운데 선, 재생 삼각형
    d.rounded_rectangle((120, 250, S // 2 - 14, S - 250), radius=60, fill=(58, 70, 96, 255))
    d.rounded_rectangle((S // 2 + 14, 250, S - 120, S - 250), radius=60, fill=(40, 48, 68, 255))
    d.rectangle((S // 2 - 6, 200, S // 2 + 6, S - 200), fill=(255, 190, 60, 255))
    d.polygon([(420, 380), (420, 644), (650, 512)], fill=(255, 255, 255, 255))
    return im


def main() -> None:
    kind, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    im = base()
    if kind == "win":
        im.save(out / "OneView.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    else:
        iconset = out / "OneView.iconset"
        iconset.mkdir(exist_ok=True)
        for s in (16, 32, 128, 256, 512):
            im.resize((s, s), Image.LANCZOS).save(iconset / f"icon_{s}x{s}.png")
            im.resize((s * 2, s * 2), Image.LANCZOS).save(iconset / f"icon_{s}x{s}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out / "OneView.icns")], check=True)


main()
