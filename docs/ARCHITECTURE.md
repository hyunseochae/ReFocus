# ReFocus — 아키텍처

시간·경계·데이터 소유를 다룬다. 요구사항은 `SPEC.md` 9.2, 결정 근거는 `DECISION.md`.

## 프로세스

```
React UI (renderer, sandbox)        장치·네트워크·Node 접근 없음
   │  preload: window.refocus.invoke(command) / on(event)   ← 닫힌 명령 집합
Electron main                       단일 인스턴스 · 트레이 · 창 · 전원 · 토큰/포트 보유
   │  HTTP + WebSocket, 127.0.0.1:임의 포트, x-refocus-token (실행마다 새 값)
Python backend (FastAPI)            오케스트레이터 = 유일한 상태 작성자
   ├─ 카메라 스레드 2개   읽기(최신 프레임만) → MediaPipe 특징 추출 → 프레임 폐기
   ├─ 마이크 스레드       PortAudio 콜백은 큐에 넣고 반환 → 16 kHz mono PCM16 → 세션 녹음 파일(.part)에 이어 쓰기
   ├─ I/O 스레드 풀       푸시 요청, 세션 종료 때의 WAV 봉인 (감지를 막지 않음)
   ├─ LCD 스레드          표정 LCD가 꽂혀 있으면 USB 시리얼로 상태·방향·눈 디자인 1바이트씩 (없어도 그대로 동작, DEC-046)
   └─ worker 프로세스     세션이 끝난 뒤: Faster-Whisper 전사 → 요약 요청 (동시성 1, 낮은 우선순위)
SQLite(WAL) + clips/*.wav           Electron userData/data 아래. 세션당 녹음 파일 하나 (DEC-048)

표정 LCD (선택 하드웨어)            ESP32-S3-LCD-1.47B, 펌웨어는 firmware/ — 한 바이트씩 받아 눈 표정만 그린다 (평소·경고, 세션 중에는 사용자의 두 눈을 따로 따라 함, 눈 디자인 다섯 가지)
```

- 창을 닫아도 main과 backend는 계속 돈다. renderer는 언제든 다시 만들 수 있고, 다시 뜨면 스냅샷을 읽는다.
- backend가 응답하지 않으면(2초 heartbeat 3회 누락 또는 프로세스 종료) 트레이가 "수집 중"을 내리고 오류를 표시한다.
  main이 backend를 다시 띄우면 열린 세션은 `interrupted`가 되고 수집은 자동으로 재개되지 않는다.
  그때까지 쓴 녹음은 "중간에 끊긴 녹음"으로 봉인돼 노트가 된다. main은 새 backend가 준비되면 앞 프로세스의
  스냅샷을 버린다 — 새 프로세스의 seq는 처음부터 다시 세고, 복구가 상태를 발행해 연결 전에 이미 1을 넘을 수 있다.
- backend는 main의 프로세스 핸들을 기다리다가 main이 사라지면 스스로 종료한다 (D-13).

## 모듈 (backend/refocus)

| 파일 | 책임 | 순수 로직 |
| --- | --- | --- |
| `config.py` | 명세의 임계값·시간 상수 전부 | — |
| `clock.py` | 단조 시계 / 가짜 시계 | ✓ |
| `detection.py` | EAR 비율, 지속 닫힘, 반복+떨굼, 유효성, 미인식, 각성 유지, 보정 | ✓ |
| `recording.py` | 세션 녹음: `.part`에 이어 쓰기, 시간↔샘플 대응(`Timeline`), gap, 봉인(헤더 → 디스크 반영 → 이름 변경 → 해시) (DEC-048) | 대응·gap은 ✓ |
| `alerts.py` | 단계 계획(+0/+10/+20/+60), Pushover 어댑터 | 계획은 ✓ |
| `orchestrator.py` | 세션·이벤트·경고·녹음(시작·기록·봉인) 상태 기계, 스냅샷 발행 | — |
| `jobs.py` | 세션당 하나인 복구 작업의 상태 기계, 재시도, 동의·예산 검사 | — |
| `worker.py` / `stt.py` / `summary.py` | 별도 프로세스 실행기, 로컬 전사, 근거 검증 요약 | 검증은 ✓ |
| `storage.py` | 한도, 만료, 삭제, 비정상 종료 복구(끊긴 녹음 봉인), 스키마 1 자료 정리 | — |
| `views.py` | 노트·기록 조회 모델, 졸았던 구간 계산(`dozed_ranges`) | — |
| `api.py` / `server.py` | 로컬 API, 인증, 진입점 | — |
| `devices.py` | 실제 카메라(OpenCV+MediaPipe)·마이크(sounddevice) | — |
| `lcd.py` | 표정 LCD 연결(포트 찾기 → 펌웨어 이름 확인 → 상태 바이트 전송·반복·재연결). 자기 스레드에서만 시리얼을 만진다 (DEC-046) | — |
| `devtools.py` | FR-36 시뮬레이션 (dev 빌드에서만 import) | — |

장치 스레드는 오케스트레이터 상태를 만지지 않고 메시지만 보낸다(`sources.py`). 오케스트레이터
루프가 메시지를 소비하고 20ms 주기로 시간 규칙을 진행한다. 그래서 잠금을 쥔 채 장치를 닫아도 교착이 없다.

## 시간축

- 세션은 시작 UTC와 단조 시계 원점을 함께 저장한다. DB의 모든 `*_ms`는 세션 원점 기준 단조 ms다.
- 화면에 보이는 시각 = `start_utc + ms`. 시스템 시계를 고쳐도 범위는 움직이지 않는다.
- 오디오 위치 = (단조 시각 − 녹음 첫 샘플 시각 − 그 앞의 gap 합) × 16 샘플/ms. gap 안의 시각은 그 gap 바로 뒤 샘플로 간다.
- 녹음 범위 = 세션에서 마이크가 켜져 있던 시간 전부. 일시정지·마이크 끊김·오버런은 gap이며 파일에는 샘플이 없다.
- 졸았던 구간 = 이벤트마다 `[onset_ms, closed_ms]`를 위 대응으로 녹음 위치에 옮긴 것. `onset_ms` = 확정 시각 − 확정에
  걸린 시간이었다(눈 감김 2초, 고개 떨굼 반복 10초, 고개 숙임 지속 30초). 2026-12-30부터는 감지기가 확정과 함께 내주는 **그 1분을 세기 시작한 첫 프레임의 시각**(`DetectorOutput.onset_ms`, DEC-054)이고, 이벤트를 만들 때 저장한다.
  녹음 안의 위치는 저장하지 않고 조회할 때 계산한다.
- 프레임 간격 250ms 초과, 얼굴 없음, 마이크 끊김은 **관찰되지 않은 시간**이다. 연속 타이머를 끊고 gap으로 남긴다.

## 상태

```
앱:    IDLE → CALIBRATING → IDLE
       IDLE → CHECKING → IDLE        (감지 확인 창의 시험 모드: 카메라만, 기록·알림 없음. 세션·보정을 시작하면 끝난다)
세션:  MONITORING ⇄ ALERTING → MONITORING
       MONITORING/ALERTING → PAUSED | DEVICE_ERROR → (수동 재개) MONITORING → 종료 시 IDLE
작업:  PENDING → TRANSCRIBING → SUMMARIZING → COMPLETED | FAILED(재개 단계 기록)
녹음:  (마이크를 처음 열 때) 쓰는 중 .part → (세션 종료) 봉인 .wav → 작업 등록
       쓰는 중에 backend가 죽으면 다음 시작 때 봉인 + partial 표시. 허가 철회는 그 자리에서 삭제
```

작업은 세션당 하나이고 녹음이 봉인된 뒤에만 생긴다. 세션이 진행 중일 때는 전사·요약이 돌지 않는다(DEC-048).

열린 이벤트는 세션당 하나(DB 부분 유니크 인덱스). 같은 시각에 겹치면
`중단·권한 철회 > 직접 확인 > 안정 개안 > 타임아웃 > 단계 상승` 순으로 처리한다(`_event_step`).

## 데이터 소유

| 데이터 | 위치 | 밖으로 나가는가 |
| --- | --- | --- |
| 웹캠 프레임 | 카메라 스레드의 메모리, 특징 추출 직후 폐기 | 보정 화면·감지 확인 창이 열려 있는 동안만 축소한 미리보기(JPEG)와 랜드마크 좌표가 그 화면으로 간다. 저장·로그 없음 (DEC-008) |
| 세션 음성 (녹음이 허가된 세션만) | 쓰는 중 `clips/<cid>.wav.part` → 세션 종료 때 `clips/<cid>.wav` (rename, sha256 기록). 세션당 하나. RAM에는 쓰기 버퍼(최대 1MB)만 있다 | 아니오. 재생은 봉인된 뒤에만, main이 인증해 중계 |
| 전사 | SQLite `segment` (세션 녹음 전체) | 외부 요약 동의 시 구간 ID + 텍스트 + 불확실 표시만. 강의 전체 분량이 한 번에 나간다 |
| 노트 | SQLite `note` (세션당 하나, 검증 통과 항목만) | 아니오 |
| 졸았던 구간 | 저장하지 않는다. `event.onset_ms`·`closed_ms`와 녹음의 gap으로 조회할 때 계산한다 | 아니오. 요약 요청에도 넣지 않는다 |
| 키 | Windows 자격 증명 관리자 (`ReFocus`) | UI에는 마스킹 값만 |
| 개인 기준 | SQLite `baseline` (EAR 중앙값·기준 자세, 장치별) | 아니오 |
| 이벤트가 열려 있는지 (1비트) | 오케스트레이터의 메모리 | 표정 LCD가 연결돼 있으면 USB 시리얼로 `'1'`(열림)·`'0'`(아님) 한 바이트 (DEC-046) |
| 이 프레임에서 두 눈이 각각 얼마나 떠 있는지 (눈마다 세 단계, 세션 중에만) | 감지기의 프레임별 출력 `DetectorOutput.eyes`(감음·가늘게·보통 — `크게`는 DEC-052로 뺐다)와 `lids`. 저장하지 않는다. 단계를 가르는 기준인 "이 눈이 이번 세션에서 평소 얼마나 떠 있었는지"도 감지기의 메모리에만 있고 세션이 끝나면 사라진다 | 표정 LCD로 한 바이트 `'A'`~`'K'` 가운데 아홉 가지(`'A'` + 왼쪽 눈 단계 × 4 + 오른쪽 눈 단계, 단계는 0~2). 프로토콜 3 펌웨어에는 `'c'`·`'o'`만. 관찰되지 않은 프레임(얼굴 없음·옆을 봄·판정 보류·프레임 공백)에는 보내지 않고 `'0'`으로 돌린다. EAR·각도 같은 측정값은 나가지 않는다. 표시 전용이며 판정에는 쓰이지 않는다 (DEC-047, DEC-049, DEC-052) |
| 표정 LCD를 그리는 방향 (1비트) | SQLite 설정 `lcd_flip`. 보드도 마지막으로 들은 방향을 자기 flash에 기억한다 | 표정 LCD로 `'n'`(바로)·`'f'`(180° 돌림) 한 바이트 (DEC-046) |
| 표정 LCD의 눈 디자인 (다섯 가지 중 하나) | SQLite 설정 `lcd_design`(`round`·`pupil`·`pixel`·`cat`·`ring`, 이름과 순서는 `config.LCD_DESIGNS`). 보드도 마지막으로 들은 디자인을 자기 flash에 기억한다 | 표정 LCD로 `'q'`~`'u'` 한 바이트(프로토콜 5 이상의 펌웨어에만). 사용자가 고른 설정값이고 사용자를 관찰한 값이 아니다. 이 선으로 나가는 것은 위 상태·두 눈의 단계·방향·이 디자인, 그리고 식별 질문 `'?'`뿐이다 (DEC-050) |

파일 경로는 backend만 안다. renderer는 `refocus-media://clip/<cid>` 같은 불투명 주소만 받는다.

## 경계 규칙

- renderer: `contextIsolation`, `sandbox`, Node 없음, 권한 요청 전부 거부, 외부 이동·새 창 차단,
  CSP `connect-src 'none'`.
- preload: `invoke`, `on`, `role` 세 가지만 노출한다.
- main: 명령 이름을 화이트리스트로 확인하고 식별자를 `^[A-Za-z0-9_-]{1,80}$`로 검사한 뒤 경로에 넣는다.
  `dev.*`는 배포 빌드에서 backend에 닿기 전에 거절한다. 패키징된 앱은 항상 배포 빌드다.
- backend: 토큰 없는 요청은 HTTP·WebSocket 모두 401. `devtools`는 `REFOCUS_BUILD=dev`일 때만 import된다.
- 설치본(DEC-045): main은 `resources\python\python.exe`만 실행하고 PATH의 Python으로 넘어가지 않는다. 그 인터프리터는
  `python311._pth` 때문에 `PYTHON*` 환경 변수·레지스트리·사용자 site-packages를 읽지 않는다. `devtools.py`는 실려 있지 않다.
  프로그램 폴더에는 쓰지 않고, 자료는 전부 `%APPDATA%\ReFocus\data`에 둔다.

## 계약

`app/src/shared/contract.ts`가 단일 출처다. backend는 상태가 바뀔 때마다(그리고 2초마다) seq가 증가하는
전체 스냅샷을 WebSocket으로 보낸다. seq가 건너뛰거나 재접속하면 main이 `GET /state`로 다시 읽는다.
