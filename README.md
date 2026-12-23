# 쿠키미디어 뷰어 (Cookie Media Viewer)

영상·이미지·이미지 시퀀스를 한 창에서 재생하고 비교하는 통합 뷰어 (맥 Apple Silicon / 윈도우 x64). 화면 문구는 한국어·English(설정에서 선택, 기본은 시스템 언어). 설계는 `docs/spec.md`.

> 이전 이름은 OneView 0.1 입니다. 0.2.0 으로 처음 실행하면 옛 설정과 캐시 폴더를 새 위치로 한 번 옮깁니다(`.cmvboard` 보드 파일은 그대로 열립니다).

## 기능

- **뷰어**: 영상·이미지·시퀀스를 최대 4칸에 불러와 좌우·상하·2x2·와이프·차이·겹치기로 비교. 모든 칸이 같은 시각에 맞춰 탐색·프레임 이동·재생되고(칸별 오프셋 가능), 확대(최대 6400%)·이동·회전·뒤집기·채널·노출·감마·화면비 강제·자르기가 칸마다 같은 좌표로 맞습니다. 8K·16K·파노라마 이미지, 카메라 RAW·HEIC·PSD·EXR 도 엽니다.
- **썸네일 브라우저**: 폴더를 격자로 보면서 영상·이미지·시퀀스(번호 이어진 파일은 한 묶음)를 한 번 클릭으로 열기(영상·시퀀스는 열자마자 재생, 설정에서 끔. 번호 이어진 이미지는 시퀀스로 열고 낱장은 우클릭 「낱장으로 열기」). 정렬·검색·썸네일 크기·한글(자모 분리 포함) 이름·즐겨찾기. 뷰어 왼쪽 패널도 같은 브라우저의 축소판입니다.
- **폴더 사이드바**(`Tab`·`F7` 로 접기/펴기): 썸네일·뷰어 화면 왼쪽에 최근 폴더·즐겨찾기·위치(디스크·외장·클라우드)와 폴더 트리. 폴더를 끌어다 놓거나 우클릭해 즐겨찾기에 추가하며, 뷰어 왼쪽 패널과 같은 즐겨찾기를 씁니다.
- **보드**: 무한 캔버스에 사진·영상 한 장면·시퀀스를 올려 배치하는 레퍼런스 보드. 이동·크기·회전·뒤집기·정렬(빈틈없이 채우기·격자)·저장/불러오기(`.cmvboard`).
- 화면 전환: `Alt+1` 뷰어 · `Alt+2` 썸네일 · `Alt+3` 보드.

### 단축키

OS 마다 기본 키표가 따로 있고 설치본은 자기 OS 표만 씁니다. 윈도우 = 팟플레이어 기준(`docs/shortcuts-windows.md`: Ctrl/Alt/F 키, 전체 화면 Enter·F11), 맥 = 맥 관례(`docs/shortcuts-mac.md`: ⌘/⌥ 중심, 전체 화면 Enter·⌃⌘F). 파일 > 「단축키 설정…」 에서 프리셋(기본 / 프레임 검토)을 고르고 동작마다 키 2개까지 바꿀 수 있습니다(그 OS 표만 보임). 설정은 저장됩니다.

| 프리셋 | 성격 |
| --- | --- |
| 기본 | 그 OS 표. Space 재생/정지, ←/→ 5초, X/C/Z 배속, 전체 화면 Enter |
| 프레임 검토 | ←/→ 한 프레임, ↑/↓ 이전/다음 파일, J/K/L 역재생/정지/재생 |

비교 전용 키는 윈도우 표 기준 `Alt+5/6/7/8/9/0/-` 레이아웃, `Ctrl+1~4` 칸 선택 등이며 맥은 `Alt+1~7` 레이아웃, `⌥⌘1~4` 칸 선택입니다(각 키 문서 참고).

## 설치

### 맥
1. `CookieMediaViewer-<버전>-arm64.dmg` 를 열어 「쿠키미디어 뷰어」를 Applications 로 끌어다 놓는다.
2. 서명 없는 앱(ad-hoc)이라 그냥 열면 막힌다. **처음 열기 전에** 터미널에서 아래를 먼저 실행한다(내려받은 파일의 격리 표시 제거).
   ```
   xattr -cr "/Applications/쿠키미디어 뷰어.app"
   ```
   - 이미 한 번 열려다 경고를 닫았다면 그 경로가 막혀서, 위 명령을 실행해도 창이 뜨지 않을 수 있다. 그때는 「시스템 설정 → 개인정보 보호 및 보안」 맨 아래의 「그래도 열기」를 누르거나, 앱 이름을 바꿔(예: `Cookie.app`) 다시 연다.
3. libmpv 는 앱 안에 들어 있어 Homebrew 가 필요 없다.

### 윈도우
1. `CookieMediaViewer-Setup-<버전>.exe` 를 실행한다.
2. SmartScreen 이 「Windows의 PC 보호」를 띄우면 「추가 정보 → 실행」.
3. 설치 중 선택 항목: 바탕화면 바로가기, 영상·이미지 확장자의 「연결 프로그램」 등록(기본값 꺼짐). 설치 폴더는 `...\CookieMediaViewer`, 시작 메뉴·바탕화면 바로가기 이름은 「쿠키미디어 뷰어」.

## 자동 업데이트

- 시작하고 잠시 뒤 **하루에 한 번** 새 버전이 있는지 확인합니다(설정 > 「업데이트 자동 확인」에서 끌 수 있음). 도움말 > 「업데이트 확인…」 으로 언제든 직접 확인합니다.
- 새 버전이면 릴리스 노트와 함께 「지금 업데이트 / 나중에 / 이 버전 건너뛰기」를 묻고, 「지금 업데이트」를 누르면 진행률을 보이며 내려받아 **SHA256 을 검증**(릴리스의 `SHA256SUMS.txt`와 대조, 다르면 중단하고 파일 삭제)한 뒤 교체·재시작합니다.
  - 맥: dmg 를 열어 새 앱을 현재 앱 옆에 복사하고 코드서명을 확인한 뒤, 앱이 끝나면 교체하고 다시 실행합니다(교체가 실패하면 원래 앱으로 되돌림). 앱이 쓰기 불가한 위치에 있으면 dmg 를 열어 주니 직접 끌어다 놓으세요.
  - 윈도우: 설치 파일을 조용히 실행해 같은 자리에 덮어 설치하고 다시 실행합니다(설정 유지).
- **저장소가 공개여야 동작합니다.** 비공개이거나 릴리스가 없으면(404) 자동 확인은 조용히 넘어가고, 직접 확인하면 「업데이트 정보를 확인할 수 없습니다」가 나옵니다. 확인 대상은 `src/oneview/updater.py` 의 `UPDATE_REPO`(릴리스 자산: `CookieMediaViewer-<버전>-arm64.dmg`, `CookieMediaViewer-Setup-<버전>.exe`, `SHA256SUMS.txt`).

## 개발 실행

```
uv sync
brew install mpv        # 맥. 개발 중에는 Homebrew libmpv 를 쓴다
uv run python -m oneview [파일...]
uv run pytest
```

## 빌드

- 맥: `brew install mpv dylibbundler` 후 `scripts/build_mac.sh` → `dist/쿠키미디어 뷰어.app`, `dist/CookieMediaViewer-<버전>-arm64.dmg`, `dist/SHA256SUMS.txt`
  (PyInstaller → libmpv·의존 dylib 을 앱 안에 묶기 → `/opt/homebrew` 참조 0개 검사 → ad-hoc 서명 → dmg → 해시 파일)
- 윈도우: GitHub Actions `build-windows` (Actions 탭에서 수동 실행, 또는 `v*` 태그 push). 한글 경로 점검 → PyInstaller → 산출물 `--qa` → Inno Setup → 설치·실행·제거 시험 → `CookieMediaViewer-Setup-<버전>.exe` 와 `SHA256SUMS.txt` 를 artifact 로 올리고 태그면 릴리스에 첨부(맥이 올린 `SHA256SUMS.txt`가 있으면 줄을 합침). 설정은 `packaging/oneview.spec`(공용), `packaging/windows/oneview.iss`.
- 버전은 `pyproject.toml` 의 `version`(`src/oneview/__init__.py` 의 `__version__` 과 같아야 하며 테스트가 확인).
- 릴리스에는 맥 dmg·윈도우 Setup exe·`SHA256SUMS.txt` 세 가지를 올려야 자동 업데이트가 동작합니다.

## 점검

- `uv run pytest` · `uv run python scripts/uicheck.py <미디어 폴더> [출력]` · `uv run python scripts/selfcheck.py <미디어 폴더> [출력]` · `uv run python scripts/pathcheck.py`
- **설치본 검수(숨은 옵션)**: `쿠키미디어 뷰어 --qa <미디어 폴더 또는 -> <출력 폴더>` — 설치된 앱 안에서 레이아웃 캡처·동기 탐색·시퀀스·8K·종횡비·한글 경로 열기·썸네일 브라우저·보드·언어 전환·단축키를 실제 창으로 실행해 캡처 PNG 와 `result.json`(통과/실패, 앱·libmpv 버전, hwdec, GL 정보)을 쓰고 종료 코드(0 = 통과)로 알립니다. 미디어 폴더가 비어 있으면 Pillow 로 최소 세트를 만듭니다. 사용자 설정·캐시는 건드리지 않습니다. 점검 코드는 `src/oneview/qa.py`.

## 라이선스 주의

번들하는 libmpv(Homebrew·mpv-winbuild 빌드)는 GPL 이다. 사내 사용 전제이며, 외부 배포 전에 LGPL 빌드로 바꿔야 한다.
