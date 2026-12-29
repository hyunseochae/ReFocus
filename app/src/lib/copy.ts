/**
 * Every machine code → Korean copy mapping lives here, so wording rules of the spec
 * (API 접수 ≠ 수신, 징후 ≠ 수면, 추측 금지) are enforced in one place.
 */
import type {
  AlertStage,
  AlertStageStatus,
  AppErrorCode,
  BridgeError,
  DeviceStatus,
  EventRecord,
  JobView,
  MobileCheck,
  NoteStatus,
  NoteVariant,
  PreviewFrame,
  RecordingPermission,
  SessionView,
} from '../shared/contract';

export type Tone = 'neutral' | 'primary' | 'success' | 'warning' | 'error';

/* ───────────── Bridge (command) errors ───────────── */

const BRIDGE_COPY: Record<string, string> = {
  calibration_required: '개인 보정이 필요합니다. 보정을 마친 뒤 다시 시작하세요.',
  camera_unavailable: '웹캠을 사용할 수 없습니다. 기기 연결을 확인하세요.',
  session_exists: '이미 열려 있는 세션이 있습니다.',
  invalid_state: '지금 상태에서는 실행할 수 없는 동작입니다.',
  not_found: '대상을 찾을 수 없습니다. 이미 삭제되었을 수 있습니다.',
  deletion_scheduled: '삭제가 예약된 자료라 열 수 없습니다.',
  job_in_progress: '같은 작업이 이미 진행 중입니다.',
  not_configured: '필요한 키가 설정되지 않았습니다. 환경 설정에서 먼저 입력하세요.',
  not_available: '이 빌드에서는 제공하지 않는 기능입니다.',
  backend_down: '백엔드가 응답하지 않습니다. 잠시 뒤 다시 시도하세요.',
  bad_request: '입력값을 확인하세요.',
  unauthorized: '내부 인증에 실패했습니다. 앱을 다시 시작하세요.',
};

export function bridgeErrorCopy(err: BridgeError | null | undefined): string {
  if (!err) return '';
  const known = BRIDGE_COPY[err.code];
  if (known) return known;
  if (err.status === 401) return BRIDGE_COPY.unauthorized!;
  if (err.status === 404) return BRIDGE_COPY.not_found!;
  if (err.status === 409) return BRIDGE_COPY.invalid_state!;
  if (err.status === 410) return BRIDGE_COPY.deletion_scheduled!;
  if (err.status === 422) return BRIDGE_COPY.bad_request!;
  if (err.status === 503) return BRIDGE_COPY.backend_down!;
  return `요청을 처리하지 못했습니다. (${err.code})`;
}

/* ───────────── Recovery job errors (S10, S12) ───────────── */

export interface JobErrorCopy {
  title: string;
  body: string;
  /** Auth errors: the key has to be fixed before a retry makes sense. */
  fixKeyFirst: boolean;
  /** Where the user fixes the cause, if not by a plain retry. */
  route: string | null;
  routeLabel: string | null;
}

const JOB_ERROR_COPY: Record<string, JobErrorCopy> = {
  queue_overflow: {
    title: '대기 중인 작업이 많아 자동 처리를 건너뛰었습니다',
    body: '음성 파일은 그대로 보존했습니다. 여유가 생기면 직접 다시 실행하세요.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  stt_model_missing: {
    title: '로컬 전사 모델이 준비되지 않았습니다',
    body: '원음은 보존되어 있습니다. 모델을 설치한 뒤 전사부터 다시 실행하세요.',
    fixKeyFirst: false,
    route: '/errors',
    routeLabel: '설치 안내 보기',
  },
  stt_failed: {
    title: '로컬 전사에 실패했습니다',
    body: '원음은 보존되어 있습니다. 전사 단계부터 다시 시도할 수 있습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  summary_auth: {
    title: '요약 서비스 인증에 실패했습니다',
    body: '자동으로 재시도하지 않습니다. 먼저 환경 설정에서 OpenAI 키를 수정한 뒤 요약 단계부터 다시 실행하세요. 전사 결과는 그대로 사용합니다.',
    fixKeyFirst: true,
    route: '/settings',
    routeLabel: '키 수정하러 가기',
  },
  summary_rate_limited: {
    title: '요약 서비스가 요청을 제한했습니다',
    body: '잠시 뒤 자동으로 다시 시도합니다(최대 2회). 기존 전사를 재사용합니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  summary_server: {
    title: '요약 서비스에 일시적인 오류가 있습니다',
    body: '잠시 뒤 자동으로 다시 시도합니다(최대 2회). 기존 전사를 재사용합니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  summary_format: {
    title: '요약 응답 형식이 올바르지 않습니다',
    body: '자동으로 재시도하지 않습니다. 원문과 원음은 그대로 볼 수 있으며, 요약 단계부터 직접 다시 실행할 수 있습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  summary_evidence: {
    title: '요약의 근거를 확인할 수 없습니다',
    body: '전사에 없는 구간을 근거로 든 응답이라 노트로 만들지 않았습니다. 원문과 원음은 그대로 볼 수 있습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  summary_response_lost: {
    title: '요약 응답을 받지 못했습니다',
    body: '요청이 처리되었을 수 있어 중복 과금을 막기 위해 자동으로 다시 보내지 않습니다. 필요하면 직접 다시 실행하세요.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  summary_budget: {
    title: '월 요약 예산 한도에 도달했습니다',
    body: '요청을 보내기 전에 차단했습니다. 환경 설정에서 한도를 확인하세요. 원문과 원음은 그대로 볼 수 있습니다.',
    fixKeyFirst: false,
    route: '/settings',
    routeLabel: '예산 한도 확인',
  },
  summary_network: {
    title: '인터넷에 연결할 수 없습니다',
    body: '감지·수집·로컬 전사는 계속됩니다. 연결되면 요약 단계부터 다시 시도할 수 있습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  clip_missing: {
    title: '음성 파일을 찾을 수 없습니다',
    body: '보존된 클립이 없어 다시 처리할 수 없습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  clip_corrupt: {
    title: '음성 파일이 손상되었습니다',
    body: '봉인 시 기록한 해시와 일치하지 않아 완료 자료로 취급하지 않습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
  interrupted: {
    title: '앱이 종료되어 작업이 중단되었습니다',
    body: '저장된 체크포인트부터 다시 실행할 수 있습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  },
};

export function jobErrorCopy(code: string | null | undefined): JobErrorCopy {
  if (code && JOB_ERROR_COPY[code]) return JOB_ERROR_COPY[code];
  return {
    title: '복구 작업에 실패했습니다',
    body: code ? `실패한 단계부터 다시 시도할 수 있습니다. (${code})` : '실패한 단계부터 다시 시도할 수 있습니다.',
    fixKeyFirst: false,
    route: null,
    routeLabel: null,
  };
}

export const KNOWN_JOB_ERROR_CODES = Object.keys(JOB_ERROR_COPY);

export function jobStageLabel(stage: JobView['failed_stage'] | JobView['phase']): string {
  switch (stage) {
    case 'PENDING':
      return '대기';
    case 'TRANSCRIBING':
      return '로컬 전사';
    case 'SUMMARIZING':
      return '요약';
    case 'COMPLETED':
      return '완료';
    case 'FAILED':
      return '실패';
    case 'CANCELLED':
      return '취소됨';
    default:
      return '—';
  }
}

/* ───────────── App errors (S15) ───────────── */

export interface AppErrorCopy {
  title: string;
  /** One-sentence explanation of what happened. */
  what: string;
  affected: string[];
  retained: string[];
  /** Ordered recovery steps. */
  steps: string[];
  action: { label: string; route: string } | null;
  tone: Extract<Tone, 'warning' | 'error'>;
}

export const APP_ERROR_COPY: Record<AppErrorCode, AppErrorCopy> = {
  backend_down: {
    title: '백엔드가 응답하지 않습니다',
    what: '감지·수집을 담당하는 프로세스의 상태 신호가 연속으로 누락되었습니다.',
    affected: ['졸음 징후 감지', '음성 수집', '알림', '복구 작업'],
    retained: ['이미 저장된 노트와 기록(백엔드가 돌아오면 열람)'],
    steps: ['수집 중이라고 가정하지 마세요.', '트레이 메뉴에서 앱을 종료한 뒤 다시 시작하세요.', '다시 시작해도 수집은 자동으로 재개되지 않습니다.'],
    action: null,
    tone: 'error',
  },
  camera_disconnected: {
    title: '웹캠 연결이 끊겼습니다',
    what: '카메라에서 프레임을 읽을 수 없어 수집을 중지했습니다. 이 시간은 졸음으로 판정하지 않습니다.',
    affected: ['졸음 징후 감지', '단계별 알림'],
    retained: ['이미 봉인된 복구 작업', '노트·기록 열람'],
    steps: ['웹캠 케이블과 다른 앱의 카메라 점유를 확인하세요.', '연결한 뒤 대시보드에서 직접 재개하세요.', '다른 카메라로 바꾸면 보정을 다시 받아야 합니다.'],
    action: { label: '기기 연결 확인', route: '/setup' },
    tone: 'error',
  },
  camera_busy: {
    title: '다른 앱이 웹캠을 사용 중입니다',
    what: '카메라를 열 수 없습니다.',
    affected: ['졸음 징후 감지', '세션 시작·재개'],
    retained: ['노트·기록 열람', '복구 작업'],
    steps: ['화상회의·카메라 앱을 종료하세요.', '기기 연결 화면에서 다시 확인하세요.'],
    action: { label: '기기 연결 확인', route: '/setup' },
    tone: 'error',
  },
  mic_disconnected: {
    title: '마이크 연결이 끊겼습니다',
    what: '끊긴 시간은 누락 구간으로 남기며, 무음이나 추측으로 채우지 않습니다.',
    affected: ['음성 수집', '끊긴 구간의 복구 노트'],
    retained: ['졸음 징후 감지', '모바일·PC 알림'],
    steps: ['마이크를 다시 연결하세요.', '복원되면 새 연속 수집 구간을 엽니다. 끊기기 전 음성과 이어 붙이지 않습니다.'],
    action: { label: '기기 연결 확인', route: '/setup' },
    tone: 'warning',
  },
  push_request_failed: {
    title: '모바일 알림 요청을 보내지 못했습니다',
    what: 'Pushover 서버에 요청이 접수되지 않았습니다. 이것은 "기기 미수신"과 다른 문제입니다 — 기기 미수신은 요청이 접수되어도 생길 수 있고, 앱이 알아낼 수 없습니다.',
    affected: ['손목·휴대폰 진동 알림'],
    retained: ['졸음 징후 감지', 'PC 전체 화면 경고(모바일과 독립적으로 동작)', '음성 수집·복구'],
    steps: ['인터넷 연결을 확인하세요.', '기기 연결 화면에서 시험 알림을 다시 보내세요.', '지나간 알림은 다시 보내지 않습니다.'],
    action: { label: '시험 알림 보내기', route: '/setup' },
    tone: 'warning',
  },
  push_auth: {
    title: 'Pushover 키가 올바르지 않습니다',
    what: '인증 오류라 다시 시도해도 같은 결과입니다.',
    affected: ['손목·휴대폰 진동 알림'],
    retained: ['졸음 징후 감지', 'PC 전체 화면 경고', '음성 수집·복구'],
    steps: ['먼저 사용자 키와 앱 토큰을 수정하세요.', '수정한 뒤 시험 알림으로 실물 수신과 진동을 확인하세요.'],
    action: { label: '키 수정하러 가기', route: '/settings' },
    tone: 'error',
  },
  push_not_configured: {
    title: '모바일 알림이 설정되지 않았습니다',
    what: 'Pushover 키가 없어 모바일 알림 단계를 건너뜁니다.',
    affected: ['손목·휴대폰 진동 알림'],
    retained: ['졸음 징후 감지', 'PC 전체 화면 경고', '음성 수집·복구'],
    steps: ['기기 연결 화면에서 키를 입력하세요.', '시험 알림을 보내 실물 수신과 진동을 직접 확인하세요.'],
    action: { label: '모바일 알림 설정', route: '/setup' },
    tone: 'warning',
  },
  summary_auth: {
    title: '요약 서비스 인증에 실패했습니다',
    what: 'OpenAI 키가 올바르지 않습니다. 자동으로 재시도하지 않습니다.',
    affected: ['외부 요약'],
    retained: ['감지·수집', '로컬 전사(원문)', '원음 재생'],
    steps: ['먼저 환경 설정에서 OpenAI 키를 수정하세요.', '복구 진행 화면에서 요약 단계부터 다시 실행하세요. 전사는 다시 하지 않습니다.'],
    action: { label: '키 수정하러 가기', route: '/settings' },
    tone: 'error',
  },
  summary_failed: {
    title: '요약에 실패한 작업이 있습니다',
    what: '외부 요약 요청이 실패했습니다. 이미 만든 전사는 보존되어 있습니다.',
    affected: ['해당 이벤트의 요약'],
    retained: ['감지·수집', '원문과 원음 열람'],
    steps: ['복구 진행 화면에서 실패 이유를 확인하세요.', '요약 단계부터 다시 시도할 수 있습니다.'],
    action: { label: '복구 진행 보기', route: '/recovery' },
    tone: 'warning',
  },
  summary_budget: {
    title: '월 요약 예산 한도에 도달했습니다',
    what: '한도를 넘는 요청은 보내기 전에 차단합니다.',
    affected: ['외부 요약'],
    retained: ['감지·수집', '로컬 전사(원문)', '원음 재생'],
    steps: ['환경 설정에서 월 한도를 확인하세요.', '한도를 조정한 뒤 요약 단계부터 다시 실행할 수 있습니다.'],
    action: { label: '예산 한도 확인', route: '/settings' },
    tone: 'warning',
  },
  stt_model_missing: {
    title: '로컬 전사 모델이 없습니다',
    what: '전사 모델이 준비되지 않아 복구 노트를 만들 수 없습니다. 원음은 보존합니다.',
    affected: ['로컬 전사', '요약'],
    retained: ['졸음 징후 감지', '알림', '세션 녹음'],
    steps: ['인터넷이 연결된 곳에서 모델을 미리 내려받으세요(설치 안내 참조).', '준비되면 복구 진행 화면에서 전사부터 다시 실행하세요.'],
    action: { label: '복구 진행 보기', route: '/recovery' },
    tone: 'warning',
  },
  storage_blocked: {
    title: '저장 공간이 부족합니다',
    what: '디스크 여유가 500MB 미만이거나 사용자 자료가 2GB에 도달했습니다. 녹음을 멈췄습니다.',
    affected: ['이 세션의 나머지 녹음', '새 세션의 녹음과 노트'],
    retained: ['졸음 징후 감지', '알림', '기존 노트(임의로 지우지 않습니다)'],
    steps: ['환경 설정에서 만료 정리 기간을 줄이거나 필요 없는 세션을 직접 삭제하세요.', '공간이 확보되면 다음 세션부터 다시 녹음합니다. 그때까지 녹음된 부분은 남아 있습니다.'],
    action: { label: '저장 공간 관리', route: '/settings' },
    tone: 'warning',
  },
  clip_write_failed: {
    title: '녹음을 저장하지 못했습니다',
    what: '세션 녹음을 디스크에 쓰지 못해 녹음을 멈췄습니다. 그때까지 쓴 부분은 남기고, 감지는 계속합니다.',
    affected: ['이 세션의 나머지 녹음과 그 부분의 노트'],
    retained: ['졸음 징후 감지', '알림', '이미 저장된 녹음과 다른 세션의 노트'],
    steps: ['저장 공간과 폴더 권한을 확인하세요.', '세션을 종료하면 저장된 데까지로 노트를 만듭니다.'],
    action: { label: '학습 기록 보기', route: '/history' },
    tone: 'warning',
  },
  crash_recovered: {
    title: '지난번에 앱이 비정상 종료되었습니다',
    what: '열려 있던 세션을 "중단"으로 기록하고 미완료 임시 파일을 정리했습니다.',
    affected: ['중단된 세션의 열린 이벤트(불완전으로 표시)'],
    retained: ['봉인이 끝난 클립과 전사 체크포인트', '기존 노트·기록'],
    steps: ['카메라와 마이크는 자동으로 다시 켜지 않습니다.', '필요하면 대시보드에서 새 세션을 시작하세요.', '중단된 작업은 복구 진행 화면에서 이어서 실행할 수 있습니다.'],
    action: { label: '학습 기록 보기', route: '/history' },
    tone: 'warning',
  },
};

export function appErrorCopy(code: AppErrorCode): AppErrorCopy {
  return (
    APP_ERROR_COPY[code] ?? {
      title: '알 수 없는 문제가 발생했습니다',
      what: `오류 코드: ${String(code)}`,
      affected: ['확인되지 않음'],
      retained: ['확인되지 않음'],
      steps: ['앱을 다시 시작해 보세요.'],
      action: null,
      tone: 'warning',
    }
  );
}

/* ───────────── Devices ───────────── */

export function deviceStateCopy(kind: 'camera' | 'mic', d: DeviceStatus): { text: string; detail: string; tone: Tone } {
  const noun = kind === 'camera' ? '카메라' : '마이크';
  if (d.state === 'on') {
    return {
      text: '켜짐',
      detail: kind === 'camera' ? '프레임에서 특징만 추출하고 영상은 폐기합니다' : '세션 전체를 이 PC에 녹음합니다',
      tone: 'success',
    };
  }
  if (d.state === 'error') {
    const detail =
      d.reason === 'disconnected'
        ? `${noun} 연결이 끊겼습니다`
        : d.reason === 'busy'
          ? `다른 앱이 ${noun}를 사용 중입니다`
          : d.reason === 'no_device'
            ? `${noun}를 찾을 수 없습니다`
            : d.reason === 'read_failed'
              ? `${noun}에서 입력을 읽지 못했습니다`
              : `${noun}에 문제가 있습니다`;
    return { text: '오류', detail, tone: 'error' };
  }
  const detail =
    d.reason === 'no_consent'
      ? '녹음 허가가 없어 닫혀 있습니다'
      : d.reason === 'paused'
        ? '일시정지 중이라 닫혀 있습니다'
        : d.reason === 'storage_blocked'
          ? '저장 공간 부족으로 녹음을 멈췄습니다'
          : d.reason === 'write_failed'
            ? '녹음 파일에 쓰지 못해 닫았습니다'
          : d.reason === 'disconnected'
            ? `${noun} 연결이 끊겼습니다`
            : d.reason === 'no_device'
              ? `${noun}를 찾을 수 없습니다`
              : '사용하지 않는 중입니다';
  return { text: '꺼짐', detail, tone: 'neutral' };
}

export function probeErrorCopy(error: string | null): string {
  switch (error) {
    case 'no_device':
      return '장치를 찾을 수 없습니다.';
    case 'busy':
      return '다른 앱이 장치를 사용 중입니다.';
    case 'read_failed':
      return '장치는 열렸지만 프레임을 읽지 못했습니다.';
    case 'format':
      return '지원하는 입력 형식을 협상하지 못했습니다.';
    default:
      return '확인에 실패했습니다.';
  }
}

export function previewReasonCopy(reason: PreviewFrame['reason']): string {
  switch (reason) {
    case 'no_face':
      return '얼굴이 보이지 않습니다. 화면 정면에 앉아 주세요.';
    case 'multi_face':
      return '얼굴이 둘 이상 보입니다. 혼자만 보이게 해 주세요.';
    case 'low_confidence':
      return '인식이 불안정합니다. 조명을 밝게 해 주세요.';
    case 'occluded':
      return '한쪽 눈이 가려졌습니다. 머리카락·손·안경 반사를 확인하세요.';
    case 'frame_gap':
      return '프레임이 끊깁니다. 다른 앱의 카메라 사용을 확인하세요.';
    default:
      return '얼굴을 인식하고 있습니다.';
  }
}

/* ───────────── Session / detection ───────────── */

export function recordingCopy(p: RecordingPermission): { label: string; tone: Tone } {
  if (p === 'permitted') return { label: '녹음 허가됨', tone: 'primary' };
  if (p === 'denied') return { label: '감지 전용 · 녹음 불허', tone: 'neutral' };
  return { label: '감지 전용 · 허가 미확인', tone: 'neutral' };
}

export function pauseReasonCopy(reason: SessionView['pause_reason']): { title: string; body: string } {
  switch (reason) {
    case 'sleep':
      return {
        title: '절전으로 일시정지했습니다',
        body: 'PC가 절전에서 돌아왔습니다. 재개를 누르기 전에는 카메라와 마이크를 켜지 않습니다.',
      };
    case 'no_response':
      return {
        title: '60초 동안 반응이 없어 일시정지했습니다',
        body: '경고를 해제하고 그때까지의 음성만 부분 보존했습니다. 잠시 쉬었다가 준비되면 직접 재개하세요.',
      };
    case 'device':
      return {
        title: '장치 문제로 일시정지했습니다',
        body: '장치 연결을 확인한 뒤 직접 재개하세요.',
      };
    case 'consent':
      return {
        title: '동의 변경으로 일시정지했습니다',
        body: '동의 상태를 확인한 뒤 직접 재개하세요.',
      };
    default:
      return {
        title: '일시정지 중입니다',
        body: '카메라와 마이크를 닫았고 학습 시간도 멈췄습니다. 지금까지의 녹음은 그대로 있고, 멈춘 동안은 녹음하지 않습니다.',
      };
  }
}

export const STAGE_LABEL: Record<AlertStage, { at: string; label: string }> = {
  mobile_1: { at: '+0초', label: '모바일 1차' },
  mobile_2: { at: '+10초', label: '모바일 2차' },
  pc: { at: '+20초', label: 'PC 경고' },
};

/**
 * `requested` means the provider accepted the request — never worded as delivered or vibrated.
 */
export function stageStatusCopy(stage: AlertStage, status: AlertStageStatus): { text: string; tone: Tone } {
  switch (status) {
    case 'scheduled':
      return { text: '예정', tone: 'neutral' };
    case 'held':
      return { text: '보류 — 졸음 근거 없음', tone: 'neutral' };
    case 'requested':
      return { text: 'API 접수 (수신·진동은 미확인)', tone: 'primary' };
    case 'request_failed':
      return { text: '요청 실패', tone: 'error' };
    case 'shown':
      // Only the PC overlay can be known to be on screen. A phone or watch never reports back.
      return stage === 'pc'
        ? { text: '표시됨', tone: 'warning' }
        : { text: 'API 접수 (수신·진동은 미확인)', tone: 'primary' };
    case 'skipped':
      return { text: '건너뜀', tone: 'neutral' };
    case 'cancelled':
      return { text: '취소됨', tone: 'neutral' };
    default:
      return { text: String(status), tone: 'neutral' };
  }
}

/** Stored `provider_status` of an alert row (S13). */
export function providerStatusCopy(stage: AlertStage, providerStatus: string): string {
  const s = providerStatus.trim();
  if (s === '' || s === 'none') return '기록 없음';
  if (s === 'skipped') return '건너뜀';
  if (s === 'held') return '보류';
  if (s === 'cancelled') return '취소됨';
  if (s === 'shown') return '화면에 표시됨';
  if (s === 'not_configured') return '키 미설정으로 보내지 않음';
  if (s === 'network') return '요청 실패 — 네트워크';
  if (s === 'timeout') return '요청 실패 — 시간 초과';
  if (s === 'requested' || s === 'accepted') return stage === 'pc' ? '표시됨' : 'API 접수 (수신·진동 미확인)';
  if (/^2\d\d$/.test(s)) return `API 접수 ${s} (수신·진동 미확인)`;
  if (s === '401' || s === '403') return `요청 거부 ${s} — 키 확인 필요`;
  if (/^[45]\d\d$/.test(s)) return `요청 실패 ${s}`;
  return s;
}

export function eventReasonCopy(reason: EventRecord['reason']): string {
  if (reason === 'nod_pattern') return '반복 눈 감김 + 고개 떨굼';
  if (reason === 'head_down') return '고개 숙임 지속 (눈 가려짐)';
  return '눈 감김 지속';
}

export function reactionCopy(reaction: EventRecord['reaction']): { text: string; tone: Tone } {
  switch (reaction) {
    case 'direct':
      return { text: '직접 확인', tone: 'success' };
    case 'estimated':
      return { text: '추정 (안정적 개안·정면 3초)', tone: 'success' };
    case 'false_alarm':
      return { text: '오탐으로 닫음', tone: 'neutral' };
    case 'interrupted':
      return { text: '중단됨', tone: 'neutral' };
    default:
      return { text: '반응 미확인', tone: 'warning' };
  }
}

/* ───────────── Mobile check (FR-17) ───────────── */

export function mobileCheckCopy(check: MobileCheck): { label: string; detail: string; tone: Tone } {
  switch (check) {
    case 'request_ok':
      return {
        label: 'API 접수됨 · 진동 미확인',
        detail: '요청이 접수된 것만 확인했습니다. 실물 기기의 수신과 진동을 직접 관찰해 기록하세요.',
        tone: 'warning',
      };
    case 'request_failed':
      return { label: '요청 실패', detail: '시험 알림 요청이 접수되지 않았습니다. 키와 인터넷 연결을 확인하세요.', tone: 'error' };
    case 'observed_ok':
      return { label: '실물 수신·진동 확인됨', detail: '사람이 직접 관찰해 기록한 결과입니다.', tone: 'success' };
    case 'observed_no_vibration':
      return { label: '수신됐지만 진동 없음', detail: '진동 없는 수신은 실패입니다. 햅틱·집중 모드 설정을 확인하세요.', tone: 'error' };
    case 'observed_not_received':
      return { label: '기기 미수신', detail: '요청은 접수됐지만 기기에 표시되지 않았습니다. 알림 허용과 기기 상태를 확인하세요.', tone: 'error' };
    default:
      return { label: '진동 미확인', detail: '아직 시험하지 않았습니다.', tone: 'neutral' };
  }
}

/* ───────────── Notes ───────────── */

export function noteStatusCopy(status: NoteStatus): { label: string; tone: Tone } {
  switch (status) {
    case 'ready':
      return { label: '준비됨', tone: 'success' };
    case 'processing':
      return { label: '처리 중', tone: 'primary' };
    case 'failed':
      return { label: '실패', tone: 'error' };
    case 'partial':
      return { label: '부분 보존', tone: 'warning' };
    default:
      return { label: String(status), tone: 'neutral' };
  }
}

export function noteVariantCopy(variant: NoteVariant | null): string | null {
  switch (variant) {
    case 'full':
      return '요약 + 원문';
    case 'transcript_only':
      return '원문만';
    case 'no_speech':
      return '발화 없음';
    default:
      return null;
  }
}
