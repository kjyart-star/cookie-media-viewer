"""자막 자동 번역(영어·일본어·중국어 -> 한국어). 이 컴퓨터 안의 llama-server + Hy-MT3-1.8B, Qt 의존 없음.

자막 글은 127.0.0.1 밖으로 나가지 않는다. 모델 파일만 사용자가 동의한 뒤 한 번 내려받는다.
시간 정보는 앱이 갖고 모델에는 번호 붙인 글만 보낸다. 결과는 앱 캐시에만 쓴다(영상 폴더에는 쓰지 않는다).
"""
from __future__ import annotations

import atexit
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from pathlib import Path

from . import decoders, subtitles

MODEL_NAME = "Hy-MT3-1.8B-Q4_K_M.gguf"
MODEL_URL = ("https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/02969629feae5b30a9c084179517a5de188f8862/"
             + MODEL_NAME)
MODEL_SHA = "bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942"
MODEL_SIZE = 1_348_432_160
DISK_SPARE = 300 * 1024 * 1024          # 내려받은 뒤에도 남겨야 할 빈 공간
PROMPT_VERSION = 1
BATCH, CTX = 15, 3
LANGS = {"en": "English", "ja": "Japanese", "zh": "Chinese"}
IMAGE_CODECS = frozenset("hdmv_pgs_subtitle pgssub dvd_subtitle dvdsub dvb_subtitle dvbsub xsub".split())


class TransError(Exception):
    """code: space | hash | net | server | empty | lang"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code} {detail}".strip())
        self.code = code


class Cancelled(Exception):
    pass


# ---------------- 위치 ----------------
def cache_root() -> Path:
    d = os.environ.get("ONEVIEW_CACHE_DIR")
    return Path(d) if d else decoders.cache_dir()


def model_path() -> Path:
    return cache_root() / "models" / MODEL_NAME


def trans_dir() -> Path:
    d = cache_root() / "subtrans"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_ready(path: Path | None = None, size: int = MODEL_SIZE) -> bool:
    try:
        return (path or model_path()).stat().st_size == size      # 해시는 내려받을 때 확인하고 이름을 바꿨다
    except OSError:
        return False


def delete_model() -> None:
    p = model_path()
    for f in (p, p.with_name(p.name + ".part")):
        f.unlink(missing_ok=True)


def find_server() -> Path | None:
    """함께 넣은 llama-server. 없으면(개발 중) None -> 기능이 꺼진 것으로 본다."""
    name = "llama-server.exe" if os.name == "nt" else "llama-server"
    env = os.environ.get("ONEVIEW_LLAMA_SERVER")
    if env:
        p = Path(env)
    elif getattr(sys, "frozen", False):
        if sys.platform == "darwin":
            p = Path(sys.executable).resolve().parent.parent / "Resources" / "llama" / name
        else:
            p = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "llama" / name
    else:
        p = Path(__file__).resolve().parents[2] / "build" / "llama" / name
    return p if p.is_file() else None


# ---------------- 내려받기 ----------------
def _ssl():
    import ssl

    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


_PART_LOCK = threading.Lock()


def download(dest: Path | None = None, url: str = MODEL_URL, sha256: str = MODEL_SHA, size: int = MODEL_SIZE,
             progress=None, cancel: threading.Event | None = None) -> Path:
    """이어받기(.part) -> 크기·SHA-256 확인 -> 이름 바꿔 확정. 취소하면 받은 만큼 남긴다."""
    dest = Path(dest or model_path())
    cancel = cancel or threading.Event()
    if model_ready(dest, size):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    with _PART_LOCK:                 # 방금 취소한 받기가 쓰는 중이면 다 쓴 뒤의 크기를 본다
        have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if shutil.disk_usage(dest.parent).free < size - have + DISK_SPARE:
        raise TransError("space")
    if have < size:
        headers = {"User-Agent": "model-downloader/1.0"}
        if have:
            headers["Range"] = f"bytes={have}-"
        ctx = _ssl() if url.startswith("https") else None
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30, context=ctx) as r:
                if have and r.status != 206:          # 서버가 이어받기를 안 해 주면 처음부터
                    have = 0
                with open(part, "ab" if have else "wb") as f:
                    while chunk := r.read(1 << 18):
                        with _PART_LOCK:          # 취소한 뒤에는 한 바이트도 더 쓰지 않는다(새 받기가 같은 파일을 잇는다)
                            if cancel.is_set():
                                raise Cancelled
                            f.write(chunk)
                            f.flush()
                        have += len(chunk)
                        if progress:
                            progress(have, size)
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001  (OSError·http.client.IncompleteRead 등)
            raise TransError("net", str(e)) from e
    if have < size:
        raise TransError("net", "incomplete")
    h = hashlib.sha256()
    with open(part, "rb") as f:
        while chunk := f.read(1 << 20):
            if cancel.is_set():
                raise Cancelled
            h.update(chunk)
    if have != size or h.hexdigest() != sha256:
        part.unlink()
        raise TransError("hash")
    os.replace(part, dest)
    return dest


# ---------------- 언어 ----------------
_EN = frozenset("the and to of is are was were be i you she it we they my your that this what not yes "
                "do don't did have has can will would just so but if on for with there here know get".split())


def tag_lang(tag: str) -> str:
    """트랙 꼬리표 -> ko/en/ja/zh, 모르면 '', 다른 언어면 'other'"""
    t = str(tag or "").strip().casefold().replace("_", "-").split("-")[0]
    if t in ("", "und", "unknown", "mis", "zxx"):
        return ""
    return subtitles._TAGS.get(t, "other")


def detect(texts, tag: str = "") -> str:
    """꼬리표와 글자로 ko/en/ja/zh. 그 밖이거나 모르겠으면 ''."""
    lang = tag_lang(tag)
    s = " ".join(list(texts)[:400])
    hangul = sum("가" <= c <= "힣" for c in s)
    kana = sum("぀" <= c <= "ヿ" for c in s)
    han = sum("一" <= c <= "鿿" for c in s)
    latin = sum(c.isascii() and c.isalpha() for c in s)
    total = sum(c.isalpha() for c in s) or 1
    if hangul / total > 0.3:
        return "ko"
    if lang:
        return lang if lang != "other" else ""
    if kana / total > 0.15:
        return "ja"
    if han / total > 0.5:
        return "zh"
    if latin / total > 0.8:
        words = re.findall(r"[a-z']+", s.lower())
        if words and sum(w in _EN for w in words) / len(words) > 0.15:
            return "en"
    return ""


# ---------------- 묶기·검사 ----------------
def split_cue(text: str) -> list[str]:
    """모델에 보낼 줄. 두 사람 대사(-)는 줄마다, 그 밖의 줄바꿈은 한 줄로 잇는다."""
    lines = [x.strip() for x in str(text).split("\n") if x.strip()]
    if len(lines) > 1 and all(x[0] in "-－–—" for x in lines):
        return lines
    joined = ""
    for x in lines:
        sep = "" if joined and (ord(joined[-1]) > 0x2E80 or ord(x[0]) > 0x2E80) else " "
        joined = f"{joined}{sep}{x}" if joined else x
    return [joined] if joined else []


def wrap(text: str, width: int = 28) -> str:
    """긴 번역은 가운데 가까운 빈칸에서 두 줄로"""
    if len(text) <= width or "\n" in text:
        return text
    spaces = [i for i, c in enumerate(text) if c == " "]
    if not spaces:
        return text
    i = min(spaces, key=lambda i: abs(i - len(text) / 2))
    return text[:i] + "\n" + text[i + 1:]


def prompt_block(lines: list[str], prev: list[str], lang: str) -> str:
    body = "\n".join(f"{k}|{x}" for k, x in enumerate(lines, 1))
    pv = ("Previous lines (context only, do not translate):\n" + "\n".join(prev) + "\n\n") if prev else ""
    return (f"{pv}Translate the following {LANGS[lang]} movie dialogue into Korean. Each input line is \"number|text\". "
            f"Output exactly {len(lines)} lines in the same \"number|translation\" format, one for each input line, "
            f"without merging lines and without any explanation.\n\n{body}")


def prompt_line(line: str, lang: str) -> str:
    if lang == "zh":
        return f"将以下文本翻译为韩语，注意只需要输出翻译后的结果，不要额外解释：\n\n{line}"
    return ("Translate the following text into Korean. Note that you should only output the translated result without "
            f"any additional explanation:\n\n{line}")


def parse_block(answer: str, n: int) -> dict[int, str]:
    got: dict[int, str] = {}
    for row in answer.splitlines():
        m = re.match(r"\s*(\d+)\s*[|｜]\s*(.+)", row)
        if m and 1 <= int(m[1]) <= n:
            got.setdefault(int(m[1]), m[2].strip())
    return got


def good(text: str | None, src: str) -> str | None:
    """번역으로 쓸 만하면 태그를 뺀 글, 아니면 None"""
    if not text:
        return None
    t = re.sub(r"<[^>]*>|\{\\[^}]*\}", "", text).strip()
    if not re.search("[가-힣ㄱ-ㅎ]", t) or len(t) > max(50, 3 * len(src) + 20):
        return None
    return t


def translatable(line: str) -> bool:
    return any(c.isalpha() for c in line)


def translate_batch(ask, cues, idx: list[int], lang: str, cancel: threading.Event) -> dict[int, str]:
    """cues[i] for i in idx -> {i: 번역문}. 빠지거나 이상한 줄만 한 줄씩 다시, 그래도 안 되면 원문."""
    parts = {i: split_cue(cues[i][2]) for i in idx}
    flat = [(i, k, x) for i in idx for k, x in enumerate(parts[i]) if translatable(x)]
    out: dict[tuple[int, int], str] = {}
    if flat:
        prev = [" ".join(split_cue(c[2])) for c in cues[max(0, idx[0] - CTX):idx[0]]]
        ans = ask(prompt_block([x for _, _, x in flat], prev, lang), 2048)
        got = parse_block(ans, len(flat))
        for n, (i, k, src) in enumerate(flat, 1):
            t = good(got.get(n), src)
            if t is None:
                if cancel.is_set():
                    raise Cancelled
                one = ask(prompt_line(src, lang), 256)
                t = good(" ".join(x.strip() for x in one.splitlines() if x.strip()), src)
            if t is not None:
                out[i, k] = t
    res = {}
    for i in idx:
        lines = [out.get((i, k)) for k in range(len(parts[i]))]
        if all(x is None for x in lines):
            res[i] = cues[i][2]
        else:
            lines = [t if t is not None else parts[i][k] for k, t in enumerate(lines)]
            res[i] = "\n".join(lines) if len(lines) > 1 else wrap(lines[0])
    return res


def next_batch(cues, done, position: float, size: int = BATCH) -> list[int]:
    """지금 재생 위치의 줄부터(끝까지 가면 처음으로) 아직 안 한 이어진 줄을 size 줄만큼"""
    n = len(cues)
    start = next((i for i, c in enumerate(cues) if c[1] > position), 0)
    first = next((i % n for i in range(start, start + n) if i % n not in done), None)
    if first is None:
        return []
    out, lines = [], 0
    for i in range(first, n):
        if i in done:
            break
        k = max(1, len(split_cue(cues[i][2])))
        if out and lines + k > size:
            break
        out.append(i)
        lines += k
    return out


# ---------------- 영상 안에 든 글자 자막 ----------------
def extract_embedded(video, ff_index: int, cancel: threading.Event) -> list[tuple[float, float, str]]:
    """재생 중인 것과 별개의 숨은 mpv 로 꺼낸다. 짧은 무음을 틀고 영상을 「외부 자막」으로 붙이면 자막 묶음만 읽고,
    sub-delay 를 크게 당기면 전부 읽힌다. 그다음 sub-step 으로 한 줄씩 넘긴다(탐색 없음)."""
    import mpv

    silent = trans_dir() / "silent.wav"
    if not silent.exists():
        with wave.open(str(silent), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\0\0" * 8000)
    m = mpv.MPV(vo="null", ao="null", pause="yes", keep_open="yes", sub_auto="no", terminal="no", **decoders.MPV_NO_SCRIPTS)
    try:
        m.command("loadfile", str(silent))
        end = time.monotonic() + 20
        while m.time_pos is None:
            if time.monotonic() > end or cancel.is_set():
                raise Cancelled if cancel.is_set() else TransError("empty")
            time.sleep(0.02)
        m.command("sub-add", str(video), "auto")
        track = next((t for t in m.track_list if t.get("type") == "sub" and t.get("ff-index") == ff_index), None)
        if track is None:
            raise TransError("empty")
        m["sid"] = track["id"]
        found: dict[tuple, None] = {}

        def read():
            raw = m._get_property("sub-text/ass-full") or ""
            text = "\n".join(x for x in raw.split("\n") if not re.search(r"\\p[1-9]", x))    # 도형 그리기 줄은 뺀다
            found.update(dict.fromkeys(subtitles._parse_ass(text)))

        before = -1
        for _ in range(3):                      # 느린 디스크: 덜 읽혔으면 한 번 더 돈다
            m["sub-delay"] = -1_000_000
            time.sleep(0.3)
            m["sub-delay"] = 0
            time.sleep(0.05)
            read()
            last, stuck = None, 0
            while stuck < 3:
                if cancel.is_set():
                    raise Cancelled
                m.command("sub-step", 1)
                read()
                d = m.sub_delay
                stuck = stuck + 1 if d == last else 0
                last = d
            if len(found) == before:
                break
            before = len(found)
        return sorted(found)
    finally:
        m.terminate()


# ---------------- llama-server ----------------
def _threads() -> int:
    n = os.cpu_count() or 2                     # 윈도우는 논리 코어 수(보통 물리의 2배)
    return max(1, min(8, n // 2 if sys.platform == "darwin" else n // 4))


def _kill_on_close_job(proc) -> int | None:
    """윈도우: 앱이 어떻게 죽든 Job 손잡이가 닫히면 자식이 함께 끝난다"""
    import ctypes
    from ctypes import wintypes as w

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", w.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", w.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD),
                    ("SchedulingClass", w.DWORD)]

    class EXT(ctypes.Structure):
        _fields_ = [("Basic", BASIC), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.CloseHandle.argtypes = [w.HANDLE]
    job = k.CreateJobObjectW(None, None)
    info = EXT()
    info.Basic.LimitFlags = 0x2000              # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if job and k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) \
            and k.AssignProcessToJobObject(job, int(proc._handle)):
        return job
    if job:
        k.CloseHandle(job)
    return None


class Server:
    """llama-server 자식 프로세스 하나. 127.0.0.1 임의 포트·임의 키·낮은 우선순위.
    GPU 로 안 되면 CPU 로, 그래도 안 되면 TransError("server")."""

    START_WAIT = 120.0

    def __init__(self, command: list | None = None, model: Path | None = None):
        self.command = command                  # 시험용: 실행 파일 대신 쓸 명령
        self.model = model
        self.proc: subprocess.Popen | None = None
        self.url = ""
        self.cpu = False                        # GPU 를 포기했다
        self._key = ""
        self._watch = None                      # 맥: 감시 셸 / 윈도우: Job 손잡이
        self._lock = threading.RLock()
        self._spawn_lock = threading.Lock()     # 띄우는 중의 stop() 은 다 띄운 뒤에 거둔다(_lock 은 준비를 기다리며 오래 쥔다)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._stopped = 0

    @property
    def running(self) -> bool:
        p = self.proc
        return p is not None and p.poll() is None

    def _spawn(self, stopped: int, cancel: threading.Event):
        with self._spawn_lock:
            if stopped != self._stopped or cancel.is_set():     # 그사이 끄는 중
                raise Cancelled
            self._launch()

    def _launch(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self._key = secrets.token_hex(16)
        self.url = f"http://127.0.0.1:{port}"
        cmd = list(self.command or [str(find_server())])
        cmd += ["-m", str(self.model or model_path()), "--host", "127.0.0.1", "--port", str(port), "-c", "4096", "-np", "1",
                "-t", str(_threads()), "--jinja", "--no-webui", "--cache-ram", "0", "--no-slots", "--offline"]
        if self.cpu:
            cmd += ["--device", "none"]
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        env = dict(os.environ, LLAMA_API_KEY=self._key)      # 키는 명령줄(ps)에 안 보이게 환경 변수로
        with open(trans_dir() / "server.log", "wb") as log:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, **kw)
        if os.name == "nt":
            self._watch = _kill_on_close_job(self.proc)
        else:
            try:
                os.setpriority(os.PRIO_PROCESS, self.proc.pid, 10)
            except OSError:
                pass
            # 앱이 강제 종료돼도 남지 않게: 앱이 쥔 파이프가 닫히면(read 가 끝나면) 서버를 끝내는 감시 셸
            self._watch = subprocess.Popen(["/bin/sh", "-c", 'read x; kill -9 "$1" 2>/dev/null', "sh", str(self.proc.pid)],
                                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           start_new_session=True)

    def _healthy(self, cancel: threading.Event, stopped: int) -> bool:
        end = time.monotonic() + self.START_WAIT
        while time.monotonic() < end:
            if cancel.is_set() or stopped != self._stopped:
                raise Cancelled
            if not self.running:
                return False
            try:
                with self._opener.open(self.url + "/health", timeout=2) as r:
                    if r.status == 200:
                        return True
            except OSError:
                pass
            time.sleep(0.1)
        return False

    def ensure(self, cancel: threading.Event | None = None):
        cancel = cancel or threading.Event()
        with self._lock:
            if self.running:
                return
            self.stop()
            stopped = self._stopped
            while True:
                try:
                    self._spawn(stopped, cancel)
                    ok = self._healthy(cancel, stopped)
                except OSError:
                    ok = False
                except Cancelled:
                    self.stop()
                    raise
                if ok:
                    return
                self.stop()
                stopped = self._stopped
                if self.cpu:
                    self.cpu = False            # 다음에 다시 시도할 때는 GPU 부터
                    raise TransError("server")
                self.cpu = True

    def _post(self, prompt: str, max_tokens: int) -> str:
        body = {"messages": [{"role": "user", "content": prompt}], "temperature": 0.2, "top_p": 0.6, "top_k": 20,
                "repeat_penalty": 1.05, "max_tokens": max_tokens, "seed": 1, "chat_template_kwargs": {"enable_thinking": False}}
        req = urllib.request.Request(self.url + "/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"})
        with self._opener.open(req, timeout=180) as r:
            return str(json.load(r)["choices"][0]["message"]["content"]).strip()

    def ask(self, prompt: str, max_tokens: int, cancel: threading.Event | None = None) -> str:
        cancel = cancel or threading.Event()
        for _ in range(2):
            self.ensure(cancel)
            try:
                return self._post(prompt, max_tokens)
            except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
                if cancel.is_set():
                    raise Cancelled from e
                if self.cpu:
                    break
                self.stop()                     # GPU 메모리 부족 등: CPU 로 다시
                self.cpu = True
            except Exception as e:  # noqa: BLE001  (http.client 의 끊김)
                if cancel.is_set():
                    raise Cancelled from e
                self.stop()
                if self.cpu:
                    break
                self.cpu = True
        self.stop()
        self.cpu = False
        raise TransError("server")

    def stop(self):
        with self._spawn_lock:
            self._stopped += 1
            p, self.proc = self.proc, None
            watch, self._watch = self._watch, None
        if watch is not None and os.name != "nt":
            watch.kill()                        # 서버를 거두기 전에(PID 재사용 방지)
            watch.wait()
            watch.stdin.close()
        if p is not None:
            p.kill()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                pass
        if watch is not None and os.name == "nt":
            import ctypes
            from ctypes import wintypes

            ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(watch))


SERVER = Server()
atexit.register(SERVER.stop)


# ---------------- 캐시 ----------------
def cache_key(cues, lang: str) -> str:
    raw = json.dumps([list(c) for c in cues], ensure_ascii=False) + f"|{lang}|{MODEL_SHA[:16]}|{PROMPT_VERSION}"
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def video_id(video) -> str:
    p = Path(video)
    st = p.stat()
    raw = f"{subtitles.nfc(p.resolve())}|{st.st_size}|{st.st_mtime_ns}"
    return hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest()[:32]


def _write_json(path: Path, data):
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


_INDEX_LOCK = threading.Lock()


def remember(video, key: str):
    """이 영상에서 번역한 것이 무엇인지(다시 열면 바로 보이게)"""
    with _INDEX_LOCK:
        f = trans_dir() / "index.json"
        d = _read_json(f)
        d.pop(video_id(video), None)
        d[video_id(video)] = key
        while len(d) > 500:
            del d[next(iter(d))]
        _write_json(f, d)


def recall(video) -> str | None:
    """remember 해 둔 캐시 키(그 캐시가 아직 있을 때만)"""
    try:
        key = _read_json(trans_dir() / "index.json").get(video_id(video))
    except OSError:
        return None
    return key if key and (trans_dir() / f"{key}.json").is_file() else None


def load_result(key: str) -> tuple[list, str, dict[int, str]]:
    d = _read_json(trans_dir() / f"{key}.json")
    try:
        cues = [(float(a), float(b), str(t)) for a, b, t in d["cues"]]
        return cues, str(d["lang"]), {int(k): str(v) for k, v in d["done"].items() if 0 <= int(k) < len(cues)}
    except (KeyError, TypeError, ValueError, AttributeError):
        return [], "", {}


def load_origin(key: str) -> str:
    """어느 자막을 번역한 것인가(외부 파일 경로 또는 "ff:트랙") — 원문을 함께 띄울 때 쓴다"""
    return str(_read_json(trans_dir() / f"{key}.json").get("origin") or "")


def save_result(key: str, cues, lang: str, done: dict, origin: str = ""):
    f = trans_dir() / f"{key}.json"
    _write_json(f, {"lang": lang, "origin": origin, "cues": cues, "done": {str(k): v for k, v in list(done.items())}})
    decoders.prune_cache(trans_dir(), 50 * 1024 * 1024, keep=f)


# ---------------- 작업 하나 ----------------
class Job:
    """자막 하나의 번역. run() 은 작업 스레드에서. GUI 는 position 을 적고 state·version·done 을 읽는다.
    state: read -> start -> run -> done | error | cancelled
    source: () -> [(시작, 끝, 글)]. source=None 이면 restore(캐시 키)만 보여 준다."""

    def __init__(self, video, source=None, tag: str = "", server: Server | None = None, restore: str | None = None):
        self.video, self.source, self.tag, self.restore = video, source, tag, restore
        self.server = server or SERVER
        self.cancel = threading.Event()
        self.position = 0.0
        self.cues: list = []
        self.done: dict[int, str] = {}
        self.lang = ""
        self.key = ""
        self.origin = ""                 # 번역한 자막(load_origin 참고)
        self.state = "read"
        self.error = ""
        self.version = 0                 # 새 줄이 생길 때마다
        self.thread: threading.Thread | None = None

    @property
    def active(self) -> bool:
        return self.state in ("read", "start", "run")

    def merged(self) -> list:
        """번역한 줄은 번역문, 아직이면 원문"""
        return [(a, b, self.done.get(i, t)) for i, (a, b, t) in enumerate(self.cues)]

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.cancel.set()
        if self.active:
            self.state = "cancelled"

    def _set(self, state: str):
        if self.cancel.is_set():
            raise Cancelled
        self.state = state

    def run(self):
        try:
            self._run()
        except Cancelled:
            self.state = "cancelled"
        except TransError as e:
            self.error, self.state = e.code, "cancelled" if self.cancel.is_set() else "error"
        except Exception as e:  # noqa: BLE001
            print(f"subtrans: {type(e).__name__}: {e}", file=sys.stderr)
            self.error, self.state = "server", "cancelled" if self.cancel.is_set() else "error"

    def _run(self):
        if self.restore:
            self.key = self.restore
            self.cues, self.lang, self.done = load_result(self.key)
            self.origin = load_origin(self.key)
            if not self.done:
                raise TransError("empty")
            self.version += 1
            self._set("done")
            return
        self.cues = list(self.source())
        if not self.cues:
            raise TransError("empty")
        self.lang = detect((c[2] for c in self.cues), self.tag)
        if self.lang not in LANGS:
            raise TransError("lang", self.lang)
        self.key = cache_key(self.cues, self.lang)
        done = load_result(self.key)[2]
        for i, c in enumerate(self.cues):
            if not any(translatable(x) for x in split_cue(c[2])):
                done.setdefault(i, c[2])
        self.done = done
        if done:
            self.version += 1
        if len(done) < len(self.cues):
            self._set("start")
            self.server.ensure(self.cancel)
            self._set("run")

        def ask(prompt, n):
            return self.server.ask(prompt, n, self.cancel)

        saved = False
        while batch := next_batch(self.cues, self.done, self.position):
            if self.cancel.is_set():
                raise Cancelled
            res = translate_batch(ask, self.cues, batch, self.lang, self.cancel)
            self.done = {**self.done, **res}       # 읽는 쪽(GUI)이 도는 중에 바뀌지 않게 새 것으로 바꿔 끼운다
            save_result(self.key, self.cues, self.lang, self.done, self.origin)
            if not saved:
                remember(self.video, self.key)
                saved = True
            self.version += 1
        if not saved:
            save_result(self.key, self.cues, self.lang, self.done, self.origin)
            remember(self.video, self.key)
        self._set("done")
