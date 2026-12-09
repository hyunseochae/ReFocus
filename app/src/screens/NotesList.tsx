import type { NoteListItem, Snapshot } from '../shared/contract';
import { Icon } from '../components/Icons';
import { Card, Chip, EmptyState, InlineAlert, Loading, PageHeader, RouteLink } from '../components/ui';
import { bridgeErrorCopy, noteStatusCopy, noteVariantCopy } from '../lib/copy';
import { useApi, useAsync } from '../lib/hooks';
import { jobHeadline, jobsSignature } from '../lib/jobs';
import { navigate, notePath } from '../lib/router';
import { formatDate, formatDuration, formatTime } from '../lib/time';

function NoteRow({ note }: { note: NoteListItem }) {
  const status = noteStatusCopy(note.status);
  const variant = noteVariantCopy(note.variant);
  return (
    <li>
      <a
        className={note.seen ? 'note-row' : 'note-row note-row--unseen'}
        href={`#${notePath(note.eid)}`}
        onClick={(e) => {
          e.preventDefault();
          navigate(notePath(note.eid));
        }}
      >
        <span className="note-row__when">
          <span className="note-row__date">{formatDate(note.detected_utc)}</span>
          <span className="note-row__time">{formatTime(note.detected_utc)} 감지</span>
        </span>
        <span className="note-row__main">
          <span className="note-row__title">
            {!note.seen && (
              <span className="new-dot">
                <span className="sr-only">새 노트 · </span>
              </span>
            )}
            {note.title}
          </span>
          <span className="note-row__meta">
            보존 구간 {formatDuration(note.duration_ms)}
            {note.status === 'processing' && note.job ? ` · ${jobHeadline(note.job)}` : ''}
          </span>
        </span>
        <span className="note-row__chips">
          {!note.seen && <Chip tone="primary">새 노트</Chip>}
          <Chip tone={status.tone}>{status.label}</Chip>
          {variant && <Chip tone="neutral">{variant}</Chip>}
        </span>
        <Icon name="chevron-right" size={18} className="note-row__chevron" />
      </a>
    </li>
  );
}

/** S11 — recovery notes, newest first. */
export function NotesList({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const notes = useAsync(() => api.call('notes.list'), [snapshot.unseen_notes, jobsSignature(snapshot.jobs)]);
  const items = [...(notes.data ?? [])].sort((a, b) => b.detected_utc.localeCompare(a.detected_utc));
  const unseen = items.filter((n) => !n.seen).length;

  return (
    <div className="page page--narrow">
      <PageHeader
        title="복구 노트"
        subtitle="놓쳤을 가능성이 있는 구간의 요약과 그 근거가 된 원문·원음입니다."
        actions={unseen > 0 ? <Chip tone="primary">새 노트 {unseen}개</Chip> : undefined}
      />

      {notes.error && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(notes.error)}
        </InlineAlert>
      )}

      {notes.loading && !notes.data ? (
        <Loading />
      ) : items.length === 0 ? (
        <Card>
          <EmptyState icon="note" title="아직 복구 노트가 없습니다">
            <p>노트는 아래 조건이 모두 충족된 이벤트마다 하나씩 만들어집니다.</p>
            <ol className="conditions">
              <li>
                <strong>녹음이 허가된 세션</strong>일 것 — 감지 전용 세션에서는 음성을 수집하지 않습니다.
              </li>
              <li>
                <strong>졸음 징후가 확정</strong>될 것 — 눈 감김이 2초 이어지거나 반복 닫힘과 고개 떨굼이 함께 관찰된 경우입니다.
              </li>
              <li>
                <strong>각성이 확인</strong>될 것 — '깨어 있어요'를 누르거나 3초간 눈을 뜨고 화면·선생님 쪽을 보고 있으면 확인됩니다.
              </li>
            </ol>
            <p className="muted">외부 요약을 허가하지 않은 세션의 노트는 원문과 원음만 담습니다.</p>
          </EmptyState>
        </Card>
      ) : (
        <Card flush>
          <ul className="note-list">
            {items.map((note) => (
              <NoteRow key={note.eid} note={note} />
            ))}
          </ul>
        </Card>
      )}

      {snapshot.jobs.length > 0 && (
        <p className="muted">
          처리 중인 작업은 <RouteLink to="/recovery">복구 진행</RouteLink>에서 단계별로 볼 수 있습니다.
        </p>
      )}
    </div>
  );
}
