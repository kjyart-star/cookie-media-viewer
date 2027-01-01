"""동작 표: 모든 동작을 한 곳에 모은다. 메뉴·버튼 풍선·단축키·도움말 목록이 전부 이 표에서 만들어진다.

동작 하나를 더하려면(4줄):
  1. 아래 ACTIONS 에 `A("id", "메뉴경로", lambda w: w.메서드())` 한 줄
  1b. 기본 키는 ui/keytables.py 의 OS 별 표(WIN·MAC, 프레임 검토 덮어쓰기 WIN_FRAME·MAC_FRAME)에 각각 적는다(키 없으면 생략)
  2. ui/i18n.py 에 `"act.id"` (이름) 과 `"act.id.d"` (한 문장 설명) 의 ko/en
  3. 끝. 메뉴 항목·단축키·도움말·단축키 설정 창·풍선이 자동으로 따라온다.
메뉴 경로: "file" "play" "view" "compare" "help" 또는 "play/loop" 처럼 하위 메뉴. None 이면 메뉴에 안 나옴(풍선·도움말 전용).
키는 공백으로 구분(최대 3개,OS·프리셋마다 따로). ctx: any(항상) / still(정지 이미지일 때) / motion(영상·시퀀스일 때) / video(소리 나는 영상·오디오일 때, 같은 키의 다른 동작보다 먼저) / board(보드 화면일 때만, 같은 키의 다른 동작보다 먼저) / browser(썸네일 화면일 때만, 같은 키의 다른 동작보다 먼저) / model(3D 를 보는 화면에서만, 같은 키의 다른 동작보다 먼저).
"""
from __future__ import annotations

import html
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeySequence

from . import keytables, submenu
from .i18n import has, tr

ANY, STILL, MOTION, BOARD, BROWSER, VIDEO, MODEL = "any", "still", "motion", "board", "browser", "video", "model"
PRESETS = ("potplayer", "frame")
DEFAULT_PRESET = "potplayer"
MAX_KEYS = 3    # 음량: ↑ · ⇧↑ · =


@dataclass
class Action:
    id: str
    menu: str | None
    cb: Callable | None = None      # cb(window)
    ctx: str = ANY
    check: str | None = None        # None | "toggle" | 라디오 묶음 이름
    grp: str = ""                   # 도움말·설정 창의 묶음(기본: 메뉴 최상위)
    sep: bool = False               # 메뉴에서 앞에 구분선
    fixed: bool = False             # 키를 바꿀 수 없음(마우스 조작 안내 등)

    @property
    def group(self) -> str:
        return self.grp or (self.menu or "").split("/")[0]

    @property
    def name(self) -> str:
        return tr(f"act.{self.id}")

    @property
    def desc(self) -> str:
        return tr(f"act.{self.id}.d")

    @property
    def list_name(self) -> str:
        """단축키 목록·설정 창처럼 메뉴 문맥 없이 보이는 곳의 이름(앞말이 필요한 항목은 act.<id>.full)"""
        return tr(f"act.{self.id}.full") if has(f"act.{self.id}.full") else self.name


class Sep:
    def __init__(self, menu):
        self.menu = menu


class Sub:
    """동적으로 채우는 하위 메뉴 자리(최근 파일·트랙)"""

    def __init__(self, path, filler):
        self.path, self.filler = path, filler


def A(id, menu, cb=None, **kw) -> Action:
    return Action(id, menu, cb, **kw)


# 이 설치본의 OS: 기본 키는 그 OS 표 한 벌만 쓴다(CMV_KEYOS=mac|win 은 점검용 덮어쓰기)
KEY_OS = os.environ.get("CMV_KEYOS") or ("mac" if sys.platform == "darwin" else "win")
IS_MAC = KEY_OS == "mac"


def table_keys(os_name: str, aid: str, preset: str = DEFAULT_PRESET) -> tuple:
    """OS 표(keytables)에서 동작의 기본 키 문자열들(프리셋이 frame 이면 덮어쓴 것 우선)"""
    base, frame = keytables.TABLES[os_name]
    s = frame.get(aid, base.get(aid, "")) if preset == "frame" else base.get(aid, "")
    return tuple(s.split())


def _layout(k):
    return lambda w: w.canvas.set_layout(k)


def _slot(i):
    return lambda w: w.canvas.set_active_slot(i)


def _file(d):
    def run(w):
        if not getattr(w, "_key_repeat", False):
            w._hold_step = True
        w.step_entry(d)
    return run


def _volume(d):
    """↑/↓ 로 파일을 넘기며 꾹 누르는 중에 영상이 열려도 음량으로 바뀌지 않고 계속 넘긴다"""
    def run(w):
        if getattr(w, "_key_repeat", False) and getattr(w, "_hold_step", False):
            w.step_entry(-1 if d > 0 else 1)
        else:
            w._hold_step = False
            w.vol_step(d)
    return run


ACTIONS: list = [
    # ---------------- 파일 ----------------
    A("new_window", "file", lambda w: w.new_window()),
    Sep("file"),
    A("open", "file", lambda w: w.open_dialog()),
    A("open_folder", "file", lambda w: w.open_folder_dialog()),
    A("open_sequence", "file", lambda w: w.open_sequence_dialog()),
    Sub("file/recent", "_fill_recent"),
    Sep("file"),
    A("batch_rename", "file", lambda w: w.batch_rename()),
    A("rename_undo", "file", lambda w: w.undo_batch_rename()),
    A("file_undo", "file", lambda w: w.undo_file_move(), ctx=BROWSER),
    Sep("file"),
    A("policy_always", "file/policy", lambda w: w.set_policy("always"), check="policy"),
    A("policy_ask", "file/policy", lambda w: w.set_policy("ask"), check="policy"),
    A("policy_never", "file/policy", lambda w: w.set_policy("never"), check="policy"),
    Sep("file"),
    A("screenshot", "file", lambda w: w.save_screenshot()),
    A("frame_capture", "file", lambda w: w.framegrab.capture()),
    A("frame_copy", "file", lambda w: w.framegrab.copy()),
    A("screenshot_dir", "file", lambda w: w.choose_screenshot_dir()),
    A("shot_open", "file", lambda w: w.open_screenshot_dir()),
    Sep("file"),
    A("settings", "file", lambda w: w.show_settings()),
    A("keysettings", "file", lambda w: w.show_key_settings()),
    *([A("default_app", "file", lambda w: w.show_default_app())] if sys.platform == "darwin" else []),   # 맥 전용
    Sep("file"),
    A("quit", "file", lambda w: w.quit_app()),

    # ---------------- 재생 ----------------
    A("play_pause", "play", lambda w: w.toggle_play(), ctx=MOTION),
    A("play_rev", "play", lambda w: w.sync.jkl(-1), ctx=MOTION),
    A("play_fwd", "play", lambda w: w.sync.jkl(1), ctx=MOTION),
    A("pause", "play", lambda w: w.sync.pause(), ctx=MOTION),
    Sep("play"),
    A("step_fwd", "play", lambda w: w.sync.step(1), ctx=MOTION),
    A("step_back", "play", lambda w: w.sync.step(-1), ctx=MOTION),
    A("seek_f5", "play", lambda w: w.seek_by(5.0), ctx=MOTION),
    A("seek_b5", "play", lambda w: w.seek_by(-5.0), ctx=MOTION),
    A("seek_f30", "play", lambda w: w.seek_by(30.0), ctx=MOTION),
    A("seek_b30", "play", lambda w: w.seek_by(-30.0), ctx=MOTION),
    A("seek_f60", "play", lambda w: w.seek_by(60.0), ctx=MOTION),
    A("seek_b60", "play", lambda w: w.seek_by(-60.0), ctx=MOTION),
    A("seek_start", "play", lambda w: w.sync.seek_time(0.0), ctx=MOTION),
    A("seek_end", "play", lambda w: w.seek_end(), ctx=MOTION),
    Sep("play"),
    Sub("play/speed", "_fill_speed"),
    Sep("play/speed"),
    A("speed_fast", "play/speed", lambda w: w.speed_step(1), ctx=MOTION),
    A("speed_slow", "play/speed", lambda w: w.speed_step(-1), ctx=MOTION),
    A("speed_x2", "play/speed", lambda w: w.speed_mul(2.0), ctx=MOTION),
    A("speed_half", "play/speed", lambda w: w.speed_mul(0.5), ctx=MOTION),
    A("speed_up10", "play/speed", lambda w: w.speed_mul(1.1), ctx=MOTION),
    A("speed_down10", "play/speed", lambda w: w.speed_mul(0.9), ctx=MOTION),
    Sep("play/speed"),
    A("speed_reset", "play/speed", lambda w: w.set_speed(1.0), ctx=MOTION),
    A("speed_show", "play/speed", lambda w: w.show_speed(), ctx=MOTION),
    A("frame_all", "play", lambda w: w.set_all_frames(not w.all_frames_now()), check="toggle"),
    A("seq_cache", "play", lambda w: w.toggle_seq_cache(), ctx=MOTION, check="toggle"),
    A("seq_cache_orig", "play", lambda w: w.toggle_cache_original(), ctx=MOTION, check="toggle"),
    A("seq_fps_up", "play/speed", lambda w: w.seq_fps_step(1), ctx=MOTION),
    A("seq_fps_down", "play/speed", lambda w: w.seq_fps_step(-1), ctx=MOTION),
    A("goto", "play", lambda w: w.goto_position()),
    A("loop_none", "play/loop", lambda w: w.set_loop_mode(0), check="loop"),
    A("loop_one", "play/loop", lambda w: w.set_loop_mode(1), check="loop"),
    A("autonext", "play/loop", lambda w: w.set_autonext(not w.autonext), check="loop"),   # 단축키는 켜기/끄기, 메뉴는 고르기
    A("loop_all", "play/loop", lambda w: w.set_loop_mode(2), check="loop"),
    A("loop_pingpong", "play/loop", lambda w: w.set_loop_mode(3), check="loop"),
    Sep("play"),
    A("ab_a", "play", lambda w: w.mark_ab("a"), ctx=MOTION),
    A("ab_b", "play", lambda w: w.mark_ab("b"), ctx=MOTION),
    A("ab_clear", "play", lambda w: w.sync.clear_ab(), ctx=MOTION),
    Sep("play"),
    A("mute", "play", lambda w: w.toggle_mute(), check="toggle"),
    A("vol_up", "play", _volume(5), ctx=VIDEO),
    A("vol_down", "play", _volume(-5), ctx=VIDEO),
    Sub("play/audio", "_fill_audio"),
    Sub("play/sub", "_fill_sub"),
    A("load_sub", "play", lambda w: w.load_subtitle()),
    A("sub_toggle", "play/subview", lambda w: submenu.toggle(w), ctx=MOTION),
    A("sub_next", "play/subview", lambda w: submenu.next_track(w), ctx=MOTION),
    A("sub_settings", "play/subview", lambda w: submenu.settings(w)),
    Sep("play/subview"),
    A("sub_scale_down", "play/subview", lambda w: submenu.scale(w, -1), ctx=MOTION),
    A("sub_scale_up", "play/subview", lambda w: submenu.scale(w, 1), ctx=MOTION),
    A("sub_pos_up", "play/subview", lambda w: submenu.move(w, 1), ctx=MOTION),
    A("sub_pos_down", "play/subview", lambda w: submenu.move(w, -1), ctx=MOTION),
    A("sub_delay_minus", "play/subview", lambda w: submenu.delay(w, -1), ctx=MOTION),
    A("sub_delay_plus", "play/subview", lambda w: submenu.delay(w, 1), ctx=MOTION),
    A("sub_reset", "play/subview", lambda w: submenu.reset(w), ctx=MOTION),
    Sep("play"),
    A("file_prev", "play/playlist", _file(-1)),
    A("file_next", "play/playlist", _file(1)),
    A("playlist_repeat", None, lambda w: w.set_playlist_repeat(not w.controls.loop_mode == 2), grp="play"),   # 메뉴에는 loop_all 하나, 지정한 단축키용
    Sep("play/playlist"),
    A("stop_clear", "play/playlist", lambda w: w.stop_and_clear()),
    A("chapter_next", "play/chapters", lambda w: w.chapter_step(1), ctx=MOTION),
    A("chapter_prev", "play/chapters", lambda w: w.chapter_step(-1), ctx=MOTION),
    Sep("play/chapters"),
    Sub("play/chapters/list", "_fill_chapter_list"),
    # 정지 이미지를 볼 때만: 화살표·Space 로도 파일 넘김
    A("img_prev", None, lambda w: w.step_entry(-1), ctx=STILL, grp="play"),
    A("img_next", None, lambda w: w.step_entry(1), ctx=STILL, grp="play"),

    # ---------------- 보기 ----------------
    A("browser_toggle", "view", lambda w: w.toggle_browser()),
    A("mode_viewer", "view", lambda w: (w.set_seq_mode(False), w.show_viewer())),
    A("mode_browser", "view", lambda w: (w.set_seq_mode(False), w.show_browser())),
    A("mode_board", "view", lambda w: w.toggle_board()),
    A("mode_seq", "view", lambda w: w.show_seq()),
    A("kind_all", "view/kind", lambda w: w.set_kind_filter("all"), check="kind"),
    A("kind_image", "view/kind", lambda w: w.set_kind_filter("image"), check="kind"),
    A("kind_video", "view/kind", lambda w: w.set_kind_filter("video"), check="kind"),
    A("kind_model", "view/kind", lambda w: w.set_kind_filter("model"), check="kind"),
    Sep("view"),
    A("m3d_spin", "view/model", lambda w: w.model_call("spin"), ctx=MODEL, check="toggle"),
    A("m3d_home", "view/model", lambda w: w.model_call("home"), ctx=MODEL),
    A("m3d_fit", "view/model", lambda w: w.model_call("fit"), ctx=MODEL),
    A("m3d_grid", "view/model", lambda w: w.model_call("grid"), ctx=MODEL, check="toggle"),
    A("m3d_shade", "view/model", lambda w: w.model_call("shade"), ctx=MODEL),
    A("m3d_info", "view/model", lambda w: w.model_call("info"), ctx=MODEL, check="toggle"),
    Sep("view"),
    A("fit", "view", lambda w: w.fit_view()),
    A("actual", "view", lambda w: w.canvas.actual_size()),
    A("zoom_in", "view", lambda w: w.zoom_view(1.25)),
    A("zoom_out", "view", lambda w: w.zoom_view(1 / 1.25)),
    A("size_50", "view/size", lambda w: w.set_size_percent(50)),
    A("size_100", "view/size", lambda w: w.set_size_percent(100)),
    A("size_200", "view/size", lambda w: w.set_size_percent(200)),
    A("size_fit", "view/size", lambda w: w.canvas.fit()),
    A("fit_window", "view", lambda w: w.fit_window()),
    Sep("view"),
    A("rot_cw", "view/transform", lambda w: w.canvas.rotate(1)),
    A("rot_ccw", "view/transform", lambda w: w.canvas.rotate(-1)),
    A("flip_h", "view/transform", lambda w: w.canvas.flip_horizontal()),
    A("flip_v", "view/transform", lambda w: w.canvas.flip_vertical()),
    Sep("view/transform"),
    A("transform_reset", "view/transform", lambda w: w.transform_reset()),
    Sub("view/video", "_fill_video"),
    A("aspect_src", "view/aspect", lambda w: w.set_aspect("source"), check="aspect"),
    A("aspect_169", "view/aspect", lambda w: w.set_aspect("16:9"), check="aspect"),
    A("aspect_43", "view/aspect", lambda w: w.set_aspect("4:3"), check="aspect"),
    A("aspect_11", "view/aspect", lambda w: w.set_aspect("1:1"), check="aspect"),
    A("aspect_219", "view/aspect", lambda w: w.set_aspect("21:9"), check="aspect"),
    A("aspect_916", "view/aspect", lambda w: w.set_aspect("9:16"), check="aspect"),
    A("crop_none", "view/crop", lambda w: w.set_crop("none"), check="crop"),
    A("crop_169", "view/crop", lambda w: w.set_crop("16:9"), check="crop"),
    A("crop_43", "view/crop", lambda w: w.set_crop("4:3"), check="crop"),
    A("crop_11", "view/crop", lambda w: w.set_crop("1:1"), check="crop"),
    A("crop_235", "view/crop", lambda w: w.set_crop("2.35:1"), check="crop"),
    A("crop_916", "view/crop", lambda w: w.set_crop("9:16"), check="crop"),
    A("deinterlace", "view", lambda w: w.set_deinterlace(not w.deinterlace), check="toggle"),
    A("ch_rgb", "view/channel", lambda w: w.set_channel("rgb"), check="channel"),
    A("ch_r", "view/channel", lambda w: w.set_channel("r"), check="channel"),
    A("ch_g", "view/channel", lambda w: w.set_channel("g"), check="channel"),
    A("ch_b", "view/channel", lambda w: w.set_channel("b"), check="channel"),
    A("ch_a", "view/channel", lambda w: w.set_channel("a"), check="channel"),
    A("ch_luma", "view/channel", lambda w: w.set_channel("luma"), check="channel"),
    A("ch_cycle", "view", lambda w: w.set_channel(w.next_channel())),
    A("color_tools", "view", lambda w: w.controls.show_color()),     # 막대가 좁거나 숨어 색 단추가 없을 때도
    A("color_reset", "view", lambda w: w.reset_color()),
    Sep("view"),
    A("labels", "view", lambda w: w.toggle_labels(), check="toggle"),
    A("panel_toggle", "view", lambda w: w.set_panel(not w.panel_want), check="toggle"),
    A("sidebar_toggle", "view", lambda w: w.set_sidebar(not w.sidebar_want), check="toggle"),
    A("left_panes_toggle", "view", lambda w: w.toggle_left_panes()),
    A("panel_thumbs", "view", lambda w: w.set_panel_thumbs(not w.panel.thumbs_on), check="toggle"),
    A("panel_view_list", "view/panelview", lambda w: w.panel.br.set_view_mode("list"), check="panelview"),
    A("panel_view_small", "view/panelview", lambda w: w.panel.br.set_view_mode("small"), check="panelview"),
    A("panel_view_large", "view/panelview", lambda w: w.panel.br.set_view_mode("large"), check="panelview"),
    A("fmt_time_frame", "view/timefmt", lambda w: w.set_time_format("time_frame"), check="timefmt"),
    A("fmt_time", "view/timefmt", lambda w: w.set_time_format("time"), check="timefmt"),
    A("fmt_frame", "view/timefmt", lambda w: w.set_time_format("frame"), check="timefmt"),
    A("fmt_tc_frame", "view/timefmt", lambda w: w.set_time_format("tc_frame"), check="timefmt"),
    Sep("view/timefmt"),
    A("remaining", "view/timefmt", lambda w: w.set_remaining(not w.controls.remaining), check="toggle"),
    A("slot_frame", "view", lambda w: w.set_slot_frame(not w.overlay.show_frames), check="toggle"),
    A("osd", "view", lambda w: w.set_osd(not w.overlay.osd), check="toggle"),
    Sep("view"),
    A("fullscreen", "view", lambda w: w.toggle_fullscreen(), check="toggle"),
    A("compact_view", "view", lambda w: w.compact.toggle(), check="toggle"),
    A("ontop", "view", lambda w: w.set_always_on_top(not w.always_on_top), check="toggle"),
    A("exit_fullscreen", None, lambda w: w.escape(), grp="view"),

    # ---------------- 비교 ----------------
    A("layout_single", "compare", _layout("single"), check="layout"),
    A("layout_side", "compare", _layout("side"), check="layout"),
    A("layout_stack", "compare", _layout("stack"), check="layout"),
    A("layout_quad", "compare", _layout("quad"), check="layout"),
    A("layout_wipe", "compare", _layout("wipe"), check="layout"),
    A("layout_diff", "compare", _layout("diff"), check="layout"),
    A("layout_overlay", "compare", _layout("overlay"), check="layout"),
    Sep("compare"),
    A("wipe_orient", "compare", lambda w: w.canvas.toggle_wipe_orientation()),
    A("toggle_ab", "compare", lambda w: w.canvas.toggle_ab()),
    A("sync_view", "compare", lambda w: w.canvas.set_sync_view(not w.canvas.sync_view), check="toggle"),
    Sep("compare"),
    A("browser_compare", "compare", lambda w: w.browser.send_compare()),
    Sep("compare"),
    A("link_play", "compare", lambda w: w.set_link_play(not w.sync.linked), check="toggle"),
    A("swap_12", "compare/swap", lambda w: w.swap_slots(0, 1)),
    A("swap_13", "compare/swap", lambda w: w.swap_slots(0, 2)),
    A("swap_14", "compare/swap", lambda w: w.swap_slots(0, 3)),
    A("swap_23", "compare/swap", lambda w: w.swap_slots(1, 2)),
    A("swap_24", "compare/swap", lambda w: w.swap_slots(1, 3)),
    A("swap_34", "compare/swap", lambda w: w.swap_slots(2, 3)),
    Sep("compare"),
    A("slot_1", "compare", _slot(0)),
    A("slot_2", "compare", _slot(1)),
    A("slot_3", "compare", _slot(2)),
    A("slot_4", "compare", _slot(3)),
    A("nudge_back", "compare", lambda w: w.nudge(-1)),
    A("nudge_fwd", "compare", lambda w: w.nudge(1)),
    A("offset_reset", "compare", lambda w: w.sync.set_offset(w.canvas.active_slot, 0)),
    Sep("compare"),
    A("seq_open_single", "compare", lambda w: w.open_frame_single()),
    A("seq_reveal", "compare", lambda w: w.reveal_frame()),
    A("replace_slot", "compare", lambda w: w.replace_slot(w.canvas.active_slot)),
    A("clear_slot", "compare", lambda w: w.clear_slot(w.canvas.active_slot)),

    # ---------------- 보드 ----------------
    A("board_new", "board", lambda w: w.boards.new_tab(), ctx=BOARD),
    A("board_open", "board", lambda w: w.board.open_dialog(), ctx=BOARD),
    Sub("board/boardrecent", "_fill_board_recent"),
    A("board_save", "board", lambda w: w.board.save(), ctx=BOARD),
    A("board_save_as", "board", lambda w: w.board.save_as(), ctx=BOARD),
    Sep("board"),
    A("board_add", "board", lambda w: w.board.add_dialog(), ctx=BOARD),
    A("board_paste", "board", lambda w: w.board.paste(), ctx=BOARD),
    A("board_memo", "board", lambda w: w.board.add_memo(), ctx=BOARD),
    A("board_memo_edit", "board/boardedit", lambda w: w.board.edit_memo(), ctx=BOARD),
    A("board_snapshot", "board", lambda w: w.snapshot_to_board()),
    A("board_send", "board", lambda w: w.browser.send_board()),
    Sep("board"),
    A("board_undo", "board/boardedit", lambda w: w.board.step_undo(), ctx=BOARD),
    A("board_redo", "board/boardedit", lambda w: w.board.step_redo(), ctx=BOARD),
    Sep("board/boardedit"),
    A("board_select_all", "board/boardedit", lambda w: w.board.select_all(), ctx=BOARD),
    A("board_delete", "board/boardedit", lambda w: w.board.delete_selected(), ctx=BOARD),
    A("board_dup", "board/boardedit", lambda w: w.board.duplicate(), ctx=BOARD),
    Sep("board/boardedit"),
    A("board_front", "board/boardedit", lambda w: w.board.to_front(), ctx=BOARD),
    A("board_back", "board/boardedit", lambda w: w.board.to_back(), ctx=BOARD),
    Sep("board/boardedit"),
    A("board_flip_h", "board/boardedit", lambda w: w.board.flip(True), ctx=BOARD),
    A("board_flip_v", "board/boardedit", lambda w: w.board.flip(False), ctx=BOARD),
    A("board_rot_cw", "board/boardedit", lambda w: w.board.rotate_by(90), ctx=BOARD),
    A("board_rot_ccw", "board/boardedit", lambda w: w.board.rotate_by(-90), ctx=BOARD),
    A("board_rot_reset", "board/boardedit", lambda w: w.board.rotate_reset(), ctx=BOARD),
    A("board_pack", "board/boardarrange", lambda w: w.board.arrange_pack(), ctx=BOARD),
    A("board_grid", "board/boardarrange", lambda w: w.board.arrange_grid(), ctx=BOARD),
    A("board_same_h", "board/boardarrange", lambda w: w.board.same_height(), ctx=BOARD),
    A("board_same_w", "board/boardarrange", lambda w: w.board.same_width(), ctx=BOARD),
    A("board_fit", "board/boardzoom", lambda w: w.board.fit_all(), ctx=BOARD),
    A("board_fit_sel", "board/boardzoom", lambda w: w.board.fit_selection(), ctx=BOARD),
    A("board_actual", "board/boardzoom", lambda w: w.board.actual_size(), ctx=BOARD),
    A("board_zoom_in", "board/boardzoom", lambda w: w.board.zoom_by(1.25), ctx=BOARD),
    A("board_zoom_out", "board/boardzoom", lambda w: w.board.zoom_by(1 / 1.25), ctx=BOARD),
    A("board_gray", "board/boardzoom", lambda w: w.board.set_gray(not w.board.gray), ctx=BOARD, check="toggle"),
    A("board_bg_dark", "board/boardbg", lambda w: w.board.set_bg("dark"), check="boardbg"),
    A("board_bg_black", "board/boardbg", lambda w: w.board.set_bg("black"), check="boardbg"),
    A("board_bg_gray", "board/boardbg", lambda w: w.board.set_bg("gray"), check="boardbg"),
    A("board_draw", "board/boarddraw", lambda w: w.board.toggle_draw(), ctx=BOARD, check="toggle"),
    Sep("board/boarddraw"),
    A("board_draw_pen", "board/boarddraw", lambda w: w.board.set_tool("pen"), ctx=BOARD),
    A("board_draw_marker", "board/boarddraw", lambda w: w.board.set_tool("marker"), ctx=BOARD),
    A("board_draw_hl", "board/boarddraw", lambda w: w.board.set_tool("hl"), ctx=BOARD),
    A("board_draw_eraser", "board/boarddraw", lambda w: w.board.set_tool("eraser"), ctx=BOARD),
    Sep("board/boarddraw"),
    A("board_draw_thinner", "board/boarddraw", lambda w: w.board.step_width(-1), ctx=BOARD),
    A("board_draw_thicker", "board/boarddraw", lambda w: w.board.step_width(1), ctx=BOARD),
    Sep("board/boarddraw"),
    A("board_draw_clear", "board/boarddraw", lambda w: w.board.clear_ink(), ctx=BOARD),
    Sep("board"),
    A("board_popup", "board", lambda w: w.board.open_popup(), ctx=BOARD),
    A("board_open_viewer", "board", lambda w: w.board.open_selected(), ctx=BOARD),
    A("board_compare", "board", lambda w: w.board.send_compare(), ctx=BOARD),
    A("board_relink", "board", lambda w: w.board.relink(), ctx=BOARD),

    # ---------------- 도움말 ----------------
    A("shortcut_list", "help", lambda w: w.show_shortcuts()),
    A("check_update", "help", lambda w: w.updater.check(manual=True)),
    Sep("help"),
    Sub("help/language", "_fill_language"),
    Sep("help"),
    A("about", "help", lambda w: w.show_about()),

    # ---------------- 풍선·도움말 전용(메뉴에 없는 조작) ----------------
    A("speed_set", None, grp="play"),
    A("loop_cycle", None, grp="play"),
    A("volume", None, grp="play"),
    A("seq_fps", None, grp="play"),
    A("timeline", None, grp="play"),
    A("time_display", None, grp="view"),
    A("exposure", None, grp="view"),
    A("gamma", None, grp="view"),
    A("slot_label", None, grp="compare"),
    A("panel_head", None, grp="file"),
    A("panel_fav", None, grp="file"),
    A("panel_slot_open", None, grp="file"),
    A("panel_add_fav", None, grp="file"),
    A("sidebar_list", None, grp="view"),
    A("sidebar_tree", None, grp="view"),
    A("browser_back", None, grp="view", fixed=True),
    A("browser_forward", None, grp="view", fixed=True),
    A("browser_up", None, grp="view", fixed=True),
    A("browser_sort", None, grp="view"),
    A("browser_order", None, grp="view"),
    A("browser_names", None, grp="view"),
    A("browser_search", None, grp="view", fixed=True),
    A("browser_size", None, grp="view"),
    A("browser_slots", None, grp="view"),
    A("browser_open", None, grp="view", fixed=True),
    A("browser_reveal", None, grp="view"),
    A("browser_move", None, grp="view"),
    A("browser_copy", None, grp="view"),
    A("browser_rename", None, lambda w: w.browser_rename(), ctx=BROWSER, grp="view"),
    A("browser_trash", None, lambda w: w.browser_trash(), ctx=BROWSER, grp="view"),
    A("browser_refresh", None, lambda w: w.browser_call("reload"), ctx=BROWSER, grp="view"),
    A("browser_computer", None, grp="view"),
    A("browser_hidden", None, lambda w: w.browser_call("toggle_hidden"), ctx=BROWSER, grp="view"),
    A("browser_view_list", None, grp="view"),
    A("browser_view_grid", None, grp="view"),
    A("browser_path", None, grp="view"),
    A("browser_path_edit", None, lambda w: w.browser_call("edit_path"), ctx=BROWSER, grp="view"),
    A("browser_new_tab", None, lambda w: w.browser_call("new_tab"), ctx=BROWSER, grp="view"),
    A("browser_close_tab", None, lambda w: w.browser_call("close_tab"), ctx=BROWSER, grp="view"),
    A("browser_next_tab", None, lambda w: w.browser_call("next_tab"), ctx=BROWSER, grp="view"),
    A("browser_prev_tab", None, lambda w: w.browser_call("prev_tab"), ctx=BROWSER, grp="view"),
    A("board_close_tab", None, lambda w: w.boards.close_tab(), ctx=BOARD, grp="board"),
    A("board_next_tab", None, lambda w: w.boards.next_tab(), ctx=BOARD, grp="board"),
    A("board_prev_tab", None, lambda w: w.boards.prev_tab(), ctx=BOARD, grp="board"),
    A("mouse_dblclick", None, grp="view", fixed=True),
    A("mouse_open", None, grp="view", fixed=True),
    A("mouse_multi", None, grp="view", fixed=True),
    A("mouse_select", None, grp="compare", fixed=True),
    A("mouse_drop", None, grp="file", fixed=True),
    A("board_bg", None, grp="board"),
    A("board_stats", None, grp="board"),
    A("board_wheel", None, grp="board", fixed=True),
    A("board_pan", None, grp="board", fixed=True),
    A("board_marquee", None, grp="board", fixed=True),
    A("board_handles", None, grp="board", fixed=True),
    A("board_dblclick", None, grp="board", fixed=True),
    A("board_drop", None, grp="board", fixed=True),
]

BY_ID: dict[str, Action] = {a.id: a for a in ACTIONS if isinstance(a, Action)}
GROUPS = ("file", "play", "view", "compare", "board", "help")


# ---------------- 키 문자열 ----------------
def canon(s: str) -> str:
    """키 문자열을 Qt 표준 표기로. 못 읽으면 빈 문자열. (맥: Ctrl=⌘, Meta=⌃)"""
    if not s:
        return ""
    ks = QKeySequence(s, QKeySequence.PortableText)
    if ks.count() != 1:
        return ""
    return ks.toString(QKeySequence.PortableText)


def event_strings(key: int, mods) -> list[str]:
    """눌린 키 -> 일치를 시도할 키 문자열들(정확히 → 시프트 무시)"""
    if IS_MAC:      # 맥: Qt 의 Control = ⌘, Meta = ⌃ 를 따로 본다
        ctrl, meta = bool(mods & Qt.ControlModifier), bool(mods & Qt.MetaModifier)
    else:           # 윈도우: Win 키(Meta)는 Ctrl 과 같게 취급
        ctrl, meta = bool(mods & (Qt.ControlModifier | Qt.MetaModifier)), False
    alt = bool(mods & Qt.AltModifier)
    shift = bool(mods & Qt.ShiftModifier)

    def make(sh):
        m = Qt.KeyboardModifier(0)
        if ctrl:
            m |= Qt.ControlModifier
        if meta:
            m |= Qt.MetaModifier
        if alt:
            m |= Qt.AltModifier
        if sh:
            m |= Qt.ShiftModifier
        return QKeySequence(m.value | key).toString(QKeySequence.PortableText)

    out = [make(shift)]
    if shift and not (Qt.Key_A <= key <= Qt.Key_Z) and key < 0x01000000:
        out.append(make(False))  # +, ?, { 같은 기호는 시프트가 이미 글자에 들어 있다
    return out


# 한글 입력기 등으로 e.key() 가 글자 코드가 아닐 때 쓰는 물리 키 표(맥 kVK_ANSI_*, 윈도 VK_*)
_MAC = {0: "A", 1: "S", 2: "D", 3: "F", 4: "H", 5: "G", 6: "Z", 7: "X", 8: "C", 9: "V", 11: "B", 12: "Q",
        13: "W", 14: "E", 15: "R", 16: "Y", 17: "T", 18: "1", 19: "2", 20: "3", 21: "4", 22: "6", 23: "5",
        24: "=", 25: "9", 26: "7", 27: "-", 28: "8", 29: "0", 30: "]", 31: "O", 32: "U", 33: "[", 34: "I",
        35: "P", 37: "L", 38: "J", 39: "'", 40: "K", 41: ";", 42: "\\", 43: ",", 44: "/", 45: "N", 46: "M",
        47: ".", 49: "Space", 50: "`"}
_WIN = {0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/", 0xC0: "`", 0xDB: "[", 0xDC: "\\",
        0xDD: "]", 0xDE: "'"}


def event_key(e) -> int:
    """e.key() 가 라틴 글자·기호·특수키가 아니면(한글 자모 등) 물리 키 코드로 되돌린다."""
    k = e.key()
    # 맥에서 ⌥+글자는 ß ∑ 같은 다른 글자가 되어 올 수 있어 물리 키로 되돌린다
    opt_mac = sys.platform == "darwin" and bool(e.modifiers() & Qt.AltModifier) and 0x80 <= k < 0x01000000 and e.nativeVirtualKey() in _MAC
    if not opt_mac and (k < 0x100 or (0x01000000 <= k < 0x01ffffff)):
        return k
    nv = e.nativeVirtualKey()
    ch = None
    if sys.platform == "darwin":
        ch = _MAC.get(nv)
    elif sys.platform.startswith("win"):
        if 0x41 <= nv <= 0x5A or 0x30 <= nv <= 0x39:
            ch = chr(nv)
        else:
            ch = _WIN.get(nv)
    if ch:
        ks = QKeySequence(ch, QKeySequence.PortableText)
        if ks.count() == 1:
            return ks[0].key().value
    return k


_ARROWS = {"Left": "←", "Right": "→", "Up": "↑", "Down": "↓"}
_NAMES = {"Return": "Enter", "PgUp": "PageUp", "PgDown": "PageDown"}
_MAC_MODS = {"Ctrl": "⌘", "Alt": "⌥", "Shift": "⇧", "Meta": "⌃"}


def pretty(s: str, mac: bool | None = None) -> str:
    """화면에 보이는 키 표기(풍선·메뉴·도움말·설정 창 공통, 여기 한 곳에서 변환).
    방향키는 ← → ↑ ↓, Return 은 Enter. 맥은 ⌘ ⌥ ⇧ ⌃ 기호를 붙여 쓰고(⌘⇧C), 윈도우는 Ctrl+Shift+C 그대로."""
    mac = IS_MAC if mac is None else mac
    mods = []
    while True:
        for m in ("Ctrl", "Alt", "Shift", "Meta"):
            if s.startswith(m + "+") and len(s) > len(m) + 1:
                mods.append(m)
                s = s[len(m) + 1:]
                break
        else:
            break
    key = _ARROWS.get(s) or _NAMES.get(s, s)
    if mac:
        order = [m for m in ("Meta", "Alt", "Shift", "Ctrl") if m in mods]  # 맥 표준 순서 ⌃⌥⇧⌘
        return "".join(_MAC_MODS[m] for m in order) + key
    return "+".join(mods + [key])


def preset_label(p: str) -> str:
    """프리셋 이름. 기본 프리셋은 이 OS 용 이름(윈도우=팟플레이어식, 맥=macOS)"""
    return tr(f"preset.potplayer.{KEY_OS}") if p == DEFAULT_PRESET else tr(f"preset.{p}")


def fixed_text(aid: str) -> str:
    """바꿀 수 없는 조작(마우스·브라우저 고정 키)의 표기. 「Alt+←」 같은 키 조합은 맥에서 ⌥← 로 바꾼다."""
    s = tr(f"act.{aid}.k")
    return " / ".join(pretty(x) if "+" in x and not x.endswith("+") else x for x in s.split(" / "))


def conflicts_ctx(a: str, b: str) -> bool:
    if BOARD in (a, b) or BROWSER in (a, b):   # 보드·썸네일 키는 그 화면에서만 쓰이고 그곳에서 다른 동작보다 앞서므로 같은 화면끼리만 겹친다
        return a == b
    if MODEL in (a, b):                        # 3D 키는 3D 화면에서만: 그 화면에도 듣는 「항상」 동작과만 겹친다
        return a == b or ANY in (a, b)
    if VIDEO in (a, b):                        # 영상 키는 영상에서 같은 키의 (항상·영상·시퀀스) 동작보다 먼저 쓰인다
        return STILL not in (a, b)
    return a == ANY or b == ANY or a == b


# ---------------- 키 설정(프리셋 + 사용자 변경) ----------------
class KeyMap(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.preset = DEFAULT_PRESET
        self.over: dict[str, dict[str, list[str]]] = {p: {} for p in PRESETS}
        self._idx: dict | None = None

    # 저장·읽기
    def load(self, cfg):
        try:
            d = json.loads(str(cfg.value("keymap", "") or "{}"))
        except ValueError:
            d = {}
        p = d.get("preset", DEFAULT_PRESET)
        self.preset = p if p in PRESETS else DEFAULT_PRESET
        self.over = {pp: {k: [canon(x) for x in v if canon(x)][:MAX_KEYS]
                          for k, v in d.get("over", {}).get(pp, {}).items() if k in BY_ID}
                     for pp in PRESETS}
        self._idx = None
        self.changed.emit()

    def save(self, cfg):
        cfg.setValue("keymap", json.dumps({"preset": self.preset, "over": self.over}, ensure_ascii=False))
        cfg.sync()

    # 조회
    def default_keys(self, aid: str, preset: str | None = None) -> list[str]:
        return [canon(x) for x in table_keys(KEY_OS, aid, preset or self.preset) if canon(x)]

    def keys(self, aid: str, preset: str | None = None) -> list[str]:
        p = preset or self.preset
        if BY_ID[aid].fixed:
            return []
        o = self.over.get(p, {})
        if aid in o:
            return list(o[aid])
        # 사용자가 다른 동작에 새로 준 키는 (업데이트로 바뀐) 기본 키보다 먼저: 안 바꾼 동작의 기본 키에서 뺀다
        # (영상 동작에 준 키는 영상에서만 먼저 쓰이므로 다른 문맥의 기본 키는 그대로 둔다)
        me = BY_ID[aid].ctx
        claimed = {k for x, ks in o.items() if conflicts_ctx(BY_ID[x].ctx, me) and (BY_ID[x].ctx not in (VIDEO, MODEL) or me == BY_ID[x].ctx)
                   for k in ks if k not in self.default_keys(x, p)}
        return [k for k in self.default_keys(aid, p) if k not in claimed]

    def is_default(self, aid: str) -> bool:
        return aid not in self.over[self.preset]

    def key_text(self, aid: str) -> str:
        return "  /  ".join(pretty(k) for k in self.keys(aid))

    def first_key(self, aid: str) -> str:
        ks = self.keys(aid)
        return pretty(ks[0]) if ks else ""

    # 변경
    def set_preset(self, p: str):
        if p in PRESETS and p != self.preset:
            self.preset = p
            self._idx = None
            self.changed.emit()

    def set_keys(self, aid: str, keys: list[str]):
        keys = [canon(k) for k in keys if canon(k)][:MAX_KEYS]
        if keys == self.default_keys(aid):
            self.over[self.preset].pop(aid, None)
        else:
            self.over[self.preset][aid] = keys
        self._idx = None
        self.changed.emit()

    def reset(self, aid: str):
        self.over[self.preset].pop(aid, None)
        self._idx = None
        self.changed.emit()

    def reset_all(self):
        self.over[self.preset] = {}
        self._idx = None
        self.changed.emit()

    def conflicts(self, aid: str, key: str) -> list[str]:
        """같은 키를 이미 쓰는(문맥이 겹치는) 다른 동작 id"""
        key = canon(key)
        me = BY_ID[aid]
        mine = key in self.default_keys(aid)

        def layered(b):   # 기본표가 일부러 겹쳐 둔 것(↑ ↓ - = : 영상·오디오는 음량, 그 밖은 파일 이동·축소·확대)은 충돌이 아니다
            return mine and VIDEO in (me.ctx, b.ctx) and key in self.default_keys(b.id)

        return [b.id for b in BY_ID.values()
                if b.id != aid and not b.fixed and key in self.keys(b.id) and conflicts_ctx(me.ctx, b.ctx) and not layered(b)]

    def take(self, aid: str, key: str):
        """key 를 aid 에 주고, 겹치던 동작에서는 뺀다"""
        key = canon(key)
        for o in self.conflicts(aid, key):
            self.over[self.preset][o] = [k for k in self.keys(o) if k != key]
        cur = [k for k in self.keys(aid) if k != key][: MAX_KEYS - 1]
        self.set_keys(aid, cur + [key])

    # 키 입력 -> 동작
    def _index(self) -> dict:
        if self._idx is None:
            idx: dict[str, list[Action]] = {}
            for a in BY_ID.values():
                if a.cb is None:
                    continue
                for k in self.keys(a.id):
                    idx.setdefault(k, []).append(a)
            self._idx = idx
        return self._idx

    def lookup(self, strings: list[str], still: bool, board: bool = False, browser: bool = False,
               sound: bool = False, model: bool = False) -> Action | None:
        idx = self._index()
        want = BOARD if board else (BROWSER if browser else (MODEL if model else (STILL if still else MOTION)))
        wants = (VIDEO, want) if sound and want in (STILL, MOTION) else (want,)   # 활성 칸이 영상·오디오면 영상 키가 먼저
        # 「+」(숫자 키패드·Shift+=)에 따로 준 동작이 없으면 「=」 와 같은 키
        for s in [*strings, *(x[:-1] + "=" for x in strings if x.endswith("+"))]:
            cand = idx.get(s, [])
            for w in wants:  # 문맥이 딱 맞는 것 먼저(보드 화면에서는 보드 동작이 먼저, 뷰어 화면에서는 보드 동작을 안 쓴다)
                for a in cand:
                    if a.ctx == w:
                        return a
            if model:     # 3D 화면의 Space = 동작 재생/멈춤(정지 이미지의 「다음 파일」보다 먼저)
                for a in cand:
                    if a.id == "play_pause":
                        return a
            for a in cand:
                if a.ctx == ANY:
                    return a
            if model:     # ← → 는 정지 이미지처럼 이전·다음 파일
                for a in cand:
                    if a.ctx == STILL:
                        return a
        return None


KM = KeyMap()


# ---------------- 풍선 ----------------
def _html(name: str, desc: str, keys: str) -> str:
    """풍선 본문. 짧으면 한 줄, 길면 폭 380px 로 줄바꿈(Qt 기본은 너무 좁게 접는다)."""
    k = f" <span style='color:#e8a33d'>({html.escape(keys)})</span>" if keys else ""
    body = f"<b>{html.escape(name)}</b> — {html.escape(desc)}{k}"
    px = sum(12.5 if ord(c) > 0x2E80 else 6.8 for c in f"{name} — {desc} ({keys})")
    if px <= 420:
        return f"<div style='white-space:nowrap'>{body}</div>"
    return f"<table width='380'><tr><td>{body}</td></tr></table>"


def tip(aid: str, also: tuple = ()) -> str:
    """「이름 — 한 문장 설명 (현재 단축키)」. also 는 키만 더 보여 줄 다른 동작 id."""
    a = BY_ID[aid]
    keys = [KM.first_key(x) for x in (aid, *also)]
    keys = [k for k in keys if k]
    if a.fixed:
        keys = [fixed_text(aid)]
    return _html(a.name, a.desc, " / ".join(keys))


def plain_tip(name: str, desc: str, keys: str = "") -> str:
    return _html(name, desc, keys)
