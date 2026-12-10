# ReFocus — 테스트 계획

fixture·측정 절차·실물 증거. 자동 시험과 실물 시험의 증거는 섞지 않는다. 판정 현황은 `PROGRESS.md`.

## 실행

| 층 | 명령 | 위치 | 현재 결과 (2026-12-10) |
| --- | --- | --- | --- |
| Unit · Integration | `.venv/Scripts/python -m pytest` (`backend/`) | `backend/tests` | 194 통과 |
| UI Unit | `npm test` (`app/`) | `app/src/**/*.test.ts(x)` | 114 통과 |
| 타입 | `npm run typecheck` (`app/`) | renderer + electron/e2e | 오류 0 |
| E2E / Windows | `npm run e2e` (`app/`) | `app/e2e` | 4건. 마지막 실행(영상 표시 반영 뒤, 두 번에 나눠 실행)에서 4건 모두 통과. 그 전의 전체 실행에서는 기준 시나리오가 파일 삭제 대기 15초 초과로 1회 실패했고 단독 재실행에서 통과했다 |
| Hardware | 사람이 실물로 수행 | 아래 "실물 시험" | 미수행 — BLOCKED |

## fixture와 대역

| 이름 | 내용 | 쓰는 곳 |
| --- | --- | --- |
| 가짜 시계 | `FakeClock` — 단조 ms를 시험이 직접 전진 | 모든 Unit·Integration |
| 합성 특징점 | `Frame(t_ms, ear, pitch, yaw, input_idle_ms)` 또는 무효·`turned` 프레임. 개안 EAR 0.30, 닫힘 0.06 | 감지·세션 시험 |
| 실측 수치 | 한 사람의 실제 측정에서 나온 값: 화면 0.229 / 키보드 0.018(+16.8°) / 감음 0.014 / 고개 떨굼 +22.7° / 선생님 −14.5°. 원자료는 보관하지 않고 수치만 시험에 넣었다 | `test_detection.py`의 회귀 시험 |
| 샘플 순번 음성 | 값이 절대 샘플 번호(mod 30000)인 PCM — 범위를 샘플 단위로 검산 | 링·클립 시험 (T-22~24) |
| 입력 대역 | `NullCamera`·`NullMic`·`StubPushClient`·`InlineExecutor`·`MemoryStore` | Integration |
| HTTP 대역 | `httpx.MockTransport`로 200/401/429/503/지연/유실 주입 | 요약·푸시 어댑터 |
| 저장 장애 | `Storage.free_bytes_override`·`used_bytes_override`, 쓰기 함수 교체, 열린 파일 핸들 | T-31, T-33, T-24 |
| 시험 음원 | `backend/fixtures/lecture_ko.wav` — Windows TTS(Heami)로 만든 한국어 강의 낭독 54.5초 | dev 빌드 가상 마이크, `scripts/check_stt.py` |
| 가상 카메라 | 시나리오: 정상 / 눈 감김 지속 / 반복 닫힘+떨굼 / 필기 / 아래 보기(눈 가려짐) / 얼굴 없음 | dev 빌드 S02, E2E |

대역과 시뮬레이션은 dev 빌드에만 있고 별도 프로필·DB를 쓴다. 시뮬레이션 세션과 대역이 받은 푸시에는
실물 관찰 기록을 남길 수 없다(409 `simulated_evidence`).

## 시험 ↔ 파일

| 시험 | 파일 |
| --- | --- |
| T-10, T-11, T-12, T-13 | `backend/tests/test_detection.py` |
| T-22, T-23·T-24의 범위 규칙 | `backend/tests/test_audio_ring.py` |
| T-18 (계획), 푸시 요청 형식 | `backend/tests/test_alerts.py` |
| T-01~T-04, T-14, T-18~T-21, T-23, T-24, T-32 | `backend/tests/test_session.py` |
| T-25~T-28, T-34 | `backend/tests/test_jobs.py`, `test_summary.py` |
| T-31, T-33, T-35 | `backend/tests/test_storage.py` |
| T-36, API 계약·인증 | `backend/tests/test_api.py` |
| T-04, T-06, T-28~T-30, T-36, 기준 시나리오 | `app/e2e/reference.spec.ts`, `resilience.spec.ts` |
| 감지 확인 창 (DEC-043, T 번호 없음) | `backend/tests/test_check.py`, `app/src/check/check.test.tsx`, `app/e2e/check.spec.ts` |
| 미리보기 영상 (DEC-008, T 번호 없음) | `backend/tests/test_preview_image.py` — 축소·좌우 반전, 두 화면이 열려 있을 때만 요청, 데이터 폴더에 흔적 없음 |
| 화면 규칙(오버레이 키, NULL 각성 시간, 단계 표시 등) | `app/src/screens/screens.test.tsx`, `app/src/lib/*.test.ts` |
| 설치 파일 (DEC-045, T 번호 없음) | `backend/scripts/build_runtime.py --check`(묶음 자체 점검), `app/e2e-packaged/packaged.spec.ts`(`npm run e2e:packaged`) |

## E2E가 실제로 확인하는 것

`reference.spec.ts` — dev 빌드, 가상 카메라·마이크, 외부 API 대역, **전사는 실제 Faster-Whisper**:
온보딩 → 기기 화면 → 20초 보정 → 세션 시작(더블클릭에도 1개) → 창 닫기 후에도 활성 시간·장치 유지 →
눈 감김 시나리오 → +0 모바일 요청 → +10 재요청 → +20~21.5초 PC 경고(최상위·전체 화면·정적) →
키보드 확인 → 창이 숨겨진 채 노트 완성(포커스 불변) → 근거 5곳 재생 위치 오차 ≤ 0.5초 →
삭제 후 파일·조회 불가 → 트레이 일시정지·재개 → 세션 종료 → 앱 종료 후 backend·worker 프로세스 0.

`resilience.spec.ts` — 배포 빌드에 `dev.*`·시험 훅·시뮬레이션 패널 없음 / 세션 중 backend 강제 종료 →
트레이 오류 → 자동 재기동 → 세션 `interrupted`, 장치 꺼짐, 자동 재개 없음.

`check.spec.ts` — dev 빌드, 가상 카메라: 대시보드 버튼으로 별도 창이 열림(역할 `check`, Node·경로 없음) →
시험 모드에서 카메라만 켜짐·영상과 특징점이 이 창에만 도착(메인 창에는 0) → 아래 보기는 보류 → 눈 감김 2초는 창에만 확정(세션·이벤트·경고 창 0) →
세션 시작 시 카메라를 넘기고 실제 판정 표시 → 세션 종료 뒤 카메라를 스스로 다시 켜지 않음 → 창을 닫으면 카메라 해제 → 트레이 메뉴로도 열림.

`e2e-packaged/packaged.spec.ts` — **패키징된 `ReFocus.exe`**(`release/win-unpacked` 또는 `REFOCUS_PACKAGED_EXE`로 지정한 설치본), 격리 프로필, 입력 없음:
backend가 앱 안의 `resources\python\python.exe`로 뜸 → 배포 빌드·IDLE·음성 모델 `ready`·카메라와 마이크 꺼짐·오류 0 →
`devtools.py` 없음, `dev.*` 404, 시험 훅 없음 → 첫 화면 표시 → 자료가 프로필에 생김 → 종료 뒤 backend 프로세스 0.
설치 파일을 만들 때는 그 전에 묶음 자체 점검이 돈다: 필요한 모듈 import, 빈 그림에 얼굴 모델, 합성 음성의 CPU 전사,
GPU 우선 요청이 CPU로 넘어가는지, backend 서버의 기동·응답·종료. **둘 다 카메라·마이크를 열지 않는다** — 설치본의 실제 수집은 사람이 확인한다.

E2E가 확인하지 **못하는** 것: 네이티브 트레이 클릭, 실제 다른 앱 위에 뜨는지, 실제 카메라·마이크, 실제 푸시, 다른 PC에서의 설치.

## 실물 시험 (Hardware — 사람이 수행)

준비: 배포 빌드(`npm start`), iPhone 14 Pro·Apple Watch SE2에 Pushover 설치, S02에서 키 입력과 개인 보정.
실행 ID는 시뮬레이션과 섞지 않는다. 화면 캡처만으로 진동을 통과시키지 않는다.

| 시험 | 절차 | 통과 조건 |
| --- | --- | --- |
| T-17 | S02 "시험 알림 보내기" → 기기를 보고 관찰 기록 작성 | 요청 결과와 관찰(기종·잠금·집중 모드·표시 기기·진동·시각)이 따로 남음 |
| T-15 | iPhone 잠금, Watch 착용·잠금 해제. 실제로 눈을 감아 확정 발생 → S13 이벤트에 관찰 기록 | Watch 표시 + 진동 체감 |
| T-16 | Watch 경로 실패 시 iPhone 잠금 해제·햅틱 확인 후 같은 방법 | iPhone 표시 + 진동. 둘 다 실패면 P0 차단 |
| T-19 | 네트워크를 끊고 VS Code 사용 중 확정 → +20초 | 1초 안에 편집기 위 표시, 닫으면 편집기로 포커스 복귀 |
| T-05 | 창을 닫고 VS Code 10분 사용 | 프레임·PCM 순번이 계속 증가 (S13 활성 시간, 노트 길이로 확인) |
| T-07 | 세션 중 절전 → 복귀 | 재개를 누르기 전 캡처 없음. 종료 후 `python.exe` 잔여 0 |
| T-08 | 세션 중 카메라 분리 | 졸음 이벤트 0, DEVICE_ERROR. 연결 후 재개하면 프레임 재개 |
| T-09 | 녹음 세션 중 마이크 분리 → 복원 | 감지 유지, 노트에 gap 위치·길이 표시, 무음 삽입 없음 |

`scripts/check_devices.py`(카메라+마이크 동시, 저장 없음)와 `scripts/check_stt.py`(GPU/CPU 전사 시간)는
I0·P2·P4의 보조 측정 도구다.

`scripts/diagnose_eyes.py <출력.jsonl>`은 실제 얼굴의 자세별 눈꺼풀·고개 수치를 재는 안내 창이다(약 80초, 7자세).
감지 규칙을 다른 사람·카메라에 맞춰 볼 때 쓴다. ReFocus 세션이 카메라를 쓰고 있으면 측정을 시작하지 않는다.
영상은 저장하지 않지만 출력 파일에는 눈 주변 랜드마크 좌표가 들어가므로 분석이 끝나면 지운다.

## 아직 설계만 있고 실행하지 않은 측정 (PRD 7장·22장)

참가자 5명 × 모의 징후 8회 감지율과 정상 5시간 오탐, 실물 20회 푸시 지연, 실제 장치 동기 오차,
12분 한국어 음성 10건의 p95, 8시간 안정성, 강의실 용어 20개 보존(P3), 사용자 가치 4개 질문.
동의한 참가자·허가된 강의 음성·실물 기기가 있어야 한다.

---

## 명세 원문 (SPEC 11장)

자동 시험과 실물 시험의 증거를 구분한다.

| 시험 | 준비·행동 | 기대 결과와 증거 |
| --- | --- | --- |
| Unit / Pytest·Vitest | 합성 특징점, 가짜 시계, 샘플 순번, 잘못된 설정으로 경계 양쪽 실행 | 상태·단계·오디오 범위·UI 표시를 단언. fixture ID와 테스트 보고서 |
| Integration | 임시 SQLite 디렉터리, 입력 대역, 401/429/503·지연·저장 실패 주입 | 이벤트와 클립·알림의 ID 일치. 전사 성공 후 재시도 시 전사 재실행 0 |
| E2E / Windows | Playwright의 실험적 `_electron.launch`, 격리 `userData`와 시험 빌드. 시작→트레이→가상 이벤트→경고 확인→노트 재생→삭제·종료 | Electron main과 renderer 상태·작업 완료·프로세스 종료 확인. 네이티브 트레이 터치와 타 앱 위 표시 여부는 실물 Windows에서 별도 검증 |
| Hardware | iPhone 14 Pro·Watch SE2, Windows PC의 실제 카메라·마이크. 시험 버튼 후 유효한 실제 징후로 확정 발생 | API 접수 ID, 관찰 기기·화면·진동 체감·잠금·집중 모드·시각 별도 기록. 화면 캡처만으로 진동 통과 금지 |

### 기기 상태별 시험 및 모바일 판정표

| 기기·조건 | 관찰할 결과 | 판정 |
| --- | --- | --- |
| iPhone 잠금 / Watch 착용·잠금 해제 | 판정 → 푸시 요청 → 실제 수신처와 진동 | Watch 수신+진동이면 통과 |
| Watch 경로 실패 / iPhone 알림 허용 | 같은 실제 판정으로 iPhone 수신·진동 관찰 | iPhone 수신+진동이면 통과 |
| 집중 모드 / 햅틱 OFF / 인터넷 차단 | 전달·체감·PC 경고를 각각 기록 | 진동 없음 또는 양쪽 실패면 필수 조건 미충족 |
| API 200 / 실제 기기 미수신 | 응답 ID는 요청 성공만 증명 | 미통과 |
| 재접속 / 만료된 알림 | TTL 30초 경과분 처리 여부 | 오래된 이벤트 재발송 금지 |

- **기준 시나리오:** 준비 → 보정 → 세션 시작 → 트레이 숨김 → 졸음 확정 → 모바일 알림 → PC 경고 → 각성 확인 → 로컬 전사·허가된 요약 → 원음 근거 재생 → 삭제 → 앱 종료. (실물과 시뮬레이션은 실행 ID 분리)
