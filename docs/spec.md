# OneView 설계 기준 (2026-12-22)

영상·이미지·이미지 시퀀스를 한 창에서 재생하고 비교하는 통합 뷰어. 맥(Apple Silicon)·윈도우(x64) 설치형. UI 문구는 한국어·English(설정에서 선택, 기본은 시스템 언어를 따라가며 한국어가 아니면 English).

## 구성

- Python 3.14 (uv), PySide6 6.12.x, libmpv 0.42 (python-mpv 1.0.8 의 렌더 컨텍스트), PyInstaller 6.22.x
- 재생 엔진은 mpv 하나. 영상·이미지·시퀀스 모두 mpv 가 디코딩한다.
- 화면은 QOpenGLWidget 하나(`Canvas`). 슬롯(최대 4개)마다 mpv 인스턴스 1개가 **FBO** 에 그리고(100% 이상 확대하면 원본 해상도, 작게 보이면 1/8~1/2 로 줄인 해상도, GL 텍스처 한계를 넘으면 한계 안으로 축소. 8bit 소스는 RGBA8, 그 이상은 RGBA16F), Canvas 의 GLSL 셰이더가 FBO 들을 합성한다.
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

시퀀스: 파일 하나를 열면 같은 폴더에서 `이름 + 구분자(. _ - 없음) + 숫자 + 확장자` 가 3장 이상 이어지면 시퀀스로 묻고(설정: 항상/묻기/안 함) 재생. fps 지정(기본 24, 1~120), 프레임 범위 표시, 누락 프레임은 직전 프레임 유지 + 타임라인에 표시. 폴더를 끌어다 놓으면 안의 시퀀스들을 목록으로.

색(팟플레이어식 기본 조작에 맞춘 간단 기능): 채널 보기 R/G/B/A/휘도, 노출(스톱), 감마, 초기화.

입력: 끌어다 놓기(슬롯 위에 놓으면 그 슬롯, 여러 개면 순서대로 채움), 파일 연결(더블클릭으로 열기).

## 단축키

모든 동작은 `ui/actions.py` 의 동작 표 한 곳에 있고, 메뉴·버튼 풍선·단축키·도움말 목록이 여기서 만들어진다. 기본 프리셋은 「팟플레이어」(팟플레이어식 기본 조작), 두 번째는 「프레임 검토」. 파일 > 「단축키 설정…」 에서 프리셋 전환·동작별 키 변경(동작당 2개, 충돌 시 교체 여부 확인, 기본값 복원)을 하고 QSettings 에 저장한다. 근거와 원본 대조표는 `docs/potplayer-keys.md`.

팟플레이어 프리셋(영상·시퀀스): Space 재생/정지 · ←/→ 5초 · Ctrl+←/→ 30초 · Shift+←/→ 1분 · ↑/↓ 음량 · M 음소거 · Enter 전체 화면(Esc 로 나감) · F/D 한 프레임 앞/뒤 · X/C/Z 배속 느리게/빠르게/기본 · [ ] 구간 시작/끝, \ 구간 해제 · Backspace·Home 처음, End 끝 · PageUp/PageDown 이전/다음 파일 · Ctrl+E(Ctrl+S) 스크린샷 · F3/Ctrl+O 열기, F2 폴더 열기 · F6/Ctrl+B 파일 목록 · Ctrl+T 항상 위

정지 이미지(영상·시퀀스가 아닐 때): ←/→/↑/↓ = 이전/다음 파일, Space = 다음 파일, PageUp/PageDown 도 이전/다음 파일. 폴더 끝에서 순환, 비교 중에는 선택한 슬롯의 파일만 넘긴다.

OneView 고유 기능(팟플레이어 키와 겹치지 않게): Alt+5/6/7/8/9/0/- 레이아웃 단일/좌우/상하/2x2/와이프/차이/겹치기 · Alt+W 와이프 가로/세로 · Tab 겹치기 A/B 전환 · Ctrl+1~4 슬롯 선택 · Alt+Shift+←/→ 슬롯 오프셋 ∓1 · Alt+R/Alt+Shift+R 회전 · Ctrl+Z/Ctrl+P 좌우/상하 뒤집기 · Ctrl+Shift+C 채널 순환 · Ctrl+0 화면 맞춤 · 2 100% · +/- 확대/축소 · Alt+J 역재생

프레임 검토 프리셋: ←/→ 한 프레임 · ↑/↓ 이전/다음 파일 · J/K/L 역재생/정지/재생 · Shift+←/→ 5초 (나머지는 팟플레이어 프리셋과 같음). 맥에서 Ctrl 은 Cmd.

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
