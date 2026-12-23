# 시퀀스 재생 성능: 실측과 프레임 캐시 설계 (2026-12-23)

측정 도구: `scripts/seqbench.py`(실제 앱 경로 Canvas+Player+SyncController, 숨김 모드). 세트: 1080p·4K(3840x2160) x PNG·JPG·EXR(half, zip) 각 120장(노이즈 그레인 포함, 장당 PNG 4K 17MB / JPG 4K 3MB / EXR 4K 36MB). 기계: 14코어 맥, 측정 중 다른 작업이 CPU 를 쓰고 있어(load 7~15) EXR 4K 는 실행마다 ±30% 흔들린다.

## 1. 이미 되는 것 / 안 되는 것 (변경 전, 숫자 = 화면에 새로 그린 fps / 드롭)
- 1080p 전 포맷: 24·30·60 모두 목표대로.
- 4K PNG: 24·30·60 목표대로(ffmpeg 단독 디코드 약 100fps — PNG 는 프레임 스레드가 먹는다).
- **4K JPG 60fps: 10fps(드롭 80/120)**, **4K EXR: 24→20(드롭 14), 30→26, 60→12(드롭 65)**.
- 원인(단독 측정, 14스레드): 4K JPG 디코드 = 30fps 가 한계(mjpeg 는 프레임 스레드 없음 -> 한 장씩 직렬), 4K EXR = 24fps 가 한계, 4K PNG ≈ 100fps. 디스크 읽기는 병목이 아니다(캐시 안 된 상태 EXR 4.3GB 읽기 3초 = 한계의 약 2배 여유). 즉 **디코드가 병목** -> OS 읽기 선행(readahead 스레드)은 효과가 없다고 판단해 구현하지 않았다.
- 디코드가 못 따라가는데도 mpv 기본값 framedrop=vo 는 「이미 디코드한 프레임을 늦었다고 버려」 한계(30fps)보다 훨씬 낮은 10fps 로 무너뜨렸다.

## 2. mpv 옵션 실측(4K 3종 x 30·60fps, 옵션당 1~2회, 숫자 = 그린 fps/진행 fps)
효과 있음: `framedrop=no` (또는 decoder). 4K JPG@60 10 -> 30, EXR@60 12~16 -> 19~39, 드롭 0.
효과 없음/해로움(기본 대비): `demuxer-readahead-secs=20`(JPG/EXR 오히려 불안정), `demuxer-max-bytes=2GiB`, `cache=no`(PNG@60 59->40), `demuxer-max-back-bytes=0`, `vd-lavc-threads=1`(전부 붕괴)/4/14/24(PNG 외 변화 없음, 24 는 손해), `hr-seek=no`(재생에 무관), `video-sync=display-resample|desync`, `vd-lavc-fast=yes`, `demuxer-thread=no`(JPG 30 에서 9fps 로 붕괴), `video-latency-hacks`, `vd-lavc-dr=yes|no`, `mf-type`(우리는 @목록이라 무관). 병행 조합(framedrop=decoder + threads/fast/desync)도 framedrop 단독보다 낫지 않다.
적용: `player.py` `SEQ_OPTS = {"framedrop": "no"}` — 시퀀스를 열 때만, 영상은 `VIDEO_OPTS` 로 기본값(vo) 복귀. ONEVIEW_MPVOPTS 로 직접 정한 옵션이 우선.

## 3. 전/후 (목표 fps -> 그린 fps / 진행 fps, `*`=드롭)
| 세트 | 24 전 -> 후 | 30 전 -> 후 | 60 전 -> 후 |
|---|---|---|---|
| 1080 PNG·JPG·EXR | 24 -> 24 | 30 -> 30 | 60 -> 60 |
| 4K PNG | 24 -> 24 | 28* -> 30 | 58* -> 58~59 |
| 4K JPG | 24 -> 24 | 30 -> 30 | **10*/31 -> 31/31** |
| 4K EXR(half zip) | 20* -> 24 | 26* -> 29~30 | **12*/30 -> 35~39 / 34~38** |
4K JPG·EXR 60fps 는 디코드 한계(JPG 약 31fps, EXR 약 35fps) 로 **여전히 목표 미달**이다. 다만 이제 드롭 없이 모든 프레임을 보여 주며 느려지고, 실제 속도는 `measured_fps` 로 읽힌다.

## 4. 제공한 API (UI 표시는 별도)
- `Player.measured_fps` / `SyncController.measured_fps`: 최근 1초 창의 time-pos 진행 / 실시간 x 미디어 fps. 정지 0.0, 표본 부족(시작·탐색 직후) None. 배속이면 배속만큼 크게.
- `Player.dropped_frames`(디코더+표시 드롭), `Player.delayed_frames`, `SyncController.dropped_frames`. 모두 mpv 알림 캐시에서 읽어 GUI 스레드가 코어를 기다리지 않는다.

## 5. 프레임 캐시 (구현됨, 2026-12-23) — 설계안 A
선택지 B(RAM LRU + 자체 렌더)·C(demuxer 캐시)·D(읽기 선행)는 위 실측대로 채택하지 않았다. A 를 구현했다.

### 구조
- `src/oneview/seqcache.py`(Qt·mpv 무관): `probe`(캐시 가능한 형식인가·크기·비트), `frame_bytes`/`pick_level`(장수 x 장당 바이트로 전체/1/2/1/4 선택), `effective_limit`(기본 min(4GB, 빈 공간 30%), 지정값은 빈 공간 - 2GB 이내), `SeqCache`(변환 스레드 풀·진행·우선순위·취소·목록 파일), `cleanup_stale`(시작 때 소유 프로세스가 없는 옛 폴더 청소), `cache_root`(`ONEVIEW_CACHE_DIR` > `QStandardPaths.CacheLocation` > 임시 폴더).
- `src/oneview/exrread.py`: 최소 EXR 읽기(캐시는 감마 2.2 를 적용한 **8bit 비압축 PPM**: `display_lut8`, 장당 4K 25MB — 16bit 의 절반이라 전체 해상도가 용량 한도 안에 들고 디스크·메모리 대역이 줄어 자동 모드가 1/2 보다 전체 해상도를 먼저 고른다)(numpy+zlib). 비압축·ZIPS·ZIP, half/float, RGB 또는 Y. 알파·타일·멀티파트·PIZ·PXR24·B44·DWA 는 `probe` 가 이유를 돌려주고 원본으로 재생한다. 블록마다 numpy 를 부르면 GIL 때문에 스레드가 늘지 않아 줄 단위로 모아 한 번에 예측기를 되돌린다(1080p 장당 0.07초, 12스레드 약 54fps).
- `src/oneview/ui/seqcachectl.py`(`SeqCacheController`, 250ms 점검): 자동/항상/끔, 시작 조건(재생 시작 1.5초 뒤부터 실제 fps < 목표의 90% 가 1초 넘게), 용량·해상도 결정과 거절 이유, 다 만들어지면 교체, 탐색(점프)하면 그 위치부터 먼저 변환(`prioritize`), 상태줄 글·타임라인 구간·화면 표시(badge).
- `Player.swap_list`/`use_original`/`cache_view`: 기존 `reload_fps` 와 같은 한 번의 `loadfile mf://@목록 mf-fps=…,start=…`(표시용 속성을 미리 채워 같은 프레임·재생 상태·fps 유지, FBO 는 그대로라 깜박임 없음). 줄여 만든 캐시를 볼 때는 `native_size`(= 원본 크기)를 유지해 화면 배율·픽셀 좌표가 원본 기준이다.
- 변환 풀은 **스레드**다(프로세스 풀·`freeze_support` 불필요, PyInstaller 맥·윈도우 모두 앱에 들어 있는 Pillow·numpy 만 쓴다). Pillow 는 디코드·축소·쓰기 중 GIL 을 놓아 4K JPG 1/2 해상도 12스레드 78fps(draft DCT 스케일), 4K PNG 1/2 32fps, 4K JPG 전체 해상도 17fps(디스크 쓰기 25MB/장이 병목), 1080p EXR 54fps, 4K EXR 약 6fps(16bit·장당 250MB 작업 메모리라 스레드를 6개로 제한).
- 변환 스레드는 우선순위를 낮춰(맥 QoS utility, 윈도우 BELOW_NORMAL) 재생을 굶기지 않는다. 4K JPG 60fps 를 자동 시작한 실측(외부 부하가 섞인 측정): 낮추기 전 만드는 동안 재생이 30 -> 3fps 로 무너졌고, 낮춘 뒤 약 25~27fps 를 유지했다(만드는 시간은 120장 1초 안팎 그대로).
- 폴더: `seqcache-<해시>/fr_000000.ppm …`, `.pid`, `list.txt`. 닫을 때(슬롯 비움·다른 파일 열기)·앱 종료 때 지운다. 누락 프레임(직전 프레임 채움)은 같은 캐시 파일을 가리켜 한 번만 만든다.

### 혼합 목록(일부만 캐시)은 안 된다 — 실측
`mf://@목록` 에 JPG 와 PPM 을 섞으면 mpv 의 mf 디먹서가 첫 파일 확장자로 디코더(mjpeg)를 정해 두고 모든 파일에 쓴다 -> PPM 에서 `mjpeg: invalid id`·`Error while decoding frame!`, 10장 중 5장만 나왔다. 그래서 점진 교체 대신 **전부 만들어진 뒤 한 번 교체**한다(만드는 순서는 재생 위치부터라 지금 보는 곳이 가장 먼저 채워지고 타임라인에 구간이 보인다).

### 색 비교(자동 점검 `scripts/uicheck.py` 「시퀀스 프레임 캐시」, 1280x720 자연 영상, 캐시 화면 FBO vs 원본 화면 FBO)
| 형식 | 최대 오차(255 단계) | 평균 | 1단계 초과 픽셀 |
|---|---|---|---|
| PNG(8bit) | 0.00 | 0.000 | 0% |
| EXR(half, 1.0 이하 값) | 1.12 | 0.04 | 0.19% |
| JPG | 19 | 0.46 | 2.9% |
- PNG: 비손실이라 같다. EXR: mpv(libplacebo 0.41, libmpv FBO)는 선형 EXR 을 sRGB 구간식이 아니라 **순수 거듭제곱 2.2** 로 화면용으로 바꾼다(실측: sRGB 식 평균 오차 1.39·최대 9.5, 2.2 식 평균 0.34·최대 1.8) -> 변환은 `exrread.DISPLAY_GAMMA = 2.2` 를 적용한 8bit 값으로 쓴다(2026-12-24 16bit -> 8bit). 허용 오차는 255 단계 기준 최대 2·평균 0.2, **단 1.0 을 넘는 값은 잘린다**(EXR 캐시는 표시용 8bit 값이라 노출 조절로 하이라이트를 되살릴 수 없다 -> 상태줄에 「1.0 넘는 밝기는 잘림」, 화면에 「캐시」 표시, 키 O 로 원본 보기). mpv 버전이 다르면 이 곡선이 달라질 수 있어 점검이 잡는다(윈도우 libmpv 는 미검증).
- JPG: **±1 을 못 맞춘다.** 원인은 4:2:0 크로마 업샘플러 — mpv 는 GPU 의 lanczos 계열(경계가 더 또렷), Pillow(libjpeg)는 삼각 필터. 색 경계(채도 높은 가장자리) 1~2픽셀에서만 차이가 나고(평탄한 곳은 ±1), 그레인만 있는 영상은 더 크다(4K 그레인 세트: 평균 0.84·최대 11·17% 가 1단계 초과). 설계 문서의 「RGB 변환 값을 mpv 와 똑같이」는 Pillow 가 서브샘플 평면을 내주지 않아 불가능. 정확한 색은 O 키로 원본을 보면 된다.

## 6. 실측: 캐시 전·후 (`scripts/seqbench.py --cache always`, 숨김 모드, 14코어 맥, 목표 fps -> 진행 fps, 드롭 0)
| 세트 | 캐시 | 24 | 30 | 60 |
|---|---|---|---|---|
| 4K JPG 120장 | 없음 | 23.8 | 29.5 | **30.4** |
| 4K JPG 120장 | 1/2 해상도(0.75GB, 만드는 데 0.8~2초) | 23.8 | 29.8 | **59.5** |
| 4K JPG 60장 | 전체 해상도(1.5GB, 1.3~2.6초) | 23.5 | 29.3 | **57.9** |
| 4K PNG 120장 | 없음 | 23.8 | 29.8 | 57.1 |
| 4K PNG 120장 | 1/2 해상도 | 23.8 | 29.7 | 59.4 |
| 4K EXR 30장(half ZIP) | 없음 | 23.6 | 28.3 | **35.2** |
| 4K EXR 30장 | 전체(16bit, 1.5GB, 5~6초) | 23.1 | 29.4 | **36.2** |
| 4K EXR 30장 | 1/2(0.4GB) | 23.2 | 28.8 | **59.0** |
- 같은 기계에서 실행마다 ±10% 흔들린다(다른 작업이 CPU 를 쓴다). EXR 4K 전체 해상도 16bit 는 장당 50MB 라 한도 4GB 에서는 1/2 로 내려가고(120장 6GB), 부하가 있으면 35~49fps 로 막혔다. -> 8bit 로 바꿔(§8) 해결.
- 4K EXR 은 30장만(디스크 여유 때문에 120장은 못 만들었다) 쟀다. 4K JPG 전체 해상도는 120장(3.0GB)을 못 만들어 60장으로 쟀다. 4K PNG 는 원래 디코드가 따라가서 캐시가 필요 없다(자동 모드는 시작하지 않는다).

## 7. 안 된 것 · 임의로 정한 것
- 혼합 목록 불가(§5)라 만드는 동안은 원본으로 재생하고 끝나면 교체한다.
- EXR: 비압축·ZIPS·ZIP 만. 알파·타일·PIZ·DWA 등은 캐시하지 않고 원본(상태줄에 이유). 1.0 넘는 하이라이트는 잘림.
- 알파 있는 PNG·16bit PNG/TIFF·DPX 등은 캐시하지 않는다(이유 표시).
- 임의 결정: 시작 조건의 준비 시간 1.5초, 탐색 판정 12프레임/250ms, 슬롯이 여러 개면 한도를 슬롯 수로 균등 분배, EXR 변환 스레드 6개 상한, 키 O(원본 보기)·Shift+O(캐시로 재생), 타임라인 막대 색(초록).

## 8. EXR 캐시 8bit 화 (2026-12-24)
- 변경: EXR 캐시를 16bit PPM(장당 4K 50MB)에서 감마 2.2 적용 8bit PPM(25MB, PNG·JPG 캐시와 같은 형식)으로. `Probe.deep` 은 EXR 도 False -> `pick_level` 이 4K EXR 120장(3.0GB)을 한도 4GB 안에서 **전체 해상도**로 고른다(16bit 는 6GB 라 1/2). 자동 모드는 기존 순서(전체 -> 1/2 -> 1/4)라 코드 변경 없이 전체 8bit 가 먼저 선택된다.
- 색: 8bit 양자화(최대 0.5단계)가 더해져도 원본 화면 대비 최대 2/255·평균 0.2 이내(uicheck 「색: EXR」 게이트).
- 실측(4K EXR 60장 half zip, `seqbench --cache always --limit-gb 3`, 60fps 목표, 다른 작업 부하 load 8~10): 원본 26.8~35 fps, 전체 해상도 캐시 8bit 45.7·53.7·54.4·59.1·59.2(드롭 0), 16bit 44.4·56.9·58.9·59.8. 부하가 낮을 때 60장 3GB 의 16bit 도 58~60 이 나와 **fps 자체는 노이즈 범위로 비슷**하다. 이득은 용량 쪽: 한도 4GB 에서 16bit 는 120장이 1/2 해상도로 떨어지고 8bit 는 전체 해상도, 디스크에 쓰는 양·읽는 양이 절반이라 부하·디스크 압박에서 덜 흔들린다.
