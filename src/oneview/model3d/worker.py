"""3D 파일을 별도 프로세스에서 읽는다. Qt 의존 없음.

왜 별도 프로세스인가
- 내려받은 파일을 해석하는 네이티브 코드가 죽거나 끝나지 않아도 앱(저장 안 한 보드 등)은 그대로다. 멈추면 죽이고 새로 띄운다.
- 큰 파일의 해석은 수백 ms 동안 GIL 을 잡는다. 같은 프로세스 스레드로 하면 그동안 화면·영상 재생이 끊긴다.
부모 -> 자식: 한 줄 JSON {"id", "path"}. 자식 -> 부모: wire 형식 "model" · "anim"(있으면) · "error" · "done"(meta.id 로 요청을 가린다)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from . import wire
from .scene import Model, ModelError

FLAG = "--model3d-worker"      # 묶인 실행 파일을 이 인자로 다시 띄운다(packaging/entry.py 가 Qt 를 불러오기 전에 가로챈다)


# ================= 자식 =================
HEAVY = 48 * 1024 * 1024       # 이보다 큰 파일을 읽었으면 끝내고 새로 뜬다(라이브러리가 쥔 메모리 수백 MB 를 돌려주려고)


def _serve(out, path: str, rid: dict):
    from . import load_model

    try:
        m, later = load_model(path)
        wire.write(out, "model", m.meta | rid, m.arr)
        try:
            a = later() if later is not None else None
        except Exception:  # noqa: BLE001  (형태는 이미 보냈다: 동작만 없는 것으로 친다)
            a = None
        if a is not None:
            wire.write(out, "anim", {"anims": a["anims"]} | rid, a["arr"])
    except ModelError as e:
        wire.write(out, "error", {"code": e.code, "detail": e.detail[:500]} | rid, {})
    except MemoryError:
        wire.write(out, "error", {"code": "too_big", "detail": "메모리"} | rid, {})


def _std_fd(n: int) -> int:
    """0(입력)·1(출력)의 파일 번호. 콘솔 없는 윈도우 exe 는 0·1 이 안 열려 있을 수 있어 부모가 준 파이프 핸들에서 직접 연다."""
    if os.name != "nt":
        return n
    import msvcrt

    try:
        os.fstat(n)
        fd = n
    except OSError:
        import ctypes
        from ctypes import wintypes

        get = ctypes.windll.kernel32.GetStdHandle
        get.argtypes, get.restype = [wintypes.DWORD], wintypes.HANDLE
        fd = msvcrt.open_osfhandle(get((-10 - n) & 0xFFFFFFFF), os.O_RDONLY if n == 0 else 0)
    msvcrt.setmode(fd, os.O_BINARY)                      # 글자 모드면 \n 이 \r\n 으로 바뀐다
    return fd


def main() -> int:
    inp, outp = _std_fd(0), _std_fd(1)
    out = os.fdopen(os.dup(outp), "wb", buffering=1 << 20)
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)                                     # 라이브러리가 찍는 글이 결과에 섞이지 않게
    os.dup2(null, 2)
    if sys.stdout is None or sys.stderr is None:         # 콘솔 없는 앱: 파이썬 쪽에서 글을 찍는 라이브러리가 죽지 않게
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    try:
        from . import fbx, gltf, simple  # noqa: F401  (첫 파일이 빨리 열리게 미리 불러 둔다)
    except Exception:  # noqa: BLE001
        pass
    for line in os.fdopen(os.dup(inp), "rb"):
        req = json.loads(line)
        _serve(out, req["path"], {"id": req["id"]})
        try:
            last = os.path.getsize(req["path"]) > HEAVY
        except OSError:
            last = False
        wire.write(out, "done", {"id": req["id"], "last": last}, {})
        if last:
            break
    return 0


# ================= 부모 =================
def _command() -> tuple[list[str], dict]:
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        return [sys.executable, FLAG], env
    env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).resolve().parents[2]), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    return [sys.executable, "-m", "oneview.model3d.worker"], env


class Loader:
    """on_message(id, kind, meta, 배열들) 은 읽기 스레드에서 불린다(화면 쪽은 Qt 신호로 넘길 것).
    kind: model | anim | error | done(늘 마지막). 새 요청이 오면 앞의 일은 버린다 — 아직 끝나지 않았으면 프로세스를 죽이고 새로 띄운다."""

    def __init__(self, on_message):
        self.on_message = on_message
        self._p: subprocess.Popen | None = None
        self._next: subprocess.Popen | None = None      # 큰 파일을 읽는 동안 미리 띄워 두는 다음 프로세스
        self._busy = 0                 # 처리 중인 요청 번호(0 = 없음)
        self._n = 0
        self._lock = threading.Lock()

    def warm(self):
        """프로세스를 미리 띄운다(약 0.15초 걸리는 시작 시간을 첫 파일에서 빼려고)"""
        with self._lock:
            self._ensure()

    def _spawn(self) -> subprocess.Popen:
        cmd, env = _command()
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, bufsize=0,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._read, args=(p,), name="oneview-model3d", daemon=True).start()
        return p

    def _ensure(self):
        if self._p is None or self._p.poll() is not None:
            self._p, self._next, self._busy = self._next or self._spawn(), None, 0

    def _prepare(self, path, rid: int):
        """큰 파일이면 읽는 동안 다음 프로세스를 띄워 둔다(지금 것은 다 읽으면 물러나고, 도중에 다른 파일로 넘어가면 죽인다)"""
        try:
            if os.path.getsize(path) <= HEAVY:
                return
        except OSError:
            return
        with self._lock:
            if self._next is None and self._busy == rid:
                self._next = self._spawn()

    def request(self, path) -> int:
        with self._lock:
            if self._busy:
                self._kill()
            self._ensure()
            self._n += 1
            self._busy = self._n
            line = json.dumps({"id": self._n, "path": str(path)}).encode() + b"\n"
            try:
                self._p.stdin.write(line)
            except OSError:                              # 막 죽은 프로세스: 한 번만 다시
                self._kill()
                self._ensure()
                self._busy = self._n
                self._p.stdin.write(line)
            threading.Thread(target=self._prepare, args=(path, self._n), daemon=True).start()
            return self._n

    def cancel(self):
        """하던 일을 그만둔다. 쉬고 있으면 프로세스는 남겨 둔다(다음 파일이 빨리 열리게)."""
        with self._lock:
            if self._busy:
                self._kill()

    def _kill(self):
        p, self._p, self._busy = self._p, None, 0
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass

    def close(self):
        with self._lock:
            self._kill()
            self._p, self._next = self._next, None
            self._kill()

    def _read(self, p: subprocess.Popen):
        import io

        fp = io.BufferedReader(p.stdout, 1 << 16)
        while True:
            try:
                got = wire.read(fp)
            except (EOFError, OSError, ValueError):
                got = None
            if got is None:
                break
            kind, meta, arr = got
            rid = meta.pop("id", 0)
            if kind == "done":
                with self._lock:
                    if self._p is p and self._busy == rid:
                        self._busy = 0
                        if meta["last"]:                 # 큰 파일을 읽고 물러남: 미리 띄워 둔 것으로 바꾼다
                            self._p = None
                            self._ensure()
            self.on_message(rid, kind, meta, arr)
        p.wait()
        with self._lock:                                 # 우리가 죽인 것이면 _p 가 이미 바뀌어 있다
            died = self._busy if self._p is p else 0
            if self._p is p:
                self._p, self._busy = None, 0
            elif self._next is p:
                self._next = None
        if died:
            self.on_message(died, "error", {"code": "crash", "detail": f"종료 {p.returncode}"}, {})


def load_sync(path, timeout: float = 60.0) -> Model:
    """한 파일을 기다려 읽는다(썸네일 스레드·점검용). 애니메이션은 받지 않는다."""
    box: dict = {}
    ev = threading.Event()

    def got(_rid, kind, meta, arr):
        if kind in ("model", "error"):
            box.setdefault("r", (kind, meta, arr))
            ev.set()

    ld = Loader(got)
    try:
        ld.request(path)
        if not ev.wait(timeout):
            raise ModelError("timeout")
    finally:
        ld.close()
    kind, meta, arr = box["r"]
    if kind == "error":
        raise ModelError(meta["code"], meta["detail"])
    return Model(meta, arr)


if __name__ == "__main__":
    raise SystemExit(main())
