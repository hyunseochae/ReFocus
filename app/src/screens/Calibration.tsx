import { useCallback, useEffect, useRef, useState } from 'react';
import type { BridgeError, PreviewFrame, Snapshot } from '../shared/contract';
import { LandmarkCanvas } from '../components/LandmarkCanvas';
import { Ring } from '../components/Ring';
import { Button, Card, InlineAlert, PageHeader, RouteLink, StatusPill } from '../components/ui';
import { toBridgeError } from '../lib/bridge';
import { bridgeErrorCopy, previewReasonCopy } from '../lib/copy';
import { useAction, useApi, useNow, useStoreState } from '../lib/hooks';
import { navigate } from '../lib/router';
import { formatDateTime, formatPercent, interpolateElapsedMs } from '../lib/time';
import { SetupSteps } from './SetupSteps';

const OPEN_EYES_MS = 15_000;
const TOTAL_MS = 20_000;

type Stage = 'preparing' | 'position' | 'measuring' | 'result' | 'blocked';

/** S03 — per-user baseline: 15 s frontal open eyes, then 5 s natural blinking (FR-10). */
export function Calibration({ snapshot, wizard }: { snapshot: Snapshot; wizard: boolean }) {
  const api = useApi();
  const { receivedAt } = useStoreState();
  const [stage, setStage] = useState<Stage>('preparing');
  const [blockError, setBlockError] = useState<BridgeError | null>(null);
  const [frame, setFrame] = useState<PreviewFrame | null>(null);
  const startAction = useAction();
  const finishAction = useAction();
  const stageRef = useRef<Stage>('preparing');
  stageRef.current = stage;

  const cal = snapshot.calibration;
  const measuringNow = cal.step === 'open_eyes' || cal.step === 'blink';
  const now = useNow(100, stage === 'measuring');

  const prepare = useCallback(async () => {
    setStage('preparing');
    setBlockError(null);
    try {
      await api.call('calibration.prepare');
      setStage('position');
    } catch (e) {
      setBlockError(toBridgeError(e));
      setStage('blocked');
    }
  }, [api]);

  // Open the camera preview on entry; always release it on leave.
  useEffect(() => {
    void prepare();
    return () => {
      if (stageRef.current === 'position' || stageRef.current === 'measuring' || stageRef.current === 'preparing') {
        api.call('calibration.cancel').catch(() => undefined);
      }
    };
  }, [api, prepare]);

  // The measurement ended on the backend → show its result.
  useEffect(() => {
    if (stage === 'measuring' && !measuringNow && cal.last_result !== null) setStage('result');
  }, [stage, measuringNow, cal.last_result]);

  async function cancelMeasurement() {
    try {
      await api.call('calibration.cancel');
    } catch {
      // Already stopped — preparing again below settles the state either way.
    }
    await prepare();
  }

  async function start() {
    const ok = await startAction.run(() => api.call('calibration.start'));
    if (ok) setStage('measuring');
  }

  async function finish() {
    if (wizard) {
      const done = await finishAction.run(() => api.call('onboarding.complete'));
      if (!done) return;
    }
    navigate('/');
  }

  const elapsed = stage === 'measuring' ? interpolateElapsedMs(cal.elapsed_ms, receivedAt, now, measuringNow, TOTAL_MS) : 0;
  const step: 'open_eyes' | 'blink' = cal.step === 'blink' || (cal.step !== 'open_eyes' && elapsed >= OPEN_EYES_MS) ? 'blink' : 'open_eyes';
  const stepRemaining = step === 'open_eyes' ? Math.ceil((OPEN_EYES_MS - elapsed) / 1000) : Math.ceil((TOTAL_MS - elapsed) / 1000);
  const result = stage === 'result' ? cal.last_result : null;
  const showPreview = stage === 'position' || stage === 'measuring';

  return (
    <div className="page">
      {wizard && <SetupSteps current={2} />}
      <PageHeader
        title="개인 보정"
        subtitle="눈의 크기와 카메라 위치는 사람마다 다릅니다. 모두에게 같은 기준을 쓰지 않고 내 눈의 기준을 20초 동안 잽니다."
        back={wizard ? { to: '/setup', label: '기기 연결' } : { to: '/settings', label: '환경 설정' }}
      />

      <div className="grid grid--calibration">
        <Card className="preview-card" flush>
          <div className={showPreview ? 'preview' : 'preview preview--idle'}>
            <div className="preview__guide" aria-hidden="true" />
            {showPreview && <LandmarkCanvas onStatus={setFrame} />}
            {(!showPreview || !frame) && (
              <p className="preview__placeholder">
                {stage === 'preparing' ? '카메라를 준비하는 중…' : stage === 'blocked' ? '카메라를 열 수 없습니다' : stage === 'result' ? '카메라를 닫았습니다' : '특징점을 기다리는 중…'}
              </p>
            )}
          </div>
          <div className="preview__foot">
            {showPreview && frame ? (
              <StatusPill tone={frame.valid ? 'success' : 'warning'}>{frame.valid ? '얼굴 인식됨' : '인식 불안정'}</StatusPill>
            ) : (
              <StatusPill tone="neutral">미리보기 없음</StatusPill>
            )}
            <span className="preview__hint">{showPreview && frame ? previewReasonCopy(frame.valid ? null : frame.reason) : '점은 감지기가 찾은 얼굴 특징점입니다.'}</span>
          </div>
          <p className="preview__privacy">영상은 이 화면에 보여 주기만 합니다. 저장하거나 PC 밖으로 보내지 않습니다.</p>
        </Card>

        <div className="stack">
          {stage === 'blocked' && (
            <Card title="지금은 보정할 수 없습니다" icon="alert">
              <InlineAlert tone="error" role="alert">
                {blockError?.code === 'invalid_state'
                  ? '학습 세션이 열려 있는 동안에는 보정할 수 없습니다. 세션을 종료한 뒤 다시 시도하세요.'
                  : bridgeErrorCopy(blockError)}
              </InlineAlert>
              <div className="card__actions">
                <Button icon="refresh" onClick={() => void prepare()}>
                  다시 시도
                </Button>
                <Button variant="ghost" onClick={() => navigate('/setup')}>
                  기기 연결 확인
                </Button>
              </div>
            </Card>
          )}

          {(stage === 'preparing' || stage === 'position') && (
            <Card title="측정 준비" icon="eye">
              <ol className="guide">
                <li>화면 정면에 앉아 얼굴이 가운데 타원 안에 들어오게 하세요.</li>
                <li>얼굴 정면이 밝도록 하고, 창을 등지는 역광은 피하세요.</li>
                <li>
                  <strong>0~15초</strong> 노트북 화면을 평소 수업 듣듯이 봅니다. 카메라를 쳐다보거나 눈을 일부러 크게 뜨지 마세요. <strong>15~20초</strong> 평소처럼 자연스럽게 깜빡입니다.
                </li>
              </ol>
              <p className="muted">유효한 프레임이 80% 이상이어야 기준을 저장합니다.</p>
              {startAction.error && (
                <InlineAlert tone="error" role="alert">
                  {bridgeErrorCopy(startAction.error)}
                </InlineAlert>
              )}
              <div className="card__actions">
                <Button variant="primary" size="lg" onClick={() => void start()} pending={startAction.pending} disabled={stage !== 'position'}>
                  측정 시작 (20초)
                </Button>
              </div>
            </Card>
          )}

          {stage === 'measuring' && (
            <Card title="측정 중" icon="clock">
              <div className="measure">
                <Ring size={148} stroke={10} tone="primary" progress={elapsed / TOTAL_MS} label={`측정 ${Math.floor(elapsed / 1000)}초 / 20초`}>
                  <span className="measure__count">{Math.max(0, stepRemaining)}</span>
                  <span className="measure__unit">초 남음</span>
                </Ring>
                <div className="measure__text" aria-live="polite">
                  <p className="measure__step">{step === 'open_eyes' ? '1/2 · 화면 보기' : '2/2 · 자연 깜빡임'}</p>
                  <p className="measure__instruction">
                    {step === 'open_eyes' ? '화면을 평소처럼 보세요. 눈을 일부러 크게 뜨지 않아도 됩니다.' : '평소처럼 자연스럽게 깜빡이세요.'}
                  </p>
                  <p className="measure__valid">
                    유효 프레임 <strong>{formatPercent(cal.valid_ratio)}</strong> <span className="muted">(기준 80% 이상)</span>
                  </p>
                </div>
              </div>
              <div className="card__actions">
                <Button variant="ghost" onClick={() => void cancelMeasurement()}>
                  측정 취소
                </Button>
              </div>
            </Card>
          )}

          {result && result.ok && (
            <Card title="개인 기준을 저장했습니다" icon="check">
              <InlineAlert tone="success" role="status" title={`유효 프레임 ${formatPercent(result.valid_ratio)}`}>
                내 개안 기준(EAR 중앙값)과 정면 자세를 저장했습니다. 카메라를 바꾸면 다시 보정해야 합니다.
              </InlineAlert>
              {finishAction.error && (
                <InlineAlert tone="error" role="alert">
                  {bridgeErrorCopy(finishAction.error)}
                </InlineAlert>
              )}
              <div className="card__actions">
                <Button variant="primary" size="lg" iconRight="arrow-right" onClick={() => void finish()} pending={finishAction.pending}>
                  {wizard ? '설정 마치고 대시보드로' : '대시보드로'}
                </Button>
                <Button variant="ghost" onClick={() => void prepare()}>
                  다시 측정
                </Button>
              </div>
            </Card>
          )}

          {result && !result.ok && (
            <Card title="기준을 저장하지 않았습니다" icon="alert">
              {result.reason === 'camera_error' ? (
                <InlineAlert tone="error" role="alert" title="카메라에서 프레임을 읽지 못했습니다">
                  <RouteLink to="/setup">기기 연결</RouteLink>에서 웹캠을 확인한 뒤 다시 측정하세요.
                </InlineAlert>
              ) : result.reason === 'cancelled' ? (
                <InlineAlert tone="neutral">측정을 취소했습니다.</InlineAlert>
              ) : (
                <>
                  <InlineAlert tone="warning" role="alert" title={`유효 프레임 ${formatPercent(result.valid_ratio)} — 80%에 미치지 못했습니다`}>
                    신뢰할 수 없는 기준은 오탐을 늘리므로 저장하지 않습니다. 아래를 조정한 뒤 다시 측정하세요.
                  </InlineAlert>
                  <ul className="guide guide--bullets">
                    <li>
                      <strong>조명</strong> — 얼굴 정면을 밝게 하고, 창이나 조명을 등지지 마세요.
                    </li>
                    <li>
                      <strong>안경</strong> — 렌즈에 화면이나 조명이 반사되면 각도를 조금 바꾸세요.
                    </li>
                    <li>
                      <strong>얼굴 위치</strong> — 얼굴이 가운데 타원 안에 오도록 카메라 각도와 거리를 맞추세요.
                    </li>
                    <li>
                      <strong>가림</strong> — 머리카락이나 손이 눈을 가리지 않게 하고, 화면에 혼자만 보이게 하세요.
                    </li>
                  </ul>
                </>
              )}
              <div className="card__actions">
                <Button variant="primary" icon="refresh" onClick={() => void prepare()}>
                  다시 측정
                </Button>
              </div>
            </Card>
          )}

          <Card title="현재 기준" icon="info">
            {cal.has_baseline ? (
              <p className="muted">
                {formatDateTime(cal.calibrated_utc)}에 저장한 기준이 있습니다{cal.device_name ? ` (${cal.device_name})` : ''}. 다시 측정해 성공하면 새 기준으로
                바뀝니다.
              </p>
            ) : (
              <p className="muted">저장된 기준이 없습니다. 보정을 마쳐야 학습 세션을 시작할 수 있습니다.</p>
            )}
            {wizard && stage !== 'result' && (
              <div className="card__actions">
                <Button variant="ghost" size="sm" onClick={() => void finish()} pending={finishAction.pending}>
                  나중에 보정하기
                </Button>
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
