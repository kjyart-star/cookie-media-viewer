"""테스트 미디어 생성 (ffmpeg + Pillow). 사용: uv run python scripts/make_testmedia.py <출력 폴더>"""
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview.qa import frame_image  # noqa: E402


def encode(out, w, h, count, label, hue, fps=24):
    with tempfile.TemporaryDirectory() as t:
        for i in range(count):
            frame_image(w, h, i, label, hue).save(f"{t}/f_{i:04d}.png")
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", f"{t}/f_%04d.png",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "12", str(out)],
            check=True,
        )


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    encode(out / "a_1280x720.mp4", 1280, 720, 72, "A", 0)
    encode(out / "b_640x480.mp4", 640, 480, 72, "B", 90)
    seq = out / "seq"
    seq.mkdir(exist_ok=True)
    for i in range(1, 31):
        frame_image(320, 240, i, "SEQ", 40).save(seq / f"seq_{i:04d}.png")
    # EXR 1장 (PNG 를 ffmpeg 로 변환)
    frame_image(400, 300, 7, "EXR", 120).save(out / "tmp_exr.png")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out / "tmp_exr.png"),
                    "-pix_fmt", "gbrpf32le", str(out / "still.exr")], check=True)
    (out / "tmp_exr.png").unlink()
    frame_image(6000, 4000, 1, "BIG", 200).save(out / "big_6000x4000.jpg", quality=90)
    print("완료:", out)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
