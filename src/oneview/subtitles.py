"""자막: 영상 옆 자막 찾기, 인코딩·SMI 처리, mpv 에 붙이기, 보기 설정(켜기·크기·위치·시간). Qt 의존 없음.

번역 같은 뒤 작업이 쓰는 창구: read_cues(파일) -> [(시작초, 끝초, 글)], write_srt(cues, 경로), Session.add(경로).
영상 안에 든 글자 자막: ffmpeg 실행 파일 없이 libmpv 만으로 꺼낼 수 있음을 확인했다(구현은 안 함) — 따로 만든 mpv(vo=null, ao=null, sid=N)에서
sub-seek 1 을 거듭하거나 빠른 배속으로 돌리며 sub-start·sub-end·sub-text 를 읽는다.
mpv 의 sub-auto 는 끈다(player.py): 같은 이름 찾기를 여기서 해야 언어 순서·NFD 이름·인코딩 변환·네트워크 폴더(GUI 안 기다림)를 맞출 수 있다.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

from . import decoders

SUB_EXTS = ("srt", "ass", "ssa", "vtt", "sub", "smi")
_FOLDERS = ("subs", "subtitles", "자막")
MAX_BYTES = 20 * 1024 * 1024        # 이보다 큰 「글자 자막」은 읽지 않고 그대로 mpv 에 준다(VobSub 등)
_LANG = {
    "ko": "ko kor korean kr kore 한글 한국어 한국", "en": "en eng english enus engb 영어", "ja": "ja jp jpn japanese 일본어 日本語",
    "zh": "zh chs cht chi zho cn tw hk sc tc hans hant gb big5 chinese 중국어 中文 简体 繁體",
}
_TAGS = {w: k for k, v in _LANG.items() for w in v.split()}
_EXTRA = frozenset("sdh forced cc default full sub subs".split())   # 언어는 아니지만 꼬리표로 인정
_SMI_CLASS = {"krcc": "ko", "kocc": "ko", "encc": "en", "egcc": "en", "jpcc": "ja", "jacc": "ja", "cncc": "zh", "zhcc": "zh"}


def nfc(s) -> str:
    return unicodedata.normalize("NFC", str(s))


def is_subtitle(path) -> bool:
    return Path(path).suffix.lower().lstrip(".") in (*SUB_EXTS, "idx")


# ---------------- 찾기 ----------------
def _tags(rest: str) -> str | None:
    """영상 이름 뒤에 남은 꼬리표(".ko", "_ko_forced" 등) -> 언어('' = 없음). 꼬리표가 아니면 None."""
    if not rest:
        return ""
    if rest[0] not in "._- ([":
        return None                                  # "show 1" 이 "show 10" 에 붙지 않게
    lang = ""
    for t in filter(None, re.split(r"[._\- ()\[\]]+", rest)):
        if t in _TAGS:
            lang = lang or _TAGS[t]
        elif t not in _EXTRA:
            return None
    return lang


def match_lang(video_stem: str, sub_stem: str) -> str | None:
    """이 자막이 이 영상 것이면 언어 코드('' = 꼬리표 없음), 아니면 None"""
    v, s = nfc(video_stem).casefold(), nfc(sub_stem).casefold()
    return _tags(s[len(v):]) if s.startswith(v) else None


def find_external(video: Path, app_lang: str = "") -> list[tuple[Path, str]]:
    """영상 폴더와 Subs·Subtitles·자막 폴더에서 [(자막 경로, 언어)]. 앱 언어 -> 꼬리표 없음 -> 나머지 순.
    폴더를 한 번씩 나열만 한다(파일 내용은 안 읽음)."""
    from .media import VIDEO_EXT

    video = Path(video)
    out: list[tuple[Path, str]] = []
    subdirs, videos = [], 0

    def scan(folder, top: bool, only_video: bool = False):
        nonlocal videos
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            return
        idx = {nfc(os.path.splitext(e.name)[0]).casefold() for e in entries if e.name.lower().endswith(".idx")}
        for e in entries:
            stem, ext = os.path.splitext(e.name)
            ext = ext.lower().lstrip(".")
            if top and ext in VIDEO_EXT and not e.name.startswith("."):
                videos += 1
            if top and nfc(e.name).casefold() in _FOLDERS:
                subdirs.append(e.path)
                continue
            if e.name.startswith(".") or ext not in (*SUB_EXTS, "idx"):
                continue
            if ext == "sub" and nfc(stem).casefold() in idx:
                continue                             # VobSub 는 .idx 로 연다
            lang = match_lang(video.stem, stem)
            if lang is None and only_video:          # 자막 폴더의 「Korean.srt」「2_English.srt」: 영상이 하나뿐일 때만
                t = re.sub(r"^\d+[._\- ]*", "", nfc(stem).casefold())
                lang = _tags("." + t) if t else None
                lang = lang or None
            if lang is not None:
                out.append((Path(e.path), lang))

    scan(video.parent, True)
    for d in sorted(subdirs):
        scan(d, False, videos <= 1)
    out.sort(key=lambda x: (0 if x[1] == app_lang and app_lang else 1 if not x[1] else 2,
                            x[0].parent != video.parent, nfc(x[0].name).casefold()))
    return out


# ---------------- 인코딩 ----------------
_KO = set("이다는고하가지기리에서나아한거그어자도있사로해니게대보인시수라을를의은요네야")
_ZH_S = set("的一是在不了有和人这我他个们中来上大为说国到你就么什没那会对过还吗样")
_ZH_T = set("的一是在不了有和人這我他個們中來上大為說國到你就麼什沒那會對過還嗎樣")


def _score(text: str, codec: str) -> float:
    """디코드 결과가 그 언어 글답게 보이는 정도: ASCII 아닌 글자 중 자주 쓰는 글자의 비율"""
    hi = [c for c in text if ord(c) > 127]
    if not hi:
        return 0.0
    if codec == "cp949":            # 짧은 글도 맞히게 한글 음절 자체에 점수(중국어를 잘못 풀면 한자가 섞여 나온다)
        good = sum(1.0 if c in _KO else 0.3 if "가" <= c <= "힣" else -0.5 if "一" <= c <= "鿿" else 0.0 for c in hi)
    elif codec == "cp932":
        good = sum("぀" <= c <= "ヿ" for c in hi)
    else:
        good = sum(c in (_ZH_S if codec == "gb18030" else _ZH_T) for c in hi)
    bad = sum(c == "�" or "" <= c <= "" or "｡" <= c <= "ﾟ" for c in hi)   # 깨짐·사용자 영역·반각 가나
    return (good - 3 * bad) / len(hi)


def decode(data: bytes, lang: str = "") -> tuple[str, str]:
    """바이트 -> (글, 인코딩). BOM -> UTF-8 -> (BOM 없는) UTF-16 -> 한·일·중 코드 페이지 중 가장 그럴듯한 것"""
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(enc, "replace"), enc
    head = data[:4096]
    if head.count(0) > len(head) // 8:
        enc = "utf-16-le" if head[1::2].count(0) > head[0::2].count(0) else "utf-16-be"
        return data.decode(enc, "replace"), enc
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError as e:
        if e.start >= len(data) - 3:
            return data.decode("utf-8", "replace"), "utf-8"
    if not lang and re.search(rb"(?i)class\s*=\s*[\"']?(krcc|kocc)", data[:100_000]):
        lang = "ko"                                    # SMI 의 언어 클래스
    hint = {"ko": "cp949", "ja": "cp932"}.get(lang, "")
    sample = data[:200_000]
    scores = {c: _score(sample.decode(c, "replace"), c) + (0.15 if c == hint else 0.0)
              for c in ("cp949", "cp932", "gb18030", "cp950")}
    best = max(scores, key=scores.get)
    if scores[best] <= 0.02:
        best = hint or "cp1252"                       # 서유럽 자막(é 등)
    return data.decode(best, "replace"), best


# ---------------- 읽기·쓰기 ----------------
_TIME = r"(?:(\d+):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})"
_ARROW = re.compile(_TIME + r"\s*-->\s*" + _TIME)


def _sec(h, m, s, f) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(f) / 10 ** len(f)


def _plain(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]*>|\{\\[^}]*\}", "", s)).replace("\xa0", " ").strip()


def _parse_srt(text: str) -> list:
    out = []
    for block in re.split(r"\n[ \t]*\n", text):
        lines = block.strip("\n").split("\n")
        for i, line in enumerate(lines):
            m = _ARROW.search(line)
            if m:
                body = _plain("\n".join(lines[i + 1:]))
                if body:
                    out.append((_sec(*m.groups()[:4]), _sec(*m.groups()[4:]), body))
                break
    return out


def _parse_ass(text: str) -> list:
    out = []
    for line in text.split("\n"):
        if line.startswith("Dialogue:"):
            f = line[9:].split(",", 9)
            if len(f) == 10:
                a, b = (re.match(_TIME, x.strip()) for x in f[1:3])
                body = _plain(f[9].replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " "))
                if a and b and body:
                    out.append((_sec(*a.groups()), _sec(*b.groups()), body))
    return sorted(out, key=lambda c: c[0])


def parse_smi(text: str) -> dict[str, list]:
    """SAMI -> {클래스(소문자, 없으면 ''): [(시작, 끝, 글)]}. 끝 = 같은 클래스의 다음 SYNC(빈 칸 &nbsp; 포함), 마지막은 +4초"""
    marks: dict[str, list] = {}
    text = re.sub(r"<!--.*?-->", "", re.split(r"(?i)</body>", text)[0], flags=re.S)
    parts = re.split(r"(?i)<sync\s+start\s*=\s*[\"']?(\d+)[^>]*>", text)
    for ms, body in zip(parts[1::2], parts[2::2]):
        ps = re.split(r"(?i)(<p\b[^>]*>)", body)
        chunks = [("", ps[0])] if ps[0].strip() else []
        for tag, chunk in zip(ps[1::2], ps[2::2]):
            m = re.search(r"(?i)class\s*=\s*[\"']?([\w-]+)", tag)
            chunks.append(((m.group(1).lower() if m else ""), chunk))
        for cls, chunk in chunks:
            line = re.sub(r"(?i)<br\s*/?>", "\x00", chunk.replace("\n", " "))
            line = "\n".join(x.strip() for x in _plain(line).split("\x00") if x.strip())
            marks.setdefault(cls, []).append((int(ms) / 1000.0, line))
    out = {}
    for cls, ms in marks.items():
        ms.sort(key=lambda x: x[0])
        cues = [(t, ms[i + 1][0] if i + 1 < len(ms) else t + 4.0, s) for i, (t, s) in enumerate(ms) if s]
        if cues:
            out[cls] = cues
    return out


def _parse_microdvd(text: str, fps: float = 23.976) -> list:
    out = []
    for m in re.finditer(r"(?m)^\{(\d+)\}\{(\d+)\}(.*)$", text):
        a, b, body = int(m[1]), int(m[2]), m[3]
        if a == b == 1:
            try:
                fps = float(body.replace(",", "."))
                continue
            except ValueError:
                pass
        body = _plain(re.sub(r"\{[a-zA-Z]:[^}]*\}", "", body).replace("|", "\n"))
        if body:
            out.append((a / fps, b / fps, body))
    return out


def _read(path: Path, lang: str = "") -> tuple[str, str]:
    text, enc = decode(Path(path).read_bytes(), lang)
    return text.replace("\r\n", "\n").replace("\r", "\n"), enc


def read_cues(path, lang: str = "") -> list[tuple[float, float, str]]:
    """자막 파일 -> [(시작초, 끝초, 글)] (꾸밈 태그 제거, 줄바꿈은 \\n). 글자 자막이 아니거나 깨졌으면 [].
    lang: SMI 에 여러 언어가 있으면 그 언어 것."""
    try:
        if Path(path).stat().st_size > MAX_BYTES:
            return []
        text, _ = _read(path, lang)
        ext = Path(path).suffix.lower()
        if ext == ".smi":
            by = parse_smi(text)
            for cls, cues in by.items():
                if _SMI_CLASS.get(cls) == lang:
                    return cues
            return next(iter(by.values()), [])
        if ext in (".ass", ".ssa"):
            return _parse_ass(text)
        return _parse_srt(text) or _parse_microdvd(text)
    except (OSError, ValueError, OverflowError, ZeroDivisionError):
        return []


def _stamp(t: float) -> str:
    ms = max(0, round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(cues, path) -> Path:
    p = Path(path)
    p.write_text("".join(f"{i}\n{_stamp(a)} --> {_stamp(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(cues, 1)), encoding="utf-8")
    return p


# ---------------- mpv 에 줄 파일로 ----------------
def cache_dir() -> Path:
    d = os.environ.get("ONEVIEW_CACHE_DIR")
    return (Path(d) if d else decoders.cache_dir()) / "subs"


def _cached(src: Path, tag: str) -> Path:
    d = cache_dir()
    d.mkdir(parents=True, exist_ok=True)
    st = src.stat()
    key = hashlib.sha256(f"{src}|{st.st_mtime_ns}|{st.st_size}|{tag}".encode("utf-8", "surrogateescape")).hexdigest()[:24]
    return d / key


def prepare(path, lang: str = "", app_lang: str = "") -> list[tuple[str, str, str]]:
    """원본은 고치지 않고 mpv 가 바로 읽을 [(경로, 제목, 언어)]. UTF-8 글 자막·이진 자막은 원본 그대로,
    다른 인코딩은 UTF-8 사본, SMI 는 언어(클래스)별 SRT 로 캐시에 둔다. SMI 에 여러 언어면 앱 언어 것을 앞에."""
    src = Path(path)
    ext = src.suffix.lower()
    title = nfc(src.name)
    asis = [(str(src), title, lang)]
    try:
        if ext == ".idx" or src.stat().st_size > MAX_BYTES:
            return asis
        data = src.read_bytes()
        if data[:4] == b"\x00\x00\x01\xba":            # VobSub 본체만 고른 경우
            return asis
        text, enc = decode(data, lang)
        if ext == ".smi":
            by = parse_smi(text.replace("\r\n", "\n").replace("\r", "\n"))
            out = []
            for cls, cues in by.items():
                lg = _SMI_CLASS.get(cls) or lang
                f = write_srt(cues, _cached(src, "smi" + cls).with_suffix(".srt"))
                out.append((str(f), title if len(by) == 1 else f"{title} [{cls.upper()}]", lg))
            out.sort(key=lambda x: x[2] != app_lang)
            if out:
                decoders.prune_cache(cache_dir(), 50 * 1024 * 1024, keep=out[0][0])
                return out
            return asis
        if enc == "utf-8":
            return asis
        f = _cached(src, enc).with_suffix(ext)
        f.write_text(text, encoding="utf-8")
        decoders.prune_cache(cache_dir(), 50 * 1024 * 1024, keep=f)
        return [(str(f), title, lang)]
    except Exception:  # noqa: BLE001  (깨진 자막·읽기 실패: mpv 에 맡긴다)
        return asis


# ---------------- 보기 설정(모든 창·칸 공용) ----------------
SYSTEM_FONT = "Malgun Gothic" if os.name == "nt" else "Apple SD Gothic Neo"
# pos: 주 자막 아랫줄 높이(100 = 맨 아래), sec_pos: 보조 자막 윗줄(0 = 맨 위). 색은 #AARRGGBB(mpv 표기)
DEFAULTS = {"on": True, "scale": 1.0, "pos": 100, "sec_pos": 3, "font": "", "size": 42, "color": "#FFFFFFFF",
            "outline": 2.6, "outline_color": "#FF000000", "shadow": False, "shadow_color": "#FF000000", "ass_force": False}
RANGES = {"scale": (0.5, 3.0), "pos": (10, 100), "sec_pos": (0, 40), "size": (20, 90), "outline": (0.0, 8.0)}
STYLE_KEYS = tuple(k for k in DEFAULTS if k != "on")
PREFS = dict(DEFAULTS, lang="")
DELAYS: dict[str, float] = {}        # 영상 경로(NFC) -> 시간 맞추기(초)
MAX_DELAYS = 500


def delay_for(video, second: bool = False) -> float:
    return DELAYS.get(nfc(video) + ("\n2" if second else ""), 0.0)


def set_delay(video, sec: float, second: bool = False) -> float:
    sec = round(max(-600.0, min(600.0, sec)), 2)
    k = nfc(video) + ("\n2" if second else "")
    DELAYS.pop(k, None)
    if sec:
        DELAYS[k] = sec
        while len(DELAYS) > MAX_DELAYS:
            del DELAYS[next(iter(DELAYS))]
    return sec


def _valid(key: str, v):
    """저장된 값(글일 수 있음) -> 기본값과 같은 형. 못 읽으면 기본값, 숫자는 범위 안으로."""
    d = DEFAULTS[key]
    if isinstance(d, bool):
        return str(v).lower() in ("true", "1")
    if key in RANGES:
        try:
            lo, hi = RANGES[key]
            return type(d)(max(lo, min(hi, float(v))))
        except (TypeError, ValueError):
            return d
    if key.endswith("color"):
        return str(v) if re.fullmatch(r"#[0-9a-fA-F]{8}", str(v)) else d
    return str(v)


def load_prefs(cfg) -> None:
    for k, d in DEFAULTS.items():
        PREFS[k] = _valid(k, cfg.value("sub_" + k, d))
    DELAYS.clear()
    try:
        DELAYS.update({str(k): float(v) for k, v in json.loads(str(cfg.value("sub_delays", "") or "{}")).items()})
    except (ValueError, TypeError, AttributeError):
        pass


def save_prefs(cfg) -> None:
    for k in DEFAULTS:
        cfg.setValue("sub_" + k, PREFS[k])
    cfg.setValue("sub_delays", json.dumps(DELAYS, ensure_ascii=False))


def view_props(second: bool = False) -> dict:
    """지금 설정의 mpv 속성(이름 -> 값). 글꼴·색·외곽선·그림자는 ASS 자막에는 「원래 꾸밈 무시」일 때만 먹는다.
    second: 보조 자막을 같이 보이는 중 — 주 자막을 너무 올려도 위의 보조 자막(두 줄)과 안 겹치게 아래로 잡는다."""
    pos = PREFS["pos"]
    if second:
        block = 2 * 1.3 * PREFS["size"] * PREFS["scale"] / 720 * 100      # 두 줄 높이(화면 %)
        pos = max(pos, min(100, round(PREFS["sec_pos"] + 2 * block)))
    on = "yes" if PREFS["on"] else "no"
    return {"sub-visibility": on, "secondary-sub-visibility": on, "sub-scale": PREFS["scale"], "sub-pos": pos,
            "secondary-sub-pos": PREFS["sec_pos"], "sub-font": PREFS["font"] or SYSTEM_FONT, "sub-font-size": PREFS["size"],
            "sub-color": PREFS["color"], "sub-border-size": PREFS["outline"], "sub-border-color": PREFS["outline_color"],
            "sub-shadow-offset": 3 if PREFS["shadow"] else 0, "sub-back-color": PREFS["shadow_color"],
            "sub-ass-override": "force" if PREFS["ass_force"] else "scale"}


def mpv_options() -> dict:
    """Player 를 만들 때의 mpv 옵션(기본: 흰 글자 + 검은 테두리, 화면 아래, ASS 는 원래 꾸밈 유지)"""
    opts = {k.replace("-", "_"): v for k, v in view_props().items()}
    return dict(opts, sub_auto="no", sub_margin_y=30, slang=PREFS["lang"])


# ---------------- 재생기에 붙이기 ----------------
class Session:
    """Player 하나의 자막 붙이기. 폴더 나열·읽기·변환은 작업 스레드에서 하고(네트워크 폴더에서도 열기가 안 막힘),
    영상이 열린 것이 확인되면 sub-add(async) 한다. 작업 스레드는 mpv 를 동기로 부르지 않는다."""

    WAIT = 60.0

    def __init__(self, player):
        self.p = player
        self.video: Path | None = None
        self._gen = 0
        self._lock = threading.Lock()
        self._added: dict[str, str] = {}      # 원본 자막 경로 -> mpv 에 준 첫 경로
        self._order = threading.Lock()        # sub-add·고르기를 한 작업씩(늦게 끝난 자동 고르기가 손으로 고른 것을 덮지 않게)
        self._asked = False                   # 이 파일에서 손으로 붙이기·고르기를 요청했다 → 자동은 고르지 않는다
        self.busy = 0                          # 도는 중인 작업 수(점검용)

    def open(self, video: Path | None):
        """새 파일(video = 영상 경로, 영상이 아니면 None)"""
        with self._lock:
            self._gen += 1
            self.video = video
            self._added = {}
            self._order = threading.Lock()    # 옛 파일의 작업이 새 파일을 붙잡지 않게
            self._asked = False
        if video is not None:
            self._run(self._auto, self._gen, video)

    def close(self):
        self.open(None)

    def add(self, path):
        """고르거나 끌어다 놓은 자막: 붙이고 바로 고른다"""
        if self.video is not None:
            with self._lock:
                self._asked = True
            self._run(self._manual, self._gen, Path(path))

    def _run(self, fn, *args):
        with self._lock:
            self.busy += 1

        def body():
            try:
                fn(*args)
            finally:
                with self._lock:
                    self.busy -= 1

        threading.Thread(target=body, daemon=True).start()

    def pair(self, primary, secondary):
        """주·보조 자막 트랙을 함께 정한다. 각각 트랙 번호(int) 또는 자막 파일 경로(붙여서 고른다), None = 끔."""
        if self.video is not None:
            with self._lock:
                self._asked = True
            self._run(self._pair, self._gen, primary, secondary)

    def _track_id(self, gen: int, want):
        """트랙 번호는 그대로, 파일이면 붙이고(이미 붙었으면 그대로) 그 트랙 번호. 실패 None."""
        if want is None or isinstance(want, int):
            return want
        src, key = Path(want), nfc(want)
        if key not in self._added:
            f, title, lang = prepare(src, "", PREFS["lang"])[0]
            with self._lock:
                if gen != self._gen:
                    return None
                self._added[key] = f
                done = self.p._mpv.command_async("sub-add", f, "auto", title, lang)
            try:
                done.result(10)
            except Exception:  # noqa: BLE001
                return None
        end = time.monotonic() + 5.0
        while time.monotonic() < end and gen == self._gen:
            for t in self.p.m._c.get("track-list") or []:
                if t.get("external-filename") == self._added.get(key):
                    return t.get("id")
            time.sleep(0.02)
        return None

    def _pair(self, gen: int, primary, secondary):
        if not self._wait_ready(gen):
            return
        with self._order:
            a, b = self._track_id(gen, primary), self._track_id(gen, secondary)
            with self._lock:
                if gen == self._gen:
                    self.p.select_pair(a, b)

    def _wait_ready(self, gen: int) -> bool:
        end = time.monotonic() + self.WAIT
        while time.monotonic() < end and gen == self._gen and not self.p.failed:
            if self._ready():
                return True
            time.sleep(0.02)
        return False

    def _auto(self, gen: int, video: Path):
        app = PREFS["lang"]
        items = []
        for f, lang in find_external(video, app):
            if gen != self._gen:
                return
            got = prepare(f, lang, app)
            items += [(f, i, x) for i, x in enumerate(got)]
        if items:
            self._attach(gen, items, auto=True)

    def _manual(self, gen: int, path: Path):
        app = PREFS["lang"]
        stem = re.split(r"[._\- ]", path.stem.casefold())[-1]
        items = [(path, i, x) for i, x in enumerate(prepare(path, _TAGS.get(stem, ""), app))]
        self._attach(gen, items)

    def _ready(self) -> bool:
        c = self.p.m._c
        path, video = c.get("path"), self.video
        return (path is not None and video is not None and os.path.abspath(path) == os.path.abspath(video)
                and c.get("time-pos") is not None and c.get("track-list") is not None)

    def _attach(self, gen: int, items, auto=False):
        if not self._wait_ready(gen):
            return
        with self._order:
            seen: set[str] = set()
            for n, (src, _i, (f, title, lang)) in enumerate(items):
                key = nfc(src)
                if key in self._added and key not in seen:
                    if n == 0 and not (auto and self._asked):   # 이미 붙은 파일을 다시 고르면 그 트랙을 켠다
                        tid = self._track_id(gen, src)          # 트랙 목록에 나타날 때까지 기다린다
                        with self._lock:
                            if gen == self._gen and tid is not None:
                                self.p.m["sid"] = tid
                    continue
                with self._lock:                    # open()/close() 와 겹치지 않게: 옛 파일의 자막이 새 파일에 붙지 않는다
                    if gen != self._gen:
                        return
                    if key not in seen:
                        seen.add(key)
                        self._added[key] = f
                    select = n == 0 and not (auto and self._asked)
                    done = self.p._mpv.command_async("sub-add", f, "select" if select else "auto", title, lang)
                try:
                    done.result(10)                 # 트랙 번호가 이 순서대로 붙게 하나씩(mpv 는 async sub-add 를 따로따로 돌린다)
                except Exception:  # noqa: BLE001  (못 읽는 자막)
                    pass
