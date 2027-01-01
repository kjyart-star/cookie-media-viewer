# 공개 API (UI 작업용)

좌표 규칙: 위젯 좌표는 논리 픽셀(QPointF), 내부 계산은 장치 픽셀. 슬롯 번호는 0~3.
창이 뜨기 전 `Canvas.load` 는 보류되었다가 GL 초기화 뒤 실행된다.

## Canvas (`oneview.canvas.Canvas`, QOpenGLWidget)

신호: `viewChanged()` · `layoutChanged(str)` · `slotsChanged()` · `doubleClicked()` · `pixelHovered(dict|None)` · `activeSlotChanged(int)` · `slotPressed(int)`(왼쪽 클릭한 슬롯)

| 시그니처 | 설명 |
|---|---|
| `load(slot, source, fps=24.0)` | 경로(str/Path) 또는 `media.Sequence` 를 슬롯에 불러온다(플레이어 자체는 정지 상태로 시작하고, 열기 자동 재생은 `MainWindow._load_entries` 가 `SyncController.start()` 로 건다) |
| `clear(slot)` | 슬롯 비우기 |
| `player(i) -> Player\|None` / `players() -> list` | 슬롯의 Player |
| `slot_count` | 불러온 마지막 슬롯 번호 + 1 |
| `shutdown()` | 종료 전 mpv·GL 해제(창 closeEvent 에서 호출) |
| `layout` / `set_layout(name)` | `single side stack quad wipe diff overlay`. 한글 이름은 `canvas.LAYOUTS` |
| `active_slot` / `set_active_slot(i)` | 단일·겹치기에서 보이는 슬롯 |
| `toggle_ab()` | 겹치기: 슬롯 0/1 전환 |
| `set_wipe(pos=None, vertical=None)` / `toggle_wipe_orientation()` | 와이프 분할선 위치(0~1)·방향. 선 근처 드래그로도 이동 |
| `set_diff_gain(g)` | 차이 레이아웃 증폭 배율 |
| `fit()` | 화면 맞춤(모든 슬롯 뷰 초기화) |
| `actual_size()` / `set_zoom_percent(p)` / `zoom_percent` | 100% / 지정 배율 / 현재 배율. 기준은 보이는 첫 슬롯(1픽셀=장치 1픽셀), 최대 6400% |
| `zoom_by(factor, anchor=None)` | anchor(위젯 좌표) 아래 점을 고정하고 확대. None 이면 중심 |
| `pan_by(dx, dy, anchor=None)` | 장치 픽셀만큼 이동(anchor 셀 기준) |
| `sync_view` / `set_sync_view(on)` | 확대·이동 동기(기본 켜짐). 끄면 커서가 있는 셀만 움직임 |
| `rotation` / `rotate(quarter_turns=1)` / `set_rotation(deg)` | 시계 방향 회전(0/90/180/270). 맞춤으로 초기화됨 |
| `flip_horizontal()` / `flip_vertical()` / `flips` | 뒤집기 토글 |
| `channel` / `set_channel(name)` / `cycle_channel()` | `rgb r g b a luma` (`CHANNEL_NAMES` 한글) |
| `exposure` / `set_exposure(stops)` / `gamma` / `set_gamma(g)` / `reset_color()` | 노출(스톱)·감마·초기화 |
| `source_size(i)` / `display_size(i)` | 슬롯 i 의 원본 표시 해상도 / 실제 렌더 FBO 크기. 화면에 작게 보이면 FBO 를 1/8·1/4·1/2 로 줄이고(100% 이상이면 원본), GL 한계(`gl_limit`, 보통 16384)를 넘으면 한계 안으로 줄인다(종횡비 유지) |
| `is_reduced(i)` / `is_limited(i)` / `gl_limit` | FBO 가 원본보다 작은가 / 원본이 GL 한계를 넘어 100% 에서도 줄여 보이는가(상태줄에 「축소 표시」를 알릴 때) / GL 한계 |
| `pixel_at(pos) -> dict\|None` | 위젯 좌표 아래 픽셀 `{slot, x, y, size, rgba(0~1 float 4개)}` |
| `cell_rects()` / `slot_at(pos)` / `wipe_pos` / `wipe_vertical` | 슬롯 라벨·클릭·드롭용: 셀 사각형(위젯 좌표, `[(슬롯, 둘째슬롯|-1, QRectF)]`), 위젯 좌표 아래 슬롯(와이프는 분할선 기준 0/1) |
| `grabFramebuffer()` | (Qt 기본) 현재 화면 QImage — 스크린샷용 |
| `frames_painted` | 그린 횟수(진단용) |

확대·이동은 "맞춤 대비 배율 + 정규화 중심" 으로 슬롯 공통 저장되어, 해상도가 다른 슬롯도 같은 영역을 본다.
회전·뒤집기·채널·노출·감마는 모든 슬롯에 공통 적용.

## SyncController (`oneview.sync.SyncController(canvas)`, QObject)

공통 시계 t(초). 슬롯 i 는 `t + offsets[i]/fps_i` 를 보여 준다. 100ms 마다 드리프트 보정·반복 처리.
신호: `changed()` (tick 마다 + 제어 직후) · `ended()` (반복 없이 끝에서 멈춤).

| 시그니처 | 설명 |
|---|---|
| `play()` / `pause()` / `toggle()` / `playing` | 재생·정지(끝에서 재생하면 처음부터) |
| `seek_time(t)` / `seek_relative(sec)` / `seek_frame(n)` | 절대 초 / 상대 초 / 프레임(0 기준) 이동 |
| `scrub_begin()` / `scrub_to(t)` / `scrub_end(t=None)` | 타임라인 스크럽: 끄는 동안 `scrub_to` 는 키프레임 탐색(빠름·근사), 놓을 때 `scrub_end` 가 정확 탐색 1회를 하고 끌기 전에 재생 중이었으면 이어서 재생 |
| `step(delta)` | 프레임 이동(정지로 전환). ±1 은 mpv 프레임 스텝 |
| `time` / `duration` / `fps` / `frame` / `frame_count` | 현재 위치 등(기준 슬롯 = 불러온 첫 슬롯, 길이는 최대값) |
| `set_speed(v)` / `speed` | 배속 0.1~8 |
| `set_offset(slot, frames)` / `nudge_offset(slot, d)` / `offsets` | 슬롯별 프레임 오프셋 |
| `set_loop(on)` / `loop` | 반복(모든 슬롯이 끝나면 처음/A 로) |
| `set_pingpong(on)` / `pingpong` | 핑퐁 반복(끝에서 거꾸로·처음에서 다시 앞으로, A-B 구간이면 그 안에서). `pingpong_turn(t, 방향, lo, hi, eps)` 가 방향 결정 순수 함수 |
| `fps_changed()` | 시퀀스 fps 를 바꾼 뒤(Player.reload_fps) 역재생 시계를 다시 맞춘다 |
| `set_ab(a, b)` / `clear_ab()` / `ab` | A-B 구간 반복(초) |
| `set_audio_slot(slot)` | 소리를 낼 슬롯(나머지 음소거) |
| `play_reverse()` / `jkl(±1)` / `direction` | 역재생(영상은 mpv play-direction, 시퀀스는 공통 시계로 직접 탐색) / J·L 동작(반복하면 1→2→4→8배) / 현재 방향 |
| `set_volume(0~100)` / `set_muted(on)` / `volume` / `muted` / `audio_slot` | 음량·전체 음소거(소리는 `audio_slot` 하나만) |
| `apply_new_player(slot)` | 새로 불러온 슬롯에 배속·음소거 적용(`canvas.slotsChanged` 에 연결해 사용) |

## Player (`oneview.player.Player`) — 슬롯 하나

GUI 스레드는 mpv 코어를 동기로 기다리지 않는다: `Player.m` 은 `_Props` 프록시로, 읽기는 `observe_property` 캐시, 쓰기는 `command_async("set")`, `loadfile`/`stop` 도 비동기(코어가 VO 의 render 를 최대 200ms 기다리는 동안 GUI 가 같이 멈추는 것을 막는다). 프레임 스텝은 작업 스레드가 한 번에 하나씩 보내고(`Player.step`), `Player.frame` 은 캐시된 time-pos×fps 로 계산한다. 새 프레임 신호는 크기를 아직 몰라도 `Canvas` 가 render 를 불러 준다. `Player.render` 는 `block_for_target_time=False` 로 부른다(기본 True 는 프레임 표시 시각까지 GUI 스레드를 막아 재생 중 이벤트 루프 지연이 중앙 30~65ms 였다).

`canvas.player(i)` 로 얻는다. 속성: `size`(표시 해상도) `fps` `duration` `time_pos` `frame`(mpv estimated-frame-number) `frame_count` `eof` `paused` `title` `source` `has_media`.
`native_size`(GL 한계 때문에 줄여 읽는 중이어도 원본 해상도) `high_depth`(8bit 초과 소스인가 — 아니면 FBO 를 RGBA8 로 잡는다).
메서드: `seek_fast(sec)`(키프레임 탐색) `set_volume(v)` `set_direction(±1)` `tracks('audio'|'sub')` `select_track(kind, id|None)` `add_subtitle(path)` `load(source, fps)` `play()` `pause()` `seek(sec)` `seek_frame(n)` `step(delta)` `speed`(setter) `set_loop(on)` `set_mute(on)` `reload_fps(fps)`(시퀀스 fps 만 바꿔 같은 프레임에서 재생 상태 그대로 다시 열기) `set_all_frames(on)`(모든 프레임 framedrop=no / 실시간 vo, 모듈 `player.FRAME_ALL` 이 종류별 기본). 직접 `player.m` 으로 mpv 속성(오디오·자막 트랙 등)에 접근 가능.

## media (`oneview.media`, Qt·mpv 무관)

`classify(path) -> 'video'|'image'|'audio'|'model'|'unknown'` · `detect_sequence(path) -> Sequence|None`(같은 폴더 3장 이상) ·
`Sequence`: `first last count length missing label frame_files() path_for(n) start_index_of(path)` ·
`neighbors(path) -> (files, index)` · `step_neighbor(path, ±1)`(순환) · `natural_key(name)`.

## UI (`oneview.ui`)

`main_window.MainWindow`: `open_paths(paths, first_slot=None)`(파일·폴더, 폴더는 안의 시퀀스를 목록으로), `save_screenshot(path=None)`, `set_always_on_top(on)`(QWindow 플래그, GL 유지), `set_policy('always'|'ask'|'never')`(낱장→시퀀스, 기본 `always`; 옛 저장값 ask 는 always 로 옮김), `set_open_autoplay(on)`(설정 `open_autoplay`, 기본 켜짐: 영상·시퀀스·오디오를 열면 바로 재생, 이미지 한 장은 해당 없음. 이후 사용자 정지는 유지), `_open_single(slot)`(우클릭 「낱장으로 열기」), `step_entry(±1)`, `clear_slot(i)`, `replace_slot(i)`.
부품: `controls.ControlBar`(타임라인·버튼·`ColorPopup`), `timeline.Timeline`, `overlay.SlotOverlay`(슬롯 라벨·선택 테두리, 캡처에 안 들어감), `filepanel.FilePanel`, `entries.list_entries(folder)`(시퀀스 한 줄 묶기), `settings.make_settings()`(환경변수 `ONEVIEW_SETTINGS_DIR` 로 ini 위치 변경).
`__main__.CookieApp.fileOpened(str)`: macOS 파일 열기 이벤트.
3D: `MainWindow.current_source()` `model_path` `model_view` `model_call("spin"|"grid"|"info"|"shade"|"home"|"fit")` `zoom_view(f)` `fit_view()`.
`model_view.ModelView`: `open(path)` `warm()` `close_model()` `shutdown()` `grab_image()` `retranslate()` `set_immersive(on)` `set_chrome(on)` `set_info(on)` `set_mode/set_view/set_grid/set_spin/set_background` `cancel_convert()`; 신호 `shown` `failed(code)` `fullscreenRequested`, `gl.doubleClicked`.
`model3d.load_model(path)` · `model3d.worker.Loader/load_sync` · `model3d.offscreen.Offscreen` · `model3d.blend.convert/read_cache/find_blender`.

## 동작 표·문구 표 (`ui/actions.py`, `ui/i18n.py`)

- `actions.ACTIONS`: `A(id, 메뉴경로, "키 키", lambda w: …, frame="프레임 검토 키", ctx=ANY|STILL|MOTION, check=None|"toggle"|묶음)` 한 줄이 동작 하나. `Sep(메뉴)` 구분선, `Sub(경로, 채움 메서드)` 동적 하위 메뉴. 메뉴 경로가 `None` 이면 풍선·도움말 전용.
- `ui/keytables.py`: OS 별 기본 키표 `WIN`·`MAC`(+프레임 검토 덮어쓰기 `WIN_FRAME`·`MAC_FRAME`). `actions.KEY_OS`/`IS_MAC`(점검용 `CMV_KEYOS`)·`table_keys(os, id, preset)`·`preset_label(p)`. `A(id, 메뉴경로, cb, ctx=…)` 에는 키를 적지 않는다.
- `actions.KM`(KeyMap): `keys(id)` `set_keys(id, [..])` `reset(id)` `reset_all()` `set_preset(name)` `conflicts(id, key)` `take(id, key)` `lookup(키 문자열들, still)`; 변경은 `changed` 신호, 저장은 `save(cfg)`(QSettings `keymap` JSON). `keys` 는 사용자가 다른 동작에 새로 준 키를 안 바꾼 동작의 기본 키에서 뺀다. `lookup` 은 `+` 에 걸린 동작이 없으면 `=` 로 찾는다. `conflicts` 는 기본표의 의도된 겹침(`↑` `↓` `-` `=`: 영상·오디오는 음량, 그 밖은 파일 이동·축소·확대)을 충돌로 치지 않는다.
- `actions.tip(id)` → 「이름 — 설명 (현재 키)」 풍선 HTML. `actions.event_key(e)` 는 한글 입력기 상태에서도 물리 키로 되돌린다.
- `i18n.tr("키", 값=…)`, `i18n.set_language("auto"|"ko"|"en")`. 동작 문구는 `act.<id>`(이름) · `act.<id>.d`(설명).
- `MainWindow.set_language(setting)` 는 메뉴를 다시 만들고 버튼·풍선·목록 머리를 즉시 갱신한다. `show_settings()` `show_key_settings()`.
- `ui/timefmt.py`(Qt 무관): `position(fr, n, fps, first, fmt, remaining) -> (현재, 전체)`, `hover(fr, n, fps, first)`, `fmt_time(sec)`, `FORMATS`. `ControlBar.time_fmt/remaining`, `Timeline.describe/hover_text(x)`, `SlotOverlay.show_frames/osd/show_osd(kind, text, frac, sub, level)/hide_osd/fullscreen`, `MainWindow.set_time_format/set_remaining/set_slot_frame/set_osd`.

## 썸네일·브라우저 (ui/browser.py, ui/thumbs.py)

- `thumbs.ThumbManager`(`thumbs.shared()`): `want(owner, [Req], priority)` 보이는 요청 목록을 통째로 교체(스크롤 취소), `pixmap(key)`, `failed(key)`, `durations`, `ready(key, QImage|None, 길이)` 신호, `stats`(made/cached/failed/mpv), `shutdown()`. `req_for(path, kind, mtime_ns, size)`, `thumb_dir()`(환경변수 `ONEVIEW_THUMB_DIR`), `decode_still(path)`.
- `browser.Browser`: `navigate(folder, select=None)` `show_folder(folder, select)` `reload()` `go_back/go_forward/go_up()` `set_sort(key, desc)` `set_filter(text)` `set_thumb_size(px)` `set_show_names(on)` `select_source(src)` `selected_items()` `entries_in_order()` `send_compare()`; 신호 `openRequested(Entry)` `compareRequested(list)` `viewerRequested` `slotDropped(slot, list)` `folderChanged`. 끌기 데이터 `ITEMS_MIME` = `[{"path","kind","seq"}]`, `entries_from_mime()`.
- `MainWindow`: `mode`("viewer"|"browser"|"board"), `show_browser(folder=None, select=None)`, `show_viewer()`, `show_start()`(마지막 폴더 Finder), `toggle_browser()`, `toggle_board()`, `back_to_browser()`(뷰어 더블클릭·Esc), `escape()`, `set_sidebar(on)`, `_layout_split()`(사이드바·패널 폭), `open_from_browser(entry)`, `send_compare(entries)`, `load_into_slot(slot, entries)`, `set_folder_open("thumbs"|"first")`, `set_panel_thumbs(on)`, `goto_position(text=None)`, `speed_mul(f)`, `stop_and_clear()`, `chapter_step(±1)`, `set_autonext(on)`, `set_playlist_repeat(on)`, `set_size_percent(p)`, `fit_window()`, `set_deinterlace(on)`, `transform_reset()`, `swap_slots(i, j)`, `set_link_play(on)`, `set_aspect(name)`, `set_crop(name)`. `timefmt.parse_position(text, fps, first)`.

## 엔진 추가 (Canvas·Sync)

- `Canvas.swap_slots(i, j)`(Player·FBO·뷰 매핑만 교환, mpv 재로드 없음) · `set_aspect(name, slot=None)` / `aspect_name(slot)`(`ASPECTS`: source 16:9 4:3 1:1 21:9 9:16) · `set_crop(name, slot=None)` / `crop_name(slot)`(`CROPS`: none 16:9 4:3 1:1 2.35:1 9:16). 슬롯 기본값은 선택 슬롯, 새로 `load` 하면 초기화. `source_rects`·`pixel_at`·확대 기준 크기는 화면비·자르기를 반영한 보이는 크기를 쓴다.
- `SyncController.set_linked(on)` / `linked`(재생 묶기. 풀면 재생·정지·탐색·프레임·스크럽·시간 표시가 선택 슬롯만, 다시 묶으면 위치 차이를 `offsets` 로) · `swap_slots(i, j)`(오프셋·소리 슬롯 교환) · `pause_all()` · `start()`(방금 연 미디어를 탐색 없이 처음부터 재생, 열기 자동 재생용).

## 보드 (ui/board.py)

- 순수 함수(Qt 무관): `flow_layout(sizes, max_w, gap)` `pack_layout(ratios, h0, aspect)` `grid_layout(n, cell, gap)` `level_for(px)`. 상수 `CAP`(4096) `LEVELS` `FILE_EXT`(`.cmvboard`) `BG_COLORS`.
- `Board(cfg, parent)`: `items()` `selected()` `targets()` `add_paths(paths, at=None)` `add_entries(entries)` `add_image(QImage, name)` `paste()` `paste_mime(md, image=None)` `drop_mime(md, scene_pos)` `add_memo(text=None)` `set_memo_text(item, text)` `edit_memo(item)` `set_gray(on)` `open_popup(item=None)`(`popup`: BoardPopup) `close_popup()` `build_menu(item)` `delete_selected()` `duplicate()` `to_front()/to_back()` `flip(horizontal)` `rotate_by(deg)` `rotate_reset()` `set_pos_size(item, center, sc, rot)` `arrange_pack()` `arrange_grid()` `same_height()` `same_width()` `fit_all()` `fit_selection()` `actual_size()` `zoom_by(f)` `set_bg(name)` `new_board()`(지금 판을 비움. 화면의 「새 보드」는 새 탭) `release()`(탭·창 닫을 때 신호 끊고 비움) `save()/save_as()/save_to(path)` `open_board(path)/load_from(path)` `relink_to(item, path)` `item_entry(item)` `open_selected()` `send_compare()` `confirm_discard()` `recent()` `loading()`(그림 대기 수), `undo`(QUndoStack), `dirty`, `title()`, `ask_save`(교체 가능한 저장 확인), `view`(BoardView: `zoom`, `set_zoom(z, anchor)`, `fit_rect`, `center_scene()`); 신호 `openRequested(Entry)` `compareRequested([Entry])` `changed` `message(str)` `topToggled(bool)` `newRequested` `openFileRequested(Path)`.
- `boardtabs.BoardTabs(cfg)`(`MainWindow.boards`): `current` `boards()` `new_tab()` `select(i)` `next_tab()` `prev_tab()` `close_tab(i=None)` `open_file(path)` `confirm_all()` `set_top(on)` `retranslate()` `release()`. 신호는 Board 와 같은 이름으로 전달.
- `windows`(창 목록): `all_windows()` `current(fallback)` `open_new(src)` `confirm_all()` `close_all()` `quit_all()` `no_ask()`. `MainWindow.new_window()` `quit_app()`.
- `BoardItem`: `src`(`Src`: key·path·kind·mem) `nat` `sc` `fx` `fy` `missing` `asset` `kind` `snap()/apply(state)` `dims()` `scene_rect()` `frame_rect()`.
- `thumbs.grab_frame(path, kind, max_side)` 원본 해상도 한 장(보드 전용 mpv 헤드리스), `thumbs.shutdown_grab()`.
- `media.group_sequences(folder, names) -> ([(Sequence, 멤버 이름)], 낱장 이름)` 시퀀스 묶기의 단일 규칙(`detect_sequence`·브라우저 공통).
- `MainWindow`: `mode`("viewer"|"browser"|"board"), `show_board()`, `board`(지금 탭의 Board), `send_to_board(entries)`, `snapshot_to_board()`, `board_open_entry(e)`, `board_compare(entries)`, `panel_want`. `actions.BOARD` 문맥, `KM.lookup(strings, still, board)`.

## 파일 패널 (ui/filepanel.py, browser.py compact)

- `Browser(compact=True)`: `set_view_mode("list"|"small"|"large")` `mode` `favorites()` `add_favorite(path=None)` `remove_favorite(path)` `recent_dirs()` `places()` `volumes()` `build_fav_menu()` `mark_open(sources)` `clear_view()`; 신호 `slotOpenRequested(slot, [Entry])` `viewModeChanged(mode)`. `ThumbDelegate.mode` = grid|list. `browser.badge_icon(kind)`.
- `FilePanel`: `br`(내부 Browser) `folder` `entries`(패널 순서의 Entry) `ready` `set_folder(folder)`(비동기 나열) `index_of(src)` `mark_current(sources)` `clear_list()` `thumbs_on` `set_thumbs(on)` `head`(경로 조각 위젯) `load(cfg)` `save(cfg)`; 신호 `openRequested` `compareRequested` `boardRequested` `slotOpenRequested`.
- `MainWindow._neighbors(src) -> (entries, index)`, `send_compare(entries, sync_panel=True)`, `panel_want`, 설정 키 `pn_*`.

- 전체 화면·OSD: `MainWindow.toggle_fullscreen()`(`_fs_enter/_fs_leave/_fs_idle`, `FS_IDLE_MS`=2500), `Canvas.set_letterbox_black(on)`, `MainWindow.seek_by(sec)`·`toggle_play()`·`set_osd(on)`(설정 `osd_on`, 기본 켜짐).
