"""일괄 이름 바꾸기 규칙·검사·실행(renaming.py). 파일은 전부 tmp_path 안에 새로 만든 것만 바꾼다."""
import hashlib
import time
import unicodedata
from pathlib import Path

import pytest

from oneview import renaming as R
from oneview.ui import actions as AC


def make(folder, *names) -> list[Path]:
    out = []
    for n in names:
        p = Path(folder) / n
        p.write_text("data:" + n, encoding="utf-8")   # 내용 = 원래 이름 → 어느 파일이 어디로 갔는지 확인
        out.append(p)
    return out


def snapshot(folder) -> dict[str, str]:
    return {unicodedata.normalize("NFC", p.name): hashlib.sha1(p.read_bytes()).hexdigest()
            for p in Path(folder).iterdir() if p.is_file()}


def sha(name: str) -> str:
    return hashlib.sha1(("data:" + name).encode()).hexdigest()


def errors(rows):
    return [r.error for r in rows]


def run(rows):
    assert not any(r.error for r in rows), errors(rows)
    res = R.execute([(r.src, r.dst) for r in rows if r.changed])
    assert res.ok, res
    return res


def test_number_rule_keeps_order_and_extension(tmp_path):
    fs = make(tmp_path, "c.PNG", "a.jpg", "b.png")
    rows = R.plan(fs, R.Rule(base="컷", sep="_", start=10, digits=3, step=5))
    assert [r.new for r in rows] == ["컷_010.PNG", "컷_015.jpg", "컷_020.png"]
    rows = R.plan(fs, R.Rule(base="x", sep="", ext_case="lower"))
    assert [r.new for r in rows] == ["x0001.png", "x0002.jpg", "x0003.png"]
    assert R.plan(fs, R.Rule(base="", sep="_"))[0].new == "0001.PNG"


def test_renumber_overlapping_shift_and_digits(tmp_path):
    fs = make(tmp_path, *[f"shot_{n:04d}.exr" for n in range(1, 6)])
    run(R.plan(fs, R.Rule(R.RENUMBER, start=2, digits=4)))   # 0001→0002, 0002→0003 …
    assert snapshot(tmp_path) == {f"shot_{n + 1:04d}.exr": sha(f"shot_{n:04d}.exr") for n in range(1, 6)}
    fs = sorted(tmp_path.iterdir())
    run(R.plan(fs, R.Rule(R.RENUMBER, start=1001, digits=5)))
    assert snapshot(tmp_path) == {f"shot_{1000 + n:05d}.exr": sha(f"shot_{n:04d}.exr") for n in range(1, 6)}


def test_renumber_counts_each_sequence_and_flags_unnumbered(tmp_path):
    fs = make(tmp_path, "a.0009.png", "a.0003.png", "b.0007.png", "b.0008.png", "memo.png")
    rows = R.plan(fs, R.Rule(R.RENUMBER, start=1, digits=2))
    assert [r.new for r in rows] == ["a.02.png", "a.01.png", "b.01.png", "b.02.png", "memo.png"]
    assert rows[-1].error == "no_number"


def test_replace_prefix_suffix_and_case(tmp_path):
    fs = make(tmp_path, "Shot A v1.png", "shot b v1.png", "other.png")
    rows = R.plan(fs, R.Rule(R.REPLACE, find="shot ", repl="컷 ", prefix="[", suffix="]"))
    assert [r.new for r in rows] == ["[컷 A v1].png", "[컷 b v1].png", "[other].png"]
    rows = R.plan(fs, R.Rule(R.REPLACE, find="shot ", repl="", case=True))
    assert [r.new for r in rows] == ["Shot A v1.png", "b v1.png", "other.png"]
    assert [r.changed for r in rows] == [False, True, False]


def test_korean_nfd_names(tmp_path):
    nfd = unicodedata.normalize("NFD", "장면 하나_0001.png")
    fs = make(tmp_path, nfd)
    assert not R.plan(fs, R.Rule(R.REPLACE, find="없는 말", repl="x"))[0].changed    # NFC/NFD 차이만으로는 바꾸지 않는다
    rows = R.plan(fs, R.Rule(R.REPLACE, find="장면 하나", repl="둘째 장면"))       # 입력(NFC)이 NFD 파일 이름에도 맞는다
    assert rows[0].new == "둘째 장면_0001.png"
    run(rows)
    assert list(snapshot(tmp_path)) == ["둘째 장면_0001.png"]


def test_detects_duplicates_existing_and_bad_names(tmp_path):
    fs = make(tmp_path, "a1.png", "a2.png")
    make(tmp_path, "KEEP_1.png")
    assert errors(R.plan(fs, R.Rule(R.REPLACE, find="1", repl="2"))) == ["dup", "dup"]        # a1 → a2 (그대로인 a2 와 겹침)
    assert errors(R.plan(fs[:1], R.Rule(R.REPLACE, find="1", repl="2"))) == ["exists"]          # 대상이 아닌 기존 파일
    assert errors(R.plan(fs[:1], R.Rule(base="keep", digits=1))) == ["exists"]                  # 대소문자만 달라도 충돌
    for base in ("a/b", "a\0"):
        assert errors(R.plan(fs, R.Rule(base=base), windows=False)) == ["invalid"] * 2
    assert errors(R.plan(fs, R.Rule(base="a?b"), windows=True)) == ["invalid"] * 2
    assert errors(R.plan(fs[:1], R.Rule(R.REPLACE, find="a1", repl="con"), windows=True)) == ["reserved"]
    assert errors(R.plan(fs[:1], R.Rule(R.REPLACE, find="a1", repl=""), windows=False)) == ["hidden"]   # 「.png」
    assert errors(R.plan(fs[:1], R.Rule(base="x" * 300), windows=False)) == ["long"]
    assert errors(R.plan(fs[:1], R.Rule(base="x" * 300), windows=True)) == ["long"]
    assert R.syntax_error("a. ", True) == "trail" and R.syntax_error("  ", False) == "invalid"


def test_nothing_changes(tmp_path):
    fs = make(tmp_path, "s_0001.png", "s_0002.png")
    rows = R.plan(fs, R.Rule(base="s", sep="_", start=1, digits=4))
    assert not any(r.changed or r.error for r in rows)


def test_targets_skip_hidden_folders_links(tmp_path):
    f, hidden = make(tmp_path, "a.png", ".hidden.png")
    (tmp_path / "dir").mkdir()
    (tmp_path / "link.png").symlink_to(f)
    assert [R.is_target(p) for p in (f, hidden, tmp_path / "dir", tmp_path / "link.png", tmp_path / "none.png")] == \
        [True, False, False, False, False]
    assert R.check_pairs([(tmp_path / "link.png", tmp_path / "z.png")])[0].error == "missing"


def test_case_only_change(tmp_path):
    fs = make(tmp_path, "abc.png")
    run(R.plan(fs, R.Rule(R.REPLACE, find="abc", repl="ABC")))
    assert [p.name for p in tmp_path.iterdir()] == ["ABC.png"]


def test_never_overwrites(tmp_path):
    a, b = make(tmp_path, "a.png", "b.png")
    with pytest.raises(FileExistsError):
        R.exclusive_rename(a, b)
    res = R.execute([(a, b)])            # 검사를 건너뛰어도 실행이 덮어쓰지 않고 되돌린다
    assert not res.ok and res.stuck == []
    assert snapshot(tmp_path) == {"a.png": sha("a.png"), "b.png": sha("b.png")}


@pytest.mark.parametrize("fail_at", range(1, 11))
def test_failure_anywhere_rolls_back(tmp_path, fail_at):
    fs = make(tmp_path, *[f"f_{n}.png" for n in range(1, 6)])   # 5개 × 2단계 = 10번
    before = snapshot(tmp_path)
    count = [0]

    def move(a, b):
        count[0] += 1
        if count[0] == fail_at:
            raise PermissionError("locked")
        R.exclusive_rename(a, b)

    rows = R.plan(fs, R.Rule(R.RENUMBER, start=2, digits=1))
    res = R.execute([(r.src, r.dst) for r in rows], move)
    assert not res.ok and res.stuck == [] and res.done == [] and "locked" in res.reason
    assert snapshot(tmp_path) == before


def test_rollback_failure_is_reported_without_losing_files(tmp_path):
    fs = make(tmp_path, "f_1.png", "f_2.png", "f_3.png")
    count = [0]

    def move(a, b):
        count[0] += 1
        if count[0] >= 5:            # 2단계 중간부터 모두 실패(되돌리기 포함)
            raise PermissionError("locked")
        R.exclusive_rename(a, b)

    res = R.execute([(r.src, r.dst) for r in R.plan(fs, R.Rule(R.RENUMBER, start=2, digits=1))], move)
    assert len(res.stuck) == 3
    assert sorted(snapshot(tmp_path).values()) == sorted(sha(f"f_{n}.png") for n in (1, 2, 3))
    assert all(now.exists() for now, _orig in res.stuck)


def test_undo_pairs_restore_and_check(tmp_path):
    fs = make(tmp_path, "s_1.png", "s_2.png", "s_3.png")
    before = snapshot(tmp_path)
    res = run(R.plan(fs, R.Rule(R.RENUMBER, start=2, digits=1)))
    back = [(b, a) for a, b in res.done]
    make(tmp_path, "s_1.png")                                   # 그 사이 원래 이름에 다른 파일이 생김
    assert "exists" in errors(R.check_pairs(back))
    (tmp_path / "s_1.png").unlink()
    assert not any(errors(R.check_pairs(back)))
    assert R.execute(back).ok and snapshot(tmp_path) == before


def test_thousand_frames_preview_and_execute_time(tmp_path):
    fs = make(tmp_path, *[f"seq_{n:04d}.png" for n in range(1, 1001)])
    names = R.listing(fs)
    t = time.perf_counter()
    rows = R.plan(fs, R.Rule(R.RENUMBER, start=2, digits=4), names)
    preview = time.perf_counter() - t
    t = time.perf_counter()
    run(rows)
    execute = time.perf_counter() - t
    print(f"\n1000장: 미리보기 {preview * 1000:.0f}ms, 실행 {execute * 1000:.0f}ms")
    assert preview < 0.5 and execute < 5.0
    assert snapshot(tmp_path) == {f"seq_{n + 1:04d}.png": sha(f"seq_{n:04d}.png") for n in range(1, 1001)}


@pytest.mark.parametrize("os_name,default", [("win", "Shift+F2"), ("mac", "Ctrl+Alt+R")])
def test_actions_are_user_configurable(os_name, default, monkeypatch):
    """새 동작은 단축키 설정 창의 목록(cb 있고 fixed 아님)에 있고, 사용자가 지정한 키로 동작한다"""
    monkeypatch.setattr(AC, "KEY_OS", os_name)
    km = AC.KeyMap()
    for aid in ("batch_rename", "rename_undo"):
        a = AC.BY_ID[aid]
        assert a.cb is not None and not a.fixed and a.group in AC.GROUPS
    assert km.keys("batch_rename") == [default] and km.keys("rename_undo") == []
    for kw in ({}, {"browser": True}, {"board": True}):
        assert km.lookup([default], False, **kw).id == "batch_rename"
    km.set_keys("rename_undo", ["Ctrl+Alt+U"])
    km.set_keys("batch_rename", ["Ctrl+Alt+N"])
    assert km.lookup(["Ctrl+Alt+U"], False, browser=True).id == "rename_undo"
    assert km.lookup(["Ctrl+Alt+N"], False).id == "batch_rename" and km.lookup([default], False) is None


def test_saved_values_follow_new_names(tmp_path):
    """최근 파일·시퀀스별 fps·「낱장으로 펼침」 설정이 새 이름을 따라간다"""
    from oneview.media import group_sequences
    from oneview.ui.batchrename import _follow
    from oneview.ui.entries import FolderPrefs, seq_id
    from oneview.ui.seqfps import SeqFpsMemory

    class Cfg(dict):
        value = dict.get
        setValue = dict.__setitem__

        def remove(self, k):
            self.pop(k, None)

    fs = make(tmp_path, "old_1.png", "old_2.png", "old_3.png")
    cfg = Cfg(recent=[str(fs[0]), "elsewhere.png"])
    old = group_sequences(tmp_path, [p.name for p in fs])[0][0][0]
    SeqFpsMemory(cfg).put(old, 30)
    FolderPrefs(cfg).set_expanded(tmp_path, seq_id(old), True)
    before = R.listing(fs)
    res = run(R.plan(fs, R.Rule(base="new", digits=4)))
    _follow(cfg, before, res.done)
    new = group_sequences(tmp_path, sorted(p.name for p in tmp_path.iterdir()))[0][0][0]
    assert new.prefix == "new" and SeqFpsMemory(cfg).get(new) == 30 and seq_id(new) in FolderPrefs(cfg).expand(tmp_path)
    assert cfg["recent"] == [str(tmp_path / "new_0001.png"), "elsewhere.png"]
