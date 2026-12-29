import { useEffect, useState } from 'react';
import type { EventRecord, SessionDetail, SessionListItem, Snapshot } from '../shared/contract';
import { DeleteCaveat } from '../components/DeleteCaveat';
import { ObservationForm } from '../components/ObservationForm';
import { Button, Card, Chip, ConfirmDialog, EmptyState, InlineAlert, Loading, PageHeader, RouteLink, Row } from '../components/ui';
import { bridgeErrorCopy, eventReasonCopy, providerStatusCopy, reactionCopy, recordingCopy, STAGE_LABEL, type Tone } from '../lib/copy';
import { useAction, useApi, useAsync } from '../lib/hooks';
import { jobHeadline, jobsSignature } from '../lib/jobs';
import { historyPath, navigate, notePath } from '../lib/router';
import { formatAwake, formatDate, formatDuration, formatTime } from '../lib/time';

function sessionStatusCopy(status: SessionListItem['status']): { label: string; tone: Tone } {
  if (status === 'active') return { label: '진행 중', tone: 'primary' };
  if (status === 'interrupted') return { label: '중단됨', tone: 'warning' };
  return { label: '종료', tone: 'neutral' };
}

/** Awake time cell: an unconfirmed reaction stays visibly empty — never "0초". */
export function AwakeValue({ awakeMs }: { awakeMs: number | null }) {
  const view = formatAwake(awakeMs);
  if (view.confirmed) return <span>{view.text}</span>;
  return (
    <span className="empty-value">
      <span aria-hidden="true">{view.text}</span> <span className="empty-value__note">{view.note}</span>
    </span>
  );
}

function EventCard({ event, notePathname, onChanged }: { event: EventRecord; notePathname: string | null; onChanged: () => void }) {
  const [observing, setObserving] = useState(false);
  const reaction = reactionCopy(event.reaction);

  return (
    <article className="event-record">
      <header className="event-record__head">
        <div>
          <h3 className="event-record__title">{formatTime(event.detected_utc)} 졸음 징후 확정</h3>
          <p className="muted">{eventReasonCopy(event.reason)}</p>
        </div>
        <div className="event-record__chips">
          <Chip tone={reaction.tone}>{reaction.text}</Chip>
          {event.incomplete && <Chip tone="warning">불완전 — 비정상 종료 때 열려 있던 이벤트</Chip>}
        </div>
      </header>

      <div className="event-record__grid">
        <div>
          <Row label="각성까지" hint="감지 → 각성 확인">
            <AwakeValue awakeMs={event.awake_ms} />
          </Row>
          <Row label="닫힌 시각">{event.closed_utc ? formatTime(event.closed_utc) : <span className="empty-value">—</span>}</Row>
          <Row label="노트에서">
            {event.reaction === 'false_alarm' ? (
              <span className="muted">오탐으로 응답해 졸음 구간으로 표시하지 않습니다</span>
            ) : notePathname ? (
              <RouteLink to={notePathname}>강의 노트에서 이 구간 보기</RouteLink>
            ) : (
              <span className="muted">이 세션에는 녹음이 없습니다</span>
            )}
          </Row>
        </div>
        <div>
          <p className="event-record__subhead">알림 이력</p>
          {event.alerts.length === 0 ? (
            <p className="muted">기록된 알림이 없습니다.</p>
          ) : (
            <ul className="alert-log">
              {event.alerts.map((a) => (
                <li key={a.stage}>
                  <span className="alert-log__stage">
                    {STAGE_LABEL[a.stage].at} {STAGE_LABEL[a.stage].label}
                  </span>
                  <span className="alert-log__time">{a.attempted_utc ? formatTime(a.attempted_utc) : '—'}</span>
                  <span className="alert-log__status">{providerStatusCopy(a.stage, a.provider_status)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <footer className="event-record__foot">
        <span className="muted">실물 관찰 기록 {event.observations}건 — API 접수와 따로 보관합니다.</span>
        <Button size="sm" variant="ghost" onClick={() => setObserving((v) => !v)} aria-expanded={observing}>
          {observing ? '닫기' : '실물 관찰 기록 추가'}
        </Button>
      </footer>
      {observing && (
        <div className="event-record__obs">
          <ObservationForm target={{ eid: event.eid }} onSaved={onChanged} />
        </div>
      )}
    </article>
  );
}

function SessionDetailView({ detail, onChanged }: { detail: SessionDetail; onChanged: () => void }) {
  const api = useApi();
  const del = useAction();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const status = sessionStatusCopy(detail.status);
  const rec = recordingCopy(detail.recording);
  const intervalSum = detail.intervals.reduce((sum, i) => sum + i.duration_ms, 0);

  async function doDelete() {
    const done = await del.run(() => api.call('data.delete', { scope: 'session', sid: detail.sid }));
    if (done) {
      setConfirmDelete(false);
      navigate('/history', { replace: true });
      onChanged();
    }
  }

  return (
    <div className="stack">
      <Card>
        <div className="session-head">
          <div>
            <h2 className="session-head__title">{formatDate(detail.started_utc)}</h2>
            <p className="muted">
              {formatTime(detail.started_utc, false)} – {detail.ended_utc ? formatTime(detail.ended_utc, false) : '진행 중'}
            </p>
          </div>
          <div className="session-head__chips">
            <Chip tone={status.tone}>{status.label}</Chip>
            <Chip tone={rec.tone}>{rec.label}</Chip>
          </div>
        </div>
        <dl className="stats">
          <div>
            <dt>활성 학습 시간</dt>
            <dd>{formatDuration(detail.active_ms)}</dd>
          </div>
          <div>
            <dt>개입 횟수</dt>
            <dd>{detail.event_count}회</dd>
          </div>
          <div>
            <dt>활성 구간</dt>
            <dd>{detail.intervals.length}개</dd>
          </div>
          <div>
            <dt>강의 노트</dt>
            <dd>
              {detail.has_note ? (
                <span className="result-cell">
                  <RouteLink to={notePath(detail.sid)}>
                    {detail.job && detail.job.phase !== 'COMPLETED' ? jobHeadline(detail.job) : '노트 열기'}
                  </RouteLink>
                  {detail.clip && (
                    <span className="muted">
                      녹음 {formatDuration(detail.clip.duration_ms)}
                      {detail.clip.partial ? ' (끝까지 저장되지 않음)' : ''}
                    </span>
                  )}
                </span>
              ) : (
                <span className="muted">{detail.recording === 'permitted' ? '녹음 없음' : '감지 전용 — 녹음 없음'}</span>
              )}
            </dd>
          </div>
        </dl>
        {detail.status === 'interrupted' && (
          <InlineAlert tone="warning" title="비정상 종료로 중단된 세션입니다">
            마지막 구간의 끝은 재시작 때 기록했습니다. 녹음은 디스크에 닿은 데까지만 저장됐고, 노트에 그렇게 표시합니다.
          </InlineAlert>
        )}
      </Card>

      <Card title="활성 구간" icon="clock" aside={<span className="muted">일시정지 시간 제외</span>}>
        <table className="table">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">시작</th>
              <th scope="col">끝</th>
              <th scope="col" className="num">
                길이
              </th>
            </tr>
          </thead>
          <tbody>
            {detail.intervals.map((interval, i) => (
              <tr key={`${interval.begin_utc}-${i}`}>
                <td>{i + 1}</td>
                <td>{formatTime(interval.begin_utc)}</td>
                <td>{interval.end_utc ? formatTime(interval.end_utc) : '진행 중'}</td>
                <td className="num">{formatDuration(interval.duration_ms)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" colSpan={3}>
                구간 합 = 활성 학습 시간
              </th>
              <td className="num">{formatDuration(intervalSum)}</td>
            </tr>
          </tfoot>
        </table>
      </Card>

      <Card title="이벤트" icon="bell" aside={<span className="muted">횟수는 집중도나 성취도를 뜻하지 않습니다</span>}>
        {detail.events.length === 0 ? (
          <p className="muted">이 세션에서는 확정된 졸음 징후가 없었습니다.</p>
        ) : (
          <div className="event-records">
            {detail.events.map((event) => (
              <EventCard key={event.eid} event={event} notePathname={detail.has_note ? notePath(detail.sid) : null} onChanged={onChanged} />
            ))}
          </div>
        )}
      </Card>

      <div className="danger-row">
        <div>
          <p className="danger-row__title">이 세션 삭제</p>
          <p className="muted">세션 기록과 그 안의 모든 이벤트 녹음·전사·노트를 삭제합니다.</p>
        </div>
        <Button variant="danger-ghost" icon="trash" onClick={() => setConfirmDelete(true)} disabled={detail.status === 'active'}>
          세션 삭제
        </Button>
      </div>
      {detail.status === 'active' && <p className="muted">진행 중인 세션은 종료한 뒤 삭제할 수 있습니다.</p>}

      <ConfirmDialog
        open={confirmDelete}
        title="이 세션을 삭제할까요?"
        confirmLabel="세션 전체 삭제"
        danger
        pending={del.pending}
        onConfirm={() => void doDelete()}
        onCancel={() => setConfirmDelete(false)}
      >
        <p>
          <strong>
            {formatDate(detail.started_utc)} {formatTime(detail.started_utc, false)}
          </strong>{' '}
          세션의 기록(이벤트 {detail.event_count}건)과 이 세션의 녹음(WAV)·전사·노트를 삭제하고 대기 중인 처리 작업을 취소합니다. 다른 세션은 그대로 둡니다.
        </p>
        <DeleteCaveat />
        {del.error && (
          <p className="field__error" role="alert">
            {bridgeErrorCopy(del.error)}
          </p>
        )}
      </ConfirmDialog>
    </div>
  );
}

/** S13 — session records (P0). Daily aggregates and charts are P1 (FR-37) and are not built. */
export function History({ sid, snapshot }: { sid: string | null; snapshot: Snapshot }) {
  const api = useApi();
  const list = useAsync(() => api.call('history.list'), [snapshot.session?.sid ?? null, snapshot.phase]);
  const detail = useAsync<SessionDetail | null>(
    () => (sid ? api.call('history.get', { sid }) : Promise.resolve(null)),
    [sid, snapshot.session?.event_count ?? 0, snapshot.phase, jobsSignature(snapshot.jobs)],
  );
  const sessions = [...(list.data ?? [])].sort((a, b) => b.started_utc.localeCompare(a.started_utc));
  const firstSid = sessions[0]?.sid ?? null;

  // Open the most recent session by default.
  useEffect(() => {
    if (!sid && firstSid) navigate(historyPath(firstSid), { replace: true });
  }, [sid, firstSid]);

  const current = detail.data && detail.data.sid === sid ? detail.data : null;

  return (
    <div className="page">
      <PageHeader title="학습 기록" subtitle="세션마다 얼마 동안 학습했고 언제 개입했는지, 기록된 사실만 보여 줍니다." />

      {list.error && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(list.error)}
        </InlineAlert>
      )}

      {list.loading && !list.data ? (
        <Loading />
      ) : sessions.length === 0 ? (
        <Card>
          <EmptyState icon="history" title="아직 기록된 세션이 없습니다" action={<Button onClick={() => navigate('/')}>대시보드로</Button>}>
            세션을 시작하면 활성 시간과 이벤트가 이 PC에만 기록됩니다.
          </EmptyState>
        </Card>
      ) : (
        <div className="grid grid--history">
          <Card flush className="session-list-card">
            <ul className="session-list" aria-label="세션 목록">
              {sessions.map((s) => {
                const st = sessionStatusCopy(s.status);
                const selected = s.sid === sid;
                return (
                  <li key={s.sid}>
                    <a
                      className={selected ? 'session-item is-selected' : 'session-item'}
                      href={`#${historyPath(s.sid)}`}
                      aria-current={selected ? 'true' : undefined}
                      onClick={(e) => {
                        e.preventDefault();
                        navigate(historyPath(s.sid));
                      }}
                    >
                      <span className="session-item__date">{formatDate(s.started_utc)}</span>
                      <span className="session-item__time">
                        {formatTime(s.started_utc, false)} – {s.ended_utc ? formatTime(s.ended_utc, false) : '진행 중'}
                      </span>
                      <span className="session-item__meta">
                        활성 {formatDuration(s.active_ms)} · 개입 {s.event_count}회
                      </span>
                      <span className="session-item__chips">
                        <Chip tone={st.tone}>{st.label}</Chip>
                        {s.recording !== 'permitted' && <Chip tone="neutral">감지 전용</Chip>}
                      </span>
                    </a>
                  </li>
                );
              })}
            </ul>
          </Card>

          <div>
            {detail.error && !current ? (
              <InlineAlert tone="error" role="alert">
                {bridgeErrorCopy(detail.error)}
              </InlineAlert>
            ) : current ? (
              <SessionDetailView
                key={current.sid}
                detail={current}
                onChanged={() => {
                  list.reload();
                  detail.reload();
                }}
              />
            ) : (
              <Loading />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
