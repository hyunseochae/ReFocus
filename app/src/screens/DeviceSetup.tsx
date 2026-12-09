import { useState } from 'react';
import type { CameraProbe, DeviceInfo, MicProbe, MobileTestResult, Snapshot } from '../shared/contract';
import { DevPanel } from '../components/DevPanel';
import { Icon } from '../components/Icons';
import { ObservationForm } from '../components/ObservationForm';
import { SecretsEditor } from '../components/SecretsEditor';
import { Button, Card, Chip, InlineAlert, Loading, PageHeader, StatusPill } from '../components/ui';
import { bridgeErrorCopy, mobileCheckCopy, probeErrorCopy } from '../lib/copy';
import { useAction, useApi, useAsync } from '../lib/hooks';
import { navigate } from '../lib/router';
import { formatTime } from '../lib/time';
import { SetupSteps } from './SetupSteps';

function CheckRow({ label, state, detail }: { label: string; state: 'ok' | 'fail' | 'idle'; detail?: string }) {
  return (
    <li className={`check check--${state}`}>
      <span className="check__mark" aria-hidden="true">
        <Icon name={state === 'ok' ? 'check' : state === 'fail' ? 'x' : 'minus'} size={14} />
      </span>
      <span className="check__label">{label}</span>
      <span className="check__state">{state === 'ok' ? '성공' : state === 'fail' ? '실패' : '확인 전'}</span>
      {detail && <span className="check__detail">{detail}</span>}
    </li>
  );
}

function DeviceSelect({
  id,
  label,
  devices,
  value,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  devices: DeviceInfo[];
  value: string | null;
  onChange: (id: string | null) => void;
  disabled: boolean;
}) {
  return (
    <div className="field">
      <label className="field__label" htmlFor={id}>
        {label}
      </label>
      <select id={id} className="input" value={value ?? ''} onChange={(e) => onChange(e.currentTarget.value || null)} disabled={disabled}>
        <option value="">시스템 기본 장치</option>
        {devices.map((d) => (
          <option key={d.id} value={d.id}>
            {d.name}
            {d.is_default ? ' (기본)' : ''}
          </option>
        ))}
      </select>
    </div>
  );
}

function providerResultCopy(result: MobileTestResult): string {
  switch (result.provider_status) {
    case 'not_configured':
      return 'Pushover 키가 설정되지 않아 요청을 보내지 않았습니다.';
    case 'network':
      return '네트워크 오류로 요청이 접수되지 않았습니다.';
    case 'timeout':
      return '시간 안에 응답이 없어 요청 접수를 확인하지 못했습니다.';
    case '401':
    case '403':
      return `Pushover가 요청을 거부했습니다 (${result.provider_status}). 먼저 키를 수정하세요.`;
    default:
      return `요청이 접수되지 않았습니다 (응답 ${result.provider_status}).`;
  }
}

/** Maps a peak level in dBFS (−60…0) onto 0…1 for the one-shot level bar. */
function levelRatio(peakDbfs: number | null): number {
  if (peakDbfs === null || !Number.isFinite(peakDbfs)) return 0;
  return Math.min(1, Math.max(0, (peakDbfs + 60) / 60));
}

/** S02 — webcam, microphone and mobile-device setup. */
export function DeviceSetup({ snapshot, wizard }: { snapshot: Snapshot; wizard: boolean }) {
  const api = useApi();
  const devices = useAsync(() => api.call('devices.list'), []);
  const settings = useAsync(() => api.call('settings.get'), []);
  const [cameraId, setCameraId] = useState<string | null | undefined>(undefined);
  const [micId, setMicId] = useState<string | null | undefined>(undefined);
  const [cameraProbe, setCameraProbe] = useState<CameraProbe | null>(null);
  const [micProbe, setMicProbe] = useState<MicProbe | null>(null);
  const [cameraChanged, setCameraChanged] = useState(false);
  const [testResult, setTestResult] = useState<MobileTestResult | null>(null);
  const selectAction = useAction();
  const cameraAction = useAction();
  const micAction = useAction();
  const testAction = useAction();

  const selectedCamera = cameraId === undefined ? (settings.data?.camera_id ?? null) : cameraId;
  const selectedMic = micId === undefined ? (settings.data?.mic_id ?? null) : micId;
  const busy = snapshot.phase !== 'IDLE';
  const mobile = mobileCheckCopy(snapshot.setup.mobile_check);

  async function chooseCamera(id: string | null) {
    setCameraId(id);
    setCameraProbe(null);
    const saved = await selectAction.run(() => api.call('settings.update', { camera_id: id }));
    if (saved) setCameraChanged(true);
  }

  async function chooseMic(id: string | null) {
    setMicId(id);
    setMicProbe(null);
    await selectAction.run(() => api.call('settings.update', { mic_id: id }));
  }

  async function probeCamera() {
    const result = await cameraAction.run(() => api.call('devices.probe_camera', { id: selectedCamera }));
    if (result) setCameraProbe(result);
  }

  async function probeMic() {
    const result = await micAction.run(() => api.call('devices.probe_mic', { id: selectedMic }));
    if (result) setMicProbe(result);
  }

  async function sendTest() {
    setTestResult(null);
    const result = await testAction.run(() => api.call('mobile.test'));
    if (result) setTestResult(result);
  }

  const cameraReady = cameraProbe?.ok === true;
  const micReady = micProbe?.ok === true;

  return (
    <div className="page">
      {wizard && <SetupSteps current={1} />}
      <PageHeader
        title="기기 연결"
        subtitle="웹캠과 마이크가 실제로 입력을 주는지, 모바일 기기가 실제로 진동하는지 수업 전에 확인합니다."
        back={wizard ? undefined : { to: '/settings', label: '환경 설정' }}
      />

      {busy && (
        <InlineAlert tone="neutral" title="세션 또는 보정이 진행 중입니다">
          장치가 사용 중이라 연결 확인은 세션을 종료한 뒤에 할 수 있습니다.
        </InlineAlert>
      )}
      {(devices.error || settings.error) && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(devices.error ?? settings.error)}
        </InlineAlert>
      )}

      <div className="grid grid--2">
        <div className="stack">
          <Card
            title="웹캠"
            icon="camera"
            aside={
              cameraProbe ? (
                <StatusPill tone={cameraReady ? 'success' : 'error'}>{cameraReady ? '준비됨' : '미준비'}</StatusPill>
              ) : (
                <StatusPill tone="neutral">확인 전</StatusPill>
              )
            }
          >
            {devices.loading && !devices.data ? (
              <Loading />
            ) : (
              <DeviceSelect
                id="camera-select"
                label="사용할 카메라"
                devices={devices.data?.cameras ?? []}
                value={selectedCamera}
                onChange={(id) => void chooseCamera(id)}
                disabled={busy || selectAction.pending}
              />
            )}
            {cameraChanged && (
              <InlineAlert tone="warning" title="카메라를 바꿨습니다">
                카메라 위치와 화각이 달라지므로 개인 보정을 다시 받아야 합니다.
              </InlineAlert>
            )}
            <ul className="checks" aria-label="웹캠 확인 결과">
              <CheckRow label="장치 열기" state={cameraProbe ? (cameraProbe.opened ? 'ok' : 'fail') : 'idle'} />
              <CheckRow
                label="첫 프레임 읽기"
                state={cameraProbe ? (cameraProbe.first_frame ? 'ok' : 'fail') : 'idle'}
                detail={
                  cameraProbe?.first_frame && cameraProbe.width && cameraProbe.height
                    ? `${cameraProbe.width}×${cameraProbe.height}${cameraProbe.fps ? ` · ${Math.round(cameraProbe.fps)}fps` : ''}`
                    : undefined
                }
              />
            </ul>
            {cameraProbe && !cameraProbe.ok && (
              <InlineAlert tone="error" role="alert" title={probeErrorCopy(cameraProbe.error)}>
                웹캠이 준비되지 않으면 학습을 시작할 수 없습니다.
              </InlineAlert>
            )}
            {cameraAction.error && (
              <InlineAlert tone="error" role="alert">
                {bridgeErrorCopy(cameraAction.error)}
              </InlineAlert>
            )}
            <div className="card__actions">
              <Button icon="refresh" onClick={() => void probeCamera()} pending={cameraAction.pending} disabled={busy}>
                {cameraProbe ? '다시 확인' : '연결 확인'}
              </Button>
              <span className="muted">영상은 이 PC에서만 처리하고 저장하지 않습니다.</span>
            </div>
          </Card>

          <Card
            title="마이크"
            icon="mic"
            aside={
              micProbe ? (
                <StatusPill tone={micReady ? 'success' : 'warning'}>{micReady ? '준비됨' : '미준비 · 감지 전용'}</StatusPill>
              ) : (
                <StatusPill tone="neutral">확인 전</StatusPill>
              )
            }
          >
            {devices.loading && !devices.data ? (
              <Loading />
            ) : (
              <DeviceSelect
                id="mic-select"
                label="사용할 마이크"
                devices={devices.data?.mics ?? []}
                value={selectedMic}
                onChange={(id) => void chooseMic(id)}
                disabled={busy || selectAction.pending}
              />
            )}
            {micProbe?.ok && (
              <div className="level">
                <div className="level__bar" role="meter" aria-label="확인 구간의 최대 입력 레벨" aria-valuemin={-60} aria-valuemax={0} aria-valuenow={Math.round(micProbe.peak_dbfs ?? -60)}>
                  <div className="level__fill" style={{ width: `${levelRatio(micProbe.peak_dbfs) * 100}%` }} />
                </div>
                <p className="level__text">
                  최대 입력 {micProbe.peak_dbfs !== null ? `${micProbe.peak_dbfs.toFixed(1)} dBFS` : '—'}
                  {micProbe.native_rate ? ` · 장치 ${Math.round(micProbe.native_rate / 100) / 10}kHz → 16kHz mono로 변환` : ''}
                </p>
              </div>
            )}
            {micProbe && !micProbe.ok && (
              <InlineAlert tone="warning" title={probeErrorCopy(micProbe.error)}>
                마이크가 없어도 학습은 시작할 수 있습니다. 녹음이 허가된 강의에서도 감지 전용으로 전환되며 복구 노트는 만들어지지 않습니다.
              </InlineAlert>
            )}
            {micAction.error && (
              <InlineAlert tone="error" role="alert">
                {bridgeErrorCopy(micAction.error)}
              </InlineAlert>
            )}
            <div className="card__actions">
              <Button icon="refresh" onClick={() => void probeMic()} pending={micAction.pending} disabled={busy}>
                {micProbe ? '다시 확인' : '입력 확인'}
              </Button>
              <span className="muted">확인하는 동안 아무것도 녹음하지 않습니다.</span>
            </div>
          </Card>
        </div>

        <div className="stack">
          <Card title="모바일 알림" icon="phone" aside={<StatusPill tone={mobile.tone}>{mobile.label}</StatusPill>}>
            <p className="card__lead">
              Pushover 일반 푸시로 iPhone에 알리고, 조건이 맞으면 Apple Watch가 진동합니다. 어느 기기가 울릴지는 iOS가 결정하며 ReFocus가
              지정할 수 없습니다. 알림 문구에는 강의명이나 점수를 넣지 않습니다.
            </p>
            <SecretsEditor names={['pushover_user_key', 'pushover_app_token']} />

            <div className="test-block">
              <h3 className="subhead">실물 알림 테스트</h3>
              <p className="muted">{mobile.detail}</p>
              <div className="card__actions">
                <Button
                  variant="primary"
                  icon="bell"
                  onClick={() => void sendTest()}
                  pending={testAction.pending}
                  disabled={!snapshot.setup.pushover_configured}
                >
                  시험 알림 보내기
                </Button>
                {!snapshot.setup.pushover_configured && <span className="muted">키 두 개를 먼저 저장하세요.</span>}
              </div>
              {testAction.error && (
                <InlineAlert tone="error" role="alert">
                  {bridgeErrorCopy(testAction.error)}
                </InlineAlert>
              )}
              {testResult && testResult.request_ok && (
                <InlineAlert tone="primary" title="API 접수됨" role="status">
                  {formatTime(testResult.sent_utc)}에 Pushover가 요청을 받았습니다 (응답 {testResult.provider_status}
                  {testResult.request_id ? ` · 요청 ID ${testResult.request_id}` : ''}). 접수는 요청이 서버에 도착했다는 뜻일 뿐, 기기에 표시되었거나
                  진동했다는 증거가 아닙니다. 아래에 직접 관찰한 결과를 기록하세요.
                </InlineAlert>
              )}
              {testResult && !testResult.request_ok && (
                <InlineAlert tone="error" title="요청 실패" role="alert">
                  {providerResultCopy(testResult)}
                </InlineAlert>
              )}
            </div>

            {testResult?.request_ok && (
              <div className="test-block">
                <h3 className="subhead">직접 관찰한 결과</h3>
                <ObservationForm key={testResult.test_id} target={{ test_id: testResult.test_id }} />
              </div>
            )}
          </Card>

          <Card title="준비 상태" icon="check">
            <ul className="readiness">
              <li>
                <Chip tone={cameraReady ? 'success' : cameraProbe ? 'error' : 'neutral'}>{cameraReady ? '웹캠 준비됨' : cameraProbe ? '웹캠 미준비' : '웹캠 확인 전'}</Chip>
                <span>{cameraReady ? '학습을 시작할 수 있습니다.' : '웹캠이 준비되지 않으면 학습 시작이 차단됩니다.'}</span>
              </li>
              <li>
                <Chip tone={micReady ? 'success' : 'neutral'}>{micReady ? '마이크 준비됨' : micProbe ? '마이크 미준비' : '마이크 확인 전'}</Chip>
                <span>{micReady ? '녹음이 허가된 강의에서 복구 노트를 만들 수 있습니다.' : '마이크가 없으면 감지 전용으로 전환됩니다.'}</span>
              </li>
              <li>
                <Chip tone={mobile.tone}>{mobile.label}</Chip>
                <span>모바일 요청이 실패해도 PC 경고는 독립적으로 동작합니다.</span>
              </li>
            </ul>
            <div className="card__actions card__actions--end">
              {wizard ? (
                <Button variant="primary" iconRight="arrow-right" onClick={() => navigate('/calibration')}>
                  다음: 개인 보정
                </Button>
              ) : (
                <Button onClick={() => navigate('/')}>대시보드로</Button>
              )}
            </div>
          </Card>
        </div>
      </div>

      {snapshot.build === 'dev' && <DevPanel />}
    </div>
  );
}
