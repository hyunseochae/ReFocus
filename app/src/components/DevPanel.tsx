import { useState } from 'react';
import type { DevScenario, DevStatus } from '../shared/contract';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi, useAsync } from '../lib/hooks';
import { Button, Card, Chip, InlineAlert, Loading, Toggle } from './ui';

const SCENARIOS: { value: DevScenario; label: string; hint: string }[] = [
  { value: 'awake', label: '정상', hint: '정면 개안' },
  { value: 'eyes_closed', label: '눈 감김 지속', hint: '0.8초 의심 → 1분 이어지면 확정' },
  { value: 'nod_pattern', label: '졸다 깨다 반복', hint: '눈을 뜰 때마다 다시 셈 — 확정 0건이어야 함' },
  { value: 'writing', label: '필기', hint: '고개만 숙임 — 확정 0건이어야 함' },
  { value: 'looking_down', label: '아래 보기 (눈 가려짐)', hint: '판정 보류 · 1분 이어지면 알림' },
  { value: 'face_lost', label: '얼굴 없음', hint: '2초 미인식 · 15초 자리 비움 가능' },
];

/**
 * FR-36 — rendered only for `build === 'dev'` snapshots. A release build has no simulation path:
 * the panel is not mounted and every dev.* command is rejected by the main process.
 */
export function DevPanel() {
  const api = useApi();
  const action = useAction();
  const { data, error, loading } = useAsync(() => api.call('dev.status'), []);
  const [override, setOverride] = useState<DevStatus | null>(null);
  const status = override ?? data;

  async function configure(patch: { sim_camera?: boolean; sim_mic?: boolean; api_stub?: boolean }) {
    const next = await action.run(() => api.call('dev.configure', patch));
    if (next) setOverride(next);
  }

  async function scenario(value: DevScenario) {
    const next = await action.run(() => api.call('dev.scenario', { scenario: value }));
    if (next) setOverride(next);
  }

  return (
    <Card title="시험 입력 · 오류 주입" icon="flask" aside={<Chip tone="warning">개발 빌드 전용</Chip>} className="dev-panel">
      <p className="card__lead">
        실물 기기나 외부 API 없이 시간 조건과 장애 경로를 재현합니다. 별도 DB를 사용하며,{' '}
        <strong>시뮬레이션 통과는 실물 시험 증거가 아닙니다.</strong>
      </p>
      {loading && !status && <Loading />}
      {error && !status && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(error)}
        </InlineAlert>
      )}
      {status && !status.enabled && <InlineAlert tone="neutral">이 실행에서는 시험 입력이 비활성화되어 있습니다.</InlineAlert>}
      {status && status.enabled && (
        <>
          <div className="dev-panel__toggles">
            <Toggle
              checked={status.sim_camera}
              onChange={(v) => void configure({ sim_camera: v })}
              label="가상 카메라"
              description="실제 웹캠 대신 합성 특징점을 주입합니다"
              disabled={action.pending}
            />
            <Toggle
              checked={status.sim_mic}
              onChange={(v) => void configure({ sim_mic: v })}
              label="가상 마이크"
              description="시험 음원을 16kHz PCM으로 주입합니다"
              disabled={action.pending}
            />
            <Toggle
              checked={status.api_stub}
              onChange={(v) => void configure({ api_stub: v })}
              label="외부 API 대역"
              description="Pushover·OpenAI 요청을 로컬 대역이 받습니다 (네트워크 차단)"
              disabled={action.pending}
            />
          </div>
          <fieldset className="dev-panel__scenarios" disabled={action.pending || !status.sim_camera}>
            <legend>가상 카메라 시나리오</legend>
            <div className="dev-panel__buttons">
              {SCENARIOS.map((s) => (
                <button
                  key={s.value}
                  type="button"
                  className={status.scenario === s.value ? 'scenario is-selected' : 'scenario'}
                  aria-pressed={status.scenario === s.value}
                  onClick={() => void scenario(s.value)}
                >
                  <span className="scenario__label">{s.label}</span>
                  <span className="scenario__hint">{s.hint}</span>
                </button>
              ))}
            </div>
            {!status.sim_camera && <p className="field__hint">가상 카메라를 켜면 시나리오를 선택할 수 있습니다.</p>}
          </fieldset>
          {action.error && (
            <InlineAlert tone="error" role="alert">
              {bridgeErrorCopy(action.error)}
            </InlineAlert>
          )}
        </>
      )}
      <div className="dev-panel__foot">
        <Button size="sm" variant="ghost" icon="refresh" onClick={() => void scenario('awake')} disabled={!status?.enabled || !status?.sim_camera || action.pending}>
          정상 상태로 되돌리기
        </Button>
      </div>
    </Card>
  );
}
