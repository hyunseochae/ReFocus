# ReFocus — 환경

OS·런타임·lockfile·모델 해시와, 이 PC에서 실제로 잰 값. 기록일 2026-12-09, 설치 파일 항목은 2026-12-10.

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
| electron-builder | 26.18.0 | 설치 파일 빌드 전용(devDependency). NSIS 3.0.4.1 |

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
| `npm run start:dev` | dev | `%APPDATA%\ReFocus-dev\data` | 실제 장치 또는 S02의 시뮬레이션 패널. 외부 API는 기본 대역(실제 호출이 나가지 않는다. 네트워크 자체를 막는 것은 아니다 — DEC-035) |

환경 변수(main → backend): `REFOCUS_TOKEN`, `REFOCUS_DATA_DIR`, `REFOCUS_BUILD`, `REFOCUS_PARENT_PID`.
시험용: `REFOCUS_USER_DATA`(프로필 격리), `REFOCUS_SECRET_STORE=memory`·`REFOCUS_DEV_STT`(dev 빌드에서만 전달).
모델 위치를 바꾸려면 `REFOCUS_MODEL_DIR`.

키 입력은 앱의 S02/S14에서 한다. Pushover 사용자 키·앱 토큰, OpenAI API 키는 자격 증명 관리자에만 저장된다.

## 설치 파일 (DEC-045)

```bash
cd app
npm run dist          # release/ReFocus-Setup-<버전>.exe  (이 PC에서 약 11분)
npm run dist:dir      # release/win-unpacked 만 (설치 파일 없이, 약 3분)
npm run e2e:packaged  # 패키징된 ReFocus.exe 기동 시험. 설치본은 REFOCUS_PACKAGED_EXE로 지정
```

`npm run dist`는 UI·main 빌드 → `backend/scripts/build_runtime.py`(묶음 만들기 + 자체 점검) → 아이콘 → electron-builder 순서로 돈다.
`backend/.venv`와 `backend/models`가 준비돼 있어야 하고, 처음 한 번은 Electron·NSIS를 내려받느라 인터넷이 필요하다.
`app/stage/`(묶음)와 `app/release/`(산출물)는 git에 올리지 않는다.

| 설치 파일에 담기는 것 | 크기 (풀린 상태) | 출처 |
| --- | --- | --- |
| Electron 45.6.2 셸 + `app.asar`(UI·main) | 약 330 MB | `app/dist`, `app/dist-electron` |
| Python 3.11.9 인터프리터·표준 라이브러리·site-packages | 688 MB | venv를 만든 Python과 `backend/.venv`. `nvidia-*`·pytest·pip·setuptools 제외 |
| `backend/refocus` | 0.6 MB | `devtools.py` 제외 |
| 모델 2종 | 490 MB | `backend/models` (`.cache` 제외) |
| 제3자 고지·SBOM | — | 빌드할 때 패키지 메타데이터에서 생성. `release/`에도 복사된다 |

| 항목 | 값 |
| --- | --- |
| 설치 파일 | `ReFocus-Setup-0.1.0.exe`, 693,500,452 B, sha256 `2d8bf70499fd7461ada1ac4d51e3e584b583fba8718080f0dc2e29137cfe0709` (2026-12-10 빌드. 다시 빌드하면 해시가 달라진다) |
| 설치 위치 | `%LOCALAPPDATA%\Programs\refocus` (사용자별, 관리자 권한 불필요), 9,637개 파일 약 1.5 GB |
| 자료 위치 | `npm start`와 같은 `%APPDATA%\ReFocus\data`. 키는 자격 증명 관리자의 `ReFocus` |
| 받는 곳 | GitHub 저장소의 `v0.1.0` **사전 릴리스**(2026-12-10 게시, 태그는 커밋 `2c211c5`). 설치 파일·`THIRD_PARTY_NOTICES.txt`·`sbom.cdx.json` 세 개. 올린 뒤 GitHub가 알려 준 크기와 SHA-256이 로컬 파일과 같음을 확인했다. 저장소가 비공개라 접근 권한이 있는 계정만 받을 수 있다 |
| 설치에 걸린 시간 | 104초, 357초 — 두 번 재서 크게 달랐다. 원인은 확인하지 않았다 (이 PC, 무인 설치 `/S`) |
| 설치본 기동 | 기동 시험 한 번에 7.8초(설치 직후 첫 실행), 4.6초(두 번째). 실행 뒤 프로그램 폴더의 파일 수·크기·시간 변화 없음 |
| 설치본의 전사 | 항상 CPU int8. 54.5초 합성 음성에 9~13초(모델 적재 포함, 묶음 자체 점검 기준) |

설치본의 Python은 `python311._pth`로 격리돼 `PYTHON*` 환경 변수를 읽지 않는다. 그래서 main이 `-u`를 인자로 준다.
`REFOCUS_*` 변수는 그대로 backend에 전달된다(`REFOCUS_USER_DATA`로 프로필을 격리해 시험할 수 있다).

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
- 설치 파일에는 **코드 서명이 없다.** 내려받은 파일을 처음 실행하면 SmartScreen 경고가 뜬다 (DEC-045).
- NSIS 설치는 파일 시간을 보존하지 않는다(설치된 파일이 전부 같은 시각으로 찍힌다 — 확인함). 시간 기준 바이트코드(`.pyc`)를 실으면 설치본이 첫 실행 때 전부 다시 컴파일해
  프로그램 폴더에 쓴다. 그래서 묶음은 해시 기준(unchecked-hash)으로 컴파일하고, 컴파일러 자신이 남기는 시간 기준 파일이
  섞이지 않게 `-B -f`로 돌린다. 빌드 스크립트가 섞였는지와, 자체 점검 뒤 묶음 폴더가 바뀌지 않았는지를 검사한다.
- electron-builder의 NSIS 틀은 설치 파일 사본을 `%LOCALAPPDATA%\refocus-updater`에 남기고 제거할 때도 지우지 않는다(자동 업데이트용).
  `app/scripts/installer.nsh`가 설치 직후와 제거 때 지운다.
- `msvcp140.dll`·`msvcp140_1.dll`은 어떤 패키지도 가져오지 않는다. 빌드 스크립트가 빌드 PC의 System32에서 복사해 넣는다.
  나머지 외부 DLL 40개는 Windows 구성 요소인데, 그중 `mf.dll`·`mfplat.dll`·`mfreadwrite.dll`(OpenCV가 요구)은
  Windows N·KN 에디션에 기본으로 없다. 그 에디션에서는 미디어 기능 팩이 필요할 것으로 보인다(확인하지 않음).
- 설치 파일은 **빌드한 이 PC에서만** 설치해 봤다. Python·VC++ 런타임이 없는 깨끗한 PC에서는 확인하지 못했다.
