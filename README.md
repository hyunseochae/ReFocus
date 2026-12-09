# ReFocus

> **잠깐 졸아도, 배움은 놓치지 않도록.**

오프라인 강의에서 졸음 징후를 웹캠으로 감지하고, 조용히 깨운 뒤, 놓친 구간의 강의 음성을 근거가 연결된 복구 노트로
돌려주는 Windows 데스크톱 앱입니다. 전체 강의를 녹음하지 않고, 영상은 저장하지 않으며, 처리는 PC 안에서 합니다.

`징후 감지` → `각성 지원` → `구간 복구`

> **현재 상태:** P0 기능(FR-01~FR-36)은 구현됐고 자동 시험은 통과합니다. 실물 기기 시험(모바일 진동, 절전, 장치 분리)은
> 아직 하지 않아 **출시 전 단계**입니다. 자세한 판정은 [docs/PROGRESS.md](docs/PROGRESS.md).

| 학습 중 | PC 경고 | 복구 노트 |
| --- | --- | --- |
| ![대시보드](docs/images/dashboard.png) | ![PC 전체 화면 경고](docs/images/pc-alert.png) | ![복구 노트](docs/images/recovery-note.png) |

화면은 dev 빌드에서 가상 카메라·마이크로 찍은 것입니다.

## 어떻게 동작하나

| 단계 | 사용자가 보는 것 | 뒤에서 일어나는 일 |
| --- | --- | --- |
| 준비 | 강의 녹음 허가 여부, 장치 확인, 개인 보정 20초 | 허가된 장치만 연다 |
| 학습 | 트레이 아이콘. 창을 닫아도 계속 동작 | 프레임에서 눈꺼풀·고개 특징만 뽑고 버린다. 최근 5·10·15분 음성만 RAM에 둔다 |
| 개입 | 휴대폰·워치 진동 → 10초 뒤 한 번 더 → 20초 뒤 PC 전체 화면 경고 | 이벤트 하나에 단계별 기록과 음성 범위를 묶는다 |
| 확인 | `깨어 있어요` 버튼, 또는 눈을 뜨고 3초 | 경고를 닫고 음성의 끝을 확정한다 |
| 복구 | 노트 준비 배지 | PC에서 전사(Faster-Whisper) → 동의했을 때만 전사 텍스트로 요약 |
| 검토 | 요약 문장의 근거를 누르면 원문과 원음이 그 위치로 이동 | 근거가 없는 문장은 표시하지 않는다 |

60초까지 반응이 없으면 경고를 닫고 세션을 일시정지한 뒤 휴식을 권합니다.

## 주요 기능

- **개인별 보정** — 사람마다 다른 눈 크기와 카메라 위치를 20초 측정으로 반영
- **졸음 판정** — 눈 감김 2초 지속, 반복 닫힘 + 고개 떨굼, 고개 숙임 30초 지속
- **판정 보류** — 키보드·마우스를 쓰는 중, 아래를 보는 중, 옆을 보는 중, 얼굴이 안 보일 때는 졸음으로 세지 않음
- **단계별 각성 지원** — 모바일 푸시(Pushover) 2회 후 PC 경고. 소리·점멸 없음
- **이벤트 음성만 보존** — 졸음 확정 시점의 직전 구간부터 각성 확인까지. 끊긴 구간은 무음으로 채우지 않고 표시
- **근거 기반 복구 노트** — 주제·요약·개념·용어·원리·예시·선행 내용, 문장마다 원문 구간 연결
- **백그라운드 실행** — 창을 닫아도 트레이에 남고, 실제 카메라·마이크 상태를 표시
- **데이터 관리** — 노트 단건·세션·전체 삭제, 보관 기간 1·7·30일, 저장 한도 2GB

## 개인정보 원칙

- 웹캠 프레임은 디스크·로그·네트워크 어디에도 남기지 않습니다. 보정 화면의 미리보기도 얼굴 특징점 좌표뿐입니다.
- 마이크는 강의 녹음이 **허가됐다고 선택한 세션**에서만 엽니다. 불허·불명이면 감지 전용입니다.
- 원음은 PC 밖으로 나가지 않습니다. 외부 요약은 세션별 동의가 켜졌을 때만, 구간 ID와 전사 텍스트만 보냅니다.
- 키보드·마우스는 **마지막 입력 이후 경과 시간**만 읽습니다. 어떤 키인지, 무엇을 입력했는지는 읽지 않습니다.
- API 키는 Windows 자격 증명 관리자에만 저장하고 화면에는 가려서 보여 줍니다.
- 푸시 문구에 강의명·시각표·판정 점수를 넣지 않습니다.

## 요구 사항

| 항목 | 내용 |
| --- | --- |
| OS | Windows 11 x64 |
| 런타임 | Python 3.11, Node.js (개발은 26.14로 했고 더 낮은 버전은 확인하지 않았습니다) |
| 장치 | 웹캠(필수), 마이크(복구 노트를 쓸 때) |
| GPU (선택) | NVIDIA GPU가 있으면 전사가 빨라집니다. 없으면 CPU로 동작 |
| 모바일 알림 (선택) | [Pushover](https://pushover.net) 계정과 iPhone 앱 |
| 요약 (선택) | OpenAI API 키. 없으면 전사 원문과 원음만 제공 |

## 설치

PowerShell 기준입니다.

```powershell
git clone https://github.com/hyunseochae/ReFocus.git
cd ReFocus\backend

py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt       # CPU만 쓸 때
.venv\Scripts\python -m pip install -r requirements-gpu.txt   # NVIDIA GPU가 있을 때 추가
.venv\Scripts\python scripts\prepare_models.py                # 얼굴·음성 모델 (약 490MB)

cd ..\app
npm ci
```

개발에 쓴 정확한 버전 조합은 `backend\requirements.lock`에 있습니다. 모델은 실행 중에 내려받지 않으므로
인터넷이 없는 교실에 가기 전에 준비해 두어야 합니다.

## 실행

```powershell
cd app
npm start            # 실제 카메라·마이크, 실제 Pushover·OpenAI
npm run start:dev    # dev 빌드: 기기 연결 화면에 시뮬레이션 패널, 별도 프로필
```

처음 실행하면 온보딩 → 기기 연결 → 개인 보정 순서로 진행합니다. 보정할 때는 카메라를 쳐다보지 말고
**노트북 화면을 평소처럼** 보세요. 창을 닫아도 앱은 트레이에 남으며, 완전히 끄려면 트레이 메뉴의 `앱 종료`를 누릅니다.

### 모바일 알림 설정

1. pushover.net에서 가입하고 iPhone에 Pushover 앱을 설치해 로그인합니다.
2. 대시보드의 **User Key**와, `Create an Application/API Token`으로 만든 **API Token**을 확인합니다.
3. ReFocus의 기기 연결 화면에 두 값을 저장하고 `시험 알림 보내기`를 누릅니다.
4. 기기에서 표시와 **진동**을 직접 확인한 뒤 관찰 결과를 기록합니다. "응답 200"은 요청이 접수됐다는 뜻일 뿐입니다.

별도의 iPhone·Watch 앱은 필요 없습니다. 어느 기기가 울릴지는 iOS가 정합니다.

## 시험

```powershell
cd backend; .venv\Scripts\python -m pytest     # 단위·통합 168개
cd ..\app;  npm run typecheck; npm test         # 타입 검사, 화면 단위 95개
npm run e2e                                     # 실제 Electron을 띄우는 E2E 3개
```

E2E는 창과 전체 화면 경고를 실제로 띄우므로 앱을 쓰고 있지 않을 때 실행하세요.

실제 얼굴에서 수치를 재 보려면 `backend\scripts\diagnose_eyes.py`를 씁니다(약 80초, 영상 저장 없음).
장치 점검은 `check_devices.py`, 전사 속도는 `check_stt.py`입니다.

## 구조

```
backend/refocus/   Python · FastAPI — 감지, 음성 링, 경고 단계, 복구 작업, 로컬 API
backend/tests/     Pytest — 가짜 시계, 합성 특징점, 샘플 순번 음성
app/electron/      Electron main(트레이·창·전원·IPC 경계), preload
app/src/           React 화면(S01~S15), shared/contract.ts = UI↔main↔backend 계약
app/e2e/           Playwright Electron E2E
docs/              PRD, SPEC, 아키텍처, 결정 기록, 시험 계획, 진행 상태
```

화면(renderer)은 장치·네트워크·파일에 직접 접근하지 않습니다. 정해진 명령만 main 프로세스에 보낼 수 있고,
main만 로컬 백엔드(127.0.0.1, 실행마다 새 비밀값)와 통신합니다.

## 알려진 한계

- **실물 시험 미수행.** 모바일 진동, 절전·복귀, 카메라·마이크 분리, 다른 앱 위의 PC 경고는 사람이 실물로 확인해야 합니다.
- **감지 규칙은 한 사람의 측정으로 맞춘 값입니다.** 다른 사람, 안경, 역광, 다른 카메라 위치에서는 확인하지 않았습니다.
- **고개를 먼저 떨군 채 조는 경우는 30초 뒤에 잡습니다.** 카메라가 화면 위에 있으면 "눈을 뜨고 아래 보기"와
  "눈 감기"가 같은 값으로 보여 구분할 수 없습니다. 눈을 먼저 감고 고개가 내려가는 경우는 2초입니다.
- **옆을 40° 넘게 보는 동안은 감지하지 않습니다.** 선생님이 옆에 있다면 노트북을 그쪽으로 돌려 두세요.
- **Pushover와 OpenAI는 실제 호출로 검증하지 않았습니다.** 요약 모델 이름과 요금은 설정에서 바꿀 수 있습니다.
- 전사는 합성 음성으로만 시험했습니다. 실제 강의실의 거리·잡음에서는 확인하지 않았습니다.
- 설치 프로그램이 없습니다. 저장소에서 실행합니다.
- 날짜별 통계(P1), 온라인 강의의 시스템 오디오(P2)는 만들지 않았습니다.

졸음 "징후"를 알려 주는 도구이며 수면 진단이나 학습 이해도 평가가 아닙니다.

## 문서

| 문서 | 내용 |
| --- | --- |
| [refocus_prd_spec.md](refocus_prd_spec.md) | 원본 제품 요구사항·기능 명세 v1.1 |
| [different.md](different.md) | 명세와 구현이 다른 점 |
| [docs/PROGRESS.md](docs/PROGRESS.md) | 시험 결과, FR별 판정, 남은 일 |
| [docs/SPEC.md](docs/SPEC.md) | 기능 명세. 0장에 실측 후 바뀐 감지 규칙 |
| [docs/DECISION.md](docs/DECISION.md) | 명세가 정하지 않은 부분을 어떻게, 왜 정했는지 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 프로세스, 시간축, 데이터 소유, 경계 |
| [docs/ENVIRONMENT.md](docs/ENVIRONMENT.md) | 버전, 모델 해시, 이 PC에서 잰 값 |
| [docs/TEST_PLAN.md](docs/TEST_PLAN.md) | 시험 구성, 실물 시험 절차 |

## 기술 스택

Electron 45 · React 19 · TypeScript · Vite / Python 3.11 · FastAPI · MediaPipe Face Landmarker · OpenCV ·
sounddevice · Faster-Whisper(CTranslate2) · SQLite / Pytest · Vitest · Playwright

라이선스는 아직 정하지 않았습니다.
