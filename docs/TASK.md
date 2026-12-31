# ReFocus — 현재 태스크

한 세션에 승인된 태스크는 하나다(WIP=1). Planner가 착수 전에 이 파일을 확정한다.

## 진행 중

### TASK-005 · 세션 전체 녹음과 세션당 노트 하나 (2026-12-29 구현 — 사용자의 실물 확인이 남음)

사용자가 2026-12-29에 실제 세션을 써 본 뒤 요청했다: "놓친 부분 앞뒤 10초 정도만 가져오는 게 아무 소용이 없다. 모든 음성을 받아서 노트 정리를 하고
그 전체 중에서 내가 졸았을 때 한 부분이 어딘지 뜨게끔 만들고 싶어." 범위를 바꾸는 일이라 세 가지를 물었고 답은 **"전체 녹음으로 바꾸고 노트 하나로, 끝날 때 한 번에"**였다.
이 태스크는 `CLAUDE.md` 범위의 "하지 않는다: 전체 강의 녹음"과 FR-22~FR-24(순환 버퍼·이전 음성 고정·봉인), FR-25~FR-29(이벤트별 복구 작업·노트)를 바꾼다. 결정은 DEC-048.

| 항목 | 내용 |
| --- | --- |
| 바뀌는 것 | 녹음을 허가한 세션은 시작부터 종료까지 한 파일로 저장한다(일시정지 동안은 비고 gap으로 남는다). 세션을 끝낼 때 전체를 한 번 전사하고, 외부 요약에 동의했으면 한 번 요약한다. 노트는 세션당 하나이고, 전사와 요약 항목 위에 졸았던 구간(이벤트의 징후 시작 ~ 닫힘)을 표시한다 |
| 없어지는 것 | RAM 순환 버퍼(5·10·15분)와 그 설정, 이벤트별 클립·작업·노트, 노트 단건(이벤트) 삭제 |
| 그대로인 것 | 녹음 허가 없이는 마이크를 열지 않는다. 원음은 밖으로 나가지 않는다. 외부 요약은 세션별 동의가 있을 때 구간 ID·전사(+불확실 표시)만, 보내기 직전에 동의·예산을 다시 확인한다. 졸았던 구간이 어디인지는 밖으로 보내지 않는다(표시는 PC에서 계산한다). 감지·경고 단계·LCD는 건드리지 않는다 |
| 변경 경로 | `backend/refocus/`의 `db.py`(스키마 2 + 이전), `recording.py`(새 파일), `audio_ring.py`, `orchestrator.py`, `jobs.py`, `storage.py`, `views.py`, `api.py`, `summary.py`, `config.py` (`devtools.py`는 계획에 넣었지만 고칠 것이 없었다) / `app/src/shared/contract.ts` → `app/electron/routes.ts`·`main.ts`(재기동한 backend의 상태를 받는 부분 — E2E가 찾은 결함) → `app/src/screens/`(대시보드·노트 목록·노트 상세·기록·설정·복구), `app/src/lib/`, `app/src/mock/` / 시험 전부 / 문서(`SPEC.md` 0장, `CLAUDE.md` 범위, README의 개인정보 원칙) |
| 기존 자료 | 스키마 1의 이벤트별 녹음·전사·노트는 새 구조로 옮길 수 없다. **새 backend가 사용자 프로필로 처음 뜰 때 지운다**(세션·이벤트 기록은 남긴다). 사용자에게 알린 뒤에만 그 프로필로 띄운다 |
| 완료 조건 | Pytest·Vitest·타입 검사 통과, dev 빌드에서 합성 음성으로 세션 → 종료 → 노트(졸음 구간 표시)까지 확인. 실제 강의 음성·실제 OpenAI 호출·실제 얼굴은 사용자 몫 |
| 제외 | 긴 전사를 나눠 요약하기(모델 한도를 넘는 강의), 진행 중 실시간 전사, 녹음 파일 내보내기, 화자 구분 |
| 판정에 미치는 영향 | FR-22~FR-29와 T-22~T-31·T-34의 내용이 바뀐다. 바뀐 요구사항은 `SPEC.md` 0장에 적고 시험을 함께 고친다. **출시 보류**는 그대로다 |

진행 순서: ① 스키마·녹음기·오케스트레이터·작업·보관·뷰·API와 Pytest ② 계약 → main → 화면 → mock과 Vitest·타입 검사 ③ dev 시뮬레이션·E2E ④ 문서. **네 단계 모두 2026-12-29에 끝냈다.**

결과: Pytest 266 · Vitest 121 · 타입 오류 0 · E2E 4건 통과. 완료 조건의 "dev 빌드에서 합성 음성으로 세션 → 종료 → 노트(졸음 구간 표시)"는 E2E 기준 시나리오가 본다.
같은 날 사용자의 선택("다시 띄우기 — 기존 이벤트별 자료 삭제")에 따라 배포 빌드를 사용자 프로필로 띄웠고, 스키마 1의 이벤트 클립 4개와 그 전사·노트가 지워졌다(세션 11·이벤트 37건의 기록은 유지).
**남은 것은 사용자의 실물 확인이다**(`PROGRESS.md` "전체 녹음과 세션 노트"의 R-1~R-5). 변경은 `feature/whole-session-recording` 브랜치에 커밋돼 있고 `main`에는 없다.

### TASK-006 · 졸음 확정 조건을 "잠든 모습 1분" 하나로 (2026-12-30 구현 — 사용자의 실물 확인과 E2E 실행이 남음)

사용자가 2026-12-30에 실제 세션을 써 본 뒤 요청했다: "수면 디텍팅이 너무 예민해. 눈만 감지하면 안될듯 … 눈이 감겨있고 몸의 움직임이 거의 없고
고개가 떨어지는 등 … 누가봐도 저 사람 잔다 하는 행동. 그런걸 다 디텍팅 해서 1분 이상일 경우 알림을 보내야 할듯. 지금 너무 많이 울려." 결정은 DEC-054.

| 항목 | 내용 |
| --- | --- |
| 바뀌는 것 | 확정 경로 셋(눈 감김 2.0초 / 10초 안의 감김 3회 + 고개 떨굼 / 고개 숙임 30초)을 하나로: 눈을 뜬 것이 보이지 않고 입력과 고개 돌림이 없는 "잠든 모습"이 관찰된 시간 60초. 민감도는 닫힘 경계만 바꾼다. 졸았던 구간의 시작은 그 1분의 첫 프레임 |
| 그대로인 것 | 닫힘 경계, 닫힘으로 세는 조건(입력·고개 숙임 보류), 고개 기준, 의심 0.8초, 미인식·자리 비움, 확정 뒤의 경고 단계와 쿨다운, 결측을 졸음으로 채우지 않는 것 |
| 변경 경로 | `backend/refocus/detection.py`·`config.py`·`orchestrator.py`·`check/probe.py`·`devtools.py`(주석) / `app/src/shared/contract.ts`(`CheckFrame`) → `app/src/check/`(문구·막대)·`mock/backend.ts`·`components/DevPanel.tsx`·`screens/Settings.tsx` / 시험(`backend/tests/` 여덟 파일, `app/src/check/check.test.tsx`, `app/e2e/reference.spec.ts`·`check.spec.ts`, `playwright.config.ts`) / 문서(`SPEC.md` 0.2절, README, `different.md` C-16) |
| 완료 조건 | Pytest·Vitest·타입 검사 통과. **실제 얼굴로 1분 규칙이 맞게 도는지는 사용자 몫**(`TEST_PLAN.md` S-1~S-6) |
| 제외 | 몸 전체의 움직임(얼굴 위치·크기 변화) 측정, 1분 미만 졸음의 알림 없는 표시, 졸다 깨다 반복을 잡는 비율 규칙, 엎드려 얼굴이 사라진 경우, 설치 파일 다시 만들기 |
| 판정에 미치는 영향 | FR-11·FR-12·FR-14의 완료 기준이 0.2절 기준으로 바뀐다(T-11·T-12). **출시 보류**는 그대로다 |

결과: Pytest 326(같은 날 DEC-055 뒤 329) · Vitest 124 · 타입 오류 0. E2E는 두 건을 고쳤고, 사용자가 돌려 달라고 한 뒤 **5건 모두 통과**했다(첫 실행은 시험의 순서 문제로 1건 실패). 세 가지가 모두 있어야 한다는 뜻이 아니라 위처럼 읽은 것은 되묻지 않고 정한 해석이다.
사용자가 v0.2.0 사전 릴리스를 요청해 `feature/whole-session-recording`에 커밋했고(`9ee4af1`, 태그 `v0.2.0`), 2026-12-30에 설치 파일을 만들어 GitHub에 사전 릴리스로 게시했다(`PROGRESS.md` "설치 파일"의 v0.2.0). 남은 확인은 `PROGRESS.md` "졸음 확정 조건 변경".

같은 날 더한 것 — **가장 큰 얼굴만 판정(DEC-055):** 새 규칙으로 돌려 본 사용자가 "아예 나를 디텍팅 못하는데"라고 했다. 실제 카메라를 재 보니 두 번째 얼굴 때문에 프레임의 86%가 무효(FR-13 "다중 얼굴 = 무효")였고, 사용자가 "가장 큰 얼굴만 판정하게 바꿔줘"라고 했다. `backend/refocus/devices.py`(`largest_face`)와 `backend/tests/test_features.py`를 고쳤다(Pytest 329). FR-13의 그 문장은 `SPEC.md` 0장의 새 행이 대신한다.

### 그 밖

**2026-12-31 — 읽으면 빠지는 비정상 종료 알림(DEC-057), v0.3.0.** 태스크로 따로 세우지 않은 작은 수정이다. 사용자가 "오류 연결 확인했으면 1이 사라져야지. 계속 떠있냐"라고 했고, `오류·연결`을 열어 읽으면 그 항목이 목록과 사이드바 건수에서 빠지게 했다(지금도 이어지는 문제는 남는다). 이어서 "커밋하고 푸시해줘 버전 3도 올려줘"라고 해서 버전을 0.3.0으로 올려 같은 브랜치에 커밋했고(`eea1eda`, 태그 `v0.3.0`), 설치 파일을 만들어 GitHub에 사전 릴리스로 게시했다. 릴리스 전의 E2E에서 재생한 녹음의 삭제가 미뤄지는 결함이 드러나 함께 고쳤다. 결과는 `PROGRESS.md` "오류·연결의 건수와 바탕화면 바로가기"와 "설치 파일"의 v0.3.0.

`TASK-000 P0 초기 구현`은 2026-12-09에 종료했다(결과는 `PROGRESS.md`).

`TASK-002 감지 확인 창`은 사용자가 직접 요청해 2026-12-10에 구현을 마쳤다(DEC-043). 자동 시험은 통과했고,
**실제 얼굴로 쓰는 확인은 사용자 몫으로 남아 있다.** 그 결과에 따라 책상을 볼 때의 오탐(아래 `PROGRESS.md`)을 다룬다.

`TASK-003 설치 파일`은 사용자가 2026-12-10에 직접 요청했다("배포해야 한다는데 — 설치 가능한 파일로 만들어 줘").
DEC-020이 "배포 준비 태스크가 승인될 때"로 미뤄 둔 일이다. 구성은 DEC-045.

| 항목 | 내용 |
| --- | --- |
| 범위 | electron-builder(NSIS) 설치 파일, Python 런타임·패키지·모델 포함, 제3자 고지·SBOM 자동 생성 |
| 변경 경로 | `backend/scripts/build_runtime.py`·`check_runtime.py`, `app/scripts/package.mjs`·`make-icon.mjs`, `app/electron-builder.yml`, `app/e2e-packaged/`, `app/electron/main.ts`(설치본의 backend·Python 경로), 문서 |
| 완료 조건 | 설치 파일이 만들어지고, 묶음 자체 점검과 패키징된 앱 기동 시험이 통과하며, 설치 → 기동 → 제거가 빌드 PC에서 확인됨 |
| 제외 | 코드 서명, 자동 업데이트, GPU(CUDA) 포함, 제거 시 자료 삭제 화면, 다른 PC에서의 설치 시험 |
| 판정에 미치는 영향 | 없음. 설치 파일이 생겼다고 FR 판정이나 **출시 보류**가 바뀌지 않는다. Hardware 시험은 그대로 BLOCKED다 |

결과와 남은 확인은 `PROGRESS.md` "설치 파일".

`TASK-004 표정 LCD 연동`은 사용자가 2026-12-29에 직접 요청했다(계획서 `code_artifact (2).md`를 주며 "이거 읽고 하드웨어 연동 만들거야").
FR 밖의 선택 하드웨어다. 구성과 계획서와 달라진 점은 DEC-046.

| 항목 | 내용 |
| --- | --- |
| 범위 | ESP32-S3-LCD-1.47B 펌웨어(눈 표정 2종), backend의 USB 시리얼 연결(포트 찾기·이름 확인·재연결), 이벤트 열림/닫힘에 맞춘 상태 전송 |
| 변경 경로 | `firmware/`, `backend/refocus/lcd.py`·`config.py`·`orchestrator.py`·`server.py`, `backend/scripts/check_lcd.py`·`check_runtime.py`, `backend/tests/test_lcd.py`, `backend/requirements.txt`·`requirements.lock`, `app/e2e/`·`app/e2e-packaged/`(`REFOCUS_LCD=off`), 방향 설정으로 `app/src/shared/contract.ts`·`app/electron/routes.ts`·`app/src/screens/Settings.tsx`·`app/src/mock/backend.ts`·`app/src/screens/screens.test.tsx`, `.gitignore`, 문서 |
| 완료 조건 | 펌웨어가 보드에 올라가 이름을 대고, backend가 그 보드를 찾아 이벤트 동안 `'1'`·그 밖에는 `'0'`을 보내며, 보드가 없어도 기존 시험이 전부 통과한다. **화면에 표정이 실제로 보이는지는 사람이 본다**(`TEST_PLAN.md` "표정 LCD 실물 확인") |
| 같은 날 사용자 요청으로 더한 것 | 경고 테두리를 유리의 둥근 모서리에 맞춤. 화면을 위아래로 뒤집는 설정 `lcd_flip`(설정 화면의 항목 하나, 계약의 `Settings`에 한 줄, 펌웨어의 방향 명령과 기억) |
| 같은 날 더한 것 (2) | 눈 깜빡임 따라 하기(DEC-047), 두 눈을 따로 네 단계로 따라 하기 — 윙크·크게 뜬 눈(DEC-049, 사용자가 "왼쪽 눈만 감거나 눈을 더 크게 뜨는 것도 보이게 할 수 없느냐"고 물음). DEC-049는 `backend/refocus/devices.py`·`detection.py`·`config.py`·`lcd.py`·`orchestrator.py`, `firmware/src/main.cpp`(프로토콜 4), `backend/scripts/check_lcd.py`·`diagnose_eyes.py`, 시험(`test_detection.py`·`test_features.py`·`test_lcd.py`)을 고쳤다. 졸음 판정 규칙은 바꾸지 않았다. 사용자가 실제 세션에서 화면을 보고 "잘 따라 해"라고 알렸다(L-9). 단계의 경계는 측정 없이 정한 값 그대로다 |
| 같은 날 더한 것 (3) | 눈 디자인 다섯 가지와 그것을 고르는 설정(DEC-050, 사용자가 "눈 디자인 좀 여러개 만들어서 설정할 수 있게 해줘"라고 요청). 펌웨어(`firmware/src/main.cpp`, 프로토콜 5 — 디자인별 그리기, `'q'`~`'u'`, flash에 기억), `backend/refocus/config.py`(`LCD_DESIGNS`)·`lcd.py`(`design_byte`, `set_design`)·`orchestrator.py`(설정 `lcd_design`), 계약 `Settings.lcd_design`·`app/electron/routes.ts`·`app/src/components/EyeDesignPicker.tsx`, `backend/scripts/check_lcd.py`(`--design=`, `--designs`), 시험(`test_lcd.py`, `screens.test.tsx`). 졸음 판정과 눈 따라 하기의 규칙은 바꾸지 않았다. 결과는 `PROGRESS.md` "표정 LCD" |
| 같은 날 더한 것 (4) | 펫 화면(DEC-051, 사용자가 "앱에 팻 목록을 만들어서 거기서 눈이랑 화면 방향 조절할 수 있게" 해 달라고 요청). 주 메뉴의 `펫`(`#/pet`)과 `app/src/screens/Pet.tsx`, `Sidebar.tsx`·`router.ts`·`App.tsx`·`Icons.tsx`, 환경 설정에서 눈 디자인·방향 항목을 빼고 `펫 열기`만 남김(`Settings.tsx`), 시험(`screens.test.tsx`, `app/e2e/pet.spec.ts`). 설정·명령·보드로 가는 바이트는 바꾸지 않았다. "팻 목록"을 주 메뉴의 항목으로 읽은 것은 되묻지 않고 정한 해석이다 |
| 2026-12-30에 뺀 것 | 눈 따라 하기의 `크게` 단계(DEC-052, 사용자가 "눈 커지는건 빼자"라고 함). 눈마다 감음·가늘게·보통 세 단계가 됐다. `backend/refocus/detection.py`·`config.py`·`lcd.py`, `firmware/src/main.cpp`(프로토콜 번호 5 그대로), `backend/scripts/check_lcd.py`·`diagnose_eyes.py`, 시험(`test_detection.py`·`test_lcd.py`). 이 PC의 보드에는 2026-12-30에 릴리스에 없는 작업본(프로토콜 7, `크게` 제거 포함)을 기록했다. 바뀐 화면을 사람이 본 기록은 아직 없다 |
| 제외 | 연결 상태를 앱 화면에 보여 주기, 세 번째 표정(의심 단계), 보드의 RGB LED·IMU·SD 카드, 거치(자석·케이스), macOS에서의 확인 |
| 판정에 미치는 영향 | 없음. FR 판정과 **출시 보류**는 그대로다. Hardware 시험(T-05, 07, 08, 09, 15, 16, 17, 19)을 대신하지 않는다 |

결과와 남은 확인은 `PROGRESS.md` "표정 LCD".

## 다음 후보 — 승인 필요

### TASK-001 · P1 모바일 우선 PoC (실물)

명세 15장 순서상 다음 단계이고, 통과하지 못하면 P0가 차단된다. 사람과 실물 기기가 있어야 한다.

| 항목 | 내용 |
| --- | --- |
| FR | FR-15, FR-16, FR-17 (+ FR-18의 실물 경로) |
| 선행 | Pushover 계정·iOS 라이선스(30일 체험), iPhone 14 Pro·Watch SE2에 앱 설치, S02에서 키 입력, 개인 보정 |
| 허용 변경 경로 | `backend/refocus/alerts.py`, `app/src/screens/DeviceSetup.tsx`, `app/src/lib/copy.ts`, `docs/PROGRESS.md`·`DECISION.md` |
| fixture | 없음 — 실물. 배포 빌드(`npm start`)로 수행. dev 빌드 기록은 증거가 아님 |
| 절차 | `TEST_PLAN.md` "실물 시험"의 T-17 → T-15 → (실패 시) T-16 |
| 완료 조건 | 실제 졸음 판정으로 보낸 알림이 한 기기에서 **표시 + 진동**으로 관찰되고, 요청 결과와 관찰이 따로 기록됨. 기기 상태별 판정표(잠금·집중 모드·햅틱 OFF·인터넷 차단) 채움 |
| 제외 | Watch 직접 지정·동시 진동 강제, 자체 iOS/watchOS 앱, 알림 재전송, 긴급 우선순위 |
| 실패하면 | iPhone 잠금 해제·햅틱 설정으로 대체 시험. 양쪽 실패면 P0 차단 — PC 경고만으로 통과시키지 않음 |

### 그 뒤 순서 (명세 15·16장)

1. **P2 입력·백그라운드** — T-05, T-07, T-08, T-09, T-19. 실제 얼굴로 보정·감지가 되는지부터 확인.
2. **P3 강의실 품질** — 허가된 한국어 강의 샘플, 전문 용어 20개 중 16개 이상 보존.
3. **P4 전사 동시성** — CPU/GPU 12분 전사와 감지 겹침, p95 측정.
4. **P5 통합** — 실물 판정 → 노트 근거 재생 → 삭제, 8시간 시험. 통과 전 FR-37 금지.
5. 첫 실제 OpenAI 호출로 D-19(모델명·요금·응답 형식) 확인.
