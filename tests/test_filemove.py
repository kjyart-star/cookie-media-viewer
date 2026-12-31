"""파일 옮기기의 규칙과 실행(filemove.py). 가장 중요한 것: 어떤 실패에서도 파일이 없어지거나 덮어써지지 않는다(내용 해시로 확인).
전부 임시 폴더의 가짜 파일. 「다른 볼륨」은 맥이면 hdiutil 로 만든 작은 임시 디스크 이미지를 실제로 붙여 본다."""
import errno
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

from oneview import filemove as FM

POSIX = os.name == "posix"
ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def make(path: Path, data: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(os.urandom(64) if data is None else data)
    return path


def hashes(*roots) -> list[str]:
    """roots 아래 모든 파일의 내용 해시(임시 복사본 포함)"""
    out = []
    for root in roots:
        for d, _dirs, names in os.walk(root):
            out += [hashlib.sha256(Path(d, n).read_bytes()).hexdigest() for n in names
                    if not n.startswith((".DS_", "._")) and not Path(d, n).is_symlink() and ".fseventsd" not in d]
    return sorted(out)


def tree(root) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


def temps(*roots) -> list[str]:
    return [str(p) for r in roots for p in Path(r).rglob(FM.TEMP_PREFIX + "*")]


def no_ask(*_a):
    raise AssertionError("겹침이 없는데 물었다")


def move(groups, dest, mode=FM.AUTO, ask=no_ask, prog=None):
    units = FM.resolve(FM.build(groups, dest, mode), ask)
    return None if units is None else FM.run(units, prog)


@pytest.fixture
def box(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    return src, dst


@pytest.fixture
def volume(tmp_path, request):
    """다른 볼륨: 8MB 임시 디스크 이미지(따로 정하지 않으면 HFS+)"""
    if sys.platform != "darwin" or not shutil.which("hdiutil"):
        pytest.skip("hdiutil 이 있는 맥에서만")
    img, mnt = tmp_path / "v.dmg", tmp_path / "vol"
    mnt.mkdir()
    fs = getattr(request, "param", "HFS+")
    subprocess.run(["hdiutil", "create", "-size", "8m", "-fs", fs, "-volname", "cmvtest", str(img)],
                   check=True, capture_output=True)
    subprocess.run(["hdiutil", "attach", str(img), "-nobrowse", "-mountpoint", str(mnt)], check=True, capture_output=True)
    try:
        assert os.stat(mnt).st_dev != os.stat(tmp_path).st_dev
        yield mnt
    finally:
        subprocess.run(["hdiutil", "detach", str(mnt), "-force"], capture_output=True)


@pytest.fixture(params=["same", "cross"])
def kind(request, monkeypatch):
    """cross: 디스크 이미지 없이도 다른 볼륨 이동 경로(복사 → 확인 → 원본 삭제)를 탄다"""
    if request.param == "cross":
        def exdev(_u):
            raise OSError(errno.EXDEV, "cross")
        monkeypatch.setattr(FM, "_rename_unit", exdev)
    return request.param


# ---------------- 기본 ----------------
def test_files_sequence_folder_move(box, kind):
    src, dst = box
    seq = [make(src / f"shot_{i:04d}.png") for i in (1, 2, 3)]
    a = make(src / "a.mp4")
    make(src / "폴더" / "속" / "b.mov")
    (src / "폴더" / "빈").mkdir()
    os.utime(a, ns=(1_000_000_000_123, 1_000_000_000_456))
    before, inner = hashes(src), tree(src / "폴더")
    rep = move([seq, [a], [src / "폴더"]], dst)
    assert not rep.failed and not rep.kept and len(rep.done) == 3
    assert hashes(src, dst) == before and not hashes(src)
    assert tree(dst / "폴더") == inner and (dst / "폴더" / "빈").is_dir()
    assert os.stat(dst / "a.mp4").st_mtime_ns // 100 == 1_000_000_000_456 // 100      # NTFS 의 시각 단위는 100ns
    assert not temps(src, dst)


def test_copy_keeps_source(box):
    src, dst = box
    a = make(src / "a.mp4")
    before = hashes(src)
    rep = move([[a]], dst, FM.COPY)
    assert rep.done[0].copy and hashes(src) == before == hashes(dst)


def test_self_subfolder_and_already_there_are_ignored(box):
    src, dst = box
    make(src / "d" / "e" / "x.png")
    a = make(src / "a.png")
    before = tree(src)
    assert FM.build([[src / "d"]], src / "d") == []
    assert FM.build([[src / "d"]], src / "d" / "e") == []
    assert FM.build([[a]], src) == [] and FM.build([[src / "d"]], src, FM.COPY) == []
    assert FM.build([[a]], a) == []                                  # 파일 위에는 못 넣는다
    if POSIX:
        os.symlink(src / "d" / "e", dst / "link")
        assert FM.build([[src / "d"]], dst / "link") == []           # 링크를 거친 자기 하위 폴더
    assert tree(src) == before


def test_parent_and_child_together_follow_the_folder(box):
    src, dst = box
    make(src / "d" / "x.png")
    units = FM.build([[src / "d"], [src / "d" / "x.png"]], dst)
    assert [u.files for u in units] == [[src / "d"]]


# ---------------- 같은 이름 ----------------
@pytest.mark.parametrize("choice", [FM.KEEP, FM.SKIP, FM.CANCEL])
def test_same_name_choices_never_overwrite(box, choice):
    src, dst = box
    a, b = make(src / "a.mp4"), make(src / "b.mp4")
    old = make(dst / "a.mp4")
    keep = old.read_bytes()
    before = hashes(src, dst)
    asked = []
    rep = move([[a], [b]], dst, ask=lambda u, rest: (asked.append((u.name, rest)) or (choice, False)))
    assert asked == [("a.mp4", 0)]
    assert hashes(src, dst) == before and old.read_bytes() == keep
    names = sorted(p.name for p in dst.iterdir())
    if choice == FM.KEEP:
        assert names == ["a 2.mp4", "a.mp4", "b.mp4"] and not list(src.iterdir())
    elif choice == FM.SKIP:
        assert names == ["a.mp4", "b.mp4"] and a.exists() and len(rep.done) == 1
    else:
        assert rep is None and names == ["a.mp4"] and a.exists() and b.exists()      # 취소: 아무것도 안 옮긴다


def test_apply_to_all_asks_once(box):
    src, dst = box
    files = [make(src / f"{n}.mp4") for n in "abc"]
    for n in "abc":
        make(dst / f"{n}.mp4")
    before = hashes(src, dst)
    asked = []
    move([[f] for f in files], dst, ask=lambda u, rest: (asked.append(rest) or (FM.KEEP, True)))
    assert asked == [2] and hashes(src, dst) == before and len(list(dst.iterdir())) == 6


@pytest.mark.parametrize("there, coming", [("Clip.MP4", "clip.mp4"),
                                           (unicodedata.normalize("NFD", "영상.mp4"), unicodedata.normalize("NFC", "영상.mp4")),
                                           (unicodedata.normalize("NFC", "영상.mp4"), unicodedata.normalize("NFD", "영상.mp4"))])
def test_case_and_normalization_count_as_same_name(box, there, coming):
    src, dst = box
    make(dst / there)
    a = make(src / coming)
    before = hashes(src, dst)
    asked = []
    move([[a]], dst, ask=lambda u, rest: (asked.append(u.name) or (FM.KEEP, False)))
    assert asked and hashes(src, dst) == before and len(list(dst.iterdir())) == 2


def test_two_sources_with_same_name(tmp_path, box):
    _src, dst = box
    a, b = make(tmp_path / "1" / "x.png"), make(tmp_path / "2" / "x.png")
    before = hashes(tmp_path)
    move([[a], [b]], dst, ask=lambda u, rest: (FM.KEEP, False))
    assert sorted(p.name for p in dst.iterdir()) == ["x 2.png", "x.png"] and hashes(tmp_path) == before


@pytest.mark.parametrize("pattern", ["shot_{:04d}.png", "shot{:04d}.png", "{:04d}.png"])
def test_keep_both_keeps_a_sequence_together(box, pattern):
    from oneview.media import group_sequences

    src, dst = box
    seq = [make(src / pattern.format(i)) for i in range(1, 5)]
    make(dst / pattern.format(2))                            # 한 장만 겹쳐도 묶음 전체의 이름을 바꾼다
    before = hashes(src, dst)
    move([seq], dst, ask=lambda u, rest: (FM.KEEP, False))
    assert hashes(src, dst) == before
    found, _rest = group_sequences(dst, os.listdir(dst))
    assert [s.count for s, _m in found] == [4]


# ---------------- 실패 ----------------
def test_failure_in_the_middle_of_a_sequence_restores_it(box, monkeypatch):
    src, dst = box
    seq = [make(src / f"s_{i}.png") for i in range(1, 6)]
    before = tree(src)
    real, calls = FM.exclusive_rename, []

    def flaky(a, b):
        calls.append(a)
        if len(calls) == 3:
            raise PermissionError(errno.EACCES, "no")
        real(a, b)

    monkeypatch.setattr(FM, "exclusive_rename", flaky)
    rep = move([seq], dst)
    assert rep.failed == [("s_1.png", "perm")] and not rep.done
    assert tree(src) == before and not list(dst.iterdir())


def test_target_appearing_after_the_check_is_not_overwritten(box, kind):
    src, dst = box
    a = make(src / "a.mp4")
    units = FM.resolve(FM.build([[a]], dst), no_ask)
    make(dst / "a.mp4")                                      # 확인한 뒤에 다른 프로그램이 만든 파일
    before = hashes(src, dst)
    rep = FM.run(units)
    assert rep.failed == [("a.mp4", "exists")] and hashes(src, dst) == before and not temps(src, dst)


def test_publish_failure_rolls_back_a_copy(box, monkeypatch):
    src, dst = box
    seq = [make(src / f"s_{i}.png") for i in range(1, 4)]
    before = tree(src)
    real = FM.exclusive_rename

    def flaky(a, b):
        if Path(b).name == "s_2.png":
            raise OSError(errno.EIO, "lost")
        real(a, b)

    monkeypatch.setattr(FM, "exclusive_rename", flaky)
    rep = move([seq], dst, FM.COPY)
    assert rep.failed == [("s_1.png", "net")] and tree(src) == before and not list(dst.iterdir())


@pytest.mark.parametrize("error", [errno.ENOSPC, errno.EIO])
def test_write_error_leaves_source_and_no_temp(box, monkeypatch, kind, error):
    if kind == "same":
        pytest.skip("같은 볼륨 이동은 쓰지 않는다")
    src, dst = box
    files = [make(src / f"{n}.bin", os.urandom(3000)) for n in "ab"]
    before = tree(src)

    def fail(_fd):
        raise OSError(error, "x")

    monkeypatch.setattr(FM.os, "fsync", fail)
    rep = move([[f] for f in files], dst)
    why = "full" if error == errno.ENOSPC else "net"
    assert [w for _n, w in rep.failed] == [why, why] and tree(src) == before and not list(dst.iterdir())


def test_cancel_during_copy(box, monkeypatch):
    src, dst = box
    small, big = make(src / "a.bin"), make(src / "b.bin", os.urandom(50_000))
    before = hashes(src)
    monkeypatch.setattr(FM, "CHUNK", 1000)
    prog = FM.Progress()
    real = prog.check

    def check():
        if prog.bytes_done > 10_000:
            prog.cancel.set()
        real()

    prog.check = check
    rep = move([[small], [big]], dst, FM.COPY, prog=prog)
    assert rep.cancelled and len(rep.done) == 1                    # 끝난 것은 남고, 하던 것은 흔적 없이
    assert sorted(p.name for p in dst.iterdir()) == ["a.bin"] and hashes(src) == before


def test_source_changed_during_copy_is_not_deleted(box, monkeypatch):
    src, dst = box
    a = make(src / "a.bin", b"first")
    monkeypatch.setattr(FM, "_rename_unit", lambda _u: (_ for _ in ()).throw(OSError(errno.EXDEV, "x")))
    real = FM.exclusive_rename

    def then_edit(t, d):
        real(t, d)
        a.write_bytes(b"edited while copying")

    monkeypatch.setattr(FM, "exclusive_rename", then_edit)
    rep = move([[a]], dst)
    assert rep.kept == [("a.bin", "changed")] and a.read_bytes() == b"edited while copying"
    assert (dst / "a.bin").read_bytes() == b"first" and rep.done[0].copy


def test_file_added_to_folder_during_copy_keeps_the_folder(box, monkeypatch):
    src, dst = box
    make(src / "d" / "a.bin")
    monkeypatch.setattr(FM, "_rename_unit", lambda _u: (_ for _ in ()).throw(OSError(errno.EXDEV, "x")))
    real = FM.exclusive_rename

    def then_add(t, d):
        real(t, d)
        make(src / "d" / "new.bin")

    monkeypatch.setattr(FM, "exclusive_rename", then_add)
    rep = move([[src / "d"]], dst)
    assert rep.kept and len(list((src / "d").iterdir())) == 2       # 아무것도 지우지 않는다


@pytest.mark.skipif(not POSIX or ROOT, reason="권한 시험")
@pytest.mark.parametrize("which", ["dest", "source"])
def test_no_permission(box, kind, which):
    src, dst = box
    a = make(src / "a.png")
    make(src / "d" / "b.png")
    before = tree(src)
    locked = dst if which == "dest" else src
    os.chmod(locked, 0o555)
    try:
        rep = move([[a], [src / "d"]], dst)
    finally:
        os.chmod(locked, 0o755)
    assert [w for _n, w in rep.failed] == ["perm", "perm"] and not rep.done
    assert tree(src) == before and not list(dst.iterdir())


@pytest.mark.skipif(sys.platform != "darwin", reason="맥 파일 잠금")
def test_locked_file_is_not_moved_but_can_be_copied(box, kind):
    src, dst = box
    a = make(src / "a.png")
    os.chflags(a, stat.UF_IMMUTABLE)
    try:
        rep = move([[a]], dst)
        assert rep.failed == [("a.png", "perm")] and a.exists() and not list(dst.iterdir())
        rep = move([[a]], dst, FM.COPY)
        assert not rep.failed and (dst / "a.png").read_bytes() == a.read_bytes()
        assert os.stat(dst / "a.png").st_flags & stat.UF_IMMUTABLE and not temps(dst)
    finally:
        for p in (a, dst / "a.png"):
            if p.exists():
                os.chflags(p, 0)


@pytest.mark.skipif(not POSIX, reason="링크")
def test_symlinks_move_as_links(box, kind):
    src, dst = box
    target = make(src / "real" / "t.png")
    make(src / "d" / "x.png")
    os.symlink(target, src / "d" / "l")
    os.symlink(target, src / "link.png")
    before = target.read_bytes()
    rep = move([[src / "d"], [src / "link.png"]], dst)
    assert not rep.failed and target.read_bytes() == before
    assert (dst / "link.png").is_symlink() and (dst / "d" / "l").is_symlink() and not (src / "d").exists()


# ---------------- 되돌리기 ----------------
def test_undo_restores_names_and_places(box, kind):
    src, dst = box
    seq = [make(src / f"s_{i}.png") for i in range(1, 4)]
    a = make(src / "a.mp4")
    make(dst / "a.mp4")
    before_s, before_d = tree(src), tree(dst)
    rep = move([seq, [a]], dst, ask=lambda u, rest: (FM.KEEP, False))
    units, bad = FM.undo_units(rep.done)
    assert not bad and not FM.run(units).failed
    assert tree(src) == before_s and tree(dst) == before_d


def test_undo_never_overwrites(box):
    src, dst = box
    a, b = make(src / "a.mp4"), make(src / "b.mp4")
    rep = move([[a], [b]], dst)
    make(src / "a.mp4")                                       # 원래 자리에 새 파일
    (dst / "b.mp4").unlink()
    make(dst / "b.mp4")                                       # 옮긴 자리의 파일이 다른 것으로 바뀜
    before = hashes(src, dst)
    units, bad = FM.undo_units(rep.done)
    out = FM.run(units)
    assert sorted(bad) == [("b.mp4", "changed")] and out.failed == [("a.mp4", "exists")]
    assert hashes(src, dst) == before


# ---------------- 다른 볼륨(실제 디스크 이미지) ----------------
def test_other_volume_copies_by_default_and_moves_on_request(box, volume):
    src, _dst = box
    a = make(src / "a.mp4", os.urandom(200_000))
    make(src / "d" / "b.png")
    os.utime(a, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
    os.chflags(a, stat.UF_HIDDEN)
    subprocess.run(["xattr", "-w", "com.example.note", "hello", str(a)], check=True)
    before = hashes(src)
    rep = move([[a], [src / "d"]], volume)
    assert [d.copy for d in rep.done] == [True, True] and hashes(src) == before == hashes(volume)
    (volume / "x").mkdir()
    rep = move([[a], [src / "d"]], volume / "x", FM.MOVE)
    assert not rep.failed and not rep.kept and hashes(volume / "x") == before and not hashes(src)
    moved = volume / "x" / "a.mp4"
    st = os.stat(moved)
    assert st.st_mtime == 1_600_000_000 and st.st_flags & stat.UF_HIDDEN
    assert subprocess.run(["xattr", "-p", "com.example.note", str(moved)], capture_output=True, text=True).stdout.strip() == "hello"
    units, bad = FM.undo_units(rep.done)                       # 볼륨을 넘는 되돌리기도 복사 → 확인 → 삭제
    assert not bad and not FM.run(units).failed and hashes(src) == before and not temps(volume, src)


def test_other_volume_disk_full(box, volume):
    src, _dst = box
    seq = [make(src / f"big_{i}.bin", os.urandom(3_000_000)) for i in range(1, 5)]     # 12MB > 8MB
    extra = make(src / "later.bin")
    before = tree(src)
    rep = move([seq, [extra]], volume, FM.MOVE)
    assert [w for _n, w in rep.failed] == ["full", "full"] and not rep.done
    assert tree(src) == before and not hashes(volume) and not temps(volume)


@pytest.mark.parametrize("volume", ["ExFAT"], indirect=True)
def test_exfat_stick(box, volume):
    """USB 메모리 같은 ExFAT: 덮어쓰지 않는 이름 바꾸기가 없는 볼륨. 볼륨 안 이동·같은 이름·볼륨을 넘는 이동"""
    src, _dst = box
    make(src / "d" / "b.png")
    a = make(src / "a.mp4")
    subprocess.run(["xattr", "-w", "com.example.note", "hi", str(a)], check=True)
    before = hashes(src)
    assert not move([[a], [src / "d"]], volume, FM.MOVE).failed and hashes(volume) == before and not hashes(src)
    (volume / "x").mkdir()
    make(volume / "x" / "a.mp4")
    both = hashes(volume)
    assert not move([[volume / "a.mp4"]], volume / "x", ask=lambda u, r: (FM.KEEP, False)).failed
    assert hashes(volume) == both and (volume / "x" / "a 2.mp4").exists()
    rep = move([[volume / "x" / "a 2.mp4"], [volume / "d"]], src, FM.MOVE)      # ExFAT → 내장 디스크
    assert not rep.failed and not rep.kept and (src / "d" / "b.png").exists() and (src / "a 2.mp4").exists()
    assert not (volume / "d").exists() and not temps(src, volume)


def test_read_only_volume(box, volume, tmp_path):
    src, _dst = box
    a = make(src / "a.png")
    before = tree(src)
    subprocess.run(["hdiutil", "detach", str(volume), "-force"], check=True, capture_output=True)
    subprocess.run(["hdiutil", "attach", str(tmp_path / "v.dmg"), "-readonly", "-nobrowse", "-mountpoint", str(volume)],
                   check=True, capture_output=True)
    rep = move([[a]], volume)
    assert rep.failed == [("a.png", "readonly")] and tree(src) == before
