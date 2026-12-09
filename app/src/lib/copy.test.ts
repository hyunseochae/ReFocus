import { describe, expect, it } from 'vitest';
import type { AlertStage, AlertStageStatus, AppErrorCode, MobileCheck } from '../shared/contract';
import {
  APP_ERROR_COPY,
  appErrorCopy,
  bridgeErrorCopy,
  jobErrorCopy,
  KNOWN_JOB_ERROR_CODES,
  mobileCheckCopy,
  providerStatusCopy,
  reactionCopy,
  stageStatusCopy,
} from './copy';

const APP_ERROR_CODES: AppErrorCode[] = [
  'backend_down',
  'camera_disconnected',
  'camera_busy',
  'mic_disconnected',
  'push_request_failed',
  'push_auth',
  'push_not_configured',
  'summary_auth',
  'summary_failed',
  'summary_budget',
  'stt_model_missing',
  'storage_blocked',
  'clip_write_failed',
  'crash_recovered',
];

/** Words that would claim a phone/watch actually got or buzzed the alert. */
const DELIVERY_CLAIM = /전달됨|전달 완료|수신됨|수신 완료|진동함|진동 완료|도착했습니다/;

describe('S15 error copy', () => {
  it('covers every AppErrorCode in the contract', () => {
    expect(Object.keys(APP_ERROR_COPY).sort()).toEqual([...APP_ERROR_CODES].sort());
  });

  it.each(APP_ERROR_CODES)('%s says what is affected, what keeps working and how to recover', (code) => {
    const copy = appErrorCopy(code);
    expect(copy.title.length).toBeGreaterThan(0);
    expect(copy.affected.length).toBeGreaterThan(0);
    expect(copy.retained.length).toBeGreaterThan(0);
    expect(copy.steps.length).toBeGreaterThan(0);
  });

  it('sends auth errors to the key first', () => {
    for (const code of ['push_auth', 'summary_auth'] as const) {
      const copy = appErrorCopy(code);
      expect(copy.steps[0]).toMatch(/먼저/);
      expect(copy.action?.route).toBe('/settings');
    }
  });

  it('separates a failed push request from a device that did not receive it', () => {
    const copy = appErrorCopy('push_request_failed');
    expect(copy.what).toMatch(/기기 미수신/);
    expect(copy.what).toMatch(/다른 문제/);
    expect(copy.retained.join(' ')).toMatch(/PC 전체 화면 경고/);
  });

  it('keeps detection listed as working when only audio or summary is affected', () => {
    for (const code of ['mic_disconnected', 'storage_blocked', 'summary_auth', 'stt_model_missing'] as const) {
      expect(appErrorCopy(code).retained.join(' ')).toMatch(/감지/);
    }
  });

  it('falls back safely for an unknown code', () => {
    const copy = appErrorCopy('something_new' as AppErrorCode);
    expect(copy.title).toMatch(/알 수 없는/);
    expect(copy.steps.length).toBeGreaterThan(0);
  });
});

describe('recovery job error copy', () => {
  const CONTRACT_CODES = [
    'queue_overflow',
    'stt_model_missing',
    'stt_failed',
    'summary_auth',
    'summary_rate_limited',
    'summary_server',
    'summary_format',
    'summary_evidence',
    'summary_response_lost',
    'summary_budget',
    'summary_network',
    'clip_missing',
    'clip_corrupt',
    'interrupted',
  ];

  it('maps every error_code named in the contract', () => {
    expect([...KNOWN_JOB_ERROR_CODES].sort()).toEqual([...CONTRACT_CODES].sort());
  });

  it('asks to fix the key first for auth errors only', () => {
    expect(jobErrorCopy('summary_auth').fixKeyFirst).toBe(true);
    expect(jobErrorCopy('summary_auth').route).toBe('/settings');
    expect(CONTRACT_CODES.filter((c) => jobErrorCopy(c).fixKeyFirst)).toEqual(['summary_auth']);
  });

  it('explains why a lost response is not retried automatically', () => {
    expect(jobErrorCopy('summary_response_lost').body).toMatch(/중복 과금/);
  });

  it('has a generic fallback that still offers a retry', () => {
    expect(jobErrorCopy('brand_new_code').body).toMatch(/다시 시도/);
    expect(jobErrorCopy(null).title.length).toBeGreaterThan(0);
  });
});

describe('alert wording: an accepted request is not a delivery', () => {
  const STAGES: AlertStage[] = ['mobile_1', 'mobile_2', 'pc'];
  const STATUSES: AlertStageStatus[] = ['scheduled', 'held', 'requested', 'request_failed', 'shown', 'skipped', 'cancelled'];

  it('never words a mobile stage as delivered or vibrated', () => {
    for (const stage of ['mobile_1', 'mobile_2'] as const) {
      for (const status of STATUSES) {
        expect(stageStatusCopy(stage, status).text).not.toMatch(DELIVERY_CLAIM);
      }
      expect(stageStatusCopy(stage, 'requested').text).toMatch(/API 접수/);
      expect(stageStatusCopy(stage, 'requested').text).toMatch(/미확인/);
    }
  });

  it('gives every stage/status pair a label', () => {
    for (const stage of STAGES) for (const status of STATUSES) expect(stageStatusCopy(stage, status).text.length).toBeGreaterThan(0);
    expect(stageStatusCopy('pc', 'shown').text).toBe('표시됨');
  });

  it('describes stored provider statuses without claiming receipt', () => {
    expect(providerStatusCopy('mobile_1', '200')).toMatch(/API 접수 200/);
    expect(providerStatusCopy('mobile_1', '200')).toMatch(/미확인/);
    expect(providerStatusCopy('mobile_1', '200')).not.toMatch(DELIVERY_CLAIM);
    expect(providerStatusCopy('mobile_1', '401')).toMatch(/키 확인/);
    expect(providerStatusCopy('mobile_2', 'network')).toMatch(/요청 실패/);
    expect(providerStatusCopy('pc', 'shown')).toBe('화면에 표시됨');
  });

  it('labels the mobile check by what was really observed', () => {
    const checks: MobileCheck[] = ['untested', 'request_ok', 'request_failed', 'observed_ok', 'observed_no_vibration', 'observed_not_received'];
    for (const c of checks) expect(mobileCheckCopy(c).label.length).toBeGreaterThan(0);
    expect(mobileCheckCopy('untested').label).toBe('진동 미확인');
    expect(mobileCheckCopy('request_ok').label).toMatch(/진동 미확인/);
    expect(mobileCheckCopy('request_ok').tone).not.toBe('success');
    expect(mobileCheckCopy('observed_no_vibration').tone).toBe('error');
    expect(mobileCheckCopy('observed_ok').tone).toBe('success');
  });

  it('keeps direct and estimated confirmations apart and names a missing reaction', () => {
    expect(reactionCopy('direct').text).toBe('직접 확인');
    expect(reactionCopy('estimated').text).toMatch(/추정/);
    expect(reactionCopy(null).text).toBe('반응 미확인');
  });
});

describe('bridge error copy', () => {
  it('maps known codes', () => {
    expect(bridgeErrorCopy({ status: 409, code: 'calibration_required' })).toMatch(/보정/);
    expect(bridgeErrorCopy({ status: 410, code: 'deletion_scheduled' })).toMatch(/삭제가 예약/);
    expect(bridgeErrorCopy({ status: 503, code: 'backend_down' })).toMatch(/백엔드/);
  });

  it('falls back by status, then to a generic message with the code', () => {
    expect(bridgeErrorCopy({ status: 422, code: 'weird' })).toMatch(/입력값/);
    expect(bridgeErrorCopy({ status: 0, code: 'weird' })).toMatch(/weird/);
    expect(bridgeErrorCopy(null)).toBe('');
  });
});
