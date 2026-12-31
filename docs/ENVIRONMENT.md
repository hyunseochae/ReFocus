# ReFocus — 환경

OS·런타임·lockfile·모델 해시와, 이 PC에서 실제로 잰 값. 기록일 2026-12-09, 설치 파일 항목은 2026-12-10, 표정 LCD 항목은 2026-12-29.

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
| Python | 3.11.9 x64 | `backend/.venv`. 바탕이 되는 설치는 `%LOCALAPPDATA%\Programs\Python\Python311`(2026-12-29에 다시 설치 — 아래 "알려진 환경 주의") |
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
| pyserial | 3.5 | 표정 LCD 연결(DEC-046). 없어도 backend는 뜨고 LCD만 찾지 못한다 |
| PlatformIO Core | 6.2.0 | 펌웨어 빌드 전용. `%USERPROFILE%\.platformio\penv`(Python 3.14로 만든 별도 환경). platform espressif32 9.0.0, Arduino core 4.0.0, esptool 5.4.0 |
| Adafruit GFX / ST7735·ST7789 / BusIO | 2.0.1 / 1.12.0 / 1.17.4 | 펌웨어 라이브러리. `firmware/platformio.ini`에 고정 |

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
시험용: `REFOCUS_USER_DATA`(프로필 격리), `REFOCUS_SECRET_STORE=memory`·`REFOCUS_DEV_STT`(dev 빌드에서만 전달),
`REFOCUS_LCD=off`(표정 LCD의 시리얼 포트를 찾지도 열지도 않는다. E2E가 켠다. 배포 빌드에도 전달된다).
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
| v0.2.0 (2026-12-30) | `ReFocus-Setup-0.2.0.exe` 693,698,790 B, sha256 `50777675…f54f49ee`. `npm run dist` 약 9분. 사전 릴리스로 게시(태그는 `feature/whole-session-recording`의 `9ee4af1`), 올린 뒤 세 파일의 크기·SHA-256 대조. 묶음 자체 점검과 패키징 기동 시험(5.6초)만 했고 설치·제거는 하지 않았다. **이때 저장소는 공개 상태였다**(API의 `private: false`) |
| v0.3.0 (2026-12-31) | `ReFocus-Setup-0.3.0.exe` 693,643,760 B, sha256 `2d24372a…9918cff0`. `npm run dist` 약 8분 반. 사전 릴리스로 게시(태그는 `feature/whole-session-recording`의 `eea1eda`), 올린 뒤 세 파일의 크기·SHA-256 대조. 묶음 자체 점검과 패키징 기동 시험(6.9초)만 했고 설치·제거는 하지 않았다. 커밋만 담은 깨끗한 사본(`git worktree`)에서 빌드했다 — 사본에는 `app/node_modules`·`backend/.venv`·`backend/models`가 없으므로 작업 트리의 것을 연결(junction)해 쓰고, 지울 때는 연결부터 끊는다. 저장소는 공개 상태였다 |
| 설치에 걸린 시간 | 104초, 357초 — 두 번 재서 크게 달랐다. 원인은 확인하지 않았다 (이 PC, 무인 설치 `/S`) |
| 설치본 기동 | 기동 시험 한 번에 7.8초(설치 직후 첫 실행), 4.6초(두 번째). 실행 뒤 프로그램 폴더의 파일 수·크기·시간 변화 없음 |
| 설치본의 전사 | 항상 CPU int8. 54.5초 합성 음성에 9~13초(모델 적재 포함, 묶음 자체 점검 기준) |

설치본의 Python은 `python311._pth`로 격리돼 `PYTHON*` 환경 변수를 읽지 않는다. 그래서 main이 `-u`를 인자로 준다.
`REFOCUS_*` 변수는 그대로 backend에 전달된다(`REFOCUS_USER_DATA`로 프로필을 격리해 시험할 수 있다).

## 표정 LCD (DEC-046)

없어도 되는 선택 하드웨어다. 앱을 돌리는 데 PlatformIO는 필요 없고, 펌웨어를 고쳐 다시 올릴 때만 쓴다.

| 항목 | 값 (2026-12-29, 이 PC) |
| --- | --- |
| 보드 | Waveshare ESP32-S3-LCD-1.47B — ESP32-S3 (QFN56) rev v0.2, 내장 PSRAM 8 MB, flash 16 MB(quad), 1.47인치 ST7789 172×320 |
| PC에서 보이는 모습 | `USB 직렬 장치(COM3)`, VID 303A · PID 1001("USB JTAG/serial debug unit"). COM 번호는 PC와 꽂은 자리에 따라 달라지고, 앱은 번호가 아니라 USB ID로 찾는다 |
| 케이블 | USB-A to C. 계획서에 따르면 C to C 직결은 보드의 CC 저항 문제로 안 잡힐 수 있다(이 PC에서 C to C는 해 보지 않았다) |
| LCD 핀 | MOSI 45, SCLK 40, CS 42, DC 41, RST 39, 백라이트 46. 백라이트는 Waveshare 위키의 1.47B 표를 따랐고 계획서에는 48로 적혀 있었다. 이 설정으로 기록한 뒤 사용자가 "화면 잘 나와"라고 알렸다(2026-12-29) |
| 화면 모서리 | 유리의 네 모서리가 둥글다(모서리 픽셀은 주소만 있고 보이지 않는다). 반지름은 Waveshare·Adafruit 문서에 없어 `LCD_CORNER_RADIUS` = 46픽셀로 넉넉하게 잡았다. 이 값으로 그린 테두리를 사용자가 보고 잘 나온다고 알렸다(2026-12-29) |
| 그리는 방향 | 기본은 전원(USB) 단자가 왼쪽일 때 바로 보이는 방향. 앱의 설정 `lcd_flip`이 `'f'`(180° 돌림)·`'n'`(바로)을 보내고 보드가 flash(NVS)에 기억한다. PC에서 보드를 재시작시켜도 `flip=1`이 남는 것을 확인했다 |
| 눈 깜빡임 따라 하기 | 펌웨어 프로토콜 3. 세션 중 `'c'`(감음)·`'o'`(뜸)를 받아 눈을 따라 감고 뜬다. 감은 눈은 최소 120 ms 보여 주고 100 ms에 걸쳐 뜬다. 카메라는 15fps(프레임 간격 약 67 ms), 화면 한 장 그리기는 약 36 ms — 실제 깜빡임보다 얼마나 늦는지는 재지 않았다 (DEC-047) |
| 두 눈을 따로 따라 하기 | 펌웨어 프로토콜 4 (DEC-049). 세션 중 `'A'` + 왼쪽 눈 단계 × 4 + 오른쪽 눈 단계(단계는 0 감음 · 1 가늘게 · 2 보통)를 받아 눈마다 따로 그린다. 단계 3(`크게`)은 2026-12-30에 뺐다(DEC-052): PC는 3을 보내지 않고, 저장소의 펌웨어는 3을 받아도 보통으로 그린다. 이 PC의 보드에는 2026-12-30에 릴리스에 없는 작업본(프로토콜 7, `크게` 제거 포함)을 기록했다. 프로토콜 번호는 올리지 않았다. `'?'`의 대답은 `lids=a`(스스로 깜빡임) 또는 두 자리 숫자(예: `lids=02` = 왼쪽 감음·오른쪽 보통). 프로토콜 3의 `'o'`·`'c'`도 그대로 받는다. PC 쪽 단계 경계는 측정 없이 정한 값이다(`config.py`의 `EYE_*`) |
| 눈 디자인 | 펌웨어 프로토콜 5 (DEC-050). `'q'`~`'u'`(둥근 눈 · 눈동자 · 픽셀 · 고양이 · 링)를 받아 그 눈으로 그리고 flash(NVS)에 기억한다. `'?'`의 대답에 `design=<0~4>`가 붙는다. 앱의 설정 `lcd_design`이 연결될 때와 바뀔 때 한 번씩 보낸다. 프로토콜 4 이하의 펌웨어에는 보내지 않는다 |
| 펌웨어 크기 | 320,889 B (앱 영역의 4.9%, 프로토콜 5의 2026-12-29 빌드), 정적 RAM 23 kB + 화면 버퍼 110 kB. PSRAM은 쓰지 않는다. `크게`를 뺀 2026-12-30의 소스는 320,729 B로 컴파일된다(`pio run`). 이 PC의 보드에는 2026-12-30에 릴리스에 없는 작업본(프로토콜 7, `크게` 제거 포함)을 기록했다 |
| 응답 | 이름 질문 `'?'`에 1~3 ms. 경고 표정 중에는 한 장면 그리는 시간(약 36 ms)만큼 늦어질 수 있다 |
| 출고 펌웨어 백업 | `firmware/backup/factory-16MB.bin`, 16,777,216 B, sha256 `621e89abc8cd1b925df65e10111b50879ea3393105ed82be8e27731072a4fae5` (git 제외) |

```bash
# PlatformIO를 처음 설치할 때 (아무 Python 3으로 만든 별도 환경. backend/.venv와 섞지 않는다)
py -3 -m venv ~/.platformio/penv
~/.platformio/penv/Scripts/python -m pip install platformio

cd firmware
~/.platformio/penv/Scripts/pio run -t upload       # 빌드 + 기록. 첫 빌드는 툴체인을 내려받아 약 12분, 그 뒤는 수 분
~/.platformio/penv/Scripts/pio device monitor      # 115200. 1 / 0 / c / o / f / n / ? 를 손으로 보내 볼 수 있다

# 출고 펌웨어로 되돌리기
~/.platformio/packages/tool-esptool/esptool --chip esp32s3 --port COM3 write-flash 0 backup/factory-16MB.bin
```

- 포트는 한 번에 한 프로그램만 연다. 앱이 떠 있으면 앱이 포트를 쥐고 있으므로, 펌웨어 기록·시리얼 모니터·`check_lcd.py`는 앱을 끄고 한다.
  반대로 시리얼 모니터가 열려 있으면 앱은 LCD를 찾지 못하고 3초마다 다시 시도한다.
- 기록이 보드에 닿지 않으면 BOOT를 누른 채 RESET을 눌렀다 떼고 BOOT를 뗀 뒤 다시 기록한다(Waveshare 위키의 절차. 이 PC에서는 그럴 필요가 없었다).
- 포트를 열 때 DTR·RTS를 내려 둔다. 이 칩에서는 그 선의 변화가 재시작 신호이기 때문이다. 포트를 닫았다 열어도 보드가 재시작하지 않는 것을 확인했다.
- PlatformIO와 툴체인은 `%USERPROFILE%\.platformio`에 설치된다(용량은 재지 않았다). 지워도 앱에는 영향이 없고, 다음 펌웨어 빌드 때 다시 내려받는다.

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

- **venv는 그것을 만든 Python 3.11 설치에 기대고 있다. 그 Python을 지우면 앱이 뜨지 않는다.** 2026-12-29에 실제로 그랬다: `%LOCALAPPDATA%\Programs\Python\Python311`의
  `python.exe`가 없었고(폴더에는 `Lib`·`Scripts`·`include`만 남아 있었다. 수정일 2026-12-15, 그 자리에 Python 3.14가 설치돼 있었다) `.venv\Scripts\python.exe`는 `No Python at …`으로 끝났다.
  main은 venv의 `python.exe` 파일이 있기만 하면 그것을 쓰므로 `npm start`·`npm run start:dev`·`npm run e2e`·`npm run dist`가 backend를 띄우지 못하는 상태였다.
  - **같은 날 고쳤다(사용자 요청).** `winget`으로 Python 3.11.9를 사용자 범위로 같은 폴더에 다시 설치했다(PATH와 `py` 런처는 건드리지 않음 — `py`의 기본은 3.14 그대로, `py -3.11`이 다시 된다).
    venv는 다시 만들지 않았다: 기존 venv가 그대로 살아났고 `pip freeze`가 `requirements.lock`과 같았다. 그 뒤 `pyserial==3.5`만 설치했고 `pip freeze`는 고친 lock과 다시 같다.
  - 고치기 전의 Pytest는 `app/stage/python/python.exe`(설치 파일용으로 복사해 둔 Python 3.11.9)에 venv의 site-packages를 경로로 얹어 돌렸다. venv가 또 깨지면 같은 방법을 쓸 수 있다.
- pyserial이 없는 환경에서는 앱이 떠도 표정 LCD를 찾지 않고 `backend.log`에 `pyserial is not installed` 한 줄만 남긴다. 오류는 내지 않는다.
- **표정 LCD의 포트가 "쓰기는 되는데 읽히지 않는" 상태로 굳은 적이 한 번 있다(2026-12-29).** 보드는 COM3으로 잡히고 포트도 열리며 PC가 보내는 바이트도 받아 가는데,
  보드에서 오는 것은 한 바이트도 없었다. 펌웨어의 대답(`'?'`)도 기록 도구의 연결(`Failed to connect to ESP32-S3: No serial data received`)도 실패했다.
  포트를 닫았다 열기, RTS로 재시작 시도, DTR 올리기로는 풀리지 않았고, **USB 케이블을 뽑았다 꽂으니 곧바로 풀렸다.** 관리자 권한이 있으면 `pnputil /restart-device`로도 될 것으로 보이나 해 보지 못했다(권한 없음).
  앱을 프로세스 번호로 강제로 닫은 직후에 생겼지만, 같은 방법으로 닫은 다른 두 번과 backend만 강제로 끝낸 세 번에는 생기지 않아 원인은 모른다.
  앱에서는 이 상태가 "보드를 찾지 못함"과 같게 보인다(`backend.log`에 `not a ReFocus display, left alone`). LCD가 갑자기 반응하지 않으면 케이블부터 다시 꽂는다.
- 포트의 RTS 선만 올렸다 내려서는 이 보드가 재시작하지 않는다(가동 시간 `up`이 이어지는 것으로 확인). 재시작이 필요하면 기록 도구의 재시작(`esptool … chip-id`)이나 보드의 RESET 버튼을 쓴다.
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
