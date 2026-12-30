# ReFocus — 작업 진입점

오프라인 강의에서 졸음 징후를 감지하고(웹캠), 조용히 깨운 뒤(모바일 → PC), 녹음이 허가된 강의의
음성 전체를 근거가 연결된 노트로 정리해 그 안에서 졸았던 구간을 표시해 주는 Windows 로컬 우선 데스크톱 앱.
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
backend/refocus/   Python 3.11 · FastAPI — 감지, 세션 녹음, 경고 단계, 복구 작업, 로컬 API
backend/tests/     Pytest (Unit · Integration) — 가짜 시계, 합성 특징점, 샘플 순번 음성
app/electron/      Electron main(트레이·창·전원·IPC 경계) · preload
app/src/           React UI (S01~S15) · shared/contract.ts = UI↔main↔backend 계약
app/e2e/           Playwright Electron E2E (dev 빌드, 시뮬레이션 입력)
app/e2e-packaged/  패키징된 앱 기동 시험 (release/win-unpacked 또는 설치본, 입력 없음)
firmware/          표정 LCD 펌웨어 (ESP32-S3-LCD-1.47B · PlatformIO · Arduino) — 선택 하드웨어, DEC-046
                   PC 쪽 연결은 backend/refocus/lcd.py 한 파일이다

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
.venv/Scripts/python scripts/check_lcd.py      # 표정 LCD 실물 점검 (앱을 끄고 실행. 화면은 사람이 본다)
# firmware/ 에서 (PlatformIO: ~/.platformio/penv/Scripts/pio)
pio run -t upload                              # 표정 LCD 펌웨어 빌드 + 보드에 기록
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
  회원가입·결제·클라우드 서버·자체 모바일 앱·모델 학습·수면 진단·이해도 판정.
- **전체 강의 녹음은 한다(DEC-048, 2026-12-29 사용자 요청 — v1.1의 비목표였다).** 녹음이 허가된 세션만 처음부터
  끝까지 한 파일로 녹음하고, 세션이 끝난 뒤 한 번 전사·요약해 세션당 노트 하나를 만든다. 졸았던 구간은 그 노트 안에
  표시한다. 세션이 진행 중일 때는 전사·요약을 하지 않는다. 바뀐 FR 동작은 `docs/SPEC.md` 0.1절에 있다.
- P5(실물 판정 → 노트 근거 재생 → 삭제, 장시간 시험)가 통과하기 전에는 P1 통계에 손대지 않는다.
- **표정 LCD(DEC-046)는 FR 밖의 선택 하드웨어다.** 사용자가 직접 요청했다. 꽂혀 있지 않아도 P0 동작은 같고,
  LCD가 생겼다고 FR 판정이나 출시 보류가 바뀌지 않는다. 눈 디자인과 화면 방향은 앱의 `펫` 화면(`app/src/screens/Pet.tsx`,
  명세의 S01~S15 밖)에서 정한다(DEC-050, DEC-051).

## 금지

- 웹캠 프레임을 디스크·로그·네트워크로 내보내지 않는다. 특징만 쓰고 버린다.
  화면에는 **보정 화면과 감지 확인 창이 열려 있는 동안만** 축소한 미리보기 영상을 보낸다(DEC-008).
  그 밖의 화면·창에는 보내지 않고, renderer도 받은 영상을 저장하거나 남겨 두지 않는다.
- 녹음 허가(`permitted`) 없이 마이크를 열지 않는다. 불허·불명은 감지 전용이다.
- 원음을 외부로 보내지 않는다. 외부 요약은 세션별 동의가 켜졌을 때 구간 ID와 전사만,
  전송 직전에 동의·예산을 다시 확인하고 보낸다. 어디에서 졸았는지(졸았던 구간)는 보내지 않는다 — 이 PC에서만 계산한다.
- 세션 중에 녹음 허가가 철회되면 그 세션의 녹음을 남기지 않는다(FR-24).
- 키·전사 원문·원음·강의명을 로그, SQLite, 푸시 문구에 넣지 않는다.
- renderer에 Node·URL·파일 경로·토큰을 주지 않는다. `contract.ts`의 명령 집합만 쓴다.
- 결측(얼굴 없음, 프레임 공백, 마이크 끊김)을 졸음이나 무음으로 채우지 않는다.
- 범위 계산에 시스템 시계를 쓰지 않는다. 단조 시계와 샘플 수만 쓴다.
- 시뮬레이션 통과를 실물 증거로 기록하지 않는다. API 200은 수신·진동의 증거가 아니다.
- 절전 복귀·재시작·백엔드 복구 뒤에 수집을 자동으로 다시 켜지 않는다.
- dev 전용 경로(`devtools.py`, `dev.*`, `__refocus*` 훅)를 배포 빌드에서 닿게 만들지 않는다.
- 표정 LCD로는 표정(`'0'`·`'1'`, 세션 중 두 눈을 따라 하는 `'A'`~`'K'`, 옛 펌웨어용 `'o'`·`'c'`), 그리는 방향(`'n'`·`'f'`), 설정에서 고른 눈 디자인(`'q'`~`'u'`, DEC-050), 식별 질문(`'?'`)의 한 바이트만 보낸다.
  눈은 **눈마다 세 단계(감음·가늘게·보통)**뿐이다(DEC-047, DEC-049. `크게`는 DEC-052로 뺐다 — 평소보다 크게 뜬 눈은 보통으로 보낸다). 프레임·랜드마크·측정값(EAR·각도)·점수·전사·이름을 보내지 않는다. 관찰되지 않은 프레임을 뜬 눈이나 감은 눈으로 보내지 않는다.
  이 단계는 **표시 전용**이다. 졸음 판정에 쓰지 않고, 판정 규칙을 LCD에 맞추려고 바꾸지 않는다.
  펌웨어가 이름을 대지 않은 포트에는 상태를 쓰지 않는다. 자동 시험은 실제 포트를 열지 않는다(`REFOCUS_LCD=off`).

## 검증 규칙

- 임계값·시간 상수는 `backend/refocus/config.py` 한 곳에 있다. 바꾸면 경계 시험과
  `docs/DECISION.md`를 같이 고친다. 감지 수치는 추측이 아니라 실제 얼굴 측정으로 바꾼다.
- 감지 규칙 중 v1.1과 달라진 부분은 `docs/SPEC.md` 0장이, 녹음·작업·노트·삭제 중 달라진 부분은 0.1절이 본문보다 우선한다.
  졸음을 확정하는 조건은 0.2절이다(DEC-054, 2026-12-30 사용자 요청): 잠든 모습이 관찰된 시간이 1분이 될 때 하나뿐이다.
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
