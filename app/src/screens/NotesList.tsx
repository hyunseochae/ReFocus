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
        href={`#${notePath(note.sid)}`}
        onClick={(e) => {
          e.preventDefault();
          navigate(notePath(note.sid));
        }}
      >
        <span className="note-row__when">
          <span className="note-row__date">{formatDate(note.started_utc)}</span>
          <span className="note-row__time">{formatTime(note.started_utc)} 시작</span>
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
            녹음 {formatDuration(note.duration_ms)}
            {note.dozed_count > 0 ? ` · 졸았던 구간 ${note.dozed_count}곳` : ' · 졸음 구간 없음'}
            {note.status === 'processing' && note.job ? ` · ${jobHeadline(note.job)}` : ''}
          </span>
        </span>
        <span className="note-row__chips">
          {!note.seen && <Chip tone="primary">새 노트</Chip>}
          {note.dozed_count > 0 && <Chip tone="warning">졸음 {note.dozed_count}곳</Chip>}
          <Chip tone={status.tone}>{status.label}</Chip>
          {variant && <Chip tone="neutral">{variant}</Chip>}
        </span>
        <Icon name="chevron-right" size={18} className="note-row__chevron" />
      </a>
    </li>
  );
}

/** S11 — one note per recorded session, newest first (DEC-048). */
export function NotesList({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const notes = useAsync(() => api.call('notes.list'), [snapshot.unseen_notes, jobsSignature(snapshot.jobs)]);
  const items = [...(notes.data ?? [])].sort((a, b) => b.started_utc.localeCompare(a.started_utc));
  const unseen = items.filter((n) => !n.seen).length;

  return (
    <div className="page page--narrow">
      <PageHeader
        title="복구 노트"
        subtitle="녹음한 강의 전체의 요약·원문·원음입니다. 졸았던 구간은 노트 안에 표시됩니다."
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
            <p>노트는 녹음한 세션마다 하나씩, 세션을 종료한 뒤에 만들어집니다.</p>
            <ol className="conditions">
              <li>
                <strong>녹음이 허가된 세션</strong>일 것 — 감지 전용 세션에서는 음성을 수집하지 않습니다.
              </li>
              <li>
                <strong>세션을 종료</strong>할 것 — 강의 전체를 한 번에 전사하고 요약합니다. 진행 중에는 노트가 없습니다.
              </li>
            </ol>
            <p className="muted">
              졸음 징후가 확정됐던 구간은 노트의 원문과 요약 위에 표시됩니다. 외부 요약을 허가하지 않은 세션의 노트는 원문과 원음만 담습니다.
            </p>
          </EmptyState>
        </Card>
      ) : (
        <Card flush>
          <ul className="note-list">
            {items.map((note) => (
              <NoteRow key={note.sid} note={note} />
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
