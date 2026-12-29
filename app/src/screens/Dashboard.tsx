import { useState } from 'react';
import type { AlertStage, OpenEventView, RecordingPermission, Snapshot } from '../shared/contract';
import { ExternalSummaryDisclosure } from '../components/ConsentDisclosure';
import { Icon } from '../components/Icons';
import { Ring } from '../components/Ring';
import { OpenCheckCard } from '../check/OpenCheckCard';
import { Button, Card, Chip, ConfirmDialog, InlineAlert, PageHeader, RouteLink, Row, Segmented, StatusPill, Toggle } from '../components/ui';
import { newCommandId } from '../lib/bridge';
import {
  bridgeErrorCopy,
  deviceStateCopy,
  eventReasonCopy,
  mobileCheckCopy,
  pauseReasonCopy,
  recordingCopy,
  STAGE_LABEL,
  stageStatusCopy,
} from '../lib/copy';
import { useAction, useApi, useNow, useStoreState } from '../lib/hooks';
import { isActiveJob, jobHeadline } from '../lib/jobs';
import { navigate } from '../lib/router';
import { deriveStatus } from '../lib/status';
import { formatClock, formatDateTime, formatDuration, formatTime, interpolateActiveMs, interpolateElapsedMs } from '../lib/time';

const STAGES: AlertStage[] = ['mobile_1', 'mobile_2', 'pc'];

function NoticeBanner({ snapshot }: { snapshot: Snapshot }) {
  const notice = snapshot.notice;
  if (!notice) return null;
  if (notice.code === 'recovered_from_crash') {
    return (
      <InlineAlert tone="warning" title="지난번에 앱이 비정상 종료되었습니다" action={<RouteLink to="/errors">자세히</RouteLink>}>
        열려 있던 세션은 중단으로 기록했습니다. 카메라와 마이크는 자동으로 다시 켜지 않았습니다.
      </InlineAlert>
    );
  }
  if (notice.code === 'queue_overflow') {
    return (
      <InlineAlert tone="warning" title="대기 중인 복구 작업이 많습니다" action={<RouteLink to="/recovery">복구 진행 보기</RouteLink>}>
        일부 이벤트는 음성만 보존하고 수동 재처리로 넘겼습니다. 감지는 계속됩니다.
      </InlineAlert>
    );
  }
  return null;
}

/* ───────────── S04 — before start ───────────── */

function StartView({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const start = useAction();
  const [recording, setRecording] = useState<RecordingPermission>('unknown');
  const [wantSummary, setWantSummary] = useState(false);

  const { setup, calibration, storage } = snapshot;
  const canSummarize = recording === 'permitted' && setup.openai_configured;
  const externalSummary = canSummarize && wantSummary;
  const mobile = mobileCheckCopy(setup.mobile_check);
  const calibrating = snapshot.phase === 'CALIBRATING';

  async function onStart() {
    if (!calibration.has_baseline) {
      navigate('/calibration');
      return;
    }
    // useAction drops re-entrant calls, so a double click opens exactly one session (FR-01).
    await start.run(async () => {
      try {
        return await api.call('session.start', { recording, external_summary: externalSummary });
      } catch (e) {
        if (typeof e === 'object' && e !== null && 'code' in e && e.code === 'calibration_required') navigate('/calibration');
        throw e;
      }
    });
  }

  return (
    <div className="page">
      <PageHeader title="학습 시작 준비" subtitle="강의마다 녹음 허가를 확인한 뒤 한 번의 시작으로 세션을 엽니다." />
      <NoticeBanner snapshot={snapshot} />
      {calibrating && (
        <InlineAlert tone="primary" title="개인 보정이 진행 중입니다" action={<RouteLink to="/calibration">보정 화면으로</RouteLink>}>
          보정을 마치거나 취소한 뒤 세션을 시작할 수 있습니다.
        </InlineAlert>
      )}

      <div className="grid grid--dashboard">
        <Card className="start-card">
          <section className="start-section">
            <h2 className="start-section__title">
              <span className="start-section__num">1</span>이 강의의 녹음 허가
            </h2>
            <p className="start-section__lead">강의 운영자와 필요한 참여자에게 녹음해도 되는지 확인했나요? 허가가 확인되지 않은 강의는 감지 전용으로 진행합니다.</p>
            <Segmented
              cards
              hideLegend
              legend="이 강의의 녹음 허가"
              value={recording}
              onChange={setRecording}
              options={[
                {
                  value: 'permitted',
                  label: '허가받았어요',
                  hint: '마이크를 열어 세션 전체를 이 PC에 녹음합니다. 종료하면 강의 전체를 전사해 노트 하나로 만들고, 졸았던 구간을 그 위에 표시합니다.',
                },
                { value: 'denied', label: '허가되지 않았어요', hint: '감지 전용 — 마이크를 열지 않고 복구 노트도 만들지 않습니다.' },
                { value: 'unknown', label: '아직 확인하지 못했어요', hint: '감지 전용 — 확인되기 전까지 마이크는 닫힌 상태입니다.' },
              ]}
            />
          </section>

          <section className="start-section">
            <h2 className="start-section__title">
              <span className="start-section__num">2</span>외부 요약
            </h2>
            <Toggle
              checked={externalSummary}
              onChange={setWantSummary}
              disabled={!canSummarize}
              label="전사 텍스트를 외부 서비스로 보내 요약 받기"
              description={
                recording !== 'permitted'
                  ? '녹음이 없으면 요약할 전사가 없습니다. 감지 전용 세션에서는 사용할 수 없습니다.'
                  : !setup.openai_configured
                    ? 'OpenAI 키가 설정되지 않았습니다. 꺼 두면 원문과 원음만 제공합니다.'
                    : '기본은 꺼짐입니다. 꺼 두면 로컬 전사 원문과 원음만 제공합니다.'
              }
            />
            {recording === 'permitted' && !setup.openai_configured && (
              <p className="muted">
                요약을 쓰려면 <RouteLink to="/settings">환경 설정</RouteLink>에서 키를 입력하세요.
              </p>
            )}
            {externalSummary && <ExternalSummaryDisclosure />}
          </section>

          {start.error && start.error.code !== 'calibration_required' && (
            <InlineAlert
              tone="error"
              role="alert"
              title="세션을 시작하지 못했습니다"
              action={start.error.code === 'camera_unavailable' ? <RouteLink to="/setup">기기 연결 확인</RouteLink> : undefined}
            >
              {bridgeErrorCopy(start.error)}
            </InlineAlert>
          )}

          <div className="start-card__go">
            <Button variant="primary" size="lg" icon={calibration.has_baseline ? 'play' : 'eye'} onClick={() => void onStart()} pending={start.pending} disabled={calibrating}>
              {calibration.has_baseline ? '학습 시작' : '보정하고 시작하기'}
            </Button>
            <span className="muted">
              {recording === 'permitted' ? '카메라 감지 + 음성 수집으로 시작합니다.' : '감지 전용으로 시작합니다. 마이크는 열지 않습니다.'}
            </span>
          </div>
        </Card>

        <div className="stack">
          <Card className="hero-card hero-card--idle">
            <Ring size={132} stroke={11} tone="neutral">
              <span className="hero__label">대기 중</span>
              <span className="hero__sub">열린 세션 없음</span>
            </Ring>
          </Card>
          <Card title="준비 상태" icon="check">
            <ul className="readiness">
              <li>
                <Chip tone={calibration.has_baseline ? 'success' : 'warning'}>{calibration.has_baseline ? '개인 보정 완료' : '개인 보정 필요'}</Chip>
                <span>
                  {calibration.has_baseline
                    ? `${formatDateTime(calibration.calibrated_utc)} 기준${calibration.device_name ? ` · ${calibration.device_name}` : ''}`
                    : '보정을 마쳐야 세션을 시작할 수 있습니다.'}
                </span>
                <RouteLink to="/calibration">{calibration.has_baseline ? '다시 보정' : '보정하러 가기'}</RouteLink>
              </li>
              <li>
                <Chip tone={mobile.tone}>{mobile.label}</Chip>
                <span>실패해도 +20초 PC 경고는 독립적으로 동작합니다.</span>
                <RouteLink to="/setup">기기 연결</RouteLink>
              </li>
              {recording === 'permitted' && (
                <li>
                  <Chip tone={setup.stt_model === 'ready' ? 'success' : setup.stt_model === 'downloading' ? 'primary' : 'warning'}>
                    {setup.stt_model === 'ready'
                      ? '전사 모델 준비됨'
                      : setup.stt_model === 'downloading'
                        ? '전사 모델 준비 중'
                        : setup.stt_model === 'error'
                          ? '전사 모델 오류'
                          : '전사 모델 없음'}
                  </Chip>
                  <span>{setup.stt_model === 'ready' ? '인터넷 없이도 PC에서 전사합니다.' : '모델이 없으면 이벤트 원음만 보존하고, 준비된 뒤 전사할 수 있습니다.'}</span>
                </li>
              )}
              {storage.blocked && recording === 'permitted' && (
                <li>
                  <Chip tone="warning">저장 공간 부족</Chip>
                  <span>새 음성은 보존하지 않고 감지만 유지합니다.</span>
                  <RouteLink to="/settings">저장 공간 관리</RouteLink>
                </li>
              )}
            </ul>
          </Card>
          <OpenCheckCard sessionRunning={false} />
          <Card title="시작하면" icon="info">
            <ul className="facts">
              <li>
                <Icon name="camera" size={18} />
                <span>웹캠 프레임에서 특징만 추출하고 영상은 바로 폐기합니다.</span>
              </li>
              <li>
                <Icon name="mic" size={18} />
                <span>{recording === 'permitted' ? '세션 전체를 이 PC에 녹음하고, 종료하면 강의 전체로 노트 하나를 만듭니다. 원음은 밖으로 나가지 않습니다.' : '이 세션에서는 마이크를 열지 않습니다.'}</span>
              </li>
              <li>
                <Icon name="bell" size={18} />
                <span>졸음 징후 확정 +0초 모바일 → +10초 모바일 → +20초 PC 경고 → +60초 휴식 권장.</span>
              </li>
              <li>
                <Icon name="minus" size={18} />
                <span>창을 닫아도 트레이에서 계속 동작합니다. 트레이에서 바로 일시정지·종료할 수 있습니다.</span>
              </li>
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}

/* ───────────── S05 — in progress ───────────── */

function EventPanel({ event, elapsedMs, recordingPermitted }: { event: OpenEventView; elapsedMs: number; recordingPermitted: boolean }) {
  const api = useApi();
  const ack = useAction();

  function send(reason: 'awake' | 'false_alarm') {
    // A fresh command_id per user action keeps the call idempotent on the backend.
    const command_id = newCommandId();
    void ack.run(() => api.call('event.ack', { eid: event.eid, reason, command_id }));
  }

  return (
    <Card
      title="졸음 징후가 확정되었습니다"
      icon="bell"
      aside={<Chip tone="warning">경과 +{Math.floor(elapsedMs / 1000)}초</Chip>}
      className="event-card"
    >
      <p className="card__lead">
        {formatTime(event.detected_utc)} · {eventReasonCopy(event.reason)}
      </p>
      <ol className="timeline">
        {STAGES.map((stage) => {
          const copy = stageStatusCopy(stage, event.stages[stage]);
          return (
            <li key={stage} className={`timeline__item timeline__item--${event.stages[stage]}`}>
              <span className="timeline__at">{STAGE_LABEL[stage].at}</span>
              <span className="timeline__label">{STAGE_LABEL[stage].label}</span>
              <Chip tone={copy.tone}>{copy.text}</Chip>
            </li>
          );
        })}
        <li className="timeline__item timeline__item--scheduled">
          <span className="timeline__at">+60초</span>
          <span className="timeline__label">무응답 시 일시정지 · 휴식 권장</span>
          <Chip tone="neutral">예정</Chip>
        </li>
      </ol>
      <p className="muted">
        모바일 알림을 열거나 닫는 것만으로는 확인되지 않습니다. 아래 버튼을 누르거나, 3초간 눈을 뜨고 화면이나 선생님 쪽을 보고 있으면 확인됩니다. 키보드·마우스를 3초 이상 쓰는 것도 깨어 있는 것으로 봅니다.
        {recordingPermitted ? ' 확인되면 이 구간의 복구를 시작합니다.' : ''}
      </p>
      {ack.error && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(ack.error)}
        </InlineAlert>
      )}
      <div className="card__actions">
        <Button variant="primary" icon="check" onClick={() => send('awake')} pending={ack.pending}>
          깨어 있어요
        </Button>
        <Button onClick={() => send('false_alarm')} disabled={ack.pending}>
          오탐이에요
        </Button>
      </div>
    </Card>
  );
}

function SessionView({ snapshot, backendAlive, receivedAt }: { snapshot: Snapshot; backendAlive: boolean; receivedAt: number }) {
  const api = useApi();
  const control = useAction();
  const stop = useAction();
  const [confirmStop, setConfirmStop] = useState(false);
  const session = snapshot.session!;
  const status = deriveStatus(snapshot, backendAlive);
  const live = backendAlive && (session.ticking || snapshot.event !== null);
  const now = useNow(250, live);
  const activeMs = interpolateActiveMs(session, receivedAt, now, backendAlive);
  const eventElapsed = snapshot.event ? interpolateElapsedMs(snapshot.event.elapsed_ms, receivedAt, now, backendAlive, 60_000) : 0;
  const paused = snapshot.phase === 'PAUSED';
  const deviceError = snapshot.phase === 'DEVICE_ERROR';
  const rec = recordingCopy(session.recording);
  const camera = deviceStateCopy('camera', snapshot.devices.camera);
  const mic = deviceStateCopy('mic', snapshot.devices.mic);
  const pauseCopy = pauseReasonCopy(session.pause_reason);
  const activeJobs = snapshot.jobs.filter(isActiveJob);
  const failedJobs = snapshot.jobs.filter((j) => j.phase === 'FAILED');

  // A silent backend overrides everything: the heading must not imply that collection is running.
  const title = !backendAlive ? '수집 상태를 확인할 수 없습니다' : deviceError ? '장치 오류로 수집을 중지했습니다' : paused ? '일시정지 중' : '학습 진행 중';

  async function doAction(action: 'pause' | 'resume') {
    await control.run(() => api.call('session.action', { action }));
  }

  async function doStop() {
    const done = await stop.run(() => api.call('session.action', { action: 'stop' }));
    if (done) setConfirmStop(false);
  }

  return (
    <div className="page">
      <PageHeader
        title={title}
        subtitle={`${formatTime(session.started_utc, false)}에 시작한 세션`}
        actions={
          <>
            <Chip tone={rec.tone} icon="mic">
              {rec.label}
            </Chip>
            <Chip tone={session.external_summary ? 'primary' : 'neutral'} icon="sparkle">
              외부 요약 {session.external_summary ? '켜짐' : '꺼짐'}
            </Chip>
          </>
        }
      />
      <NoticeBanner snapshot={snapshot} />

      <div className="grid grid--dashboard">
        <Card className="hero-card">
          {/* The ring keeps the brand purple while everything is normal; other states recolour it. */}
          <Ring size={264} stroke={16} tone={status.tone === 'success' ? 'primary' : status.tone}>
            <span className="hero__eyebrow">활성 학습 시간</span>
            <span className="hero__clock" role="timer" aria-label={`활성 학습 시간 ${formatClock(activeMs)}`}>
              {formatClock(activeMs)}
            </span>
            <span className="hero__sub">일시정지 시간 제외</span>
          </Ring>

          <div className="hero__status" aria-live="polite">
            <StatusPill tone={status.tone} large>
              {status.label}
            </StatusPill>
            <p>{status.detail}</p>
          </div>

          {control.error && (
            <InlineAlert tone="error" role="alert" action={control.error.code === 'camera_unavailable' ? <RouteLink to="/setup">기기 연결 확인</RouteLink> : undefined}>
              {control.error.code === 'camera_unavailable' ? '카메라가 아직 연결되지 않아 재개할 수 없습니다.' : bridgeErrorCopy(control.error)}
            </InlineAlert>
          )}

          <div className="hero__controls">
            {paused || deviceError ? (
              <Button variant="primary" size="lg" icon="play" onClick={() => void doAction('resume')} pending={control.pending} disabled={!backendAlive}>
                재개
              </Button>
            ) : (
              <Button size="lg" icon="pause" onClick={() => void doAction('pause')} pending={control.pending} disabled={!backendAlive}>
                일시정지
              </Button>
            )}
            <Button size="lg" variant="danger-ghost" icon="stop" onClick={() => setConfirmStop(true)} disabled={!backendAlive}>
              세션 종료
            </Button>
          </div>

          <p className="hero__disclaimer">표시된 상태는 카메라로 관찰한 징후일 뿐, 수면이나 학습 성취에 대한 평가가 아닙니다.</p>
        </Card>

        <div className="stack">
          {paused && (
            <InlineAlert
              tone={session.pause_reason === 'no_response' ? 'warning' : 'neutral'}
              icon={session.pause_reason === 'sleep' ? 'moon' : session.pause_reason === 'no_response' ? 'alert' : 'pause'}
              title={pauseCopy.title}
              role="status"
            >
              {pauseCopy.body}
              {snapshot.notice?.code === 'rest_recommended' && <strong className="rest-note"> 휴식을 권장합니다.</strong>} 재개는 항상 직접 눌러야 합니다.
            </InlineAlert>
          )}
          {deviceError && (
            <InlineAlert tone="error" role="alert" title="카메라 입력이 끊겼습니다" action={<RouteLink to="/errors">복구 방법 보기</RouteLink>}>
              이 시간은 졸음으로 판정하지 않습니다. 장치를 다시 연결한 뒤 직접 재개하세요.
            </InlineAlert>
          )}

          {snapshot.event && <EventPanel event={snapshot.event} elapsedMs={eventElapsed} recordingPermitted={session.recording === 'permitted'} />}

          <Card title="장치" icon="camera">
            <div className="device-rows">
              <div className="device-row">
                <Icon name="camera" size={20} />
                <div className="device-row__text">
                  <span className="device-row__name">카메라{snapshot.devices.camera.name ? ` · ${snapshot.devices.camera.name}` : ''}</span>
                  <span className="device-row__detail">{backendAlive ? camera.detail : '상태를 확인할 수 없습니다'}</span>
                </div>
                <StatusPill tone={backendAlive ? camera.tone : 'error'}>{backendAlive ? camera.text : '확인 불가'}</StatusPill>
              </div>
              <div className="device-row">
                <Icon name="mic" size={20} />
                <div className="device-row__text">
                  <span className="device-row__name">마이크{snapshot.devices.mic.name ? ` · ${snapshot.devices.mic.name}` : ''}</span>
                  <span className="device-row__detail">
                    {!backendAlive
                      ? '상태를 확인할 수 없습니다'
                      : snapshot.devices.mic.state === 'on'
                        ? `세션 전체를 녹음하는 중${session.recorded_ms !== null ? ` · ${formatDuration(session.recorded_ms)}` : ''}`
                        : mic.detail}
                  </span>
                </div>
                <StatusPill tone={backendAlive ? mic.tone : 'error'}>{backendAlive ? mic.text : '확인 불가'}</StatusPill>
              </div>
            </div>
          </Card>

          <Card
            title="복구 작업"
            icon="sparkle"
            aside={snapshot.jobs.length > 0 ? <RouteLink to="/recovery">진행 보기</RouteLink> : undefined}
          >
            {snapshot.jobs.length === 0 ? (
              <p className="muted">진행 중인 복구 작업이 없습니다.</p>
            ) : (
              <ul className="job-badges">
                {snapshot.jobs.slice(0, 3).map((job) => (
                  <li key={job.jid}>
                    <Chip tone={job.phase === 'FAILED' ? (job.retry_at_utc ? 'warning' : 'error') : 'primary'}>{jobHeadline(job)}</Chip>
                  </li>
                ))}
                {snapshot.jobs.length > 3 && <li className="muted">외 {snapshot.jobs.length - 3}건</li>}
              </ul>
            )}
            {activeJobs.length > 0 && backendAlive && !paused && !deviceError && <p className="muted">복구 작업 중에도 감지와 수집은 멈추지 않습니다.</p>}
            {failedJobs.length > 0 && activeJobs.length === 0 && <p className="muted">실패한 단계부터 다시 시도할 수 있습니다.</p>}
            {snapshot.unseen_notes > 0 && (
              <p className="note-badge">
                <RouteLink to="/notes">새 복구 노트 {snapshot.unseen_notes}개</RouteLink>
                <span className="muted"> — 필요할 때 여세요. 작업 화면을 가리지 않습니다.</span>
              </p>
            )}
          </Card>

          <OpenCheckCard sessionRunning />
          <Card title="이번 세션" icon="clock">
            <Row label="개입 횟수" hint="집중도나 성취도를 뜻하지 않습니다">
              {session.event_count}회
            </Row>
            <Row label="녹음">{rec.label}</Row>
            {session.recording === 'permitted' && (
              <Row label="녹음된 길이" hint="종료하면 전체를 한 번에 전사합니다">
                {session.recorded_ms !== null ? formatDuration(session.recorded_ms) : <span className="empty-value">녹음 중 아님</span>}
              </Row>
            )}
          </Card>
        </div>
      </div>

      <ConfirmDialog
        open={confirmStop}
        title="세션을 종료할까요?"
        confirmLabel="세션 종료"
        danger
        pending={stop.pending}
        onConfirm={() => void doStop()}
        onCancel={() => setConfirmStop(false)}
      >
        <p>카메라와 마이크를 해제하고 종료 시각과 활성 시간을 확정합니다.</p>
        <p>열려 있는 이벤트는 중단으로 마감하며 자동 요약하지 않습니다. 이미 봉인된 복구 작업은 계속 처리합니다.</p>
        {stop.error && (
          <p className="field__error" role="alert">
            {bridgeErrorCopy(stop.error)}
          </p>
        )}
      </ConfirmDialog>
    </div>
  );
}

/** S04 (no session) / S05 (session open). */
export function Dashboard({ snapshot }: { snapshot: Snapshot }) {
  const { backendAlive, receivedAt } = useStoreState();
  if (snapshot.session) return <SessionView snapshot={snapshot} backendAlive={backendAlive} receivedAt={receivedAt} />;
  return <StartView snapshot={snapshot} />;
}
