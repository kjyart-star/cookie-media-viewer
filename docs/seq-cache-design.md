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

## 5. 프레임 캐시 설계 (미구현 — 남은 일)
### 선택지와 실측 근거
디코드 병목을 풀려면 「디코드를 여러 코어로 병렬」+「재생 때 디코드가 필요 없는 형태」가 필요하다. mpv 단독으로는 불가(JPG 직렬).
- **A. 캐시 폴더에 비압축 PPM(필요하면 절반/4분의1 해상도)을 병렬로 만들고 mf 목록을 그 폴더로 교체 — 권장.** 실측: 4K JPG -> 풀해상도 PPM 8프로세스 병렬 변환 34fps(120장 3.5초, 디스크 쓰기 포함), JPG 는 PIL `draft` 로 절반 해상도 DCT 스케일 디코드 122fps. 만든 PPM 을 같은 앱 경로로 재생: 4K JPG 풀해상도 PPM **60fps 달성(59/60, 드롭 0)**, 절반 해상도 **60/60**, EXR 절반(16bit PPM) **60/60**, EXR 풀해상도 16bit PPM 46fps(장당 50MB, 메모리 대역 한계). 용량: 4K PPM 25MB/장 -> 120장 2.8GB(절반 0.7GB, EXR 16bit 풀 5.6GB/절반 1.4GB). EXR 변환은 ffmpeg 단독 프로세스 8개 병렬 풀 24fps(절반)/8fps(풀) -> 120장 EXR 은 5~16초 선적재가 필요.
- B. 앱이 디코드한 프레임을 RAM(LRU)에 두고 libmpv 외 자체 렌더 경로(GL 텍스처 업로드). 가장 빠르고 pdplayer 와 같은 구조지만 Canvas 렌더·보기 모드·색 처리·마스크를 다 바꿔야 해 규모가 크다. 위 A 가 60fps 를 이미 달성하므로 당장은 불필요.
- C. mpv 의 demuxer 캐시(`demuxer-max-bytes`)로 메모리 선적재: 실측상 디코드 전 패킷만 캐시되므로 효과 없음(§2).
- D. 파일 읽기 선행(OS 페이지 캐시): 병목이 I/O 가 아니라서 효과 없음(§1).

### A 의 구조(제안)
1. `seqcache.py`: `SeqCache(sequence, level)` — level = 전체/1/2/1/4(캐시 해상도). 백그라운드 `ProcessPoolExecutor`(코어 수-2)가 현재 재생 위치부터 앞쪽 -> 뒤쪽 순서로 프레임을 변환해 `CACHE_DIR/seqcache-<해시>/` 에 `fr_%06d.ppm`(8bit) 또는 16bit PPM(EXR·16bit 원본) 으로 쓴다. JPG/PNG/TIFF 는 PIL(`draft`), EXR 는 ffmpeg(`-threads 1 -pix_fmt rgb48be`).
2. 메모리 한도: 기본 = min(물리 RAM 25%, 8GB), 설정 가능. 캐시 폴더 크기가 한도를 넘으면 level 을 한 단계 낮춰 다시 만든다. 「RAM 에 둔다」는 OS 페이지 캐시에 맡긴다(별도 RAM 디스크 없음). 열 때 전체 용량 = 장수 x 장당 바이트를 계산해 level 자동 결정, 캐시 폴더는 앱 종료·닫기에 지우고 시작 때 옛 폴더 청소.
3. 재생 연결: 모든 프레임이 만들어지면 `Player.load` 의 `mf://@목록` 을 캐시 목록으로 교체하고 같은 프레임·재생 상태에서 이어 간다(교체 시 한 프레임 깜박임 방지 필요). 캐시가 덜 만들어진 동안은 원본으로 재생하고, 목록은 「만들어진 프레임은 캐시 파일, 아닌 프레임은 원본」으로 섞어 만들 수 있다(mf 는 파일마다 디코더를 고르므로 혼합 가능 — 미검증).
4. UI(대표 담당): 상태줄에 「캐시 37/120 (1/2 해상도, 1.2GB)」, 캐시 켜기/끄기, 해상도 선택. `Player.measured_fps` 가 목표보다 낮을 때 「캐시로 재생」 제안.
5. 해상도를 낮춘 캐시를 보면 화면이 원본이 아님을 표시해야 하고(밝기·픽셀 검사 값이 달라짐), 색 정확 확인용 원본 보기 전환 키가 필요하다.

### 남은 일
- seqcache.py 구현(변환 풀·진행률·취소·용량 계산·청소), Player 에 목록 교체와 이음새 처리, 누락 프레임 규칙(직전 프레임 채움) 유지.
- 혼합 목록(일부만 캐시) 재생 가능 여부 실측, 16bit 풀해상도 EXR(46fps)을 위한 8bit 캐시 옵션 검토.
- 다중 슬롯(2~4개)에서 각 캐시 한도 분배, 탐색(점프) 시 우선순위 재조정, 캐시 폴더 디스크 여유 점검.
- EXR 색 공간(리니어/sRGB 표시 변환)이 캐시 PPM 에 어떻게 반영되는지 확인(현재 mpv 가 EXR 을 그리는 방식과 같게 만들어야 함).
