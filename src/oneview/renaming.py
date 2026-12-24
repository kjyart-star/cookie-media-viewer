"""일괄 이름 바꾸기의 규칙·검사·실행. Qt 의존 없음(단위 시험이 직접 검증한다).

안전 규칙: 덮어쓰지 않는다 / 모두 임시 이름을 거쳐 2단계로 바꾼다 / 중간에 실패하면 이미 바꾼 것을 되돌린다.
"""
from __future__ import annotations

import ctypes
import errno
import os
import re
import secrets
import stat
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .media import _SEQ_RE

NUMBER, RENUMBER, REPLACE = "number", "renumber", "replace"
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)}
NAME_MAX = 255


@dataclass
class Rule:
    mode: str = NUMBER
    base: str = ""          # 새 이름 + 번호
    sep: str = "_"
    start: int = 1          # 새 이름 + 번호 / 번호 다시 매기기
    digits: int = 4
    step: int = 1
    find: str = ""          # 찾아 바꾸기 / 앞뒤에 붙이기
    repl: str = ""
    case: bool = False
    prefix: str = ""
    suffix: str = ""
    ext_case: str = "keep"  # keep lower upper


@dataclass
class Row:
    src: Path
    new: str                 # 새 파일 이름(바뀌지 않으면 src.name 그대로)
    error: str | None = None  # no_number invalid reserved trail hidden long dup exists missing

    @property
    def changed(self) -> bool:
        return self.new != self.src.name

    @property
    def dst(self) -> Path:
        return self.src.with_name(self.new)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def name_key(name: str) -> str:
    """같은 파일로 볼 이름의 키: 맥·윈도우는 대소문자를, 맥은 NFC/NFD 도 가리지 않는다"""
    return nfc(nfc(name).casefold())


def has_bad_chars(name: str, windows: bool) -> bool:
    """경로 구분자 등 어느 화면에서도 못 쓰는 글자(한 개 이름 바꾸기 fileops.name_error 와 같이 쓴다)"""
    return any(c in name for c in "/\\\0") or (windows and any(c in name for c in ':*?"<>|'))


def syntax_error(name: str, windows: bool) -> str | None:
    if not name.strip() or name in (".", "..") or has_bad_chars(name, windows):
        return "invalid"
    if name.startswith("."):
        return "hidden"
    if windows:
        if any(ord(c) < 32 for c in name):
            return "invalid"
        if name.endswith((" ", ".")):
            return "trail"
        if name.split(".")[0].rstrip().upper() in _RESERVED:
            return "reserved"
    size = len(name.encode("utf-16-le", "surrogatepass")) // 2 if windows else len(os.fsencode(name))
    return "long" if size > NAME_MAX else None


# ---------- 새 이름 만들기 ----------
def _ext(ext: str, how: str) -> str:
    return ext.lower() if how == "lower" else ext.upper() if how == "upper" else ext


def new_names(files: list[Path], rule: Rule) -> list[tuple[str, str | None]]:
    """files 순서대로 (새 이름, 오류). 새 이름이 지금 이름과 NFC 로 같으면 지금 이름 그대로 돌려준다."""
    out: list[tuple[str, str | None]] = [(p.name, None) for p in files]

    def put(i: int, stem: str):
        name = stem + _ext(files[i].suffix, rule.ext_case)
        if nfc(name) != nfc(files[i].name):
            out[i] = (name, None)

    if rule.mode == NUMBER:
        base = nfc(rule.base)
        head = base + rule.sep if base else ""
        for i in range(len(files)):
            put(i, f"{head}{rule.start + i * rule.step:0{rule.digits}d}")
    elif rule.mode == RENUMBER:
        groups: dict[tuple, list] = {}   # 시퀀스(폴더·앞 이름·확장자)마다 시작 번호부터 다시
        for i, p in enumerate(files):
            m = _SEQ_RE.match(p.stem)
            if not m:
                out[i] = (p.name, "no_number")
                continue
            groups.setdefault((p.parent, m["prefix"], m["sep"], p.suffix.lower()), []).append((int(m["num"]), i, m))
        for lst in groups.values():
            for n, (_num, i, m) in enumerate(sorted(lst, key=lambda t: t[:2])):
                put(i, f"{m['prefix']}{m['sep']}{rule.start + n * rule.step:0{rule.digits}d}")
    else:
        find, repl = nfc(rule.find), nfc(rule.repl)
        pat = re.compile(re.escape(find), 0 if rule.case else re.IGNORECASE) if find else None
        for i, p in enumerate(files):
            stem = nfc(p.stem)
            if pat:
                stem = pat.sub(lambda _m: repl, stem)
            put(i, nfc(rule.prefix) + stem + nfc(rule.suffix))
    return out


# ---------- 검사 ----------
def listing(files) -> dict[Path, list[str]]:
    """대상이 든 폴더들의 지금 파일 이름(읽을 수 없는 폴더는 빈 목록 → 대상이 missing 으로 잡힌다)"""
    out: dict[Path, list[str]] = {}
    for folder in {Path(p).parent for p in files}:
        try:
            out[folder] = os.listdir(folder)
        except OSError:
            out[folder] = []
    return out


def is_target(path: Path) -> bool:
    """이름을 바꿔도 되는 것: 숨김이 아닌 일반 파일(폴더·심볼릭 링크 제외)"""
    if path.name.startswith("."):
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    hidden = getattr(st, "st_flags", 0) & getattr(stat, "UF_HIDDEN", 0) or getattr(st, "st_file_attributes", 0) & 2
    return stat.S_ISREG(st.st_mode) and not hidden


def check(rows: list[Row], names: dict[Path, list[str]], windows: bool) -> list[Row]:
    """rows 의 error 를 채운다: 이름 문법, 원본 없음, 새 이름끼리 중복, 대상이 아닌 기존 파일과 충돌."""
    have = {f: {name_key(n) for n in lst} for f, lst in names.items()}
    mine = Counter((r.src.parent, name_key(r.src.name)) for r in rows)
    want = Counter((r.src.parent, name_key(r.new)) for r in rows)
    for r in rows:
        folder, key = r.src.parent, name_key(r.new)
        if r.error:
            continue
        if name_key(r.src.name) not in have.get(folder, ()):
            r.error = "missing"
        elif r.changed and (e := syntax_error(r.new, windows)):
            r.error = e
        elif want[(folder, key)] > 1:
            r.error = "dup"
        elif r.changed and key in have.get(folder, ()) and not mine[(folder, key)]:
            r.error = "exists"
    return rows


def plan(files: list[Path], rule: Rule, names: dict[Path, list[str]] | None = None, windows: bool | None = None) -> list[Row]:
    files = [Path(p) for p in files]
    rows = [Row(p, n, e) for p, (n, e) in zip(files, new_names(files, rule))]
    return check(rows, listing(files) if names is None else names, os.name == "nt" if windows is None else windows)


def check_pairs(pairs: list[tuple[Path, Path]], windows: bool | None = None) -> list[Row]:
    """(지금 경로, 바꿀 경로) 목록의 검사(실행 직전·되돌리기). 지금 디스크를 다시 읽는다."""
    rows = [Row(Path(a), Path(b).name, None if is_target(Path(a)) else "missing") for a, b in pairs]
    return check(rows, listing(r.src for r in rows), os.name == "nt" if windows is None else windows)


# ---------- 실행 ----------
def exclusive_rename(src: Path, dst: Path):
    """dst 가 있으면 절대 덮어쓰지 않고 FileExistsError. (맥·리눅스의 os.rename 은 조용히 덮어쓴다)"""
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, "exists", str(dst))
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renamex_np(os.fsencode(src), os.fsencode(dst), 0x4) == 0:   # RENAME_EXCL: 확인과 바꾸기가 한 번에
            return
        err = ctypes.get_errno()
        if err not in (errno.ENOTSUP, errno.EINVAL):   # 지원하지 않는 볼륨만 아래 os.rename 으로
            raise OSError(err, os.strerror(err), str(src))
    os.rename(src, dst)


@dataclass
class Result:
    done: list[tuple[Path, Path]]     # 성공한 (옛 경로, 새 경로). 실패하면 빈 목록
    failed: Path | None = None        # 처음 실패한 파일
    reason: str = ""
    stuck: list[tuple[Path, Path]] | None = None   # 원래대로 못 돌린 것: (지금 경로, 원래 경로)

    @property
    def ok(self) -> bool:
        return self.failed is None


def execute(pairs: list[tuple[Path, Path]], move=exclusive_rename) -> Result:
    """2단계(원래 → 임시 → 새 이름)로 바꾼다. 하나라도 실패하면 거꾸로 되돌린다."""
    pairs = [(Path(a), Path(b)) for a, b in pairs if str(a) != str(b)]   # 글자로 비교: 윈도우의 Path 는 대소문자만 다르면 같다고 본다
    token = secrets.token_hex(3)
    tmps = [a.with_name(f"{a.stem[:50]}~tmp{token}-{i}{a.suffix[:16]}") for i, (a, _b) in enumerate(pairs)]
    where = [a for a, _b in pairs]      # 각 파일이 지금 있는 곳
    log: list[tuple[int, Path, Path]] = []
    steps = [(i, a, t) for i, ((a, _b), t) in enumerate(zip(pairs, tmps))] + \
            [(i, t, b) for i, ((_a, b), t) in enumerate(zip(pairs, tmps))]
    i = 0
    try:
        for i, a, b in steps:
            move(a, b)
            log.append((i, a, b))
            where[i] = b
    except BaseException as e:   # 중단(KeyboardInterrupt)이어도 먼저 되돌린다
        for j, a, b in reversed(log):
            if where[j] != b:
                continue
            try:
                move(b, a)
                where[j] = a
            except OSError:
                pass
        if not isinstance(e, Exception):
            raise
        stuck = [(w, a) for w, (a, _b) in zip(where, pairs) if w != a]
        return Result([], pairs[i][0], str(e), stuck)
    return Result(pairs)
