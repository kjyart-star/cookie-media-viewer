"""화면 문구 표(키 -> (한국어, English)). 코드에는 한글 문구를 직접 쓰지 않고 tr("키") 로 읽는다.
언어 설정: auto(시스템 따라가기, 한국어가 아니면 English) / ko / en.
문구 추가: STR 에 한 줄. 동작(act.<id>, act.<id>.d)은 actions.py 의 동작 표와 짝이다."""
from __future__ import annotations

from PySide6.QtCore import QLocale

_lang = "ko"
_setting = "auto"


def system_lang() -> str:
    return "ko" if QLocale.system().name().lower().startswith("ko") else "en"


def set_language(setting: str) -> str:
    """setting: auto | ko | en. 실제로 쓰는 언어(ko/en)를 돌려준다."""
    global _lang, _setting
    _setting = setting if setting in ("auto", "ko", "en") else "auto"
    _lang = system_lang() if _setting == "auto" else _setting
    return _lang


def language() -> str:
    return _lang


def setting() -> str:
    return _setting


def tr(key: str, **kw) -> str:
    v = STR.get(key)
    s = key if v is None else (v[0] if _lang == "ko" else v[1])
    return s.format(**kw) if kw else s


def lang_name(code: str) -> str:
    return tr(f"lang.{code}")


STR: dict[str, tuple[str, str]] = {
    # ---- 메뉴 제목 ----
    "menu.file": ("파일", "File"),
    "menu.play": ("재생", "Playback"),
    "menu.view": ("보기", "View"),
    "menu.compare": ("비교", "Compare"),
    "menu.help": ("도움말", "Help"),
    "menu.file.d": ("파일을 열고 저장하고 설정을 바꿉니다.", "Open and save files, and change settings."),
    "menu.play.d": ("재생·탐색·배속·반복·소리 조작입니다.", "Playback, seeking, speed, repeat and audio controls."),
    "menu.view.d": ("확대·회전·채널·화면 표시를 바꿉니다.", "Zoom, rotation, channels and display options."),
    "menu.compare.d": ("레이아웃과 슬롯 비교 도구입니다.", "Layouts and slot comparison tools."),
    "menu.help.d": ("단축키 목록과 프로그램 정보입니다.", "Shortcut list and program information."),
    "sub.recent": ("최근 파일", "Recent Files"),
    "sub.recent.d": ("최근에 연 파일을 다시 엽니다.", "Reopen a recently opened file."),
    "sub.policy": ("낱장 열 때 시퀀스로", "Open Single Frame as Sequence"),
    "sub.policy.d": ("번호가 이어진 낱장 이미지를 열 때 시퀀스로 열지 정합니다.", "Choose whether a numbered image opens as a whole sequence."),
    "sub.speed": ("배속", "Speed"),
    "sub.speed.d": ("재생 속도를 고릅니다.", "Pick a playback speed."),
    "sub.loop": ("반복", "Repeat"),
    "sub.loop.d": ("재생이 끝났을 때의 동작을 고릅니다.", "Choose what happens when playback ends."),
    "sub.audio": ("오디오 트랙", "Audio Track"),
    "sub.audio.d": ("선택한 슬롯의 오디오 트랙을 고릅니다.", "Pick the audio track of the selected slot."),
    "sub.sub": ("자막 트랙", "Subtitle Track"),
    "sub.sub.d": ("선택한 슬롯의 자막 트랙을 고릅니다.", "Pick the subtitle track of the selected slot."),
    "sub.channel": ("채널", "Channel"),
    "sub.channel.d": ("보여 줄 색 채널을 고릅니다.", "Pick which color channel to show."),

    # ---- 파일 ----
    "act.open": ("열기…", "Open…"),
    "act.open.d": ("파일을 골라 선택한 슬롯에 엽니다.", "Open files into the selected slot."),
    "act.open_folder": ("폴더 열기…", "Open Folder…"),
    "act.open_folder.d": ("폴더의 파일·시퀀스를 목록에 올리고 첫 항목을 엽니다.", "List a folder's files and sequences and open the first one."),
    "act.policy_always": ("항상", "Always"),
    "act.policy_always.d": ("번호가 이어진 이미지는 늘 시퀀스로 엽니다.", "Always open numbered images as a sequence."),
    "act.policy_ask": ("묻기", "Ask"),
    "act.policy_ask.d": ("시퀀스로 열지 그때마다 묻습니다.", "Ask each time whether to open as a sequence."),
    "act.policy_never": ("안 함", "Never"),
    "act.policy_never.d": ("항상 낱장 하나만 엽니다.", "Always open the single file only."),
    "act.screenshot": ("스크린샷 저장", "Save Screenshot"),
    "act.screenshot.d": ("지금 합성된 화면을 PNG 로 저장합니다.", "Save the current composited view as a PNG."),
    "act.screenshot_dir": ("스크린샷 폴더 지정…", "Set Screenshot Folder…"),
    "act.screenshot_dir.d": ("스크린샷이 저장될 폴더를 정합니다.", "Choose where screenshots are saved."),
    "act.settings": ("설정…", "Settings…"),
    "act.settings.d": ("언어·시퀀스·기본 fps·슬롯 라벨 설정 창을 엽니다.", "Open language, sequence, default fps and slot label settings."),
    "act.keysettings": ("단축키 설정…", "Keyboard Shortcuts…"),
    "act.keysettings.d": ("프리셋을 고르고 동작별 단축키를 바꿉니다.", "Pick a preset and change the shortcut of each action."),
    "act.quit": ("종료", "Quit"),
    "act.quit.d": ("OneView 를 끝냅니다.", "Quit OneView."),

    # ---- 재생 ----
    "act.play_pause": ("재생 / 정지", "Play / Pause"),
    "act.play_pause.d": ("영상·시퀀스를 재생하거나 멈춥니다.", "Play or pause the video or sequence."),
    "act.play_rev": ("역재생", "Play Reverse"),
    "act.play_rev.d": ("거꾸로 재생합니다(반복하면 배속).", "Play backwards (repeat to speed up)."),
    "act.play_fwd": ("재생 (반복 누르면 배속)", "Play Forward (repeat to speed up)"),
    "act.play_fwd.d": ("앞으로 재생합니다(반복하면 배속).", "Play forwards (repeat to speed up)."),
    "act.pause": ("정지", "Pause"),
    "act.pause.d": ("재생을 멈춥니다.", "Stop playback."),
    "act.step_fwd": ("한 프레임 앞", "Next Frame"),
    "act.step_fwd.d": ("한 프레임 앞으로 갑니다.", "Step forward one frame."),
    "act.step_back": ("한 프레임 뒤", "Previous Frame"),
    "act.step_back.d": ("한 프레임 뒤로 갑니다.", "Step back one frame."),
    "act.seek_f5": ("5초 앞", "Forward 5 s"),
    "act.seek_f5.d": ("5초 앞으로 건너뜁니다.", "Skip forward 5 seconds."),
    "act.seek_b5": ("5초 뒤", "Back 5 s"),
    "act.seek_b5.d": ("5초 뒤로 건너뜁니다.", "Skip back 5 seconds."),
    "act.seek_f30": ("30초 앞", "Forward 30 s"),
    "act.seek_f30.d": ("30초 앞으로 건너뜁니다.", "Skip forward 30 seconds."),
    "act.seek_b30": ("30초 뒤", "Back 30 s"),
    "act.seek_b30.d": ("30초 뒤로 건너뜁니다.", "Skip back 30 seconds."),
    "act.seek_f60": ("1분 앞", "Forward 1 min"),
    "act.seek_f60.d": ("1분 앞으로 건너뜁니다.", "Skip forward one minute."),
    "act.seek_b60": ("1분 뒤", "Back 1 min"),
    "act.seek_b60.d": ("1분 뒤로 건너뜁니다.", "Skip back one minute."),
    "act.seek_start": ("처음", "Go to Start"),
    "act.seek_start.d": ("맨 처음 프레임으로 갑니다.", "Jump to the first frame."),
    "act.seek_end": ("끝", "Go to End"),
    "act.seek_end.d": ("맨 끝 프레임으로 갑니다.", "Jump to the last frame."),
    "act.speed_fast": ("배속 올림", "Faster"),
    "act.speed_fast.d": ("재생 속도를 한 단계 올립니다.", "Raise the playback speed one step."),
    "act.speed_slow": ("배속 내림", "Slower"),
    "act.speed_slow.d": ("재생 속도를 한 단계 내립니다.", "Lower the playback speed one step."),
    "act.speed_reset": ("배속 1x", "Normal Speed"),
    "act.speed_reset.d": ("재생 속도를 1배로 되돌립니다.", "Reset the playback speed to 1x."),
    "act.loop_none": ("반복 없음", "No Repeat"),
    "act.loop_none.d": ("끝에서 멈춥니다.", "Stop at the end."),
    "act.loop_one": ("한 개 반복", "Repeat One"),
    "act.loop_one.d": ("지금 파일을 처음부터 되풀이합니다.", "Loop the current file."),
    "act.loop_all": ("전체 반복", "Repeat All"),
    "act.loop_all.d": ("끝나면 폴더의 다음 파일로 넘어가 계속 재생합니다.", "At the end, continue with the next file in the folder."),
    "act.ab_a": ("A-B 시작", "A-B Start"),
    "act.ab_a.d": ("구간 반복의 시작점을 지금 위치로 정합니다.", "Set the loop start point at the current position."),
    "act.ab_b": ("A-B 끝", "A-B End"),
    "act.ab_b.d": ("구간 반복의 끝점을 지금 위치로 정합니다.", "Set the loop end point at the current position."),
    "act.ab_clear": ("A-B 해제", "Clear A-B"),
    "act.ab_clear.d": ("구간 반복을 해제합니다.", "Clear the A-B loop."),
    "act.mute": ("음소거", "Mute"),
    "act.mute.d": ("소리를 끄거나 켭니다.", "Mute or unmute the sound."),
    "act.vol_up": ("음량 올림", "Volume Up"),
    "act.vol_up.d": ("음량을 5% 올립니다.", "Raise the volume by 5%."),
    "act.vol_down": ("음량 내림", "Volume Down"),
    "act.vol_down.d": ("음량을 5% 내립니다.", "Lower the volume by 5%."),
    "act.load_sub": ("외부 자막 불러오기…", "Load Subtitle File…"),
    "act.load_sub.d": ("자막 파일을 골라 선택한 슬롯에 붙입니다.", "Attach a subtitle file to the selected slot."),
    "act.file_prev": ("이전 파일", "Previous File"),
    "act.file_prev.d": ("같은 폴더의 이전 파일로 갑니다(처음이면 마지막으로).", "Go to the previous file in the folder (wraps around)."),
    "act.file_next": ("다음 파일", "Next File"),
    "act.file_next.d": ("같은 폴더의 다음 파일로 갑니다(끝이면 처음으로).", "Go to the next file in the folder (wraps around)."),
    "act.img_prev": ("이미지: 이전 파일", "Image: Previous File"),
    "act.img_prev.d": ("정지 이미지를 볼 때 이전 파일로 갑니다.", "While viewing a still image, go to the previous file."),
    "act.img_next": ("이미지: 다음 파일", "Image: Next File"),
    "act.img_next.d": ("정지 이미지를 볼 때 다음 파일로 갑니다.", "While viewing a still image, go to the next file."),

    # ---- 보기 ----
    "act.fit": ("화면 맞춤", "Fit to Window"),
    "act.fit.d": ("이미지 전체가 보이게 맞춥니다.", "Fit the whole image in the window."),
    "act.actual": ("100%", "Actual Size (100%)"),
    "act.actual.d": ("원본 1픽셀을 화면 1픽셀로 봅니다.", "Show one image pixel per screen pixel."),
    "act.zoom_in": ("확대", "Zoom In"),
    "act.zoom_in.d": ("화면 중심 기준으로 확대합니다.", "Zoom in around the center."),
    "act.zoom_out": ("축소", "Zoom Out"),
    "act.zoom_out.d": ("화면 중심 기준으로 축소합니다.", "Zoom out around the center."),
    "act.rot_cw": ("시계 방향 회전", "Rotate Clockwise"),
    "act.rot_cw.d": ("90도 시계 방향으로 돌립니다.", "Rotate 90 degrees clockwise."),
    "act.rot_ccw": ("반시계 방향 회전", "Rotate Counterclockwise"),
    "act.rot_ccw.d": ("90도 반시계 방향으로 돌립니다.", "Rotate 90 degrees counterclockwise."),
    "act.flip_h": ("좌우 뒤집기", "Flip Horizontal"),
    "act.flip_h.d": ("화면을 좌우로 뒤집습니다.", "Mirror the image left to right."),
    "act.flip_v": ("상하 뒤집기", "Flip Vertical"),
    "act.flip_v.d": ("화면을 위아래로 뒤집습니다.", "Mirror the image top to bottom."),
    "act.ch_rgb": ("RGB", "RGB"),
    "act.ch_rgb.d": ("모든 색 채널을 그대로 봅니다.", "Show all color channels."),
    "act.ch_r": ("R", "R"),
    "act.ch_r.d": ("빨강 채널만 봅니다.", "Show the red channel only."),
    "act.ch_g": ("G", "G"),
    "act.ch_g.d": ("초록 채널만 봅니다.", "Show the green channel only."),
    "act.ch_b": ("B", "B"),
    "act.ch_b.d": ("파랑 채널만 봅니다.", "Show the blue channel only."),
    "act.ch_a": ("A", "A"),
    "act.ch_a.d": ("알파(투명도) 채널만 봅니다.", "Show the alpha channel only."),
    "act.ch_luma": ("휘도", "Luma"),
    "act.ch_luma.d": ("밝기(휘도)만 흑백으로 봅니다.", "Show brightness (luma) as grayscale."),
    "act.ch_cycle": ("채널 순환", "Cycle Channel"),
    "act.ch_cycle.d": ("RGB, R, G, B, A, 휘도 순으로 바꿉니다.", "Cycle through RGB, R, G, B, A and Luma."),
    "act.color_reset": ("노출·감마 초기화", "Reset Exposure / Gamma"),
    "act.color_reset.d": ("채널·노출·감마를 처음 값으로 되돌립니다.", "Reset channel, exposure and gamma."),
    "act.labels": ("슬롯 라벨 표시", "Show Slot Labels"),
    "act.labels.d": ("슬롯마다 파일 이름·해상도 라벨을 보입니다.", "Show a filename and resolution label on each slot."),
    "act.panel_toggle": ("파일 목록", "File List"),
    "act.panel_toggle.d": ("왼쪽 파일 목록을 접거나 폅니다.", "Show or hide the file list on the left."),
    "act.time_mode": ("프레임 번호로 표시", "Show Frame Numbers"),
    "act.time_mode.d": ("시간을 타임코드와 프레임 번호로 번갈아 보여 줍니다.", "Switch the time display between timecode and frame numbers."),
    "act.fullscreen": ("전체 화면", "Full Screen"),
    "act.fullscreen.d": ("전체 화면으로 들어가거나 나옵니다.", "Enter or leave full screen."),
    "act.ontop": ("항상 위", "Always on Top"),
    "act.ontop.d": ("다른 창 위에 항상 떠 있게 합니다.", "Keep this window above other windows."),
    "act.exit_fullscreen": ("전체 화면 나가기", "Exit Full Screen"),
    "act.exit_fullscreen.d": ("전체 화면에서 빠져나옵니다.", "Leave full screen."),

    # ---- 비교 ----
    "act.layout_single": ("단일", "Single"),
    "act.layout_single.d": ("선택한 슬롯 하나만 크게 봅니다.", "Show only the selected slot."),
    "act.layout_side": ("좌우", "Side by Side"),
    "act.layout_side.d": ("두 슬롯을 좌우로 나란히 봅니다.", "Show two slots side by side."),
    "act.layout_stack": ("상하", "Stacked"),
    "act.layout_stack.d": ("두 슬롯을 위아래로 나란히 봅니다.", "Show two slots one above the other."),
    "act.layout_quad": ("2x2", "2x2"),
    "act.layout_quad.d": ("네 슬롯을 격자로 봅니다.", "Show four slots in a grid."),
    "act.layout_wipe": ("와이프", "Wipe"),
    "act.layout_wipe.d": ("분할선을 끌어 두 슬롯을 겹쳐 비교합니다.", "Drag the divider to compare two slots."),
    "act.layout_diff": ("차이", "Difference"),
    "act.layout_diff.d": ("두 슬롯의 차이(|A-B|)를 증폭해 봅니다.", "Show the amplified difference |A-B| of two slots."),
    "act.layout_overlay": ("겹치기", "Overlay"),
    "act.layout_overlay.d": ("두 슬롯을 같은 자리에 겹쳐 두고 번갈아 봅니다.", "Stack two slots in place and flip between them."),
    "act.wipe_orient": ("와이프 가로 / 세로", "Wipe Horizontal / Vertical"),
    "act.wipe_orient.d": ("와이프 분할선의 방향을 바꿉니다.", "Switch the wipe divider direction."),
    "act.toggle_ab": ("A/B 전환", "Swap A/B"),
    "act.toggle_ab.d": ("겹치기에서 슬롯 1과 2를 바꿔 보입니다.", "In Overlay, swap which of slot 1 and 2 is shown."),
    "act.sync_view": ("확대·이동 동기", "Sync Zoom / Pan"),
    "act.sync_view.d": ("확대·이동을 모든 슬롯에 함께 적용합니다.", "Apply zoom and pan to all slots together."),
    "act.slot_1": ("슬롯 1 선택", "Select Slot 1"),
    "act.slot_1.d": ("슬롯 1을 소리·오프셋 대상으로 고릅니다.", "Select slot 1 as the target for audio and offset."),
    "act.slot_2": ("슬롯 2 선택", "Select Slot 2"),
    "act.slot_2.d": ("슬롯 2를 소리·오프셋 대상으로 고릅니다.", "Select slot 2 as the target for audio and offset."),
    "act.slot_3": ("슬롯 3 선택", "Select Slot 3"),
    "act.slot_3.d": ("슬롯 3을 소리·오프셋 대상으로 고릅니다.", "Select slot 3 as the target for audio and offset."),
    "act.slot_4": ("슬롯 4 선택", "Select Slot 4"),
    "act.slot_4.d": ("슬롯 4를 소리·오프셋 대상으로 고릅니다.", "Select slot 4 as the target for audio and offset."),
    "act.nudge_back": ("선택 슬롯 오프셋 -1프레임", "Slot Offset -1 Frame"),
    "act.nudge_back.d": ("선택한 슬롯을 한 프레임 일찍 보여 줍니다.", "Show the selected slot one frame earlier."),
    "act.nudge_fwd": ("선택 슬롯 오프셋 +1프레임", "Slot Offset +1 Frame"),
    "act.nudge_fwd.d": ("선택한 슬롯을 한 프레임 늦게 보여 줍니다.", "Show the selected slot one frame later."),
    "act.offset_reset": ("선택 슬롯 오프셋 초기화", "Reset Slot Offset"),
    "act.offset_reset.d": ("선택한 슬롯의 프레임 오프셋을 0으로 되돌립니다.", "Reset the selected slot's frame offset to 0."),
    "act.replace_slot": ("선택 슬롯 바꾸기…", "Replace Selected Slot…"),
    "act.replace_slot.d": ("선택한 슬롯에 다른 파일을 엽니다.", "Open a different file in the selected slot."),
    "act.clear_slot": ("선택 슬롯 비우기", "Clear Selected Slot"),
    "act.clear_slot.d": ("선택한 슬롯을 비웁니다.", "Empty the selected slot."),

    # ---- 도움말 ----
    "act.shortcut_list": ("단축키 목록", "Shortcut List"),
    "act.shortcut_list.d": ("지금 설정의 단축키를 한눈에 봅니다.", "See all shortcuts of the current setup at a glance."),
    "act.about": ("OneView 정보", "About OneView"),
    "act.about.d": ("프로그램 정보를 봅니다.", "Show program information."),

    # ---- 풍선·도움말 전용 ----
    "act.speed_set": ("배속", "Speed"),
    "act.speed_set.d": ("재생 속도를 0.1~8배 중에서 고릅니다.", "Pick a playback speed from 0.1x to 8x."),
    "act.loop_cycle": ("반복", "Repeat"),
    "act.loop_cycle.d": ("눌러서 없음 → 한 개 → 전체 반복으로 바꿉니다.", "Click to cycle No Repeat, Repeat One and Repeat All."),
    "act.volume": ("음량", "Volume"),
    "act.volume.d": ("소리 크기를 0~100%로 정합니다.", "Set the sound level from 0 to 100%."),
    "act.seq_fps": ("시퀀스 fps", "Sequence fps"),
    "act.seq_fps.d": ("시퀀스를 재생할 초당 프레임 수입니다(1~120).", "Frames per second used to play sequences (1-120)."),
    "act.timeline": ("타임라인", "Timeline"),
    "act.timeline.d": ("눌러서 또는 끌어서 원하는 프레임으로 이동합니다.", "Click or drag to jump to a frame."),
    "act.color_tools": ("색 도구", "Color Tools"),
    "act.color_tools.d": ("채널·노출·감마를 조절하는 창을 엽니다.", "Open the channel, exposure and gamma panel."),
    "act.exposure": ("노출", "Exposure"),
    "act.exposure.d": ("화면 밝기를 스톱 단위로 올리거나 내립니다.", "Brighten or darken the view in stops."),
    "act.gamma": ("감마", "Gamma"),
    "act.gamma.d": ("중간 톤의 밝기를 조절합니다.", "Adjust the brightness of midtones."),
    "act.slot_label": ("슬롯 라벨", "Slot Label"),
    "act.slot_label.d": ("슬롯 번호·파일 이름·해상도·오프셋을 보여 줍니다.", "Shows the slot number, filename, resolution and offset."),
    "act.panel_head": ("파일 목록", "File List"),
    "act.panel_head.d": ("지금 폴더의 파일과 시퀀스입니다. 더블클릭으로 열고 슬롯으로 끌어 놓을 수 있습니다.", "Files and sequences in this folder. Double-click to open or drag onto a slot."),
    "act.mouse_dblclick": ("더블클릭", "Double-click"),
    "act.mouse_dblclick.d": ("화면을 더블클릭하면 전체 화면으로 들어가거나 나옵니다.", "Double-click the view to enter or leave full screen."),
    "act.mouse_dblclick.k": ("더블클릭", "Double-click"),
    "act.mouse_select": ("슬롯 선택", "Select Slot"),
    "act.mouse_select.d": ("슬롯을 클릭하면 소리·오프셋 대상으로 선택됩니다.", "Click a slot to select it as the target for audio and offset."),
    "act.mouse_select.k": ("클릭", "Click"),
    "act.mouse_drop": ("끌어다 놓기", "Drag and Drop"),
    "act.mouse_drop.d": ("파일을 슬롯 위에 놓으면 그 슬롯에, 여러 개면 순서대로 채웁니다.", "Drop a file on a slot to fill it; several files fill slots in order."),
    "act.mouse_drop.k": ("끌어다 놓기", "Drag and Drop"),

    # ---- 상태 메시지·대화상자 ----
    "say.volume": ("음량 {v}%", "Volume {v}%"),
    "about.text": ("OneView 0.1\n영상·이미지·시퀀스 통합 비교 뷰어", "OneView 0.1\nVideo, image and sequence compare viewer"),
    "help.title": ("단축키", "Shortcuts"),
    "help.col.key": ("키", "Key"),
    "help.col.action": ("동작", "Action"),
    "help.preset": ("프리셋: {name}", "Preset: {name}"),
    "preset.potplayer": ("팟플레이어", "PotPlayer"),
    "preset.frame": ("프레임 검토", "Frame Review"),
}
