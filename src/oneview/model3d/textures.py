"""텍스처 풀기(Pillow). 여러 스레드에서 부른다 — 푸는 동안 GIL 을 놓는다."""
from __future__ import annotations

import io

import numpy as np

STRIP = 8 * 1024 * 1024        # GL 에 한 번에 올리는 조각(M4 Pro 에서 약 2ms). 4096 한 장을 통째로 올리면 화면 스레드가 20~140ms 멈춘다


def side_limit(count: int) -> int:
    """그림 수에 맞춘 긴 변 한도. 그래픽 메모리가 넘치지 않게(4096 한 장이 약 85MB)"""
    return 4096 if count <= 4 else 2048 if count <= 24 else 1024


def decode(img: dict, arr: dict, limit: int) -> tuple[int, int, list[bytes]] | None:
    """meta["images"] 의 한 항목 -> (폭, 높이, RGBA 를 위에서부터 몇 줄씩 자른 조각들). 못 풀면 None"""
    from PIL import Image

    try:
        if "blob" in img:
            data = io.BytesIO(np.asarray(arr[img["blob"]]).tobytes())
        elif "src" in img:
            path, off, n = img["src"]
            with open(path, "rb") as f:
                f.seek(off)
                data = io.BytesIO(f.read(n))
        else:
            return None
        with Image.open(data) as im:
            if max(im.size) > limit:
                im.draft("RGB", (limit, limit))              # JPEG 은 반씩 줄여 바로 푼다
            if im.mode.startswith("I;16"):
                im = im.point(lambda v: v / 256).convert("L")
            im = im.convert("RGBA")
            if max(im.size) > limit:
                k = limit / max(im.size)
                size, box = (max(1, round(im.width * k)), max(1, round(im.height * k))), Image.Resampling.BOX
                alpha = im.getchannel("A").resize(size, box)
                im = im.convert("RGB").resize(size, box)     # 따로 줄인다: RGBA 로 줄이면 알파를 곱해 알파 0 인 곳의 색이 지워진다
                im.putalpha(alpha)
            w, h = im.size
            rows = max(1, STRIP // (4 * w))
            return w, h, [im.crop((0, y, w, min(h, y + rows))).tobytes() for y in range(0, h, rows)]
    except Exception:  # noqa: BLE001  (모르는 형식·손상: 회색으로 두고 화면에 알린다)
        return None
