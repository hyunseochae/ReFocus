import type { JobView, NoteListItem, Snapshot } from '../shared/contract';
import { Icon, type IconName } from '../components/Icons';
import { Button, Card, Chip, EmptyState, InlineAlert, PageHeader, RouteLink } from '../components/ui';
import { bridgeErrorCopy, jobErrorCopy, jobStageLabel } from '../lib/copy';
import { useAction, useApi, useAsync, useStoreState } from '../lib/hooks';
import { deriveJobSteps, isActiveJob, jobHeadline, jobsSignature, STEP_STATE_LABEL, type StepState } from '../lib/jobs';
import { navigate, notePath } from '../lib/router';
import { formatDateTime, formatTime } from '../lib/time';

const STEP_ICON: Record<StepState, IconName> = {
  done: 'check',
  current: 'refresh',
  waiting: 'minus',
  failed: 'x',
  skipped: 'minus',
  cancelled: 'minus',
};

function JobCard({ job, note }: { job: JobView; note: NoteListItem | undefined }) {
  const api = useApi();
  const retry = useAction();
  const steps = deriveJobSteps(job);
  const failed = job.phase === 'FAILED';
  const copy = failed ? jobErrorCopy(job.error_code) : null;
  const resumeFrom = job.failed_stage === 'SUMMARIZING' ? '요약' : job.failed_stage === 'TRANSCRIBING' ? '로컬 전사' : '처음';

  return (
    <Card
      as="article"
      title={note?.title ?? '복구 작업'}
      icon="sparkle"
      aside={<Chip tone={failed ? (job.retry_at_utc ? 'warning' : 'error') : 'primary'}>{jobHeadline(job)}</Chip>}
    >
      <p className="card__lead">{note ? `${formatDateTime(note.detected_utc, true)}에 감지한 이벤트` : `이벤트 ${job.eid}`}</p>

      <ol className="job-steps" aria-label="복구 단계">
        {steps.map((step) => (
          <li key={step.key} className={`job-step job-step--${step.state}`} aria-current={step.state === 'current' ? 'step' : undefined}>
            <span className="job-step__mark" aria-hidden="true">
              <Icon name={STEP_ICON[step.state]} size={14} />
            </span>
            <div className="job-step__text">
              <span className="job-step__label">{step.label}</span>
              {step.hint && <span className="job-step__hint">{step.hint}</span>}
            </div>
            <span className="job-step__state">{STEP_STATE_LABEL[step.state]}</span>
          </li>
        ))}
      </ol>

      {failed && copy && (
        <InlineAlert tone={job.retry_at_utc ? 'warning' : 'error'} title={copy.title} role="alert">
          <p>{copy.body}</p>
          <p className="alert__meta">
            실패 단계: <strong>{jobStageLabel(job.failed_stage)}</strong> · 시도 {job.attempt}회
            {job.retry_at_utc && (
              <>
                {' '}
                · 자동 재시도 예정 <strong>{formatTime(job.retry_at_utc)}</strong>
              </>
            )}
          </p>
        </InlineAlert>
      )}

      {retry.error && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(retry.error)}
        </InlineAlert>
      )}

      <div className="card__actions">
        {failed && copy?.route && copy.routeLabel && (
          <Button variant={copy.fixKeyFirst ? 'primary' : 'secondary'} icon={copy.fixKeyFirst ? 'key' : undefined} onClick={() => navigate(copy.route!)}>
            {copy.routeLabel}
          </Button>
        )}
        {failed && (
          <Button
            variant={copy?.fixKeyFirst ? 'secondary' : 'primary'}
            icon="refresh"
            onClick={() => void retry.run(() => api.call('jobs.retry', { jid: job.jid }))}
            pending={retry.pending}
          >
            {copy?.fixKeyFirst ? `키를 수정한 뒤 ${resumeFrom} 단계부터 다시 시도` : `${resumeFrom} 단계부터 다시 시도`}
          </Button>
        )}
        <RouteLink to={notePath(job.eid)}>원문·원음 보기</RouteLink>
      </div>
    </Card>
  );
}

/** S10 — recovery progress. Steps only: unpredictable stages get no percentage. */
export function Recovery({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const notes = useAsync(() => api.call('notes.list'), [jobsSignature(snapshot.jobs)]);
  const byEid = new Map((notes.data ?? []).map((n) => [n.eid, n]));
  const jobs = [...snapshot.jobs].sort((a, b) => Number(isActiveJob(b)) - Number(isActiveJob(a)) || b.updated_utc.localeCompare(a.updated_utc));
  const { backendAlive } = useStoreState();
  // Only claim that detection continues when it verifiably does.
  const sessionOpen = backendAlive && snapshot.session !== null && snapshot.phase !== 'PAUSED' && snapshot.phase !== 'DEVICE_ERROR';

  return (
    <div className="page page--narrow">
      <PageHeader
        title="학습 내용 복구 진행"
        subtitle="각성이 확인되면 이벤트 음성을 봉인하고, PC에서 전사한 뒤 허가된 경우에만 요약합니다."
        back={{ to: '/', label: '대시보드' }}
      />

      <InlineAlert tone="primary" icon="shield">
        {sessionOpen
          ? '복구 작업 중에도 졸음 징후 감지와 음성 수집은 계속됩니다. 작업은 별도 프로세스에서 한 번에 하나씩 처리합니다.'
          : '작업은 수집과 분리된 프로세스에서 한 번에 하나씩 처리합니다.'}{' '}
        걸리는 시간을 예측할 수 없어 퍼센트는 표시하지 않고, 끝난 단계와 지금 단계만 보여 줍니다.
      </InlineAlert>

      {jobs.length === 0 ? (
        <Card>
          <EmptyState icon="sparkle" title="진행 중인 복구 작업이 없습니다" action={<Button onClick={() => navigate('/notes')}>복구 노트 보기</Button>}>
            완성된 노트는 복구 노트 목록에 쌓입니다. 새 노트가 준비되어도 작업 화면을 가리지 않고 배지로만 알립니다.
          </EmptyState>
        </Card>
      ) : (
        <div className="stack">
          {jobs.map((job) => (
            <JobCard key={job.jid} job={job} note={byEid.get(job.eid)} />
          ))}
        </div>
      )}
    </div>
  );
}
