"""llama.cpp 공식 릴리스에서 llama-server 와 필요한 라이브러리만 build/llama/ 로 받는다(자막 번역용, 앱에 함께 넣는다).
받은 압축 파일은 SHA-256 고정값으로 확인한다. 사용: python scripts/fetch_llama.py  (맥 arm64 / 윈도우 x64)"""
from __future__ import annotations

import fnmatch
import hashlib
import io
import shutil
import ssl
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

TAG = "b13842"
BASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/"
ASSETS = {
    "darwin": (f"llama-{TAG}-bin-macos-arm64.tar.gz", "521315441466304bd7af15533003b6f95eb5e0ef6e204c7c5f1b9327a756b3bd"),
    # 윈도우는 Vulkan 판: GPU 드라이버가 없으면 ggml-vulkan.dll 만 안 올라가고 CPU 백엔드로 돈다
    "win32": (f"llama-{TAG}-bin-win-vulkan-x64.zip", "b1c734dc22d56592f142b4632a7d6d7e8ad6f9c597006472ff2661998d2c9d17"),
}
# llama-server 가 실제로 쓰는 것만
MAC_FILES = ("llama-server", "libllama-server-impl.dylib", "libllama-common.1.dylib", "libllama.1.dylib", "libmtmd.1.dylib",
             "libggml.1.dylib", "libggml-base.1.dylib", "libggml-cpu.1.dylib", "libggml-blas.1.dylib", "libggml-metal.1.dylib",
             "libggml-rpc.1.dylib")
WIN_FILES = ("llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll", "mtmd.dll", "ggml.dll",
             "ggml-base.dll", "ggml-cpu-*.dll", "ggml-vulkan.dll", "libomp.dll", "LICENSE-LLVM-OpenMP")
OUT = Path(__file__).resolve().parent.parent / "build" / "llama"


def fetch(url: str) -> bytes:
    try:
        import certifi

        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "build-script"}), context=ctx, timeout=120) as r:
        return r.read()


def main():
    name, sha = ASSETS[sys.platform]
    data = fetch(BASE + name)
    got = hashlib.sha256(data).hexdigest()
    if got != sha:
        sys.exit(f"SHA-256 불일치: {name} {got}")
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                base = n.rsplit("/", 1)[-1]
                if any(fnmatch.fnmatch(base, p) for p in WIN_FILES):
                    (OUT / base).write_bytes(z.read(n))
        missing = [p for p in WIN_FILES if not list(OUT.glob(p))]
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            members = {m.name.rsplit("/", 1)[-1]: m for m in t.getmembers()}
            for want in MAC_FILES:
                m = members.get(want)
                while m is not None and m.issym():             # 이름 링크 -> 실제 파일(링크 이름으로 저장)
                    m = members.get(m.linkname)
                if m is not None:
                    (OUT / want).write_bytes(t.extractfile(m).read())
                    (OUT / want).chmod(0o755)
        missing = [n for n in MAC_FILES if not (OUT / n).exists()]
    if missing:
        sys.exit(f"압축 안에 없음: {missing}")
    print(f"llama.cpp {TAG}: {len(list(OUT.iterdir()))}개, {sum(f.stat().st_size for f in OUT.iterdir()) / 1e6:.1f} MB -> build/llama")


if __name__ == "__main__":
    main()
