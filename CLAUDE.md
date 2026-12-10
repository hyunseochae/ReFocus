# ReFocus — 작업 진입점

오프라인 강의에서 졸음 징후를 감지하고(웹캠), 조용히 깨운 뒤(모바일 → PC), 놓친 구간의
음성을 근거가 연결된 복구 노트로 돌려주는 Windows 로컬 우선 데스크톱 앱.
`징후 감지 → 각성 지원 → 구간 복구`.

## 읽는 순서

1. `docs/PROGRESS.md` — 지금 어디까지 됐고 무엇이 막혀 있는지
2. `docs/TASK.md` — 현재 승인된 태스크 (한 세션에 하나, WIP=1)
3. `docs/SPEC.md` — FR·상태·예외·합격 기준 / `docs/PRD.md` — 왜, 범위, 비목표
4. `docs/ARCHITECTURE.md` — 프로세스·시간축·데이터 소유 / `docs/DESIGN.md` — 화면·토큰
5. `docs/DECISION.md` — 명세가 정하지 않은 부분을 어떻게 정했는지
6. `docs/TEST_PLAN.md`, `docs/ENVIRONMENT.md`, `docs/HARNESS.md`, `docs/CLEANUP.md`

`refocus_prd_spec.md`는 v1.1 설계 제출본 원본이다. 수정하지 않는다.

## 구조

```
backend/refocus/   Python 3.11 · FastAPI — 감지, 음성 링, 경고 단계, 복구 작업, 로컬 API
backend/tests/     Pytest (Unit · Integration) — 가짜 시계, 합성 특징점, 샘플 순번 음성
app/electron/      Electron main(트레이·창·전원·IPC 경계) · preload
app/src/           React UI (S01~S15) · shared/contract.ts = UI↔main↔backend 계약
app/e2e/           Playwright Electron E2E (dev 빌드, 시뮬레이션 입력)
app/e2e-packaged/  패키징된 앱 기동 시험 (release/win-unpacked 또는 설치본, 입력 없음)

감지 확인 창(DEC-043)은 디렉터리를 따로 둔다 — 이 창의 코드는 여기에만 넣는다:
backend/refocus/check/   시험 모드 상태와 창에 보내는 판정 payload
app/electron/check/      창 생성 (별도 BrowserWindow, 역할 'check')
app/src/check/           창 화면 · 그래프 · 문구 · 스타일 · 단위 시험
```

## 명령

```bash
# backend/ 에서
.venv/Scripts/python -m pytest                 # 단위·통합
.venv/Scripts/python scripts/prepare_models.py # 얼굴·STT 모델 준비 (오프라인 전에)
.venv/Scripts/python scripts/check_devices.py  # 실제 카메라·마이크 점검 (저장 없음)
.venv/Scripts/python scripts/diagnose_eyes.py out.jsonl  # 실제 얼굴의 자세별 수치 측정
# app/ 에서
npm run typecheck && npm test                  # 타입 · Vitest
npm run e2e                                    # 빌드 후 Electron E2E
npm start                                      # 배포 모드 실행 (실제 장치·실제 API)
npm run start:dev                              # dev 빌드 (FR-36 시뮬레이션 패널, 별도 프로필)
npm run dist                                   # 설치 파일 → release/ReFocus-Setup-<버전>.exe (DEC-045)
npm run dist:dir && npm run e2e:packaged       # 설치 파일 없이 묶음만 만들어 기동 시험
```

## 범위

- **P0만** 구현한다: FR-01~FR-36. 완료·차단 현황은 `docs/PROGRESS.md`.
- **하지 않는다:** FR-37(날짜별 통계, P1), P2(시스템 오디오·적응형 길이·컨디션 분석),
  회원가입·결제·클라우드 서버·자체 모바일 앱·모델 학습·전체 강의 녹음·수면 진단·이해도 판정.
- P5(실물 판정 → 노트 근거 재생 → 삭제, 장시간 시험)가 통과하기 전에는 P1 통계에 손대지 않는다.

## 금지

- 웹캠 프레임을 디스크·로그·네트워크로 내보내지 않는다. 특징만 쓰고 버린다.
  화면에는 **보정 화면과 감지 확인 창이 열려 있는 동안만** 축소한 미리보기 영상을 보낸다(DEC-008).
  그 밖의 화면·창에는 보내지 않고, renderer도 받은 영상을 저장하거나 남겨 두지 않는다.
- 녹음 허가(`permitted`) 없이 마이크를 열지 않는다. 불허·불명은 감지 전용이다.
- 원음을 외부로 보내지 않는다. 외부 요약은 세션별 동의가 켜졌을 때 구간 ID와 전사만,
  전송 직전에 동의·예산을 다시 확인하고 보낸다.
- 키·전사 원문·원음·강의명을 로그, SQLite, 푸시 문구에 넣지 않는다.
- renderer에 Node·URL·파일 경로·토큰을 주지 않는다. `contract.ts`의 명령 집합만 쓴다.
- 결측(얼굴 없음, 프레임 공백, 마이크 끊김)을 졸음이나 무음으로 채우지 않는다.
- 범위 계산에 시스템 시계를 쓰지 않는다. 단조 시계와 샘플 수만 쓴다.
- 시뮬레이션 통과를 실물 증거로 기록하지 않는다. API 200은 수신·진동의 증거가 아니다.
- 절전 복귀·재시작·백엔드 복구 뒤에 수집을 자동으로 다시 켜지 않는다.
- dev 전용 경로(`devtools.py`, `dev.*`, `__refocus*` 훅)를 배포 빌드에서 닿게 만들지 않는다.

## 검증 규칙

- 임계값·시간 상수는 `backend/refocus/config.py` 한 곳에 있다. 바꾸면 경계 시험과
  `docs/DECISION.md`를 같이 고친다. 감지 수치는 추측이 아니라 실제 얼굴 측정으로 바꾼다.
- 감지 규칙 중 v1.1과 달라진 부분은 `docs/SPEC.md` 0장이 본문보다 우선한다.
- FR을 바꾸면 해당 T-xx 시험을 같이 고친다. 추적표는 `docs/SPEC.md` 23장.
- 판정은 `PASS`(완료 조건 전부 + 증거) / `FAIL`(재현된 불일치) / `BLOCKED`(장치·허가·환경
  증거 없음) 셋뿐이다. 구현자의 자기 보고만으로 PASS를 쓰지 않는다.
- Hardware 유형 시험(T-05, 07, 08, 09, 15, 16, 17, 19)은 사람이 실물로 관찰해 기록하기 전까지 BLOCKED다.
- UI 계약을 바꾸면 `contract.ts` → backend 스냅샷/뷰 → `app/electron/routes.ts` → 화면 순으로 맞춘다.

## 중단 조건 (멈추고 사용자에게 묻는다)

- 실제 알림 발송, 실제 강의 녹음, 참가자 시험이 필요한 단계
- Pushover·OpenAI 키나 유료 호출이 필요한 단계
- 명세의 고정 조건(모바일 P0, 백그라운드 감지, 허가 조건)을 바꿔야만 진행되는 경우
- 실물 모바일 경로가 양쪽 다 실패 — P0 차단이며 PC 경고만으로 통과시키지 않는다

## 세션을 끝낼 때

`docs/CLEANUP.md` 체크리스트를 따르고 `docs/PROGRESS.md`에 결과·차단 사유·다음 진입점을 남긴다.
