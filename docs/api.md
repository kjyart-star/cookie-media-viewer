# 공개 API (UI 작업용)

좌표 규칙: 위젯 좌표는 논리 픽셀(QPointF), 내부 계산은 장치 픽셀. 슬롯 번호는 0~3.
창이 뜨기 전 `Canvas.load` 는 보류되었다가 GL 초기화 뒤 실행된다.

## Canvas (`oneview.canvas.Canvas`, QOpenGLWidget)

신호: `viewChanged()` · `layoutChanged(str)` · `slotsChanged()` · `doubleClicked()` · `pixelHovered(dict|None)` · `activeSlotChanged(int)` · `slotPressed(int)`(왼쪽 클릭한 슬롯)

| 시그니처 | 설명 |
|---|---|
| `load(slot, source, fps=24.0)` | 경로(str/Path) 또는 `media.Sequence` 를 슬롯에 불러온다(정지 상태) |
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
| `step(delta)` | 프레임 이동(정지로 전환). ±1 은 mpv 프레임 스텝 |
| `time` / `duration` / `fps` / `frame` / `frame_count` | 현재 위치 등(기준 슬롯 = 불러온 첫 슬롯, 길이는 최대값) |
| `set_speed(v)` / `speed` | 배속 0.1~8 |
| `set_offset(slot, frames)` / `nudge_offset(slot, d)` / `offsets` | 슬롯별 프레임 오프셋 |
| `set_loop(on)` / `loop` | 반복(모든 슬롯이 끝나면 처음/A 로) |
| `set_ab(a, b)` / `clear_ab()` / `ab` | A-B 구간 반복(초) |
| `set_audio_slot(slot)` | 소리를 낼 슬롯(나머지 음소거) |
| `play_reverse()` / `jkl(±1)` / `direction` | 역재생(영상은 mpv play-direction, 시퀀스는 공통 시계로 직접 탐색) / J·L 동작(반복하면 1→2→4→8배) / 현재 방향 |
| `set_volume(0~100)` / `set_muted(on)` / `volume` / `muted` / `audio_slot` | 음량·전체 음소거(소리는 `audio_slot` 하나만) |
| `apply_new_player(slot)` | 새로 불러온 슬롯에 배속·음소거 적용(`canvas.slotsChanged` 에 연결해 사용) |

## Player (`oneview.player.Player`) — 슬롯 하나

`canvas.player(i)` 로 얻는다. 속성: `size`(표시 해상도) `fps` `duration` `time_pos` `frame`(mpv estimated-frame-number) `frame_count` `eof` `paused` `title` `source` `has_media`.
메서드: `set_volume(v)` `set_direction(±1)` `tracks('audio'|'sub')` `select_track(kind, id|None)` `add_subtitle(path)` `load(source, fps)` `play()` `pause()` `seek(sec)` `seek_frame(n)` `step(delta)` `speed`(setter) `set_loop(on)` `set_mute(on)`. 직접 `player.m` 으로 mpv 속성(오디오·자막 트랙 등)에 접근 가능.

## media (`oneview.media`, Qt·mpv 무관)

`classify(path) -> 'video'|'image'|'audio'|'unknown'` · `detect_sequence(path) -> Sequence|None`(같은 폴더 3장 이상) ·
`Sequence`: `first last count length missing label frame_files() path_for(n) start_index_of(path)` ·
`neighbors(path) -> (files, index)` · `step_neighbor(path, ±1)`(순환) · `natural_key(name)`.

## UI (`oneview.ui`)

`main_window.MainWindow`: `open_paths(paths, first_slot=None)`(파일·폴더, 폴더는 안의 시퀀스를 목록으로), `save_screenshot(path=None)`, `set_always_on_top(on)`(QWindow 플래그, GL 유지), `set_policy('always'|'ask'|'never')`(낱장→시퀀스), `step_entry(±1)`, `clear_slot(i)`, `replace_slot(i)`.
부품: `controls.ControlBar`(타임라인·버튼·`ColorPopup`), `timeline.Timeline`, `overlay.SlotOverlay`(슬롯 라벨·선택 테두리, 캡처에 안 들어감), `filepanel.FilePanel`, `entries.list_entries(folder)`(시퀀스 한 줄 묶기), `settings.make_settings()`(환경변수 `ONEVIEW_SETTINGS_DIR` 로 ini 위치 변경).
`__main__.OneViewApp.fileOpened(str)`: macOS 파일 열기 이벤트.
