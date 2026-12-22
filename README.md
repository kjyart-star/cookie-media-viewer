# OneView

영상·이미지·이미지 시퀀스를 한 창에서 재생하고 비교하는 통합 뷰어 (맥 Apple Silicon / 윈도우 x64). 설계는 `docs/spec.md`.

## 설치

### 맥
1. `OneView-<버전>-arm64.dmg` 를 열어 OneView 를 Applications 로 끌어다 놓는다.
2. 서명 없는 앱(ad-hoc)이라 처음엔 막힌다. 아래 중 하나로 연다.
   - 앱을 한 번 열려다 막힌 뒤 「시스템 설정 → 개인정보 보호 및 보안」 맨 아래의 「그래도 열기」
   - 또는 터미널에서 `xattr -cr /Applications/OneView.app`
3. libmpv 는 앱 안에 들어 있어 Homebrew 가 필요 없다.

### 윈도우
1. `OneView-Setup-<버전>.exe` 를 실행한다.
2. SmartScreen 이 「Windows의 PC 보호」를 띄우면 「추가 정보 → 실행」.
3. 설치 중 선택 항목: 바탕화면 바로가기, 영상·이미지 확장자의 「연결 프로그램」 등록(기본값 꺼짐).

## 개발 실행

```
uv sync
brew install mpv        # 맥. 개발 중에는 Homebrew libmpv 를 쓴다
uv run python -m oneview [파일...]
```

## 빌드

- 맥: `brew install mpv dylibbundler` 후 `scripts/build_mac.sh` → `dist/OneView.app`, `dist/OneView-<버전>-arm64.dmg`
  (PyInstaller → libmpv·의존 dylib 을 앱 안에 묶기 → `/opt/homebrew` 참조 0개 검사 → ad-hoc 서명 → dmg)
- 윈도우: GitHub Actions `build-windows` (Actions 탭에서 수동 실행, 또는 `v*` 태그 push). `OneView-Setup-<버전>.exe` 가 artifact 로 올라가고 태그면 릴리스에 첨부된다. 설정은 `packaging/oneview.spec`(공용), `packaging/windows/oneview.iss`.
- 버전은 `pyproject.toml` 의 `version`.

## 라이선스 주의

번들하는 libmpv(Homebrew·mpv-winbuild 빌드)는 GPL 이다. 사내 사용 전제이며, 외부 배포 전에 LGPL 빌드로 바꿔야 한다.
