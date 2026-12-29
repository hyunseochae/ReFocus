/**
 * Sample data for the browser preview (vite dev server without Electron).
 * Never bundled into the production build.
 */
import type { DozedRange, EventRecord, JobView, NoteBody, NoteDetail, Segment, SessionDetail } from '../shared/contract';

type SegSpec = [startSec: number, endSec: number, text: string, uncertain?: boolean];

function segments(prefix: string, specs: SegSpec[]): Segment[] {
  return specs.map(([t0, t1, text, uncertain], i) => ({
    seg_id: `${prefix}-s${String(i + 1).padStart(2, '0')}`,
    t0: t0 * 1000,
    t1: t1 * 1000,
    text,
    flag: uncertain ? 'uncertain' : 'ok',
    dozed: false,
  }));
}

/** Marks the segments spoken inside a dozed range, as the backend does (DEC-048). */
export function withDozed(segs: Segment[], ranges: readonly DozedRange[]): Segment[] {
  return segs.map((s) => ({ ...s, dozed: ranges.some((r) => s.t0 < r.t1 && s.t1 > r.t0) }));
}

function iso(base: Date, offsetMs: number): string {
  return new Date(base.getTime() + offsetMs).toISOString();
}

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;

const EFFECT_SEGMENTS: SegSpec[] = [
  [4, 19, '자, 그러면 지금까지 useState로 화면에 보이는 값을 바꾸는 것까지 해 봤고요, 이제 화면 밖의 일을 다루는 useEffect로 넘어가겠습니다.'],
  [22, 41, '이펙트는 렌더링이 끝난 다음에 실행되는 코드입니다. 서버에서 데이터를 가져오거나 타이머를 거는 것처럼 리액트 바깥과 맞추는 일을 여기서 합니다.'],
  [47, 65, '첫 번째 인자는 실행할 함수고, 두 번째 인자가 오늘 제일 중요한 의존성 배열입니다.'],
  [72, 94, '의존성 배열을 아예 안 쓰면 렌더링할 때마다 매번 실행됩니다. 빈 배열을 넣으면 처음 마운트될 때 한 번만 실행되고요.'],
  [100, 122, '배열 안에 값을 넣으면, 그 값이 이전 렌더링과 달라졌을 때만 다시 실행됩니다. 비교는 Object.is로 합니다.'],
  [130, 151, '그래서 객체나 배열을 렌더링마다 새로 만들어서 의존성에 넣으면, 내용이 같아도 매번 다르다고 판단해서 계속 실행됩니다.'],
  [158, 175, '이걸 피하려면 유즈메모로 감싸거나 필요한 원시 값만 꺼내서 넣으면 됩니다.', true],
  [182, 200, '예를 들어 볼게요. userId가 바뀔 때마다 프로필을 다시 가져오는 컴포넌트를 만든다고 합시다.'],
  [206, 228, 'useEffect 안에서 fetch를 호출하고, 의존성 배열에는 userId 하나만 넣습니다. 그러면 아이디가 바뀔 때만 요청이 나갑니다.'],
  [235, 248, '여기서 자주 하는 실수가 의존성에서 userId를 빼먹는 겁니다.'],
  [258, 279, '그러면 화면은 새 사용자로 바뀌었는데 데이터는 옛날 사용자 그대로인, 오래된 값을 붙잡고 있는 버그가 생깁니다.'],
  [286, 305, '린트 규칙 exhaustive-deps가 이걸 잡아 주니까, 경고를 끄지 말고 경고가 말하는 대로 의존성을 채우세요.'],
  [312, 333, '다음은 클린업입니다. 이펙트 함수가 함수를 반환하면, 리액트가 다음 이펙트를 실행하기 직전과 언마운트될 때 그 함수를 호출합니다.'],
  [340, 358, '타이머를 걸었으면 clearInterval로, 이벤트를 구독했으면 구독 해제로 정리합니다.'],
  [365, 387, '정리를 안 하면 컴포넌트가 사라진 뒤에도 타이머가 계속 돌아서 메모리가 새고, 사라진 컴포넌트의 상태를 바꾸려고 하게 됩니다.'],
  [394, 415, 'fetch도 마찬가지예요. 응답이 늦게 도착하면 이전 요청의 결과가 최신 화면을 덮어쓰는 경쟁 상태가 생길 수 있습니다.'],
  [422, 444, '그래서 클린업에서 ignore 플래그를 true로 바꾸거나 AbortController로 요청을 취소합니다.'],
  [451, 470, '개발 모드의 스트릭트 모드에서는 이펙트가 일부러 두 번 실행되는데, 클린업이 제대로 됐는지 확인하라는 의미입니다.', true],
  [478, 496, '정리하면, 이펙트는 동기화입니다. 무엇과 맞출지, 언제 다시 맞출지, 어떻게 끊을지 세 가지만 생각하세요.'],
  [504, 525, '자, 이제 실습입니다. 아까 만든 프로필 컴포넌트에 userId 의존성과 AbortController 클린업을 직접 넣어 보세요.'],
  [532, 550, '5분 드릴게요. 콘솔에 요청이 한 번만 찍히는지, 아이디를 빠르게 바꿔도 마지막 것만 남는지 확인합니다.'],
  [560, 578, '막히는 분은 네트워크 탭에서 취소된 요청이 빨갛게 보이는지 먼저 보세요.'],
  [606, 624, '다 되신 분은 의존성 배열을 빈 배열로 바꿔 보고 어떤 경고가 뜨는지도 확인해 보세요.'],
  [627, 634, '네, 2분 남았습니다.'],
];

function effectNote(p: string): NoteBody {
  const s = (n: number) => `${p}-s${String(n).padStart(2, '0')}`;
  return {
    topic: { text: 'useEffect의 의존성 배열과 클린업으로 외부 시스템과 동기화하기', evidence: [s(2), s(19)] },
    summary: [
      { text: '이펙트는 렌더링이 끝난 뒤 실행되며, 데이터 요청이나 타이머처럼 리액트 바깥과 맞추는 일을 담당한다.', evidence: [s(2)] },
      { text: '의존성 배열이 없으면 매 렌더링마다, 빈 배열이면 마운트 때 한 번, 값이 있으면 그 값이 바뀔 때만 다시 실행된다.', evidence: [s(4), s(5)] },
      { text: '이펙트가 반환한 함수는 다음 이펙트 직전과 언마운트 때 호출되어 타이머·구독·요청을 정리한다.', evidence: [s(13), s(14)] },
      { text: '실습 과제: 프로필 컴포넌트에 userId 의존성과 AbortController 클린업을 넣고 요청이 한 번만 나가는지 확인한다.', evidence: [s(20), s(21)] },
    ],
    concepts: [
      { label: '의존성 배열', text: '이펙트를 언제 다시 실행할지 정하는 두 번째 인자.', evidence: [s(3), s(5)] },
      { label: '클린업', text: '이펙트가 반환하는 정리 함수.', evidence: [s(13)] },
      { label: '경쟁 상태', text: '늦게 도착한 이전 응답이 최신 화면을 덮어쓰는 문제.', evidence: [s(16)] },
    ],
    terms: [
      { label: 'Object.is', text: '의존성 값이 이전 렌더링과 달라졌는지 비교하는 방식.', evidence: [s(5)] },
      { label: 'exhaustive-deps', text: '빠진 의존성을 경고해 주는 린트 규칙.', evidence: [s(12)] },
      { label: 'AbortController', text: '클린업에서 진행 중인 fetch를 취소하는 데 쓴다.', evidence: [s(17)] },
    ],
    principles: [
      { text: '렌더링마다 새로 만든 객체·배열을 의존성에 넣으면 내용이 같아도 매번 다시 실행된다.', evidence: [s(6)] },
      { text: '이펙트는 동기화로 보고, 무엇과 맞출지·언제 다시 맞출지·어떻게 끊을지를 정한다.', evidence: [s(19)] },
    ],
    examples: [
      { text: 'userId가 바뀔 때만 프로필을 다시 가져오도록 의존성 배열에 userId 하나를 넣는다.', evidence: [s(8), s(9)] },
      { text: '의존성에서 userId를 빼면 화면은 새 사용자인데 데이터는 이전 사용자로 남는다.', evidence: [s(10), s(11)] },
    ],
    prerequisites: [{ text: 'useState로 화면에 보이는 값을 바꾸는 방법을 앞에서 다뤘다.', evidence: [s(1)] }],
  };
}

const CACHE_SEGMENTS: SegSpec[] = [
  [6, 24, '브라우저가 같은 파일을 매번 다시 받지 않게 하려고 서버는 응답에 캐시 정책을 실어 보냅니다.'],
  [31, 52, 'Cache-Control의 max-age는 이 응답을 몇 초 동안 신선하다고 볼지 정합니다. 그 시간 안에는 서버에 묻지도 않고 캐시를 씁니다.'],
  [60, 82, '시간이 지나면 바로 버리는 게 아니라, 서버에 아직 그대로인지 물어봅니다. 이걸 재검증이라고 합니다.'],
  [90, 113, '이때 쓰는 게 ETag입니다. 서버가 내용의 지문 같은 값을 주고, 브라우저는 If-None-Match 헤더에 그 값을 넣어 다시 묻습니다.'],
  [121, 140, '안 바뀌었으면 서버는 본문 없이 304만 보냅니다. 그래서 전송량이 거의 들지 않습니다.'],
  [150, 171, 'no-cache는 저장하지 말라는 뜻이 아니라 쓸 때마다 재검증하라는 뜻이고, 아예 저장을 막는 건 no-store입니다.', true],
  [180, 203, '정적 파일은 이름에 해시를 붙이고 max-age를 1년으로 길게 줍니다. 내용이 바뀌면 이름이 바뀌니까 안전합니다.'],
  [212, 232, 'HTML만 no-cache로 두면 새 배포가 바로 반영됩니다. 이 조합을 실습에서 설정해 볼 겁니다.'],
  [388, 404, '개발자 도구 네트워크 탭에서 Size 열에 disk cache라고 나오는지 확인해 보세요.'],
];

function cacheNote(p: string): NoteBody {
  const s = (n: number) => `${p}-s${String(n).padStart(2, '0')}`;
  return {
    topic: { text: 'HTTP 캐시: max-age와 ETag 재검증', evidence: [s(1), s(3)] },
    summary: [
      { text: 'max-age 동안은 서버에 묻지 않고 캐시를 쓰고, 지나면 버리지 않고 재검증한다.', evidence: [s(2), s(3)] },
      { text: '재검증은 ETag를 If-None-Match로 보내고, 바뀌지 않았으면 본문 없는 304를 받는다.', evidence: [s(4), s(5)] },
      { text: '해시가 붙은 정적 파일은 길게 캐시하고 HTML만 no-cache로 두면 새 배포가 바로 반영된다.', evidence: [s(7), s(8)] },
    ],
    concepts: [{ label: '재검증', text: '신선 기간이 지난 응답이 아직 유효한지 서버에 묻는 것.', evidence: [s(3)] }],
    terms: [
      { label: 'ETag', text: '응답 내용의 지문 같은 값.', evidence: [s(4)] },
      { label: '304', text: '바뀌지 않았다는 본문 없는 응답.', evidence: [s(5)] },
    ],
    principles: [],
    examples: [{ text: '정적 파일 이름에 해시를 붙이고 max-age를 1년으로 준다.', evidence: [s(7)] }],
    prerequisites: [],
  };
}

const INDEX_SEGMENTS: SegSpec[] = [
  [8, 27, '인덱스는 책 뒤의 찾아보기 같은 겁니다. 테이블을 처음부터 다 읽지 않고 원하는 행으로 바로 갑니다.'],
  [35, 58, '대부분 B-트리 구조라서 같다, 크다, 작다 같은 범위 조건과 정렬에 잘 맞습니다.'],
  [66, 88, '대신 쓰기가 느려집니다. 행을 넣거나 고칠 때마다 인덱스도 같이 고쳐야 하니까요.'],
  [97, 118, '복합 인덱스는 컬럼 순서가 중요합니다. 앞 컬럼 조건 없이 뒤 컬럼만으로는 인덱스를 타기 어렵습니다.'],
  [126, 147, 'EXPLAIN으로 실행 계획을 보면 풀 스캔인지 인덱스 스캔인지 확인할 수 있습니다.'],
];

export interface MockNote extends NoteDetail {
  /** Segment spec retained so the synthetic audio can mark where speech is. */
  _speech: [number, number][];
  /** The session's external-summary consent, read when its job reaches the summary. */
  _summary?: boolean;
}

export interface Seed {
  notes: MockNote[];
  sessions: SessionDetail[];
}

function job(jid: string, sid: string, base: Date, over: Partial<JobView> = {}): JobView {
  return {
    jid,
    sid,
    phase: 'COMPLETED',
    failed_stage: null,
    attempt: 1,
    revision: 1,
    error_code: null,
    retry_at_utc: null,
    variant: 'full',
    updated_utc: iso(base, 0),
    ...over,
  };
}

function clip(cid: string, startUtc: string, durationMs: number, gaps: { at_ms: number; duration_ms: number }[], partial = false) {
  return { cid, duration_ms: durationMs, start_utc: startUtc, gaps, partial, audio_url: '' };
}

/** Builds sample notes and history anchored on `now`, so "today" always looks current. */
export function createSeed(now: Date): Seed {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 13, 30, 0);
  if (today.getTime() > now.getTime() - 70 * MIN) today.setTime(now.getTime() - 70 * MIN);
  const d1 = new Date(today.getTime() - DAY);
  d1.setHours(9, 0, 0, 0);
  const d2 = new Date(today.getTime() - 4 * DAY);
  d2.setHours(14, 0, 0, 0);
  const d3 = new Date(today.getTime() - 6 * DAY);
  d3.setHours(10, 0, 0, 0);

  // One note per recorded session (DEC-048): the whole lecture, with the dozed ranges marked.
  const dozed = (eid: string, t0: number, t1: number, detected: string, closed: string, over: Partial<DozedRange> = {}): DozedRange => ({
    eid,
    t0,
    t1,
    detected_utc: detected,
    closed_utc: closed,
    reason: 'eye_closure',
    reaction: 'direct',
    ...over,
  });

  // Today — full note, unseen. Dozed once, about five minutes in.
  const aDetected = iso(today, 50 * MIN);
  const dozedA = [dozed('ev-a', 308_000, 372_000, aDetected, iso(today, 50 * MIN + 35_000))];
  const noteA: MockNote = {
    sid: 'ses-today',
    title: 'useEffect 의존성 배열과 클린업',
    started_utc: iso(today, 0),
    ended_utc: iso(today, 68 * MIN),
    duration_ms: 635_000,
    status: 'ready',
    variant: 'full',
    seen: false,
    dozed_count: dozedA.length,
    job: null,
    model: 'gpt-6.1-terra',
    clip: clip('clip-a', iso(today, 0), 635_000, [{ at_ms: 251_000, duration_ms: 3200 }]),
    dozed: dozedA,
    segments: withDozed(segments('ev-a', EFFECT_SEGMENTS), dozedA),
    note: effectNote('ev-a'),
    hidden_count: 1,
    _speech: EFFECT_SEGMENTS.map(([t0, t1]) => [t0, t1]),
  };

  // Yesterday — full note, seen. Two dozed ranges; a third event was answered "false alarm" and is not marked.
  const bDetected = iso(d1, 62 * MIN);
  const cDetected = iso(d1, 131 * MIN);
  const dozedB = [
    dozed('ev-b', 96_000, 131_000, bDetected, iso(d1, 62 * MIN + 32_000), { reason: 'nod_pattern', reaction: 'estimated' }),
    dozed('ev-c', 300_000, 362_000, cDetected, iso(d1, 132 * MIN), { reaction: null }),
  ];
  const noteB: MockNote = {
    sid: 'ses-d1',
    title: 'HTTP 캐시와 ETag 재검증',
    started_utc: iso(d1, 0),
    ended_utc: iso(d1, 170 * MIN),
    duration_ms: 412_000,
    status: 'ready',
    variant: 'full',
    seen: true,
    dozed_count: dozedB.length,
    job: null,
    model: 'gpt-6.1-terra',
    clip: clip('clip-b', iso(d1, 0), 412_000, [{ at_ms: 296_000, duration_ms: 18 * MIN }]),
    dozed: dozedB,
    segments: withDozed(segments('ev-b', CACHE_SEGMENTS), dozedB),
    note: cacheNote('ev-b'),
    hidden_count: 0,
    _speech: CACHE_SEGMENTS.map(([t0, t1]) => [t0, t1]),
  };

  // Four days ago — recording permitted, no external consent → transcript only.
  const eDetected = iso(d2, 44 * MIN);
  const dozedE = [dozed('ev-e', 64_000, 90_000, eDetected, iso(d2, 44 * MIN + 13_000))];
  const noteE: MockNote = {
    sid: 'ses-d2',
    title: '데이터베이스 인덱스 기초',
    started_utc: iso(d2, 0),
    ended_utc: iso(d2, 95 * MIN),
    duration_ms: 163_000,
    status: 'ready',
    variant: 'transcript_only',
    seen: true,
    dozed_count: dozedE.length,
    job: null,
    model: null,
    clip: clip('clip-e', iso(d2, 0), 163_000, []),
    dozed: dozedE,
    segments: withDozed(segments('ev-e', INDEX_SEGMENTS), dozedE),
    note: null,
    hidden_count: 0,
    _speech: INDEX_SEGMENTS.map(([t0, t1]) => [t0, t1]),
  };

  const rec = (over: Partial<EventRecord> & Pick<EventRecord, 'eid' | 'detected_utc'>): EventRecord => ({
    closed_utc: null,
    reason: 'eye_closure',
    reaction: 'direct',
    awake_ms: null,
    alerts: [],
    incomplete: false,
    observations: 0,
    ...over,
  });

  const sessions: SessionDetail[] = [
    {
      sid: 'ses-today',
      started_utc: iso(today, 0),
      ended_utc: iso(today, 68 * MIN),
      status: 'stopped',
      active_ms: 61 * MIN + 12_000,
      event_count: 1,
      recording: 'permitted',
      has_note: true,
      clip: { cid: 'clip-a', duration_ms: 635_000, partial: false },
      job: job('job-a', 'ses-today', new Date(today.getTime() + 70 * MIN)),
      intervals: [
        { begin_utc: iso(today, 0), end_utc: iso(today, 30 * MIN), duration_ms: 30 * MIN },
        { begin_utc: iso(today, 36 * MIN + 48_000), end_utc: iso(today, 68 * MIN), duration_ms: 31 * MIN + 12_000 },
      ],
      events: [
        rec({
          eid: 'ev-a',
          detected_utc: aDetected,
          closed_utc: iso(today, 50 * MIN + 35_000),
          reaction: 'direct',
          awake_ms: 35_000,
          alerts: [
            { stage: 'mobile_1', attempted_utc: aDetected, provider_status: '200' },
            { stage: 'mobile_2', attempted_utc: iso(today, 50 * MIN + 10_000), provider_status: '200' },
            { stage: 'pc', attempted_utc: iso(today, 50 * MIN + 20_000), provider_status: 'shown' },
          ],
          observations: 1,
        }),
      ],
    },
    {
      sid: 'ses-d1',
      started_utc: iso(d1, 0),
      ended_utc: iso(d1, 170 * MIN),
      status: 'stopped',
      active_ms: 152 * MIN,
      event_count: 3,
      recording: 'permitted',
      has_note: true,
      clip: { cid: 'clip-b', duration_ms: 412_000, partial: false },
      job: job('job-b', 'ses-d1', new Date(d1.getTime() + 172 * MIN)),
      intervals: [
        { begin_utc: iso(d1, 0), end_utc: iso(d1, 132 * MIN), duration_ms: 132 * MIN },
        { begin_utc: iso(d1, 150 * MIN), end_utc: iso(d1, 170 * MIN), duration_ms: 20 * MIN },
      ],
      events: [
        rec({
          eid: 'ev-b',
          detected_utc: bDetected,
          closed_utc: iso(d1, 62 * MIN + 32_000),
          reason: 'nod_pattern',
          reaction: 'estimated',
          awake_ms: 32_000,
          alerts: [
            { stage: 'mobile_1', attempted_utc: bDetected, provider_status: '200' },
            { stage: 'mobile_2', attempted_utc: iso(d1, 62 * MIN + 10_000), provider_status: '200' },
            { stage: 'pc', attempted_utc: iso(d1, 62 * MIN + 20_000), provider_status: 'shown' },
          ],
        }),
        rec({
          eid: 'ev-d',
          detected_utc: iso(d1, 95 * MIN),
          closed_utc: iso(d1, 95 * MIN + 6000),
          reaction: 'false_alarm',
          awake_ms: null,
          alerts: [
            { stage: 'mobile_1', attempted_utc: iso(d1, 95 * MIN), provider_status: 'network' },
            { stage: 'mobile_2', attempted_utc: null, provider_status: 'cancelled' },
            { stage: 'pc', attempted_utc: null, provider_status: 'cancelled' },
          ],
        }),
        rec({
          eid: 'ev-c',
          detected_utc: cDetected,
          closed_utc: iso(d1, 132 * MIN),
          reaction: null,
          awake_ms: null,
          alerts: [
            { stage: 'mobile_1', attempted_utc: cDetected, provider_status: '200' },
            { stage: 'mobile_2', attempted_utc: iso(d1, 131 * MIN + 10_000), provider_status: '200' },
            { stage: 'pc', attempted_utc: iso(d1, 131 * MIN + 20_000), provider_status: 'shown' },
          ],
        }),
      ],
    },
    {
      sid: 'ses-d2',
      started_utc: iso(d2, 0),
      ended_utc: iso(d2, 95 * MIN),
      status: 'stopped',
      active_ms: 95 * MIN,
      event_count: 1,
      recording: 'permitted',
      has_note: true,
      clip: { cid: 'clip-e', duration_ms: 163_000, partial: false },
      job: job('job-e', 'ses-d2', new Date(d2.getTime() + 97 * MIN), { variant: 'transcript_only' }),
      intervals: [{ begin_utc: iso(d2, 0), end_utc: iso(d2, 95 * MIN), duration_ms: 95 * MIN }],
      events: [
        rec({
          eid: 'ev-e',
          detected_utc: eDetected,
          closed_utc: iso(d2, 44 * MIN + 13_000),
          reaction: 'direct',
          awake_ms: 13_000,
          alerts: [
            { stage: 'mobile_1', attempted_utc: eDetected, provider_status: '200' },
            { stage: 'mobile_2', attempted_utc: iso(d2, 44 * MIN + 10_000), provider_status: 'held' },
            { stage: 'pc', attempted_utc: null, provider_status: 'cancelled' },
          ],
        }),
      ],
    },
    {
      sid: 'ses-d3',
      started_utc: iso(d3, 0),
      ended_utc: iso(d3, 48 * MIN),
      status: 'interrupted',
      active_ms: 48 * MIN,
      event_count: 1,
      recording: 'unknown',
      has_note: false,
      clip: null,
      job: null,
      intervals: [{ begin_utc: iso(d3, 0), end_utc: iso(d3, 48 * MIN), duration_ms: 48 * MIN }],
      events: [
        rec({
          eid: 'ev-f',
          detected_utc: iso(d3, 47 * MIN + 20_000),
          closed_utc: iso(d3, 48 * MIN),
          reaction: 'interrupted',
          awake_ms: null,
          alerts: [{ stage: 'mobile_1', attempted_utc: iso(d3, 47 * MIN + 20_000), provider_status: 'not_configured' }],
          incomplete: true,
        }),
      ],
    },
  ];

  return { notes: [noteA, noteB, noteE], sessions };
}

/** Transcript used for notes created during an interactive mock session. */
export function liveNoteParts(key: string): { segments: Segment[]; note: NoteBody; speech: [number, number][] } {
  const eid = key;
  const specs = EFFECT_SEGMENTS.slice(12, 19).map(([t0, t1, text, u]): SegSpec => [t0 - 308, t1 - 308, text, u]);
  const segs = segments(eid, specs);
  const s = (n: number) => `${eid}-s${String(n).padStart(2, '0')}`;
  return {
    segments: segs,
    speech: specs.map(([t0, t1]) => [t0, t1]),
    note: {
      topic: { text: '이펙트 클린업과 요청 경쟁 상태', evidence: [s(1), s(4)] },
      summary: [
        { text: '이펙트가 반환한 함수는 다음 이펙트 직전과 언마운트 때 호출된다.', evidence: [s(1)] },
        { text: '늦게 도착한 이전 응답이 최신 화면을 덮어쓰지 않도록 클린업에서 요청을 무시하거나 취소한다.', evidence: [s(4), s(5)] },
      ],
      concepts: [{ label: '클린업', text: '이펙트가 반환하는 정리 함수.', evidence: [s(1)] }],
      terms: [{ label: 'AbortController', text: '진행 중인 fetch를 취소한다.', evidence: [s(5)] }],
      principles: [{ text: '이펙트는 동기화로 본다.', evidence: [s(7)] }],
      examples: [{ text: '타이머는 clearInterval로, 구독은 구독 해제로 정리한다.', evidence: [s(2)] }],
      prerequisites: [],
    },
  };
}
