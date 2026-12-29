# ReFocus — 디자인

화면 번호·토큰·접근성 규칙. 화면별 동작과 예외는 `PRD.md` 6장.

## 토큰 (`app/src/styles/tokens.css`)

| 용도 | 값 |
| --- | --- |
| 기본 / 진한 보라 / 강조 | `#6C5DD3` / `#584AC5` / `#8B7DFF` |
| 성공 / 주의 / 오류 | `#22C55E` / `#F59E0B` / `#EF4444` |
| 배경 / 표면 | `#F8F9FC` / `#FFFFFF` |

- 서체: 한글 Pretendard, 영문 Inter. 둘 다 npm 패키지에서 번들한다(CDN 없음).
- 모티프: 보라색 링, 1.5px 선 아이콘(인라인 SVG), 고정 사이드바와 밝은 회색 작업 영역.
- 기본 창 1360×860, 최소 1100×720.

## 화면 ↔ 구현

| 화면 | 경로 | 파일 (`app/src/screens`) |
| --- | --- | --- |
| S01 온보딩 | `#/welcome` | `Onboarding.tsx` |
| S02 기기 연결 | `#/setup` | `DeviceSetup.tsx` (+ dev 빌드에서만 `DevPanel`) |
| S03 개인 보정 | `#/calibration` | `Calibration.tsx`, `LandmarkCanvas` |
| S04 / S05 대시보드 | `#/` | `Dashboard.tsx` |
| S06 트레이 | — (네이티브) | `app/electron/main.ts`, `routes.ts`의 `trayModel` |
| S07 / S08 모바일 알림 | — (기기 화면) | 앱 안에서는 S02 시험 알림 + 관찰 기록, S13 이벤트별 관찰 기록 |
| S09 PC 경고 | 별도 창 `#/overlay` | `Overlay.tsx` |
| S10 복구 진행 | `#/recovery` | `Recovery.tsx` |
| S11 노트 목록 | `#/notes` | `NotesList.tsx` |
| S12 노트 상세 | `#/notes/<sid>` (세션당 노트 하나, DEC-048) | `NoteDetail.tsx`(졸았던 구간 카드·표시), `AudioPlayer`(졸았던 구간·음성 누락 막대) |
| S13 학습 기록 | `#/history[/<sid>]` | `History.tsx` (일별 통계·차트 없음 — FR-37은 P1) |
| S14 환경 설정 | `#/settings` | `Settings.tsx` |
| S15 오류·연결 실패 | `#/errors` | `Errors.tsx` |
| 펫 (명세 밖, DEC-051) | `#/pet` — 주 메뉴에서 학습 기록과 환경 설정 사이 | `Pet.tsx`, `components/EyeDesignPicker.tsx`. 표정 LCD의 지금 모습(설정값으로 그린 그림) · 눈 디자인 다섯 가지 · 화면 방향. 보드의 연결 여부는 보여 주지 않는다 |
| 감지 확인 (명세 밖, DEC-043) | 별도 창 `#/check` (480×860) | `app/src/check/` — `CheckApp.tsx`, `CheckChart.tsx`, `view.ts`, `check.css`. 창 생성은 `app/electron/check/window.ts` |

코드 → 한국어 문구는 `app/src/lib/copy.ts` 한 곳에서 관리한다.

## 지켜야 하는 표현 규칙

- 상태는 색과 문구를 함께 쓴다. 색만으로 구분하지 않는다(트레이도 같다).
- 눈을 관찰할 수 없는 상태는 졸음이 아니라 **판정 보류**로 보여 준다: `작업 중`(키보드·마우스 사용), `아래를 보는 중`(고개 숙임), `옆을 보는 중`(40° 초과), `얼굴 미인식`, `자리 비움 가능`. 문구는 `app/src/lib/status.ts` 한 곳에서 정한다.
- "API 접수"를 "전달됨"·"진동함"으로 쓰지 않는다. 요청 결과와 사람의 관찰은 따로 보여 준다.
- 표시된 안정 상태가 수면·성취에 대한 평가가 아님을 S05에 적는다. 이벤트 횟수로 점수를 매기지 않는다.
- 각성 미확인 시간은 "—"와 "확인되지 않음"이다. 0으로 쓰지 않는다.
- S10에는 퍼센트·가짜 진행 막대가 없다. 완료 / 현재 / 실패 단계만 구분한다.
- S09는 정적이다. 점멸·반복 애니메이션·소리·강의명이 없다.
- S12에서 인식 불확실 구간과 gap은 표시만 하고 내용을 추측하지 않는다. 근거 없는 항목은 숨기고 개수만 알린다.
- 새 노트는 배지로만 알린다. 창을 띄우거나 포커스를 가져오지 않는다.
- 삭제 확인에는 범위를 명시하고, 물리 디스크 완전 소거와 이미 외부로 보낸 데이터의 회수는 보장하지 않는다고 적는다.

## 접근성

- 모든 조작은 키보드로 가능하고 포커스 링이 보인다.
- S09: `Enter`/`Space` 깨어 있어요, `F` 오탐, `Esc` 중단. 화면이 뜬 직후 0.8초는 키 입력을 받지 않는다(D-16).
- `prefers-reduced-motion`을 따른다.
- 라디오는 시각적으로 숨긴 input + label 구조다. 자동화에서는 `getByRole('radio')`로 잡는다.
