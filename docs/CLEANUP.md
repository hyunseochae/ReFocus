# ReFocus — 종료 체크리스트

세션을 끝낼 때마다 수행한다. 명세 19장.

## 체크리스트

1. **임시 자료**
   - [ ] `%TEMP%\refocus-e2e-*`, `%TEMP%\refocus-drive-*` (E2E·수동 구동의 격리 프로필) 삭제
   - [ ] `app/e2e-results/`, `app/test-results/` 삭제
   - [ ] 임시 음성·디버그 파일 삭제. 익명 재현 입력(`backend/fixtures/`)은 보존
2. **실행 환경**
   - [ ] Electron·`python.exe -m refocus.server`·worker 프로세스가 남아 있지 않은지 확인
   - [ ] 카메라 표시등이 꺼졌는지, 마이크 사용 표시가 없는지 확인
3. **정보 점검**
   - [ ] 저장소에 키·`.env`·`*.db`·`*.wav`(fixture 제외)가 들어가지 않았는지 확인 (`.gitignore`)
   - [ ] 로그·문서·시험 산출물에 키, 전사 원문, 원음, 강의명이 없는지 확인
   - [ ] 디버그용 출력과 임시 훅이 배포 경로에 남지 않았는지 확인 (`__refocus*` 훅은 dev 빌드 전용)
   - [ ] 자격 증명 관리자에 시험용 항목(`ReFocus-selftest` 등)이 남지 않았는지 확인
4. **기록**
   - [ ] `docs/PROGRESS.md`: 시험 결과, 판정, 차단 사유, 수정 범위, 다음 진입점
   - [ ] 기술 결정이 있었다면 `docs/DECISION.md`, 요구사항이 바뀌었다면 `SPEC.md`와 해당 시험
5. **인계**
   - [ ] 실물 시험을 하지 못한 항목은 `BLOCKED`로 남기고 필요한 장치·허가를 적는다
   - [ ] 증거 위치(시험 파일, 관찰 기록, 측정 스크립트 출력)를 적는다

확인 명령:

```powershell
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='electron.exe'" | Select-Object ProcessId, CommandLine
Get-ChildItem $env:TEMP -Directory -Filter 'refocus-*'
```

## 보존하는 증거

| 증거 | 위치 |
| --- | --- |
| 자동 시험 | `backend/tests/`, `app/src/**/*.test.ts(x)`, `app/e2e/` — 명령은 `TEST_PLAN.md` |
| 환경·측정값 | `docs/ENVIRONMENT.md`, `backend/requirements.lock`, `app/package-lock.json` |
| 실물 관찰 기록 | 앱 DB의 `observation`·`mobile_test` 테이블 (S02·S13에서 입력) |
| 재현 입력 | `backend/fixtures/lecture_ko.wav` (합성 음성 — 개인 음성 아님) |

## 다음 세션 재현 절차

```bash
cd backend && .venv/Scripts/python -m pytest        # 194 통과가 기준선
cd ../app && npm run typecheck && npm test && npm run e2e
```

기준선이 깨져 있으면 새 작업을 시작하지 말고 원인부터 기록한다.

## 2026-12-09 세션 정리 기록

- E2E·수동 구동의 임시 프로필, `app/e2e-results/` 삭제함.
- 남은 Electron·backend·worker 프로세스 없음을 확인함.
- 자격 증명 관리자의 시험 항목(`ReFocus-selftest`)은 시험 직후 삭제했고 잔여 없음을 확인함.
- 실제 `%APPDATA%\ReFocus`·`ReFocus-dev` 프로필은 만들지 않았다(모든 실행이 격리 프로필 사용).
- 실제 카메라·마이크는 장치 점검으로 두 번(각 5~6초) 열었고, 프레임·음성은 저장하지 않았다.

## 2026-12-09 세션 정리 기록 (감지 규칙 조정)

- 실제 얼굴 측정 파일(눈 주변 랜드마크 좌표 포함)과 분석 스크립트를 임시 폴더에서 삭제함. 문서에는 집계 수치만 남김.
- 측정은 사용자가 창에서 `시작`을 누른 뒤에만 카메라를 열었고 영상은 저장하지 않았다(두 번, 각 약 80초).
- E2E 임시 프로필과 `app/e2e-results/` 삭제함.
- 사용자가 직접 실행한 배포 빌드(`%APPDATA%\ReFocus`)는 건드리지 않았다. 새 규칙은 앱을 다시 시작해야 적용된다.

## 2026-12-10 세션 정리 기록 (문서 작업)

- 문서만 바꿨다: `docs/DECISION.md` 형식 변경, `different.md`·`PROGRESS.md`에 그 사실 반영.
- 세션 초반에 dev 빌드를 격리 프로필(`%TEMP%\refocus-paste-probe-*`, 가상 입력·메모리 키 저장소)로 네 번 띄웠다가 닫았다. 임시 프로필과 남은 프로세스가 없음을 확인함. 실제 카메라·마이크·외부 API는 쓰지 않았다.

## 2026-12-10 세션 정리 기록 (감지 확인 창)

- E2E를 네 번 돌렸다(감지 확인 2회, 전체 1회, 기준 시나리오 1회). 모두 격리 프로필·가상 입력이다. `%TEMP%\refocus-e2e-*` 4개와 `app/e2e-results/`를 삭제함.
- 사용자가 직접 띄운 배포 빌드(`%APPDATA%\ReFocus`, 10:15 시작)가 실행 중이었다. 건드리지 않았다. 그 인스턴스는 빌드 전의 코드로 돌고 있으므로 새 창을 쓰려면 앱을 완전히 종료한 뒤 다시 시작해야 한다.
- 사용자 앱 DB는 읽기 전용으로 집계만 조회했다(이벤트 사유·횟수, 키 유무). 값·원문은 읽지 않았다.
- 실제 카메라·마이크·Pushover·OpenAI는 쓰지 않았다.

## 2026-12-10 세션 정리 기록 (미리보기 영상)

- E2E를 두 번 더 돌렸다(감지 확인 1회, 기준 시나리오+복원력 1회). 격리 프로필·가상 카메라다. 임시 프로필과 `app/e2e-results/`를 삭제함.
- 영상 경로는 가상 카메라가 그린 그림과 합성 프레임으로만 확인했다. **실제 카메라의 영상은 한 번도 켜 보지 않았다.**
- 사용자가 실행 중인 앱(11:24 시작)은 건드리지 않았다. 영상 표시는 앱을 다시 시작해야 적용된다.

## 2026-12-10 세션 정리 기록 (고개 기준 자세 수정 · README · main 병합)

- DEC-044 수정 뒤에는 Pytest만 다시 돌렸다(194 통과). **E2E는 DEC-044와 README 커밋 뒤에 다시 돌리지 않았다** — 마지막 E2E 통과는 영상 표시 커밋 시점이다.
- 작업 브랜치 셋(`feature/detection-check-window`, `feature/preview-video`, `fix/pose-reference`)을 `main`으로 fast-forward 병합해 올렸다. 원격 브랜치는 지우지 않았다.
- 임시 프로필(`%TEMP%\refocus-*`), `app/e2e-results/`, `app/test-results/` 없음. 자격 증명 관리자에 시험 항목(`selftest`) 없음. 추적 중인 `.env`·`*.db` 없음, `*.wav`는 fixture 하나뿐임을 확인함.
- Pushover 키가 저장소에 올라갔는지 사용자 요청으로 점검했다: 모든 git 객체·프로젝트 파일·앱 데이터에서 유무만 확인했고 값은 출력하지 않았다. 저장소에는 없다.
- **정리 시점에 앱이 실행 중이다.** 사용자 요청("재시작")으로 띄운 배포 빌드(`%APPDATA%\ReFocus`, 12:29 시작)이고 사용자가 쓰고 있어 닫지 않았다. 체크리스트 2번(남은 프로세스·카메라 표시등)은 사용자가 트레이에서 종료한 뒤에야 충족된다.
- 이 세션에서 실제 카메라·마이크를 연 것은 사용자가 그 앱에서 직접 한 조작뿐이다. Pushover·OpenAI는 호출하지 않았다.

## 2026-12-10 세션 정리 기록 (설치 파일 · DEC-045)

- 설치 파일을 두 번 빌드했고(리허설, 최종) 각각 이 PC에 무인 설치 → 기동 시험 → 무인 제거를 했다. 정리 시점에 설치 폴더(`%LOCALAPPDATA%\Programs\refocus`),
  바탕 화면·시작 메뉴 바로 가기, 제거 항목이 **남아 있지 않음**을 확인함. 지금 이 PC에 ReFocus는 설치돼 있지 않다.
- 리허설 설치가 남긴 `%LOCALAPPDATA%\refocus-updater\installer.exe`(693 MB)는 직접 지웠다. 최종본은 스스로 지운다(`installer.nsh`).
- 사용자 프로필 `%APPDATA%\ReFocus`는 설치·제거 전후 파일 수·크기·최근 수정 시각만 비교했고 같았다. 내용은 읽지 않았다.
  기동 시험은 전부 격리 프로필(`%TEMP%\refocus-e2e-*`)이었다. 다만 패키징된 앱은 배포 빌드라 자격 증명 관리자의 `ReFocus` 항목 **유무**를 읽는다(값은 화면에도 기록에도 나오지 않는다).
- E2E 전체 1회 + 기준 시나리오 단독 1회, 패키징 기동 시험 5회. `%TEMP%\refocus-e2e-*` 4개, `app/e2e-results/`, 작업용 임시 파일을 삭제함.
- 남은 Electron·ReFocus·python 프로세스 없음. 자격 증명 관리자에 시험 항목(`selftest`) 없음.
- 실제 카메라·마이크·Pushover·OpenAI는 쓰지 않았다. 묶음 자체 점검의 얼굴 모델은 빈 그림, 음성 모델은 합성 음성 fixture로 돌렸다.
- **남겨 둔 것:** `app/stage/`(묶음 약 690 MB)와 `app/release/`(설치 파일 694 MB, 풀린 앱 1.5 GB). 둘 다 `.gitignore`에 있고 `npm run dist`로 다시 만들 수 있다. 설치 파일을 다른 곳에 옮긴 뒤에는 지워도 된다.
- 패키징 도구(electron-builder 26.18.0)를 `app/`의 devDependency로 추가했다(`package.json`, `package-lock.json`). 빌드 때 Electron·NSIS·7zip을 `%LOCALAPPDATA%\electron-builder\Cache`와 `%LOCALAPPDATA%\electron\Cache`에 내려받았고 그대로 두었다.
- 사용자 요청으로 `feature/installer` 브랜치에 커밋해 올렸고, 같은 날 다시 사용자 요청으로 `main`에 fast-forward 병합했다.
  **다른 PC·실제 카메라로 확인하기 전의 작업이라는 점은 병합 뒤에도 그대로다**(`PROGRESS.md` "설치 파일"의 남은 확인).

## 2026-12-10 세션 정리 기록 (GitHub 사전 릴리스 · DECISION Status)

- 사용자 요청으로 GitHub에 `v0.1.0` 사전 릴리스를 만들고 설치 파일·고지·SBOM을 올렸다. 태그 `v0.1.0`이 원격에 생겼다(`2c211c5`).
  이 PC에 GitHub CLI가 없어서, 사용자에게 물은 뒤 `git push`가 쓰는 저장된 로그인(Git Credential Manager)으로 GitHub API를 호출했다.
  토큰 값은 화면·파일·로그에 남기지 않았고, 새로 설치한 도구도 없다. 저장소는 비공개다.
- 올리기 전에 풀린 앱 폴더 전체에서 사용자 이름과 빌드 PC 경로가 들어 있는지 찾아봤고 없었다.
- `DECISION.md`의 Status를 현재 구현 상태로 고쳐 쓰느라 코드를 읽기만 했다. 앱·시험·장치는 실행하지 않았다.
- 릴리스용 임시 파일(업로드 스크립트, 릴리스 설명, Status 변환 스크립트)은 작업용 임시 폴더에 있었고 삭제함.
- 남은 Electron·ReFocus·python 프로세스 없음. 설치된 ReFocus 없음(위 기록과 같다).
- 이 문서 변경(`README.md`의 릴리스 안내, `docs/DECISION.md`, `docs/ENVIRONMENT.md`, `docs/PROGRESS.md`, `docs/CLEANUP.md`)은 릴리스를 올린 뒤에
  사용자 요청으로 `main`에 커밋해 올렸다. **릴리스 태그(`2c211c5`)에는 들어 있지 않다** — 태그의 문서는 Status가 아직 `확인 대기`로 적힌 판이다.
