"""Qt 앱 없이 되는 UI 순수 함수: 위치 입력 해석, 키 표기"""
from oneview.ui import timefmt
from oneview.ui.actions import pretty


def test_parse_position():
    p = timefmt.parse_position
    assert p("1:23.5", 24) == ("time", 83.5)
    assert p("83,5", 24) == ("time", 83.5)
    assert p("01:02:03", 24) == ("time", 3723.0)
    assert p("f120", 24) == ("frame", 119)
    assert p("120f", 24) == ("frame", 119)
    assert p("f1010", 24, 1001) == ("frame", 9)
    assert p("00:00:01:12", 24) == ("frame", 36)
    assert p("abc", 24) is None and p("", 24) is None


def test_pretty_keys():
    assert pretty("Shift+Right", mac=False) == "Shift+→"
    assert pretty("Ctrl+Shift+C", mac=True) == "⇧⌘C"
    assert pretty("Alt+Left", mac=True) == "⌥←"
    assert pretty("Return", mac=False) == "Enter"
    assert pretty("Ctrl++", mac=False) == "Ctrl++"


def test_status_fps_text():
    f = timefmt.fps_text
    assert f(24, None, False) == ("target", "24", "")
    assert f(24, 23.94, False) == ("target", "24", "")          # 정지면 목표만
    assert f(24, None, True) == ("target", "24", "")            # 표본 부족이면 목표만
    assert f(23.976, 23.9, True) == ("live", "23.976", "23.9")
    assert f(24, 0.0, True) == ("target", "24", "")


def test_status_seq_summary():
    assert timefmt.seq_summary(1001, 1096, 96, 24, 4) == ("1001", "1096", 96, "24")
    assert timefmt.seq_summary(1, 120, 120, 23.976, 4) == ("0001", "0120", 120, "23.976")
    assert timefmt.seq_summary(5, 9, 5, 24, 0) == ("5", "9", 5, "24")


def test_parse_frame():
    p = timefmt.parse_frame
    assert p("25", 120) == 24 and p("f25", 120) == 24 and p("#25", 120) == 24 and p("120", 120) == 119
    assert p("0", 120) is None and p("121", 120) is None and p("abc", 120) is None and p("", 120) is None
    assert p("1010", 96, 1001) == 9 and p("1096", 96, 1001) == 95          # 시퀀스 = 파일 번호
    assert p("25", 96, 1001) == 24                                          # 파일 번호 범위 밖이면 몇 번째
    assert p("i25", 96, 1001) == 24 and p("(25)", 96, 1001) == 24 and p("i97", 96, 1001) is None
    assert p("5", 10, 1) == 4 and p("1001", 96, 1001) == 0
    assert p("5", 0) is None
