"""3D 파일 보기(Qt 화면은 ui/model_view.py).

- 읽기: worker.py 가 별도 프로세스에서 load_model() 을 부른다. 손상 파일이 네이티브 라이브러리를 죽이거나 멈추게 해도
  앱은 살아 있고, 무거운 해석이 화면 스레드의 GIL 을 잡지 않는다. 결과는 scene.Model(숫자 배열 + JSON 으로 옮길 수 있는 표) 하나다.
- 그리기: renderer.py(OpenGL 4.1 core). 화면 위젯과 썸네일(오프스크린)이 같은 코드를 쓴다.
"""
from __future__ import annotations

from pathlib import Path

GLTF_EXT = frozenset(("glb", "gltf"))
UFBX_EXT = frozenset(("fbx", "obj"))
USD_EXT = frozenset(("usdz", "usd", "usdc", "usda"))
MODEL_EXT = GLTF_EXT | UFBX_EXT | USD_EXT | frozenset(("stl", "ply", "3mf", "dae", "vox", "blend"))


def load_model(path):
    """(Model, 나중에 할 일 | None). 나중에 할 일은 애니메이션을 굽는 함수로, 형태를 먼저 화면에 보낸 뒤 부른다.
    실패는 scene.ModelError(code) — 화면 문구는 ui/model_text.py 가 code 로 고른다."""
    from .scene import ModelError

    path = Path(path)
    ext = path.suffix.lower().lstrip(".")
    if ext in GLTF_EXT:
        from . import gltf as m
    elif ext in UFBX_EXT:
        from . import fbx as m
    elif ext in USD_EXT:
        from . import usd as m
    elif ext == "blend":
        from . import blend as m
    else:
        from . import simple as m
    try:
        return m.load(path)
    except (ModelError, MemoryError):
        raise
    except FileNotFoundError as e:
        raise ModelError("missing", str(e)) from None
    except Exception as e:  # noqa: BLE001  (손상된 파일은 온갖 예외를 낸다: 화면에는 한 가지로 알린다)
        raise ModelError("bad", f"{type(e).__name__}: {e}") from e
