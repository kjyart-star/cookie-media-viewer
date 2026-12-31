"""파일·폴더 옮기기/복사의 규칙과 실행. Qt 의존 없음(단위 시험이 직접 검증한다).

안전 규칙: 덮어쓰지 않는다 / 복사는 숨김 임시 이름에 쓰고 확인한 뒤 이름을 확정한다 /
다른 볼륨으로의 이동은 복사가 확인된 뒤에만, 복사한 것(그 사이 바뀌지 않은 것)만 지운다 /
한 묶음(시퀀스·폴더)은 전부 되거나 전부 원래대로.
"""
from __future__ import annotations

import ctypes
import errno
import os
import secrets
import shutil
import stat
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .media import _SEQ_RE
from .renaming import exclusive_rename, name_key

AUTO, COPY, MOVE = "auto", "copy", "move"
KEEP, SKIP, CANCEL = "keep", "skip", "cancel"
TEMP_PREFIX = ".cmvcopy-"
CHUNK = 1 << 20
_LOCKED = 0x2 | 0x4 | 0x00020000 | 0x00040000     # 맥 st_flags: 잠금·덧붙이기 전용(사용자·시스템)


class Cancelled(Exception):
    pass


class SourceChanged(OSError):
    pass


@dataclass
class Unit:
    """끌어 온 것 하나: 파일·폴더 하나, 또는 시퀀스의 모든 장(같은 폴더)"""
    files: list[Path]
    dest: Path
    copy: bool = False                  # True = 원본을 남긴다
    targets: list[str] = field(default_factory=list)   # 대상 폴더에서의 새 이름(files 와 같은 순서)

    @property
    def name(self) -> str:
        return self.files[0].name

    @property
    def pairs(self) -> list[tuple[Path, Path]]:
        return [(f, self.dest / n) for f, n in zip(self.files, self.targets or [f.name for f in self.files])]


@dataclass
class Done:
    copy: bool
    pairs: list[tuple[Path, Path]]      # (원래 경로, 새 경로)
    ids: list[tuple[int, int]]          # 새 경로의 (st_dev, st_ino): 되돌리기 때 같은 것인지 확인


@dataclass
class Report:
    done: list[Done] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)   # (이름, 사유)
    kept: list[tuple[str, str]] = field(default_factory=list)     # 복사는 됐고 원본이 남은 것
    cancelled: bool = False


class Progress:
    def __init__(self):
        self.cancel = threading.Event()
        self.units = self.units_done = 0
        self.bytes = self.bytes_done = 0

    def check(self):
        if self.cancel.is_set():
            raise Cancelled


def reason(e: OSError) -> str:
    """실패 사유 코드(화면 문구는 mv.err.<코드>)"""
    if isinstance(e, SourceChanged):
        return "changed"
    if getattr(e, "winerror", None) in (32, 33) or e.errno == errno.EBUSY:
        return "busy"
    table = {"perm": ("EACCES", "EPERM"), "readonly": ("EROFS",), "full": ("ENOSPC", "EDQUOT"), "gone": ("ENOENT",),
             "exists": ("EEXIST", "ENOTEMPTY"), "name": ("ENAMETOOLONG", "EINVAL", "EILSEQ"),
             "net": ("EIO", "ENXIO", "ENODEV", "ENOTCONN", "ETIMEDOUT", "ESTALE", "EHOSTDOWN", "EHOSTUNREACH",
                     "ENETDOWN", "ENETUNREACH", "ECONNRESET", "ECONNABORTED")}
    for code, names in table.items():
        if e.errno in [getattr(errno, n, None) for n in names]:
            return code
    return "fail"


# ---------------- 무엇을 어디로 ----------------
def same(a, b) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def allowed(src: Path, dest: Path) -> bool:
    """src 를 dest 폴더에 넣을 수 있나: 이미 그 폴더에 있거나 자기 자신·하위 폴더면 안 된다"""
    if not os.path.isdir(dest) or same(src.parent, dest) or same(src, dest):
        return False
    if os.path.isdir(src) and not os.path.islink(src):
        real = Path(os.path.realpath(dest))
        if any(same(p, src) for p in (real, *real.parents)):
            return False
    return True


def _device(path) -> int | None:
    try:
        return os.lstat(path).st_dev
    except OSError:
        return None


def wants_copy(src: Path, dest: Path, mode: str) -> bool:
    """파인더 규칙: 따로 정하지 않으면 같은 볼륨은 이동, 다른 볼륨은 복사. 볼륨 뿌리는 언제나 복사(지우지 않는다)"""
    if mode == COPY or os.path.ismount(src):
        return True
    if mode == MOVE:
        return False
    a, b = _device(src), _device(os.path.realpath(dest))     # 링크 폴더는 그것이 가리키는 디스크로
    return a is not None and b is not None and a != b


def build(groups: list[list[Path]], dest: Path, mode: str = AUTO) -> list[Unit]:
    """끌어 온 묶음들 -> 실행할 Unit. 넣을 수 없는 것은 조용히 뺀다(없어진 원본은 남겨 실패로 알린다)."""
    dest = Path(dest)
    groups = [[Path(p) for p in g] for g in groups if g]
    dirs = [g[0] for g in groups if len(g) == 1 and os.path.isdir(g[0]) and not os.path.islink(g[0])]
    out, seen = [], set()
    for g in groups:
        g = [p for p in g if str(p) not in seen]
        seen.update(str(p) for p in g)
        if not g or any(d in g[0].parents for d in dirs):      # 함께 끌어 온 폴더 안의 것은 폴더를 따라간다
            continue
        if not allowed(g[0], dest):
            continue
        out.append(Unit(g, dest, wants_copy(g[0], dest, mode)))
    return out


def _numbered(u: Unit, n: int) -> list[str]:
    """「둘 다 유지」 이름. 파일 하나는 「이름 2.ext」, 시퀀스는 묶음이 그대로 남게 앞 이름에 번호를 넣는다"""
    out = []
    for f in u.files:
        stem, ext = (f.name, "") if os.path.isdir(f) else os.path.splitext(f.name)
        m = _SEQ_RE.match(stem) if len(u.files) > 1 else None
        if m:
            head = f"{m['prefix']} {n}" if m["prefix"] else str(n)
            out.append(f"{head}{m['sep'] or '_'}{m['num']}{ext}")
        else:
            out.append(f"{stem} {n}{ext}")
    return out


def resolve(units: list[Unit], ask) -> list[Unit] | None:
    """같은 이름(대소문자·NFC/NFD 무시)이 있으면 ask(unit, 남은 겹침 수) -> (KEEP|SKIP|CANCEL, 모두 적용).
    새 이름(targets)을 채운 목록을 돌려준다. 취소면 None. 대상 폴더를 읽지 못하면 OSError."""
    if not units:
        return []
    have = {name_key(n) for n in os.listdir(units[0].dest)}
    keys = [{name_key(f.name) for f in u.files} for u in units]
    every: str | None = None
    taken, out = set(have), []
    for i, u in enumerate(units):
        names = [f.name for f in u.files]
        if keys[i] & taken:
            choice = every
            if choice is None:
                rest = sum(1 for k in keys[i + 1:] if k & have)
                choice, apply_all = ask(u, rest)
                if apply_all:
                    every = choice
            if choice == CANCEL:
                return None
            if choice == SKIP:
                continue
            n = 2
            while True:
                names = _numbered(u, n)
                if not {name_key(x) for x in names} & taken:
                    break
                n += 1
        u.targets = names
        taken |= {name_key(x) for x in names}
        out.append(u)
    return out


# ---------------- 복사 ----------------
def scan(root: Path, check=lambda: None) -> list[tuple[str, str, int, int]]:
    """(상대 경로, f|d|l, 크기, mtime_ns). 폴더는 안의 것 뒤에 온다. 특수 파일·정션은 OSError"""
    out: list[tuple[str, str, int, int]] = []

    def walk(path: str, rel: str):
        check()                     # 큰 폴더를 읽는 중에도 취소가 듣게
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            out.append((rel, "l", 0, 0))
        elif stat.S_ISDIR(st.st_mode):
            if getattr(os.path, "isjunction", lambda _p: False)(path):
                raise OSError(errno.EINVAL, "junction", path)
            with os.scandir(path) as it:
                names = sorted(e.name for e in it)
            for n in names:
                walk(os.path.join(path, n), os.path.join(rel, n) if rel else n)
            out.append((rel, "d", 0, 0))
        elif stat.S_ISREG(st.st_mode):
            out.append((rel, "f", st.st_size, st.st_mtime_ns))
        else:
            raise OSError(errno.EINVAL, "special file", path)

    walk(str(root), "")
    return out


def _at(root: Path, rel: str) -> str:
    return os.path.join(str(root), rel) if rel else str(root)


def _removable(root: Path, items) -> bool:
    """이동 전에: 원본을 지울 수 있나(부모·하위 폴더 쓰기 권한, 잠긴 파일 없음)"""
    if not os.access(root.parent, os.W_OK):
        return False
    for rel, kind, _s, _m in items:
        p = _at(root, rel)
        if getattr(os.lstat(p), "st_flags", 0) & _LOCKED or (kind == "d" and not os.access(p, os.W_OK)):
            return False
    return True


def _copy_meta(src: str, dst: str):
    """수정 시각·권한·숨김 표시·맥 확장 속성. 대상 볼륨이 지원하지 않으면 되는 것만 옮긴다"""
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        flags = 2 | 4      # COPYFILE_STAT | XATTR. ACL 은 옮기지 않는다: 홈 폴더의 「삭제 금지」가 임시 이름 바꾸기를 막는다
        if os.path.islink(src):
            flags |= (1 << 18) | (1 << 19)          # 링크 자체(NOFOLLOW)
        if libc.copyfile(os.fsencode(src), os.fsencode(dst), None, flags) == 0:
            return
        err = ctypes.get_errno()
        if err in (errno.ENOSPC, errno.EDQUOT, errno.EIO):
            raise OSError(err, os.strerror(err), dst)
    try:
        shutil.copystat(src, dst, follow_symlinks=False)
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32":
        attrs = getattr(os.lstat(src), "st_file_attributes", 0) & 0x27   # 읽기 전용·숨김·시스템·보관
        if attrs:
            ctypes.windll.kernel32.SetFileAttributesW(dst, attrs)


def _copy_file(src: str, dst: str, prog: Progress, created):
    before = os.stat(src)
    with open(src, "rb") as fi, open(dst, "xb") as fo:
        created()
        while True:
            prog.check()
            buf = fi.read(CHUNK)
            if not buf:
                break
            fo.write(buf)
            prog.bytes_done += len(buf)
        fo.flush()
        os.fsync(fo.fileno())
    after = os.stat(src)
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        raise SourceChanged(errno.EAGAIN, "source changed", src)
    if os.stat(dst).st_size != before.st_size:
        raise OSError(errno.EIO, "size mismatch", dst)


def _copy_tree(src: Path, tmp: Path, items, prog: Progress, temps: list):
    created = lambda: temps.append(tmp) if tmp not in temps else None  # noqa: E731
    for rel, kind, _s, _m in sorted(items, key=lambda t: (t[0].count(os.sep) + bool(t[0]), t[1] != "d")):   # 위 폴더부터
        prog.check()
        s, d = _at(src, rel), _at(tmp, rel)
        if kind == "d":
            os.mkdir(d)
            created()
        elif kind == "l":
            os.symlink(os.readlink(s), d, target_is_directory=os.path.isdir(s))
            created()
            _copy_meta(s, d)
        else:
            _copy_file(s, d, prog, created)
            _copy_meta(s, d)
    for rel, kind, _s, _m in items:                 # 폴더의 시각·권한은 안을 다 채운 뒤(깊은 곳부터)
        if kind == "d":
            _copy_meta(_at(src, rel), _at(tmp, rel))


def _unlock(path: str):
    try:
        st = os.lstat(path)
        if getattr(st, "st_flags", 0) & _LOCKED:
            os.chflags(path, st.st_flags & ~_LOCKED, follow_symlinks=False)
        if not stat.S_ISLNK(st.st_mode):
            os.chmod(path, stat.S_IMODE(st.st_mode) | stat.S_IWUSR | stat.S_IRUSR | (stat.S_IXUSR if stat.S_ISDIR(st.st_mode) else 0))
    except OSError:
        pass


def _remove_temp(path: str):
    """우리가 만든 임시 복사본만 지운다(이름으로 다시 확인)"""
    if not os.path.basename(path).startswith(TEMP_PREFIX):
        return

    def rm(p: str):
        _unlock(p)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                for n in os.listdir(p):
                    rm(os.path.join(p, n))
                os.rmdir(p)
            else:
                os.unlink(p)
        except OSError:
            pass

    rm(path)


def _remove_source(root: Path, items) -> bool:
    """복사를 확인한 원본만 하나씩 지운다. 남은 것이 있으면 False(새로 생긴 파일이 있으면 폴더는 남는다)"""
    ok = True
    for rel, kind, size, mtime in items:
        p = _at(root, rel)
        try:
            if kind == "d":
                if sys.platform == "win32":
                    os.chmod(p, stat.S_IWRITE)      # 읽기 전용 표시가 붙은 폴더는 못 지운다
                os.rmdir(p)
                continue
            st = os.lstat(p)
            if kind == "f" and (st.st_size, st.st_mtime_ns) != (size, mtime):
                ok = False
                continue
            if sys.platform == "win32":
                os.chmod(p, stat.S_IWRITE)
            os.unlink(p)
        except FileNotFoundError:
            pass                     # FAT 의 `._이름` 처럼 짝 파일을 지우면 같이 사라지는 것
        except OSError:
            ok = False
    return ok


def _copy_unit(u: Unit, scans, move: bool, prog: Progress) -> str | None:
    """임시 이름에 모두 복사 -> 이름 확정 -> (이동이면) 원본 삭제. 원본이 남았으면 사유를 돌려준다."""
    pairs = u.pairs
    if move and not all(_removable(s, scans[s]) for s, _d in pairs):
        raise PermissionError(errno.EACCES, "source is read-only", str(pairs[0][0]))
    token = secrets.token_hex(4)
    tmps = [d.with_name(f"{TEMP_PREFIX}{token}-{i}") for i, (_s, d) in enumerate(pairs)]
    temps: list[Path] = []
    published: list[tuple[Path, Path]] = []
    try:
        for (s, d), t in zip(pairs, tmps):
            if os.path.lexists(d):
                raise FileExistsError(errno.EEXIST, "exists", str(d))
            _copy_tree(s, t, scans[s], prog, temps)
        prog.check()
        for (_s, d), t in zip(pairs, tmps):
            flags = getattr(os.lstat(t), "st_flags", 0)
            if flags & _LOCKED:                      # 잠금 표시가 있으면 이름을 못 바꾼다: 잠깐 풀었다가 다시
                os.chflags(t, flags & ~_LOCKED, follow_symlinks=False)
            exclusive_rename(t, d)
            published.append((t, d))
            if flags & _LOCKED:
                os.chflags(d, flags, follow_symlinks=False)
    except BaseException:
        for t, d in reversed(published):
            try:
                _unlock(str(d))
                exclusive_rename(d, t)
            except OSError:
                pass
        for t in temps:
            _remove_temp(str(t))
        raise
    if not move:
        return None
    try:
        if any(sorted(scan(s)) != sorted(scans[s]) for s, _d in pairs):
            return "changed"
    except OSError as e:
        return reason(e)
    left = [s for s, _d in pairs if not _remove_source(s, scans[s])]
    return "leftover" if left else None


def _rename_unit(u: Unit):
    done: list[tuple[Path, Path]] = []
    try:
        for s, d in u.pairs:
            exclusive_rename(s, d)
            done.append((s, d))
    except BaseException:
        for s, d in reversed(done):
            try:
                exclusive_rename(d, s)
            except OSError:
                pass
        raise


def _ids(pairs) -> list[tuple[int, int]]:
    out = []
    for _s, d in pairs:
        try:
            st = os.lstat(d)
            out.append((st.st_dev, st.st_ino))
        except OSError:
            out.append((0, 0))
    return out


def run(units: list[Unit], prog: Progress | None = None) -> Report:
    prog = prog or Progress()
    rep = Report()
    prog.units = len(units)
    scans: dict[Path, list] = {}

    def scanned(u: Unit) -> int:
        for s in u.files:
            if s not in scans:
                scans[s] = scan(s, prog.check)
        return sum(t[2] for s in u.files for t in scans[s])

    for u in units:                       # 진행 표시의 전체 용량(복사하는 것만)
        if u.copy or _device(u.files[0]) != _device(u.dest):
            try:
                prog.bytes += scanned(u)
            except Cancelled:
                break                    # 아래에서 「취소」로 끝낸다
            except OSError:
                pass
    for n, u in enumerate(units):
        if prog.cancel.is_set():
            rep.cancelled = True
            break
        try:
            copy, left = u.copy, None
            cross = False
            if not copy:
                try:
                    _rename_unit(u)
                except OSError as e:
                    if e.errno != errno.EXDEV:
                        raise
                    cross = True
            if copy or cross:
                scanned(u)
                left = _copy_unit(u, scans, cross, prog)
            if left:
                rep.kept.append((u.name, left))
            if left in (None, "changed"):     # 원본을 일부만 지웠거나 볼 수 없으면 되돌리기(사본 휴지통)에 넣지 않는다
                rep.done.append(Done(copy or bool(left), u.pairs, _ids(u.pairs)))
        except Cancelled:
            rep.cancelled = True
            break
        except OSError as e:
            why = reason(e)
            rep.failed.append((u.name, why))
            if why == "full":             # 더 옮길 자리가 없다: 남은 것은 손대지 않는다
                rep.failed += [(v.name, why) for v in units[n + 1:]]
                break
        prog.units_done += 1
    return rep


def undo_units(done: list[Done]) -> tuple[list[Unit], list[tuple[str, str]]]:
    """이동한 것을 되돌릴 Unit 들. 그 자리에 다른 파일이 있거나 없어진 것은 (이름, 사유)로."""
    units, bad = [], []
    for d in reversed(done):
        if d.copy:
            continue
        try:
            now = [os.lstat(new) for _old, new in d.pairs]
        except OSError as e:
            bad.append((d.pairs[0][1].name, reason(e)))
            continue
        if [(st.st_dev, st.st_ino) for st in now] != d.ids:
            bad.append((d.pairs[0][1].name, "changed"))
        elif not d.pairs[0][0].parent.is_dir():
            bad.append((d.pairs[0][0].name, "gone"))
        else:
            units.append(Unit([new for _old, new in d.pairs], d.pairs[0][0].parent, False,
                              [old.name for old, _new in d.pairs]))
    return units, bad
