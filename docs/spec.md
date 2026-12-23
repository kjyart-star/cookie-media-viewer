# 쿠키미디어 뷰어 설계 기준 (2026-12-22)

영상·이미지·이미지 시퀀스를 한 창에서 재생하고 비교하는 통합 뷰어. 맥(Apple Silicon)·윈도우(x64) 설치형. UI 문구는 한국어·English(설정에서 선택, 기본은 시스템 언어를 따라가며 한국어가 아니면 English).

## 구성

- Python 3.14 (uv), PySide6 6.12.x, libmpv 0.42 (python-mpv 1.0.8 의 렌더 컨텍스트), PyInstaller 6.22.x
- 재생 엔진은 mpv 하나. 영상·이미지·시퀀스 모두 mpv 가 디코딩한다.
- 화면은 QOpenGLWidget 하나(`Canvas`). 슬롯(최대 4개)마다 mpv 인스턴스 1개가 **FBO** 에 그리고(100% 이상 확대하면 원본 해상도, 작게 보이면 1/8~1/2 로 줄인 해상도, GL 텍스처 한계를 넘으면 한계 안으로 축소. 8bit 소스는 RGBA8, 그 이상은 RGBA16F), Canvas 의 GLSL 셰이더가 FBO 들을 합성한다. mpv render 는 `block_for_target_time=False`(GUI 스레드가 프레임 표시 시각을 기다리지 않음). 창 이동·리사이즈 성능은 `scripts/motionperf.py` 로 잰다.
- 확대·이동·채널·노출·감마·차이·와이프는 전부 Canvas 셰이더에서 한다(mpv 의 video-zoom 은 쓰지 않는다). 그래서 모든 슬롯이 같은 좌표계로 동기된다.
- mpv/ffmpeg 가 못 여는 포맷(카메라 RAW, 일부 HEIC·PSD)은 `decoders.py` 가 16비트 TIFF 로 풀어 캐시 폴더에 두고 그 파일을 mpv 에 넘긴다(rawpy, pillow-heif, psd-tools).

## 모듈 (src/oneview/)

| 파일 | 책임 |
|---|---|
| `media.py` | 확장자 분류(video/image/audio), 시퀀스 인식, 폴더 내 이웃 파일 목록. Qt·mpv 의존 없음, 단위 테스트 대상 |
| `decoders.py` | 폴백 디코딩 → 캐시 TIFF 경로 반환 |
| `player.py` | mpv 인스턴스 1개 + 렌더 컨텍스트 래퍼. load / play / pause / seek(초·프레임) / step / speed / 속성(길이·fps·해상도·현재 프레임) |
| `sync.py` | 슬롯들의 동기 제어: 모두 재생·정지·탐색·프레임 이동, 슬롯별 프레임 오프셋, 드리프트 보정, 반복·A-B 구간 |
| `canvas.py` | GL 합성: 레이아웃(단일 / 좌우 / 상하 / 2x2 / 와이프 / 차이 / 겹치기), 뷰 변환, 채널·노출·감마, 픽셀 값 읽기 |
| `ui/` | 메인 창, 하단 조작 막대·타임라인, 파일 목록 패널, 메뉴, 설정 저장. `ui/actions.py`(동작 표: 메뉴·풍선·단축키·도움말의 단일 원천), `ui/i18n.py`(문구 표 키→{ko,en}, `tr()`), `ui/keysettings.py`(단축키 설정 창), `ui/prefs.py`(설정 창) |
| `__main__.py` | 진입점. 명령줄 인자·파일 연결로 넘어온 경로 열기 |

## 기능

재생(영상·시퀀스 공통): 재생/정지, 프레임 앞뒤 이동, 5초·1분 이동, 타임라인 드래그(스크럽), 배속(0.1~8배), 역재생(시퀀스는 정확히, 영상은 mpv play-direction), 반복(없음/한 개/전체), A-B 구간 반복, 음량·음소거, 오디오 트랙·자막 트랙 선택, 외부 자막 불러오기, 스크린샷(현재 화면 PNG 저장), 전체 화면, 항상 위, 재생 목록(폴더의 다음/이전 파일), 최근 파일, 시간·프레임 표시(타임라인 왼쪽 = 현재 위치, 오른쪽 = 전체 길이. 형식: 시간+프레임(기본)/시간만/프레임만/타임코드+프레임, 남은 시간 표시, 숫자를 누르면 형식 순환, 시퀀스는 실제 파일 번호 병기, 타임라인 위 풍선에 그 지점의 시간·타임코드·프레임), 비교 중 슬롯 라벨에 슬롯별 현재 프레임(오프셋 반영, 설정으로 끔), 화면 위 큰 글씨 OSD(기본 끔, 스크린샷 제외).

이미지: 맞춤/100%/확대·축소(휠은 커서 기준, 최대 6400%, 400% 이상은 최근접 필터로 픽셀이 보이게), 드래그 이동, 90도 회전, 좌우·상하 뒤집기, 폴더 이전/다음, 애니메이션 GIF/WebP/APNG 재생, 정보(해상도·비트·크기), 커서 아래 픽셀 값(RGBA) 표시.

비교(영상·이미지·시퀀스를 섞어도 됨): 슬롯 1·2·4개. 레이아웃 = 좌우, 상하, 2x2, 와이프(드래그 분할선, 세로/가로), 차이(|A-B| x 증폭), 겹치기(A/B 를 키 하나로 순간 전환). 확대·이동은 모든 슬롯 동기(끄기 가능). 재생·탐색 동기, 슬롯별 프레임 오프셋(±1프레임). 슬롯마다 파일명 표시. 오디오는 선택한 슬롯 하나만.

시퀀스: 파일 하나를 열면 같은 폴더에서 `이름 + 구분자(. _ - 없음) + 숫자 + 확장자` 가 3장 이상 이어지면 시퀀스로 연다(설정 「시퀀스 처리」: 항상(기본)/묻기/안 함. 정책과 무관하게 낱장 하나로 보려면 우클릭 「낱장으로 열기」: Finder 격자 항목·뷰어 슬롯 메뉴). 옛 저장값 `ask` 는 새 기본값 `always` 로 옮겨진다. fps 지정(기본 24, 1~120), 프레임 범위 표시, 누락 프레임은 직전 프레임 유지 + 타임라인에 표시. 폴더를 끌어다 놓으면 안의 시퀀스들을 목록으로.


열기 자동 재생(설정 `open_autoplay`, 기본 켜짐): 모든 열기 경로(썸네일 클릭·화살표/PgUp·PgDn·파일·폴더 끌어다 놓기·파일/폴더 메뉴·명령행·Finder 「다음으로 열기」·최근 파일·비교로 보내기·보드에서 열기)는 `MainWindow._load_entries` 하나로 모이고, 영상·시퀀스·오디오가 들어 있으면 열린 직후 재생을 시작한다(여러 슬롯은 함께). 이미지 한 장은 해당 없음. 끄면 첫 화면에서 일시정지로 열린다. 열린 뒤 사용자가 정지한 것은 그대로 두고 끝에 닿으면 반복·다음 파일 설정을 따른다. 폴더를 「첫 파일부터」로 열면 첫 항목을 재생, 번호 이어진 이미지만 있는 폴더는 묻지 않고 시퀀스로 재생.

색(팟플레이어식 기본 조작에 맞춘 간단 기능): 채널 보기 R/G/B/A/휘도, 노출(스톱), 감마, 초기화.

입력: 끌어다 놓기(슬롯 위에 놓으면 그 슬롯, 여러 개면 순서대로 채움), 파일 연결(더블클릭으로 열기).

## 단축키

모든 동작은 `ui/actions.py` 의 동작 표 한 곳에 있고, 메뉴·버튼 풍선·단축키·도움말 목록이 여기서 만들어진다. 기본 프리셋은 「팟플레이어」(팟플레이어식 기본 조작), 두 번째는 「프레임 검토」. 파일 > 「단축키 설정…」 에서 프리셋 전환·동작별 키 변경(동작당 2개, 충돌 시 교체 여부 확인, 기본값 복원)을 하고 QSettings 에 저장한다. 근거와 원본 대조표는 `docs/potplayer-keys.md`.

팟플레이어 프리셋(영상·시퀀스): Space 재생/정지 · ←/→ 5초 · Ctrl+←/→ 30초 · Shift+←/→ 1분 · Shift+↑/↓ 또는 휠 음량(영상·오디오; 이미지·시퀀스에서 휠은 확대, Ctrl+휠은 항상 확대) · ↑/↓ 이전/다음 파일 · M 음소거 · Enter 전체 화면(Esc 로 나감) · F/D 한 프레임 앞/뒤 · X/C/Z 배속 느리게/빠르게/기본 · [ ] 구간 시작/끝, \ 구간 해제 · Backspace·Home 처음, End 끝 · PageUp/PageDown 이전/다음 파일 · Ctrl+E(Ctrl+S) 스크린샷 · F3/Ctrl+O 열기, F2 폴더 열기 · F6/Ctrl+B 파일 목록 · Ctrl+T 항상 위

정지 이미지(영상·시퀀스가 아닐 때): ←/→ = 이전/다음 파일(↑/↓ 는 모든 종류 공통으로 이전/다음 파일), Space = 다음 파일, PageUp/PageDown 도 이전/다음 파일. 폴더 끝에서 순환, 비교 중에는 선택한 슬롯의 파일만 넘긴다.

쿠키미디어 뷰어 고유 기능(팟플레이어 키와 겹치지 않게): Alt+5/6/7/8/9/0/- 레이아웃 단일/좌우/상하/2x2/와이프/차이/겹치기 · Alt+W 와이프 가로/세로 · Tab 겹치기 A/B 전환 · Ctrl+1~4 슬롯 선택 · Alt+Shift+←/→ 슬롯 오프셋 ∓1 · Alt+R/Alt+Shift+R 회전 · Ctrl+Z/Ctrl+P 좌우/상하 뒤집기 · Ctrl+Shift+C 채널 순환 · Ctrl+0 화면 맞춤 · 2 100% · +/- 확대/축소 · Alt+J 역재생

프레임 검토 프리셋: ←/→ 한 프레임 · ↑/↓ 이전/다음 파일(팟플레이어 프리셋과 같음) · 키를 꾹 누르면 150ms 마다 그때의 목적지 하나만 열고 마지막 것을 연다 · J/K/L 역재생/정지/재생 · Shift+←/→ 5초 (나머지는 팟플레이어 프리셋과 같음). 맥에서 Ctrl 은 Cmd.

한글 입력기가 켜져 있어도 동작하도록 글자 코드가 라틴 키가 아니면 물리 키 코드(nativeVirtualKey)로 처리한다.

## 지원 확장자

영상: mp4 m4v mov mkv webm avi wmv flv ts m2ts mts mpg mpeg vob ogv 3gp mxf f4v rm rmvb asf divx y4m
이미지: jpg jpeg png gif webp bmp tif tiff tga exr hdr dpx cin psd psb avif heic heif jxl jp2 j2k pbm pgm ppm pnm pfm sgi ico svg(가능하면) + RAW(cr2 cr3 nef arw dng raf orf rw2 pef srw)
오디오: mp3 wav flac m4a aac ogg opus (파형 없이 재생만)
목록에 없는 확장자도 mpv 로 일단 열어 본다.

## 규칙

- mpv 옵션: `vo=libmpv`, `hwdec=auto-safe`, `hr-seek=yes`, `keep-open=yes`, `image-display-duration=inf`, `osc=no`, `input-default-bindings=no`. Qt 초기화 뒤 `locale.setlocale(LC_NUMERIC, "C")`.
- FBO 크기에 devicePixelRatio 를 반영한다.
- libmpv 위치: 번들 앱에서는 앱 안의 라이브러리를 먼저 찾고, 개발 중에는 Homebrew(`/opt/homebrew/lib`).
- 배포: 맥은 PyInstaller `.app` + dylibbundler 로 libmpv 의존 묶기 + ad-hoc 서명 + `.dmg`. 윈도우는 GitHub Actions(windows-latest)에서 mpv 공식 libmpv zip 을 받아 PyInstaller onedir + Inno Setup.
- libmpv(Homebrew)는 GPL. 사내 사용 전제. 외부 배포 전에 LGPL 빌드로 바꿔야 한다.

## 썸네일 브라우저 (ui/browser.py · ui/thumbs.py)

폴더를 열거나 끌어다 놓으면 같은 창의 영상 자리에 썸네일 격자(브라우저)가 먼저 펼쳐진다(설정 「폴더를 열면」: 썸네일부터(기본) / 첫 파일부터). 파일 하나를 열면 뷰어로 바로 가고, Esc(또는 B, 조작 막대 격자 단추)로 그 폴더의 브라우저를 다시 펼치며 방금 보던 파일이 선택·스크롤되어 있다(5초 안이면 다시 나열하지 않음). 브라우저를 펼치면 재생은 멈추고 조작 막대는 숨는다.

- 격자 항목: 이미지·영상(대표 프레임 + 길이)·이미지 시퀀스(한 묶음, 첫 프레임 + 프레임 범위·장수)·오디오(아이콘)·하위 폴더(폴더 아이콘, 더블클릭으로 진입). 투명 이미지는 체크무늬 위에.
- 위쪽(한 줄: 왼쪽 이동·경로, 오른쪽 크기·정렬·이름·검색·개수·비교로 보내기·보드·뷰어로): 뒤로/앞으로/상위 폴더, 경로 조각(눌러서 이동, 좁으면 앞쪽을 「…」 메뉴로), 썸네일 크기 슬라이더(96~256), 정렬(이름·수정한 날짜·크기·종류 × 오름/내림, 폴더는 항상 앞), 파일명 표시, 이름 검색(Ctrl/Cmd+F, Esc 로 지움), 비교로 보내기, 뷰어로. 아래: 슬롯 받침(썸네일을 끌기 시작하면 나타나고 끝나면 사라진다. 놓으면 그 슬롯에 로드, 브라우저에 머묾).
- 조작: 방향키 이동, **한 번 클릭·Enter = 열기**(같은 자리에서 뷰어로. 폴더는 더블클릭·Enter 로 진입. 뷰어의 이전/다음 파일은 브라우저의 정렬·검색 순서), Cmd/Ctrl+클릭 선택·해제 토글, Shift+클릭 이름 순서 범위, 빈 곳 클릭·Esc 전체 해제(개수는 「N개 중 M개 선택」), 2~4장 선택 → 비교로 보내기(2장 좌우, 3~4장 2x2), 우클릭(열기·비교로 보내기·파인더/탐색기에서 보기·경로 복사), Backspace 상위, Alt+←/→ 뒤로/앞으로, F5 새로 고침.
- 나열은 스레드(QThreadPool)에서 하고 점진 표시(수천 개·네트워크 드라이브에서도 UI 가 안 멈춤). 시퀀스는 `media.detect_sequence` 와 같은 규칙(이름+구분자+숫자+확장자, 3장 이상)으로 한 번에 묶는다. 표시는 NFC, 여는 경로는 원본.
- 썸네일: 디스크 캐시 `decoders.cache_dir()/thumbs`(환경변수 `ONEVIEW_THUMB_DIR` 로 변경), 키 = 경로+수정시각+크기, 긴 변 256px JPEG(투명하면 PNG, 영상은 길이를 `.dur` 로), 400MB 넘으면 오래된 것부터 삭제. 이미지는 QImageReader(크기 지정 디코딩) → Pillow(HEIC 등) → rawpy 내장 미리보기 → 그래도 못 열면(EXR·HDR·DPX 등)·영상은 **mpv 헤드리스 인스턴스 1개**(vo=null + `screenshot-raw`, 영상은 10% 지점)로 뽑는다(배포본에 ffmpeg 실행 파일 없음). `ThumbManager.want(주인, 요청들)` 가 매번 대기 목록을 통째로 바꾸므로 보이는 항목이 먼저이고 스크롤하면 취소된다. 메모리에는 700장까지.
- **폴더 사이드바(0.2.2, ui/sidebar.py · ui/places.py)**: **메인 창 가로 스플리터 맨 왼쪽**(`MainWindow.splitter` = [사이드바][옛 파일 패널][화면 스택])에 놓여 썸네일·뷰어 화면 모두에서 보인다(보드·전체 화면에서는 숨김). 폭 조절·저장 `sb_width`, 끝까지 끌거나 Tab·F7·보기 > 「폴더 사이드바」·왼쪽 위 단추로 접기, 접힘 `sb_on`. 뷰어 중에 폴더를 누르면 썸네일 화면으로 돌아가 그 폴더를 보여 준다(`Browser(external_sidebar=True)`, 따로 쓰는 Browser 는 예전처럼 내부 스플리터). 위 목록 = 최근 폴더(최대 10) / 즐겨찾기(홈·문서·데스크탑·응용 프로그램(맥)·다운로드·동영상·사진 + 사용자 추가) / 위치(QStorageInfo 볼륨, 맥은 /Volumes·iCloud Drive·~/Library/CloudStorage, 윈도우는 드라이브·OneDrive; 구역 이름을 누르면 접힘 `sb_fold`), 아래 = QFileSystemModel 폴더 트리(폴더만·숨김 제외·지연 로딩·현재 폴더까지 펼침). 누르면 격자가 이동하고, 격자에서 이동하면 목록 강조·트리 선택이 따라온다. 즐겨찾기·최근 폴더는 뷰어 왼쪽 패널과 **같은 QSettings 키**(`pn_favs`, `pn_recent_dirs`)를 `places.py` 로 함께 쓴다. 추가: 격자·트리의 폴더 우클릭 「즐겨찾기에 추가」, 폴더를 사이드바로 끌어다 놓기(격자의 폴더는 `FOLDERS_MIME`, 파인더 폴더는 주소). 제거: 사용자 추가 항목 우클릭 「제거」. 없는 최근 폴더·빠진 볼륨은 목록에서 빠지고, 사라졌거나 권한 없는 즐겨찾기는 회색(눌러도 이동 안 함). 점검 `scripts/sidebartests.py`(uicheck 가 부름).
- 왼쪽 파일 목록 머리의 단추(또는 보기 > 「파일 목록에 작은 썸네일」)로 목록 항목마다 작은 썸네일을 켠다(같은 캐시·관리자).

## 재생·보기 메뉴 보완

재생: 위치로 가기(Ctrl+G: 1:23.5 · f120 · 00:01:23:12) · 배속 단계(×2, ×0.5, ×1.1, ×0.9, 1배 초기화, 현재 배속 표시, 하위 메뉴 머리에도 표시) · 재생 중단 후 목록 비우기 · 스크린샷 폴더 열기 · 재생 목록 하위 메뉴(이전/다음 파일, 영상 끝나면 다음 파일 자동 재생(설정 저장, 마지막이면 멈춤), 재생 목록 반복 = 전체 반복) · 챕터(다음/이전 Ctrl+PgDn/PgUp, 챕터 목록, 타임라인 눈금, 챕터가 없으면 흐리게).
보기: 크기 50·100·200%·맞춤 · 창을 영상 크기에 맞추기(단일 보기, Ctrl+Shift+F, 화면보다 크면 줄여 맞춤) · 비디오 트랙 선택 · 디인터레이스(Ctrl+Shift+D) · 회전·뒤집기 하위 메뉴(+초기화) · 화면비 강제(원본/16:9/4:3/1:1/21:9/9:16)·화면 자르기(없음/16:9/4:3/1:1/2.35:1/9:16)는 **선택 슬롯 기준**이며 Canvas 셰이더에서 처리(자르기 = 표시 영역의 가운데를 그 비율로, 새 파일을 열면 초기화).
비교: 칸 맞바꾸기(슬롯 1↔2 Alt+X·버튼·메뉴, 다른 쌍은 하위 메뉴, 2x2 에서는 슬롯 라벨을 다른 칸에 끌어 놓음. Player·FBO 를 바꿔 끼울 뿐 mpv 재로드가 없고 위치·오프셋·소리 슬롯이 내용을 따라감) · 재생 묶기(Alt+L, 기본 켬. 끄면 재생·탐색·프레임 이동이 선택 슬롯에만, 다시 켜면 그때의 위치 차이가 슬롯 오프셋으로 남음).
타임라인 끌기는 `sync.scrub_begin/scrub_to/scrub_end`(끄는 동안 키프레임, 놓으면 정확 탐색). 상태줄 해상도는 원본(`canvas.source_size`)과 실제 렌더(`display_size`)를 구분해 「축소 렌더 W×H」(`is_reduced`), 「GL 한계로 축소 표시」(`is_limited`)를 덧붙인다.
단축키 표기는 `actions.pretty()` 한 곳에서 바꾼다(← → ↑ ↓, 맥은 ⌘⌥⇧⌃ 기호, 윈도는 Ctrl+…). 메뉴 문맥 없이 보이는 목록에서는 `act.<id>.full` 이름(예: 「시퀀스로 열기: 항상」)을 쓴다.

## 레퍼런스 보드 (ui/board.py)

같은 창에서 **썸네일(Finder) / 뷰어 / 보드** 세 화면을 쓴다. **시작 화면은 마지막 폴더(`last_dir`)의 썸네일**(인자로 파일이 오면 뷰어, 폴더면 그 폴더). 썸네일을 한 번 클릭하면 같은 자리(스택)가 뷰어로 바뀌고, 뷰어를 더블클릭하거나 Esc(전체 화면이 아닐 때)를 누르면 썸네일로 돌아와 보던 파일이 선택·스크롤에 보인다(열자마자 이어진 더블클릭의 둘째 클릭은 무시). 전체 화면은 Enter·조작 막대 단추. 위쪽 전환 줄에는 **「보드」 토글 하나**만 있다(보드 ↔ Finder; Alt+3 도 같음, Alt+1/2·B 는 보기 메뉴·단축키로 유지). 보드 화면에서는 조작 막대·사이드바가 숨고 재생은 멈춘다. 옛 파일 패널(뷰어 왼쪽 작은 목록)은 기본 숨김(`panel_on` 기본 꺼짐, 보기 메뉴 「파일 목록」·F6 으로 켬). Tab = 사이드바 접기/펴기(겹치기 A/B 전환은 Ctrl+Tab 으로 옮김).

- **구성**: QGraphicsView 무한 캔버스(장면 ±5e6, 스크롤바 없음). 항목 = `BoardItem`(이미지·영상·시퀀스의 **스틸 한 장**; 위치=중심, 배율, 회전, 좌우·상하 뒤집기, z). 영상은 10% 지점, 시퀀스는 가운데 프레임, 한 변 최대 4096.
- **올리기**: 끌어다 놓기(파일 여러 개는 낱장 그대로, 폴더는 안의 시퀀스를 한 항목으로), 붙여 넣기(이미지 데이터·파일 경로·경로 글자), 썸네일 브라우저 「보드로 보내기」(단추·우클릭), 뷰어 「현재 화면을 보드로」(Alt+B, 합성 화면 스냅샷). 새 항목은 높이 360 으로 줄바꿈 배치해 올린 곳에 가운데를 맞추고, 비어 있던 보드면 전체 맞춤. 크기를 아직 모르는 영상·EXR 은 읽은 뒤 배치.
- **조작**: 이동, 모서리 핸들(비율 유지, 반대 모서리 고정)·회전 핸들(Shift 15도), 키 R/Shift+R 90도, Shift+H/V 뒤집기, Ctrl+]/[ 앞뒤, Ctrl+D 복제, Delete 삭제, Ctrl+A, 드래그 상자·Shift/Cmd 클릭, 다중 선택은 묶음으로 이동·크기(핸들)·뒤집기·회전. 모든 변경은 QUndoStack(Ctrl+Z / Ctrl+Shift+Z).
- **캔버스**: 휠 = 커서 기준 확대(0.02~32배), 가운데 버튼·Space+끌기 이동, Ctrl+0 전체 맞춤, Ctrl+9 선택 맞춤, 2 = 100%(선택 항목 원본 1픽셀=화면 1픽셀), +/-.
- **정렬**(선택, 없으면 전체; 회전은 0 으로): P 빈틈없이 채우기(`pack_layout`: 높이 중앙값 기준 줄 단위, 줄 끝 폭 맞춤, 마지막 줄은 늘이지 않음, 겹침·틈 0) / G 격자(`grid_layout`, 정사각 칸에 맞춤) / 같은 높이·같은 너비(중앙값).
- **창**: 항상 위(기존 Ctrl+T 와 같은 동작), 창 투명도 슬라이더 20~100%(보드 화면에서만 적용, 떠나면 불투명·값은 기억), 배경 어두운 회색(기본 #2b2b2f)/검정/중간 회색(설정 `board_bg`).
- **큰 이미지 다수**: 표시는 긴 변 256·512·1024·2048·4096 단계 축소본을 **화면 배율(devicePixelRatio 포함)에 맞는 단계만** 백그라운드(QThreadPool 3)에서 만들어 `PixCache`(700MB 한도, LRU)에 둔다. Qt 가 여는 포맷(jpg png bmp gif webp tif tga)은 크기 지정 디코딩(JPEG 은 디코더가 바로 축소), 그 밖(영상·EXR·시퀀스 프레임)은 `thumbs.grab_frame`(보드 전용 mpv 헤드리스 1개, 원본 해상도) 결과를 최근 3장만 메모리에 두고 단계로 만든다. RAW·HEIC·PSD·SVG 는 `decoders.fallback_decode` 를 거친다. 확대하면 원본 단계(최대 4096)를 읽고, 그 전까지는 있는 단계로 그린다.
- **저장**: `.cmvboard` JSON `{format, version, bg, view{cx,cy,zoom}, items[{path, rel, asset, kind, x, y, scale, rot, fx, fy, z, nat, name}]}`. 원본 파일 항목은 `path`(원본 문자열 그대로, NFD 포함)+`rel`(보드 파일 기준 상대 경로, 폴더를 옮겼을 때 대비). 클립보드·스냅샷은 `<이름>_assets/NNN.png` 에 저장하고 `asset` 으로 가리킨다(다른 이름으로 저장하면 에셋도 복사). 열 때 원본이 없으면 크기를 보존한 **자리 표시**(점선·「파일 없음」)로 남고, 우클릭·「파일 다시 연결…」(실행 취소 가능), 다시 저장해도 원래 경로를 잃지 않는다. 저장 안 된 변경(QUndoStack 가 깨끗하지 않음)이 있으면 새 보드·열기·창 닫기 때 저장/저장 안 함/취소를 묻고, 제목에 `*`. 최근 보드 10개(설정 `board_recent`).
- **뷰어 연동**: 항목 더블클릭(또는 Enter·「뷰어로 열기」) → 단일 보기로 열기, Esc 로 보드 복귀(보기 상태·선택 그대로, 보드를 그대로 두고 화면만 바꿈). 2~4장 선택 → 「비교로 보내기」(2장 좌우, 3~4장 2x2), 비교에서도 Esc 로 보드 복귀. 메모리 이미지는 캐시 폴더 `board_tmp/` 에 PNG 로 풀어 넘긴다.
- **단축키 문맥**: `actions.BOARD` 문맥은 보드 화면에서만 동작하고 같은 키의 다른 동작보다 먼저다(Ctrl+Z 가 뒤집기 대신 실행 취소, Ctrl+S 가 스크린샷 대신 보드 저장). 설정 창의 충돌 검사는 보드 키끼리만 본다. 보드 화면에서는 재생·비교 키가 막힌다.
- **넣지 않은 것**: 메모/텍스트, 색 추출, 자르기, 그룹/잠금, 링크.

## 뷰어 왼쪽 파일 패널 = 브라우저의 축소판 (ui/filepanel.py + Browser(compact=True))

패널은 `Browser(compact=True)` 하나를 감싼 껍질이다. 나열(스레드)·시퀀스 묶기(`media.group_sequences`)·썸네일 캐시·정렬·검색·우클릭 메뉴는 썸네일 브라우저와 같은 코드이고, 패널만의 것은 Browser 의 compact 분기에 있다.
- **머리**: 뒤로·앞으로·상위 폴더, 즐겨찾기/바로가기(★), 보기 방식 3종(목록·작은 썸네일·큰 썸네일) / 클릭 가능한 경로 조각(좁으면 앞쪽을 「…」 메뉴로) / 이름 검색 + 정렬(이름·날짜·크기·종류, 오름·내림, 폴더는 항상 앞).
- **즐겨찾기 메뉴**: 홈·데스크탑·문서·다운로드·동영상·사진, 연결된 볼륨(맥 /Volumes/*, 윈도우 드라이브), 최근 폴더(10개), 내 즐겨찾기(현재 폴더 추가·삭제). 저장 = QSettings `pn_favs` `pn_recent_dirs`.
- **조작**: 파일 한 번 클릭 = 선택 슬롯에 열기(Ctrl/Shift/Cmd 클릭은 다중 선택만), 폴더는 더블클릭·Enter 로 진입, 우클릭 = 열기·슬롯 N 에 열기·비교로 보내기·보드로 보내기·파인더/탐색기에서 보기·경로 복사·즐겨찾기에 추가(폴더). 열려 있는 항목은 강조(`Item.is_open`). 뷰어의 이전/다음 파일(PageUp/Down)은 패널이 그 폴더를 보여 주는 중이면 패널의 정렬·검색 순서, 아니면 폴더를 바로 나열한다(`MainWindow._neighbors`, 패널 이동은 건드리지 않음).
- **흐름 배치**: 목록은 열 최소 폭 190px 로 폭에 맞춰 1열→여러 열, 격자는 썸네일 64(작게)/128(크게) 기준으로 열 수가 폭에 따라 늘어난다(세로 스크롤바 폭을 미리 뺀다). 패널과 화면 사이 구분선(5px)을 끌어 조절하고 최대 창의 70%. 보기 방식은 `pn_mode`, 정렬은 `pn_sort` `pn_desc`, 폭은 `panel_width` 로 저장. 목록 보기에서는 썸네일을 요청하지 않고, 안 보이는 동안에도 요청하지 않는다.
- 브라우저/보드 화면에서는 패널이 숨고 뷰어로 돌아오면 복원(`panel_want`).

## 이름·버전·배포 (0.2.0)

- 화면 이름: ko 「쿠키미디어 뷰어」 / en 「Cookie Media Viewer」(`i18n` 의 `app.name`). 코드 패키지는 `src/oneview`(내부 이름), ASCII 이름 `APP_ID = "CookieMediaViewer"`(`oneview/__init__.py`)를 실행 파일·캐시 폴더·QSettings 조직/앱 이름에 쓴다. 버전은 `pyproject.toml` = `__version__`(테스트가 대조), `CMV_FAKE_VERSION` 환경변수는 업데이트 시험용 덮어쓰기.
- 맥 번들 `쿠키미디어 뷰어.app`(CFBundleName/DisplayName 한글, CFBundleExecutable `CookieMediaViewer`, 번들 ID `com.appleseed.cookiemediaviewer`). 윈도우: 설치 폴더 `...\CookieMediaViewer`, exe `CookieMediaViewer.exe`, 표시 이름·바로가기 한글, AppId 는 OneView 때와 같아 덮어 설치된다. `.iss` 는 UTF-8 BOM 이어야 한글이 읽힌다.
- 첫 실행 이전(`migrate.py`): 옛 QSettings(OneView/OneView)가 있고 새 설정이 비었으면 키를 전부 복사(`migrated_from` 표시), 캐시 폴더 `oneview` → `CookieMediaViewer` 로 이동. `ONEVIEW_SETTINGS_DIR` 를 쓰면(점검용) 설정 이전은 하지 않는다. 환경변수 이름 `ONEVIEW_*`·내부 MIME·`.cmvboard` 는 유지.
- 산출물: `CookieMediaViewer-<버전>-arm64.dmg`, `CookieMediaViewer-Setup-<버전>.exe`, `SHA256SUMS.txt`(`<sha256>  <파일 이름>` 줄).

## 설치본 검수 `--qa` (src/oneview/qa.py)

숨은 옵션 `--qa <미디어 폴더|-> <출력 폴더>`. 점검 본문은 `qa.QA.core(구역들)`(옛 selfcheck 본문: layouts·sync·seq·zoom·color·stills·quad·mixed·aspect·8k·huge·engine) 하나이고, `scripts/selfcheck.py` 는 전 구역, `--qa` 는 layouts·sync·seq·aspect·8k 만 돌린다. `qa.path_checks()`(한글·일본어·공백·괄호·NFD 경로를 mpv vo=null 로 열기)는 `scripts/pathcheck.py` 와 `--qa` 가 같이 쓴다. `--qa` 는 여기에 한글 경로 열기(창)·썸네일 브라우저(항목 수·썸네일 생성·빈 그림 아님)·보드(올리기·`.cmvboard` 저장/열기)·언어 전환·단축키 변경/복원을 더한다. 출력: 캡처 PNG, `result.json`(앱 버전·libmpv·hwdec·GL 정보·항목별 결과), `qa.log`. 종료 코드 0 = 필수 항목 전부 통과. GL 컨텍스트가 없으면(GPU 없는 CI) GL 이 필요한 구역을 「건너뜀」으로 기록한다. 미디어가 없으면 Pillow 로 최소 세트(시퀀스 3벌+큰 JPG)를 만들고 영상 대신 72장 시퀀스를 쓴다. 사용자 설정·캐시는 임시 폴더로 격리(`CMV_QA_PREFS=set|check` 와 `ONEVIEW_SETTINGS_DIR` 를 함께 주면 덮어 설치 뒤 단축키·언어 유지를 확인).

## 자동 업데이트 (src/oneview/updater.py, ui/update_ui.py)

- 대상: `https://api.github.com/repos/<UPDATE_REPO>/releases/latest`(`UPDATE_REPO = "kjyart-star/cookie-media-viewer"`, 환경변수 `CMV_UPDATE_URL` 로 릴리스 JSON 주소를 바꿀 수 있다). semver 비교(시험판 < 정식). 자산: 맥 `CookieMediaViewer-*-arm64.dmg`, 윈도우 `CookieMediaViewer-Setup-*.exe`, 해시 `SHA256SUMS.txt`(없으면 `SHA256SUMS*.txt`). 해시가 없거나 다르면 중단하고 파일 삭제.
- 네트워크는 urllib(타임아웃 15초)+QThread. 오류는 자동 확인이면 조용히, 수동 확인이면 알린다. 404·401·403(비공개 저장소·릴리스 없음·호출 한도) = 「업데이트 정보를 확인할 수 없습니다」.
- 설정: `update_auto`(기본 켜짐), `update_skip`(건너뛴 버전, 수동 확인은 무시), `update_last`(자동 확인은 24시간에 한 번). 시작 8초 뒤 자동 확인(`__main__`). 숨은 옵션 `--update-now` 는 시험용으로 묻지 않고 바로 내려받아 교체한다.
- 맥 교체: `hdiutil attach -nobrowse -readonly -mountpoint` → 앱을 현재 앱 옆 `.CookieMediaViewer-update.app` 로 `ditto` → `codesign --verify --deep --strict`·번들 ID·버전(현재보다 높음) 확인 → `hdiutil detach` → 분리 실행한 셸 스크립트(`updater.SWAP_SCRIPT`)가 앱 종료를 기다려 `현재 → 백업`, `새 앱 → 현재`로 바꾸고 `xattr -cr` 후 `open`, 실패하면 백업을 되돌린다. 쓰기 불가 위치·개발 실행이면 dmg 만 열어 안내한다. 로그: `~/Library/Logs/CookieMediaViewer-update.log`, 앱 쪽 `$TMPDIR/CookieMediaViewer-update.log`.
- 윈도우 교체: Setup exe 를 `/SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS` 로 분리 실행하고 앱을 끝낸다. 앱은 시작할 때 뮤텍스 `CookieMediaViewerMutex` 를 쥐고(`AppMutex`), `.iss` 의 AppId 는 그대로다.
