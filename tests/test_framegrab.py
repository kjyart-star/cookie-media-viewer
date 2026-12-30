"""프레임 캡처·복사: 파일 이름(순수 함수)과, 실제 OpenGL·mpv 로 확인한 번호·해상도·색(별도 프로세스, 숨김 창).
GL·ffmpeg 가 없는 환경에서는 실제 확인을 건너뛴다."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from oneview.ui import framegrab

SCREEN_TOL = 2      # 캡처 대 같은 프레임의 화면 값(8bit 채널 최대 차)
SOURCE_TOL = 6      # 캡처 대 원래 색(영상 압축·색 변환 오차 포함)


def test_safe_stem():
    tail = "_f000001.png"
    assert framegrab.safe_stem('a<b>:c"d/e\\f|g?h*i\n', tail) == "a_b__c_d_e_f_g_h_i_"
    assert framegrab.safe_stem(" . ", tail) == "frame"
    assert framegrab.safe_stem(".hidden", tail) == "hidden"
    long = framegrab.safe_stem("映像" * 200, tail)
    assert len((long + tail).encode()) <= framegrab.NAME_BYTES and long.startswith("映像")


def test_save_png_numbers_duplicates_and_reports_errors(tmp_path):
    from PySide6.QtGui import QImage

    img = QImage(4, 4, QImage.Format_RGB888)
    img.fill(0)
    names = [framegrab.save_png(img, tmp_path / "s", "클립", 7).name for _ in range(3)]
    assert names == ["클립_f000007.png", "클립_f000007_2.png", "클립_f000007_3.png"]
    (tmp_path / "file").write_text("x")
    with pytest.raises(OSError):
        framegrab.save_png(img, tmp_path / "file", "a", 1)
    assert sorted(p.name for p in (tmp_path / "s").iterdir()) == sorted(names)    # 임시 파일이 안 남는다


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    d = tmp_path_factory.mktemp("grab")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env |= {"CMV_TEST_HIDE": "1", "ONEVIEW_NOAUDIO": "1", "ONEVIEW_SETTINGS_DIR": str(d / "s"),
            "ONEVIEW_THUMB_DIR": str(d / "t"), "ONEVIEW_CACHE_DIR": str(d / "c")}
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("framegrab_probe.py")), str(d)],
                       capture_output=True, text=True, timeout=280, env=env)
    lines = [x for x in r.stdout.splitlines() if x.startswith("{")]
    if not lines:
        if "GL 초기화 실패" in r.stderr:
            pytest.skip("GL 을 쓸 수 없음")
        raise AssertionError(f"종료 {r.returncode}\n{r.stderr[-3000:]}")
    return json.loads(lines[-1])


@pytest.mark.parametrize("name", ["h264_bframes_24", "hevc10_30", "prores_60", "sar_4_3", "uhd_30"])
def test_video_frame_size_color(probe, name):
    r = probe["cases"][name]
    for want, pixels, shown, filename in r["frames"]:
        assert want == pixels == shown == filename, r["frames"]
    assert r["size"] == r["want_size"]
    assert r["color_vs_screen"] <= SCREEN_TOL and r["color_vs_source"] <= SOURCE_TOL, r


@pytest.mark.parametrize("deg", [90, 180, 270])
def test_rotation_metadata(probe, deg):
    r = probe[f"rot{deg}"]
    w, h = (640, 360) if deg == 180 else (360, 640)
    assert r["size"] == r["capture"] == r["pixel"][0] == r["actual"] == [w, h], r
    assert r["fbo_portrait"] == (h > w) and r["screen"] == [round(w / h, 3), True], r      # 화면비 그대로, 칸에 꽉 차게
    assert r["user_rotate"] == [round(h / w, 3), True], r
    assert f"{w}\u00d7{h}" in r["badge"] and f"{w}\u00d7{h}" in r["labels"], r
    assert len(set(r["frame"])) == 1 and r["color_vs_source"] <= SOURCE_TOL and r["screen_mean_diff"] <= 4, r
    assert r["pixel"][1] <= SCREEN_TOL and r["pixel"][2] and r["pan"] == [-40, -30], r


def test_rotation_elsewhere(probe):
    assert probe["rot_compare"] == [[0.562, True], [1.778, True]]
    assert probe["rot_fit_window"] == [0.562, True]
    capped = probe["rot_capped"]
    assert capped["fbo"] == [180, 320] and capped["native"] == [360, 640] and capped["screen"] == [0.562, True], capped
    assert probe["rot_thumb"] == [360, 640]
    assert all(abs(v - 0.56) <= 0.02 for v in probe["rot_popup"].values()), probe["rot_popup"]
    r = probe["rot_exif"]
    assert r["size"] == r["copy"] == [360, 640] and r["number"] == 5 and r["screen"] == [0.562, True], r


@pytest.mark.parametrize("name", ["seq_png", "seq_exr"])
def test_sequence(probe, name):
    r = probe[name]
    for want, pixels, shown in r["frames"]:
        assert want == pixels == shown, r["frames"]
    assert r["size"] == [640, 360] and r["color_vs_screen"] <= SCREEN_TOL, r
    assert r["names"][0] == ("shot_f000101.png" if name == "seq_png" else "beauty_f000101.png")


def test_reduced_cache_still_original_size(probe):
    r = probe["cache"]
    assert r["size"] == [640, 360] and len(set(r["frame"])) == 1 and r["view_kept"], r


def test_view_changes_do_not_leak(probe):
    assert probe["view_ignored"] and probe["collision"][0].endswith("_2.png")


def test_right_after_drag_step_pause(probe):
    bad = [x for x in probe["just"] if len(set(x[1:])) != 1]
    assert not bad, probe["just"]


def test_while_playing(probe):
    for key, r in probe["playing"].items():
        assert r["kept_playing"] and r["diff"], (key, r)
        assert all(abs(d) <= 1 for d in r["diff"]), (key, r)    # 재생 중 번호는 mpv 재생 위치라 ±1 까지


def test_compare_and_still_slot(probe):
    r = probe["compare"]
    assert r["name"].startswith("sar_f") and r["size"] == [640, 360] and len(set(r["frame"])) == 1, r
    assert probe["still_and_video"]["name"].startswith("h264_f")


def test_still_image_copy_keeps_alpha(probe):
    r = probe["still_copy"]
    assert r["size"] == [300, 200] and r["alpha"] and not r["capture_enabled"] and r["copy_enabled"], r
    assert r["px"][0][3] == 0 and r["px"][2] == [200, 40, 40, 255], r
    assert all(abs(a - b) <= 3 for a, b in zip(r["px"][1], (40, 200, 40, 128))), r
    assert probe["still_capture"]["saved"] == 0


def test_copy_frame_makes_no_file(probe):
    r = probe["copy"]
    assert r["size"] == [640, 360] and r["frame"] == [21, 21] and not r["alpha"] and r["new_files"] == 0, r
    assert "22" in r["osd"]


def test_shortcuts_viewer_only(probe):
    assert probe["keys"] == {"copy": 1, "save": 1, "browser_copy": 0, "browser_osd": False}


def test_copy_key_with_list_focus(probe):
    """[프레임 복사 횟수, 키가 위젯까지 내려간 횟수]: 파일 목록은 프레임 복사, 검색칸·썸네일·보드는 원래대로"""
    f = probe["focus"]
    assert f["clicked_list_has_focus"] and f["list"] == [1, 0], f
    assert f["search"] == f["browser"] == f["board"] == [0, 1], f


def test_subtitles_not_in_capture(probe):
    r = probe["subs"]
    assert r["screen_has_subs"] > 100 and r["capture_vs_clean"] <= SCREEN_TOL and r["screen_kept"] <= SCREEN_TOL, r


def test_names_failure_audio(probe):
    first, second, size = probe["names"]
    assert first.startswith("한글 映像テスト") and second.endswith("_2.png") and size <= framegrab.NAME_BYTES
    assert probe["fail"]["error"] != "NoneType" and probe["fail"]["status"]
    assert not probe["leftover_tmp"]
    assert probe["audio"] == {"capture_enabled": False, "copy_enabled": False}
