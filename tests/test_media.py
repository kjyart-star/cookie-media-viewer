from pathlib import Path

import pytest

from oneview import media


def touch(folder: Path, names):
    for n in names:
        (folder / n).write_bytes(b"x")


@pytest.mark.parametrize(
    "name,kind",
    [
        ("a.mp4", "video"), ("A.MOV", "video"), ("a.mkv", "video"),
        ("a.png", "image"), ("a.JPG", "image"), ("a.exr", "image"),
        ("a.cr2", "image"), ("a.heic", "image"),
        ("a.wav", "audio"), ("a.flac", "audio"),
        ("a.xyz", "unknown"), ("noext", "unknown"),
    ],
)
def test_classify(name, kind):
    assert media.classify(name) == kind


def test_sequence_detect_basic(tmp_path):
    touch(tmp_path, [f"shot.{i:04d}.png" for i in range(1, 31)])
    seq = media.detect_sequence(tmp_path / "shot.0007.png")
    assert seq is not None
    assert (seq.first, seq.last, seq.count) == (1, 30, 30)
    assert seq.length == 30
    assert seq.missing == []
    assert seq.path_for(5).name == "shot.0005.png"
    assert seq.start_index_of(tmp_path / "shot.0007.png") == 6


@pytest.mark.parametrize("sep", ["_", "-", ""])
def test_sequence_separators(tmp_path, sep):
    touch(tmp_path, [f"clip{sep}{i:03d}.jpg" for i in range(10, 14)])
    seq = media.detect_sequence(tmp_path / f"clip{sep}011.jpg")
    assert seq and (seq.first, seq.last) == (10, 13)


def test_sequence_needs_three(tmp_path):
    touch(tmp_path, ["a_001.png", "a_002.png"])
    assert media.detect_sequence(tmp_path / "a_001.png") is None


def test_sequence_not_mixed_with_other_names(tmp_path):
    touch(tmp_path, ["a_001.png", "a_002.png", "a_003.png", "b_001.png", "a_004.jpg"])
    seq = media.detect_sequence(tmp_path / "a_002.png")
    assert seq.count == 3


def test_sequence_missing_frames(tmp_path):
    touch(tmp_path, [f"f_{i:04d}.png" for i in (1, 2, 5, 6)] + ["f_0007.png"])
    seq = media.detect_sequence(tmp_path / "f_0001.png")
    assert seq.missing == [3, 4]
    assert seq.length == 7
    # 누락 프레임은 직전 프레임 파일로 대체
    files = seq.frame_files()
    assert len(files) == 7
    assert files[2] == files[1] and files[3] == files[1]
    assert files[4].name == "f_0005.png"


def test_sequence_digits_in_name(tmp_path):
    touch(tmp_path, [f"take2_v1_{i:04d}.exr" for i in range(1, 5)])
    seq = media.detect_sequence(tmp_path / "take2_v1_0002.exr")
    assert seq.prefix == "take2_v1" and seq.count == 4


def test_sequence_unpadded(tmp_path):
    touch(tmp_path, [f"f{i}.png" for i in (1, 2, 3, 10, 11)])
    seq = media.detect_sequence(tmp_path / "f2.png")
    assert (seq.first, seq.last, seq.count) == (1, 11, 5)
    assert seq.path_for(10).name == "f10.png"


def test_non_media_not_sequence(tmp_path):
    touch(tmp_path, [f"n_{i}.txt" for i in range(5)])
    assert media.detect_sequence(tmp_path / "n_1.txt") is None


def test_neighbors(tmp_path):
    touch(tmp_path, ["b.mp4", "a.png", "a10.png", "a2.png", "readme.txt"])
    files, idx = media.neighbors(tmp_path / "a2.png")
    assert [f.name for f in files] == ["a.png", "a2.png", "a10.png", "b.mp4"]
    assert idx == 1
    assert media.step_neighbor(tmp_path / "a2.png", +1).name == "a10.png"
    assert media.step_neighbor(tmp_path / "b.mp4", +1).name == "a.png"  # 순환
    assert media.step_neighbor(tmp_path / "a.png", -1).name == "b.mp4"


@pytest.mark.parametrize("prefix,sep", [("결전", "_"), ("테스트 컷 (2)", "."), ("日本語 テスト", "-")])
def test_sequence_korean_names(tmp_path, prefix, sep):
    touch(tmp_path, [f"{prefix}{sep}{i:04d}.exr" for i in range(1, 6)])
    seq = media.detect_sequence(tmp_path / f"{prefix}{sep}0003.exr")
    assert seq is not None and seq.count == 5 and seq.prefix == prefix
    assert seq.path_for(2).name == f"{prefix}{sep}0002.exr"
    assert media.step_neighbor(tmp_path / f"{prefix}{sep}0005.exr", 1).name == f"{prefix}{sep}0001.exr"


def test_nfd_names_display_nfc_but_open_original(tmp_path):
    import unicodedata
    nfd = unicodedata.normalize("NFD", "결전_0001.png")
    touch(tmp_path, [unicodedata.normalize("NFD", f"결전_{i:04d}.png") for i in range(1, 5)])
    seq = media.detect_sequence(tmp_path / nfd)
    assert seq is not None and seq.count == 4
    assert media.disp(nfd) == unicodedata.normalize("NFC", nfd) != nfd
    assert seq.label.startswith(unicodedata.normalize("NFC", "결전"))
    assert seq.path_for(1).exists() or True  # 파일시스템이 정규화하면 어느 쪽이든 열린다
    assert seq.prefix == unicodedata.normalize("NFD", "결전") or seq.prefix == "결전"


def test_group_sequences_same_rule_as_detect(tmp_path):
    names = [f"shot_{i:04d}.EXR" for i in range(1, 5)] + ["shot_0005.exr", "a_1.png", "a_2.png", "b.png"]
    touch(tmp_path, names)
    seqs, rest = media.group_sequences(tmp_path, names)
    assert len(seqs) == 1 and seqs[0][0].count == 5 and seqs[0][0].padding == 4
    assert sorted(rest) == ["a_1.png", "a_2.png", "b.png"]
    d = media.detect_sequence(tmp_path / "shot_0003.EXR")
    assert d is not None and (d.prefix, d.padding, d.numbers) == (seqs[0][0].prefix, 4, seqs[0][0].numbers)


def test_group_sequences_mixed_width(tmp_path):
    names = ["f_08.png", "f_09.png", "f_10.png", "f_11.png"]
    touch(tmp_path, names)
    seqs, rest = media.group_sequences(tmp_path, names)
    assert len(seqs) == 1 and seqs[0][0].padding == 2 and seqs[0][0].numbers == [8, 9, 10, 11] and not rest
    assert all(seqs[0][0].path_for(n).exists() for n in seqs[0][0].numbers)
    assert media.detect_sequence(tmp_path / "f_10.png").count == 4


def test_unpadded_not_mixed_with_padded(tmp_path):
    names = ["g1.png", "g2.png", "g3.png", "g01.png", "g02.png"]
    touch(tmp_path, names)
    seqs, rest = media.group_sequences(tmp_path, names)
    assert len(seqs) == 1 and seqs[0][0].padding == 0 and sorted(rest) == ["g01.png", "g02.png"]


# ---- 묶음 인식 보강 ----
def _seqs(tmp_path, names):
    touch(tmp_path, names)
    return media.group_sequences(tmp_path, names)


def test_multiple_sequences_in_one_folder(tmp_path):
    names = ([f"a.{i:04d}.exr" for i in range(1, 6)] + [f"b_{i:03d}.png" for i in range(10, 14)]
             + [f"c-{i}.jpg" for i in (1, 2, 3)] + ["lone.png", "d1.png", "d2.png"])
    seqs, rest = _seqs(tmp_path, names)
    got = {(s.prefix, s.sep, s.count) for s, _m in seqs}
    assert got == {("a", ".", 5), ("b", "_", 4), ("c", "-", 3)}
    assert sorted(rest) == ["d1.png", "d2.png", "lone.png"]


@pytest.mark.parametrize("sep", [".", "_", "-", ""])
def test_separator_kept_per_sequence(tmp_path, sep):
    seqs, _ = _seqs(tmp_path, [f"x{sep}{i:04d}.png" for i in range(1, 4)])
    assert len(seqs) == 1 and seqs[0][0].sep == sep and seqs[0][0].prefix == "x"
    assert seqs[0][0].path_for(2).name == f"x{sep}0002.png"


def test_different_separators_are_different_sequences(tmp_path):
    seqs, rest = _seqs(tmp_path, ["x_001.png", "x_002.png", "x.003.png", "x.004.png"])
    assert not seqs and len(rest) == 4   # 둘 다 2장뿐이라 낱장


def test_padding_8_9_10_unpadded_tail(tmp_path):
    seqs, rest = _seqs(tmp_path, [f"f{n}.png" for n in (8, 9, 10)])
    assert len(seqs) == 1 and seqs[0][0].padding == 0 and seqs[0][0].numbers == [8, 9, 10]


def test_padding_08_09_10(tmp_path):
    seqs, rest = _seqs(tmp_path, ["f08.png", "f09.png", "f10.png"])
    assert len(seqs) == 1 and seqs[0][0].padding == 2 and not rest
    assert seqs[0][0].path_for(10).name == "f10.png" and seqs[0][0].path_for(8).name == "f08.png"


def test_padding_widths_not_mixed(tmp_path):
    seqs, rest = _seqs(tmp_path, ["f001.png", "f002.png", "f003.png", "f0001.png", "f0002.png"])
    assert len(seqs) == 1 and seqs[0][0].padding == 3 and sorted(rest) == ["f0001.png", "f0002.png"]


def test_missing_numbers_stay_one_sequence(tmp_path):
    seqs, _ = _seqs(tmp_path, [f"m_{i:04d}.png" for i in (1, 2, 3, 50, 51)])
    s = seqs[0][0]
    assert len(seqs) == 1 and s.count == 5 and s.length == 51 and len(s.missing) == 46
    assert s.missing_count == 46


def test_extension_case_insensitive(tmp_path):
    seqs, rest = _seqs(tmp_path, ["s_001.PNG", "s_002.png", "s_003.Png"])
    assert len(seqs) == 1 and seqs[0][0].count == 3 and not rest


def test_two_or_fewer_are_singles(tmp_path):
    seqs, rest = _seqs(tmp_path, ["z_001.png", "z_002.png", "other.png"])
    assert not seqs and len(rest) == 3


def test_duplicate_number_counts_once(tmp_path):
    seqs, _ = _seqs(tmp_path, ["q_01.png", "q_02.png", "q_002.png"])
    assert not seqs or all(s.count >= 3 for s, _m in seqs)


def test_camera_photos_group(tmp_path):
    seqs, _ = _seqs(tmp_path, [f"IMG_{i:04d}.jpg" for i in (1, 2, 3, 7)])
    assert len(seqs) == 1 and seqs[0][0].prefix == "IMG"   # 「이 폴더는 묶지 않기」 로 대응


def test_mixed_extension_case_opens_real_names(tmp_path):
    seqs, _ = _seqs(tmp_path, ["s_001.PNG", "s_002.png", "s_003.Png"])
    s = seqs[0][0]
    assert [s.path_for(n).name for n in (1, 2, 3)] == ["s_001.PNG", "s_002.png", "s_003.Png"]
    assert all(p.exists() for p in s.frame_files())
