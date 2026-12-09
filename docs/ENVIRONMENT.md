# ReFocus — 환경

OS·런타임·lockfile·모델 해시와, 이 PC에서 실제로 잰 값. 기록일 2026-12-09.

## 기준 장비 (I0에서 확인)

| 항목 | 값 |
| --- | --- |
| OS | Windows 11 Home 10.0.26200 x64 |
| CPU / RAM | Intel Core i5-14450HX / 15.6 GB |
| GPU | NVIDIA GeForce RTX 5060 Laptop 8 GB, 드라이버 610.47 |
| 카메라 / 마이크 | ASUS FHD webcam / 마이크 배열(Realtek(R) Audio) |

## 런타임

| 구성 | 버전 | 비고 |
| --- | --- | --- |
| Python | 3.11.9 x64 | `backend/.venv` |
| Electron | 45.6.2 | 탑재 Node 24.23.0, Chromium 156.0.8078.129 |
| 빌드용 Node / npm | 26.14.0 / 11.21.3 | 명세 후보는 Node 24. Electron 탑재 Node와 별개다 (D-21) |
| React / Vite / TypeScript | 19.3.1 / 8.4.2 / 7.0.2 | |
| Vitest / Playwright | 5.1.2 / 1.65.2 | |
| FastAPI / Uvicorn | 0.166.0 / 0.56.0 | WebSocket 구현은 `websockets-sansio` |
| MediaPipe / OpenCV | 1.3.0 / opencv-contrib-python 5.1.0.95 | numpy 2.4.6 |
| sounddevice / soxr | 0.5.6 / 1.2.0 | WASAPI `auto_convert`로 16 kHz 직접 수집 |
| faster-whisper / CTranslate2 | 1.2.1 / 4.9.2 | |
| CUDA 런타임 (pip) | nvidia-cublas-cu12 12.9.2.10, nvidia-cudnn-cu12 9.29.0.40 | 없으면 CPU int8로 동작 |
| keyring | 25.7.0 | WinVaultKeyring (Windows 자격 증명 관리자) |

고정 파일: `backend/requirements.txt`(직접 의존성), `backend/requirements-gpu.txt`(선택),
`backend/requirements.lock`(pip freeze), `app/package-lock.json`.

## 모델 (`backend/models/`, git 제외)

| 파일 | 크기 | sha256 |
| --- | --- | --- |
| `face_landmarker.task` (float16/1) | 3,758,596 B | `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff` |
| `faster-whisper-small/model.bin` | 483,546,902 B | `3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671` |

모델은 실행 중에 내려받지 않는다. 오프라인 교실에 가기 전에 준비한다.

## 처음 설치

```bash
cd backend
py -3.11 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.lock      # 또는 requirements.txt (+ requirements-gpu.txt)
.venv/Scripts/python scripts/prepare_models.py                # 모델 2종 (약 490 MB)
cd ../app
npm ci
```

## 실행

| 명령 (`app/`) | 빌드 | 데이터 위치 | 장치·외부 API |
| --- | --- | --- | --- |
| `npm start` | 배포 | `%APPDATA%\ReFocus\data` | 실제 카메라·마이크, 실제 Pushover·OpenAI |
| `npm run start:dev` | dev | `%APPDATA%\ReFocus-dev\data` | 실제 장치 또는 S02의 시뮬레이션 패널. 외부 API는 기본 대역(네트워크 차단) |

환경 변수(main → backend): `REFOCUS_TOKEN`, `REFOCUS_DATA_DIR`, `REFOCUS_BUILD`, `REFOCUS_PARENT_PID`.
시험용: `REFOCUS_USER_DATA`(프로필 격리), `REFOCUS_SECRET_STORE=memory`·`REFOCUS_DEV_STT`(dev 빌드에서만 전달).
모델 위치를 바꾸려면 `REFOCUS_MODEL_DIR`.

키 입력은 앱의 S02/S14에서 한다. Pushover 사용자 키·앱 토큰, OpenAI API 키는 자격 증명 관리자에만 저장된다.

## 이 PC에서 잰 값

조건을 함께 읽을 것. PRD 7장의 목표 달성 선언이 아니다.

| 항목 | 결과 | 조건 |
| --- | --- | --- |
| 카메라 열기 → 첫 프레임 | 2.5초 | DirectShow, 640×480@15 요청 |
| 프레임 처리 | 16~17 fps, 간격 p95 94ms / 최대 94ms | 5~6초, **화면에 얼굴 없음**(유효 프레임 0) |
| 마이크 | 5.00초에 80,000 샘플, gap 0 | 16 kHz mono PCM16, 카메라와 동시 |
| GPU 전사 | 54.5초 음성 → 1.7초 (RTF 0.032), 첫 실행 7.9초(모델 적재 포함) | **합성 음성**(Windows TTS) 낭독, float16 |
| CPU int8 전사 | 54.5초 음성 → 8.7초 (RTF 0.16), 첫 실행 10.4초 | 같은 음원, 스레드 = 코어의 절반 |
| 앱 내 복구 | 각성 확인 → 노트 4.1초 | 11초 클립, GPU, 요약은 대역 |
| 고개 각도 축 | 카메라 −Z, +Y 위, 얼굴 법선 +Z 확인 | 정지 이미지 1장. 랜드마크 깊이와 부호 일치 |
| 실제 얼굴 (1명) | 얼굴 인식 100%, 1280×720에서 30fps. 개안 EAR 0.229~0.303, 감음 0.014 | 노트북 상단 카메라, 밝기 평균 110/255. 자세별 수치는 `PROGRESS.md` |
| 두 프로그램이 카메라를 동시에 열 때 | 나중 쪽은 초당 1프레임, 얼굴 0 | ReFocus 세션 중에 측정 도구를 켠 경우 |

**아직 재지 않은 것:** 조정한 규칙으로 실제 수업 시간 동안의 오탐·미탐, 다른 사람·안경·역광, 12분 실제 강의 음성의 전사 시간과 용어 보존,
8시간 안정성, 카메라↔마이크 동기 오차, 절전·장치 분리, 실물 푸시 지연. → `PROGRESS.md`의 BLOCKED 항목.

## 알려진 환경 주의

- backend에 stdin 파이프를 물려 블로킹으로 읽으면 Windows에서 자식 프로세스(STT worker)가 시작 중에 멈춘다. stdin은 `ignore`로 둔다 (D-13).
- 카메라 이름은 느린 OS 조회라서 백그라운드로 가져와 캐시한다. 카메라 열기는 이를 기다리지 않는다.
- 콘솔이 cp949면 `•` 같은 문자를 출력하다 실패한다. 스크립트는 `PYTHONIOENCODING=utf-8`로 실행한다.
- 설치 프로그램(패키징, Python 번들)은 아직 없다. 지금은 저장소에서 실행한다 (D-20).
