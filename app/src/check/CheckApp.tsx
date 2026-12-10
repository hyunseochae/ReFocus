import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import type { CheckFrame, Phase, Sensitivity } from '../shared/contract';
import { LandmarkCanvas } from '../components/LandmarkCanvas';
import { Button, Card, InlineAlert, StatusPill, Toggle } from '../components/ui';
import { getBridge } from '../lib/bridge';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi, useStoreState } from '../lib/hooks';
import { CheckChart } from './CheckChart';
import {
  deriveCheckStatus,
  isChecked,
  newConfirmations,
  pushSample,
  REASON_LABEL,
  sampleOf,
  seconds,
  signedDeg,
  type CheckedFrame,
  type Confirmation,
  type Flash,
  type Sample,
} from './view';
import './check.css';

const FLASH_MS = 4000;
const STALE_MS = 1500;
const SENSITIVITY_LABEL: Record<Sensitivity, string> = { low: '낮음', standard: '표준', high: '높음' };

/** HH:MM:SS, for display only. */
function clock(at: Date): string {
  return [at.getHours(), at.getMinutes(), at.getSeconds()].map((n) => String(n).padStart(2, '0')).join(':');
}

function isLive(phase: Phase): boolean {
  return phase === 'CHECKING' || phase === 'MONITORING' || phase === 'ALERTING';
}

/** A bar that fills toward a limit, with an optional earlier mark (e.g. 0.8 s on the way to 2.0 s). */
function Progress({ value, max, mark, label, tone }: { value: number; max: number; mark?: number; label: string; tone: 'warning' | 'neutral' }) {
  const ratio = max > 0 ? Math.min(1, Math.max(0, value / max)) : 0;
  return (
    <div className="check-progress">
      <div className="check-progress__track" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={Math.min(max, Math.round(value))}>
        <div className={`check-progress__fill check-progress__fill--${tone}`} style={{ width: `${ratio * 100}%` }} />
        {mark !== undefined && max > 0 && <span className="check-progress__mark" style={{ left: `${(mark / max) * 100}%` }} aria-hidden="true" />}
      </div>
      <span className="check-progress__text">{label}</span>
    </div>
  );
}

/** Where r sits between "closed" and "clearly open". */
function RatioGauge({ r, limits }: { r: number | null; limits: CheckFrame['limits'] }) {
  const max = 1.3;
  const pos = (v: number) => `${(Math.min(max, Math.max(0, v)) / max) * 100}%`;
  return (
    <div className="check-gauge" aria-hidden="true">
      <span className="check-gauge__zone check-gauge__zone--closed" style={{ width: pos(limits.close_r) }} />
      <span className="check-gauge__zone check-gauge__zone--open" style={{ left: pos(limits.open_r) }} />
      {r !== null && <span className="check-gauge__needle" style={{ left: pos(r) }} />}
    </div>
  );
}

function Measure({ name, value, hint, children }: { name: string; value: string; hint: string; children?: ReactNode }) {
  return (
    <div className="check-measure">
      <div className="check-measure__line">
        <span className="check-measure__name">{name}</span>
        <strong className="check-measure__value">{value}</strong>
      </div>
      {children}
      <p className="check-measure__hint">{hint}</p>
    </div>
  );
}

/**
 * Detection check window (DEC-043). A separate window that shows what the detector sees and
 * how it judges it: the camera image with the landmark points over it, and the numbers.
 * The image is shown only while this window is open and is never stored (DEC-008).
 *
 * - No session: a dry run. The camera is on for this window only; nothing is recorded and no
 *   alert is sent, so closing the eyes on purpose is safe.
 * - Session running: it watches the real detector. Alerts are real.
 */
export function CheckApp() {
  const { snapshot, backendAlive } = useStoreState();
  const api = useApi();
  const start = useAction();
  const [frame, setFrame] = useState<CheckedFrame | null>(null);
  const [log, setLog] = useState<Confirmation[]>([]);
  const [flash, setFlash] = useState<Flash | null>(null);
  const [wantOn, setWantOn] = useState(true);
  const [pinned, setPinned] = useState(false);
  const history = useRef<Sample[]>([]);
  const marks = useRef<number[]>([]);
  const lastCount = useRef<number | null>(null);
  const logId = useRef(0);
  const opened = useRef(false);

  // index.html carries the app name; this window says what it is in the title bar and task bar.
  useEffect(() => {
    document.title = 'ReFocus 감지 확인';
  }, []);

  const phase = snapshot?.phase ?? null;
  const live = phase !== null && isLive(phase) && backendAlive;
  const hasBaseline = snapshot?.calibration.has_baseline ?? false;

  // The stream: every frame carries the detector's judgement of it.
  useEffect(() => {
    let staleTimer = 0;
    let flashTimer = 0;
    const off = getBridge().on('preview', (incoming) => {
      if (!isChecked(incoming)) return;
      const now = performance.now();
      const c = incoming.check;
      pushSample(history.current, sampleOf(incoming, now));
      const fresh = newConfirmations(lastCount.current, c.confirmations);
      lastCount.current = c.confirmations;
      if (fresh > 0) {
        marks.current = [...marks.current.slice(-49), now];
        logId.current += 1;
        const entry: Confirmation = {
          id: logId.current,
          at: new Date(),
          reason: c.last_reason,
          mode: c.mode,
          r: incoming.r,
          down: c.pitch_down_deg,
          yaw: incoming.yaw_deg ?? null,
        };
        setLog((prev) => [entry, ...prev].slice(0, 20));
        setFlash({ reason: c.last_reason, mode: c.mode });
        window.clearTimeout(flashTimer);
        flashTimer = window.setTimeout(() => setFlash(null), FLASH_MS);
      }
      setFrame(incoming);
      window.clearTimeout(staleTimer);
      // No frame for a while: say so rather than keep showing an old judgement.
      staleTimer = window.setTimeout(() => setFrame(null), STALE_MS);
    });
    return () => {
      off();
      window.clearTimeout(staleTimer);
      window.clearTimeout(flashTimer);
    };
  }, []);

  const begin = useCallback(() => start.run(() => api.call('check.start')), [api, start.run]);

  // Opening the window is the request to look: with no session, start a dry run once.
  // It is never restarted by itself afterwards — a camera that was closed stays closed.
  useEffect(() => {
    if (opened.current || phase === null || !backendAlive) return;
    opened.current = true;
    if (phase === 'IDLE' && hasBaseline) void begin();
  }, [phase, backendAlive, hasBaseline, begin]);

  // A session that is (or becomes) active: attach to its detector. This opens no device.
  useEffect(() => {
    if (!wantOn || !backendAlive) return;
    if (phase === 'MONITORING' || phase === 'ALERTING') api.call('check.start').catch(() => undefined);
  }, [phase, wantOn, backendAlive, api]);

  async function turnOn() {
    setWantOn(true);
    await begin();
  }

  async function turnOff() {
    setWantOn(false);
    start.clearError();
    await api.call('check.stop').catch(() => undefined);
  }

  function togglePin(next: boolean) {
    setPinned(next);
    api.call('window.check_pin', { on: next }).catch(() => setPinned(!next));
  }

  if (!snapshot || phase === null) {
    return (
      <div className="splash">
        <p role="status">감지 확인 창을 준비하는 중…</p>
      </div>
    );
  }

  const session = phase === 'MONITORING' || phase === 'ALERTING';
  const showing = live && wantOn;
  const current = showing ? frame : null;
  const status = current ? deriveCheckStatus(current, flash) : null;
  const c = current?.check ?? null;
  const poseRef = current && c && current.pitch_deg !== null && c.pitch_down_deg !== null ? current.pitch_deg - c.pitch_down_deg : null;

  return (
    <main className="checkwin">
      <header className="checkwin__head">
        <div>
          <h1 className="checkwin__title">감지 확인</h1>
          <p className="checkwin__sub">감지기가 지금 무엇을 보고 어떻게 판정하는지 보여 줍니다.</p>
        </div>
        {showing ? (
          <StatusPill tone={session ? 'warning' : 'primary'}>{session ? '학습 세션 중 · 실제 판정' : '시험 모드 · 알림 없음'}</StatusPill>
        ) : (
          <StatusPill tone="neutral">꺼짐</StatusPill>
        )}
      </header>

      {!backendAlive && (
        <InlineAlert tone="error" role="alert" title="백엔드가 응답하지 않습니다">
          감지 상태를 확인할 수 없습니다. 메인 창의 오류·연결 화면을 확인하세요.
        </InlineAlert>
      )}

      {showing && !session && (
        <InlineAlert tone="primary" title="시험 모드입니다">
          카메라만 켜고 판정만 보여 줍니다. 알림·녹음·기록은 없으니 눈을 일부러 감아 봐도 됩니다. 10분이 지나면 카메라를 자동으로 끕니다.
        </InlineAlert>
      )}
      {showing && session && (
        <InlineAlert tone="warning" title="학습 세션이 진행 중입니다">
          실제 세션의 판정을 그대로 보여 줍니다. 여기서 졸음 징후가 확정되면 알림이 실제로 나갑니다.
        </InlineAlert>
      )}

      {!showing && backendAlive && (
        <Card title="지금은 표시할 판정이 없습니다" icon="info">
          {phase === 'PAUSED' ? (
            <p className="muted">학습 세션이 일시정지 상태라 카메라가 닫혀 있습니다. 메인 창에서 재개하면 다시 표시됩니다.</p>
          ) : phase === 'DEVICE_ERROR' ? (
            <p className="muted">카메라 오류로 수집이 중지됐습니다. 메인 창의 오류·연결 화면을 확인하세요.</p>
          ) : phase === 'CALIBRATING' ? (
            <p className="muted">개인 보정이 진행 중입니다. 보정이 끝난 뒤 시험을 시작하세요.</p>
          ) : !hasBaseline ? (
            <>
              <p className="muted">개인 보정이 아직 없습니다. 내 눈의 기준이 있어야 판정을 보여 줄 수 있습니다.</p>
              <div className="card__actions">
                <Button variant="primary" onClick={() => void api.call('window.show_main', { route: '/calibration' }).catch(() => undefined)}>
                  메인 창에서 보정하기
                </Button>
              </div>
            </>
          ) : (
            <>
              <p className="muted">
                {session ? '표시를 꺼 두었습니다. 세션은 그대로 진행 중입니다.' : '카메라가 꺼져 있습니다. 시험을 시작하면 카메라만 켜고 판정을 보여 줍니다(알림·기록 없음).'}
              </p>
              {start.error && (
                <InlineAlert tone="error" role="alert">
                  {bridgeErrorCopy(start.error)}
                </InlineAlert>
              )}
              <div className="card__actions">
                <Button variant="primary" icon="play" onClick={() => void turnOn()} pending={start.pending}>
                  {session ? '다시 표시' : '시험 시작'}
                </Button>
              </div>
            </>
          )}
        </Card>
      )}

      {showing && (
        <>
          <Card className="check-preview" flush>
            <div className="check-preview__stage">
              <LandmarkCanvas />
              {!current && <p className="check-preview__placeholder">카메라 영상을 기다리는 중…</p>}
            </div>
            <p className="check-preview__privacy">영상은 이 창에 보여 주기만 합니다. 저장하거나 PC 밖으로 보내지 않습니다. 점은 감지기가 찾은 얼굴 특징점입니다.</p>
          </Card>

          <Card title="지금 판정" icon="eye">
            {status && c ? (
              <div className="check-status" aria-live="polite">
                <StatusPill tone={status.tone} large>
                  {status.label}
                </StatusPill>
                <p className="check-status__detail">{status.detail}</p>
                <Progress
                  value={c.closed_ms}
                  max={c.limits.confirm_ms}
                  mark={c.limits.suspect_ms}
                  tone="warning"
                  label={`눈 감김 ${seconds(c.closed_ms)}초 / ${seconds(c.limits.confirm_ms)}초`}
                />
                {c.head_down_ms > 0 && (
                  <Progress
                    value={c.head_down_ms}
                    max={c.limits.head_down_confirm_ms}
                    tone="neutral"
                    label={`고개 숙임 지속 ${seconds(c.head_down_ms, 0)}초 / ${seconds(c.limits.head_down_confirm_ms, 0)}초`}
                  />
                )}
                {c.cooldown_ms > 0 && <p className="check-status__note">직전 알림이 끝난 뒤라 {seconds(c.cooldown_ms, 0)}초 동안은 다시 확정하지 않습니다.</p>}
              </div>
            ) : (
              <p className="muted">프레임을 기다리는 중입니다.</p>
            )}
          </Card>

          <Card title="측정값" icon="info">
            {current && c ? (
              <div className="check-measures">
                <Measure
                  name="눈 뜸 비율"
                  value={current.r !== null ? current.r.toFixed(2) : '—'}
                  hint={`보정 때의 내 눈을 1로 본 값. ${c.limits.close_r.toFixed(2)} 미만이면 감김, ${c.limits.open_r.toFixed(2)} 이상이면 분명히 뜸.`}
                >
                  <RatioGauge r={current.r} limits={c.limits} />
                </Measure>
                <Measure
                  name="고개 숙임"
                  value={signedDeg(c.pitch_down_deg)}
                  hint={`눈을 뜨고 있던 최근 자세 대비. +${c.limits.head_low_deg}° 이상이면 '아래를 보는 중'으로 보류. (기준 자세 ${signedDeg(poseRef)}, 지금 ${signedDeg(current.pitch_deg)})`}
                />
                <Measure name="좌우 회전" value={signedDeg(current.yaw_deg)} hint={`±${c.limits.turned_yaw_deg}°를 넘으면 '옆을 보는 중'으로 보류.`} />
                <Measure
                  name="마지막 입력"
                  value={c.input_idle_ms === null ? '알 수 없음' : `${seconds(c.input_idle_ms)}초 전`}
                  hint={`키보드·마우스를 쓴 지 ${seconds(c.limits.input_active_ms, 0)}초 이내면 '작업 중'. 경과 시간만 읽고 내용은 읽지 않습니다.`}
                />
                <Measure name="민감도" value={SENSITIVITY_LABEL[c.sensitivity]} hint="메인 창의 환경 설정에서 바꿉니다." />
              </div>
            ) : (
              <p className="muted">프레임을 기다리는 중입니다.</p>
            )}
          </Card>

          <Card title="최근 60초" icon="clock">
            <div className="check-chart">
              <div className="check-chart__labels" aria-hidden="true">
                <span>눈 뜸 비율</span>
                <span>고개 숙임</span>
              </div>
              <CheckChart history={history} marks={marks} limits={c?.limits ?? null} active={showing} />
            </div>
            <ul className="check-legend">
              <li>
                <span className="check-legend__swatch check-legend__swatch--closed" />눈 감김을 센 구간
              </li>
              <li>
                <span className="check-legend__swatch check-legend__swatch--hold" />판정 보류
              </li>
              <li>
                <span className="check-legend__swatch check-legend__swatch--lost" />얼굴을 놓침
              </li>
              <li>
                <span className="check-legend__swatch check-legend__swatch--confirm" />확정
              </li>
            </ul>
          </Card>
        </>
      )}

      <Card title="확정 기록" icon="bell">
        {log.length === 0 ? (
          <p className="muted">이 창을 연 뒤로 확정된 졸음 징후가 없습니다.</p>
        ) : (
          <ol className="check-log">
            {log.map((entry) => (
              <li key={entry.id} className="check-log__item">
                <div className="check-log__line">
                  <time dateTime={entry.at.toISOString()}>{clock(entry.at)}</time>
                  <strong>{entry.reason ? REASON_LABEL[entry.reason] : '졸음 징후'}</strong>
                  <span className="check-log__mode">{entry.mode === 'dry_run' ? '시험 · 알림 없음' : '세션 · 알림 발송'}</span>
                </div>
                <p className="check-log__values">
                  그 순간: 눈 뜸 비율 {entry.r !== null ? entry.r.toFixed(2) : '—'} · 고개 숙임 {signedDeg(entry.down)} · 좌우 {signedDeg(entry.yaw)}
                </p>
              </li>
            ))}
          </ol>
        )}
      </Card>

      <Card title="이렇게 확인하세요" icon="check">
        <table className="check-guide">
          <thead>
            <tr>
              <th scope="col">해 볼 동작</th>
              <th scope="col">나와야 하는 표시</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>화면을 평소처럼 보기, 깜빡이기</td>
              <td>정상 · 눈 뜸</td>
            </tr>
            <tr>
              <td>손을 떼고 3초 뒤, 눈을 2초 넘게 감기</td>
              <td>세는 중 → 의심(0.8초) → 확정(2.0초)</td>
            </tr>
            <tr>
              <td>키보드나 책상 내려다보기</td>
              <td>아래를 보는 중</td>
            </tr>
            <tr>
              <td>옆 사람·선생님 쪽으로 고개 돌리기</td>
              <td>정상, 많이 돌리면 옆을 보는 중</td>
            </tr>
            <tr>
              <td>타이핑하거나 마우스 쓰기</td>
              <td>작업 중</td>
            </tr>
            <tr>
              <td>카메라 밖으로 나가기</td>
              <td>얼굴 미인식(2초) → 자리 비움 가능(15초)</td>
            </tr>
          </tbody>
        </table>
        <p className="check-guide__note">
          눈을 감은 동안은 화면을 볼 수 없으니, 뜬 뒤에 <strong>확정 기록</strong>과 그래프를 보세요. 책상을 볼 때 <strong>아래를 보는 중</strong>이 아니라{' '}
          <strong>눈 감김 세는 중</strong>이 뜬다면 그때의 <strong>고개 숙임</strong> 값을 확인하세요. 보류 기준에 못 미치면 감지기는 눈을 감은 것으로 셉니다.
        </p>
      </Card>

      <footer className="checkwin__foot">
        <Toggle checked={pinned} onChange={togglePin} label="항상 위에 두기" description="다른 앱을 쓰는 동안에도 이 창을 맨 위에 둡니다." />
        {showing && (
          <Button variant="ghost" icon="stop" onClick={() => void turnOff()}>
            {session ? '표시 끄기' : '시험 끄기 (카메라 닫기)'}
          </Button>
        )}
      </footer>
    </main>
  );
}
