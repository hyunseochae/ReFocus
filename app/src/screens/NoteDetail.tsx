import { useEffect, useMemo, useRef, useState } from 'react';
import type { Cited, DozedRange, NoteBody, NoteDetail as NoteDetailData, Segment, Snapshot } from '../shared/contract';
import { AudioPlayer, type AudioPlayerHandle } from '../components/AudioPlayer';
import { DeleteCaveat } from '../components/DeleteCaveat';
import { Icon } from '../components/Icons';
import { Button, Card, Chip, ConfirmDialog, InlineAlert, Loading, PageHeader, RouteLink } from '../components/ui';
import { bridgeErrorCopy, eventReasonCopy, jobErrorCopy, noteStatusCopy, noteVariantCopy } from '../lib/copy';
import {
  buildTranscriptRows,
  citesDozed,
  firstSegmentOf,
  indexSegments,
  resolveEvidence,
  seekSeconds,
  segmentAt,
  type SegmentIndex,
} from '../lib/evidence';
import { useAction, useApi, useAsync } from '../lib/hooks';
import { navigate } from '../lib/router';
import { formatDateTime, formatDuration, formatTime, formatTimecode } from '../lib/time';

const SECTIONS: { key: Exclude<keyof NoteBody, 'topic'>; title: string }[] = [
  { key: 'summary', title: '요약' },
  { key: 'concepts', title: '개념' },
  { key: 'terms', title: '용어' },
  { key: 'principles', title: '원리' },
  { key: 'examples', title: '예시' },
  { key: 'prerequisites', title: '선행 내용' },
];

function EvidenceChips({ item, index, selectedId, onPick }: { item: Cited; index: SegmentIndex; selectedId: string | null; onPick: (segment: Segment) => void }) {
  const segments = resolveEvidence(item.evidence, index);
  if (segments.length === 0) return null;
  return (
    <span className="evidence">
      <span className="evidence__label">근거</span>
      {segments.map((segment) => (
        <button
          key={segment.seg_id}
          type="button"
          className={[
            'evidence__chip',
            selectedId === segment.seg_id ? 'is-selected' : '',
            segment.dozed ? 'evidence__chip--dozed' : '',
          ]
            .filter(Boolean)
            .join(' ')}
          onClick={() => onPick(segment)}
          aria-label={`근거 구간 ${formatTimecode(segment.t0)}${segment.dozed ? ' (졸았던 구간)' : ''}로 이동해 원음 재생`}
        >
          <Icon name="play" size={12} />
          {formatTimecode(segment.t0)}
        </button>
      ))}
    </span>
  );
}

function CitedItem({ item, index, selectedId, onPick }: { item: Cited; index: SegmentIndex; selectedId: string | null; onPick: (segment: Segment) => void }) {
  // Said while the user dozed: this is the part of the lecture they are here to catch up on.
  const missed = citesDozed(item, index);
  return (
    <li className={missed ? 'cited cited--dozed' : 'cited'}>
      <p className="cited__text">
        {missed && <span className="cited__dozed">졸았던 구간</span>}
        {item.label && <strong className="cited__label">{item.label}</strong>}
        {item.text}
      </p>
      <EvidenceChips item={item} index={index} selectedId={selectedId} onPick={onPick} />
    </li>
  );
}

function StateNotice({ data }: { data: NoteDetailData }) {
  if (data.status === 'processing') {
    return (
      <InlineAlert tone="primary" title="강의 전체를 처리하는 중입니다" action={<RouteLink to="/recovery">진행 보기</RouteLink>}>
        녹음 전체를 한 번에 전사하고 요약합니다. 길이에 따라 몇 분이 걸릴 수 있고, 끝난 단계까지의 결과를 먼저 보여 줍니다.
      </InlineAlert>
    );
  }
  if (data.status === 'failed') {
    const copy = jobErrorCopy(data.job?.error_code);
    return (
      <InlineAlert tone="error" title={copy.title} action={<RouteLink to="/recovery">진행 화면에서 다시 시도</RouteLink>}>
        {copy.body} 요약이 없어도 녹음과 끝난 데까지의 원문은 그대로 확인할 수 있습니다.
      </InlineAlert>
    );
  }
  if (data.clip?.partial) {
    return (
      <InlineAlert tone="warning" title="끝까지 저장되지 못한 녹음입니다">
        앱이 비정상적으로 종료됐을 때 디스크에 닿아 있던 데까지만 담았습니다. 마지막 몇 초와 그 사이의 누락 위치는 정확하지 않을 수 있습니다.
      </InlineAlert>
    );
  }
  if (data.variant === 'no_speech') {
    return (
      <InlineAlert tone="neutral" title="이 녹음에서 발화를 인식하지 못했습니다">
        내용이 없어 요약 요청을 보내지 않았습니다. 원음은 아래에서 직접 들어 볼 수 있습니다.
      </InlineAlert>
    );
  }
  if (data.variant === 'transcript_only' || data.note === null) {
    return (
      <InlineAlert tone="neutral" icon="lock" title="원문과 원음만 제공합니다">
        이 세션은 외부 요약을 허가하지 않아 전사 텍스트를 외부로 보내지 않았습니다.
      </InlineAlert>
    );
  }
  return null;
}

function DozedList({ ranges, selectedEid, onPick }: { ranges: readonly DozedRange[]; selectedEid: string | null; onPick: (range: DozedRange) => void }) {
  if (ranges.length === 0) {
    return <p className="muted">이 세션에서는 졸음 징후가 확정된 구간이 없습니다. 아래는 강의 전체의 노트입니다.</p>;
  }
  return (
    <ol className="dozed-list">
      {ranges.map((range, i) => (
        <li key={range.eid}>
          <button
            type="button"
            className={selectedEid === range.eid ? 'dozed-item is-selected' : 'dozed-item'}
            onClick={() => onPick(range)}
            aria-label={`졸았던 구간 ${i + 1}, ${formatTimecode(range.t0)}부터 ${formatTimecode(range.t1)}까지. 눌러서 그 위치부터 원음 재생`}
          >
            <span className="dozed-item__no">{i + 1}</span>
            <span className="dozed-item__main">
              <span className="dozed-item__range">
                <Icon name="play" size={12} />
                {formatTimecode(range.t0)} ~ {formatTimecode(range.t1)}
              </span>
              <span className="dozed-item__meta">
                {formatTime(range.detected_utc)} 확정 · {eventReasonCopy(range.reason)}
              </span>
            </span>
            <span className="dozed-item__len">{formatDuration(Math.max(1000, range.t1 - range.t0))}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}

function NoteView({ data }: { data: NoteDetailData }) {
  const api = useApi();
  const del = useAction();
  const playerRef = useRef<AudioPlayerHandle>(null);
  const rowRefs = useRef(new Map<string, HTMLLIElement>());
  const scrollRef = useRef<HTMLDivElement>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedEid, setSelectedEid] = useState<string | null>(null);
  const [playingId, setPlayingId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const index = useMemo(() => indexSegments(data.segments), [data.segments]);
  const rows = useMemo(() => buildTranscriptRows(data.segments, data.clip, data.dozed), [data.segments, data.clip, data.dozed]);
  const status = noteStatusCopy(data.status);
  const variant = noteVariantCopy(data.variant);

  function scrollTo(segId: string) {
    // Scroll only the transcript pane, so the summary the user is reading stays where it is.
    const row = rowRefs.current.get(segId);
    const pane = scrollRef.current;
    if (row && pane && typeof pane.scrollTo === 'function') {
      const reduced = typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      const top = row.offsetTop - pane.clientHeight / 2 + row.clientHeight / 2; // pane is the offset parent
      pane.scrollTo({ top: Math.max(0, top), behavior: reduced ? 'auto' : 'smooth' });
    }
  }

  function pick(segment: Segment) {
    setSelectedId(segment.seg_id);
    setSelectedEid(null);
    scrollTo(segment.seg_id);
    // Transcript highlight and audio position move together (FR-29).
    playerRef.current?.seekAndPlay(seekSeconds(segment));
  }

  /** A dozed range: play from where it began and bring its first words into view. */
  function pickRange(range: DozedRange) {
    setSelectedEid(range.eid);
    const first = firstSegmentOf(range, data.segments);
    setSelectedId(first ? first.seg_id : null);
    if (first) scrollTo(first.seg_id);
    playerRef.current?.seekAndPlay(Math.max(0, range.t0) / 1000);
  }

  async function doDelete() {
    const done = await del.run(() => api.call('data.delete', { scope: 'note', sid: data.sid }));
    if (done) navigate('/notes');
  }

  return (
    <div className="page">
      <PageHeader
        back={{ to: '/notes', label: '복구 노트' }}
        title={data.title}
        subtitle={`${formatDateTime(data.started_utc, true)} 시작 · 녹음 ${formatDuration(data.duration_ms)} · ${
          data.dozed_count > 0 ? `졸았던 구간 ${data.dozed_count}곳` : '졸음 구간 없음'
        }`}
        actions={
          <>
            <Chip tone={status.tone}>{status.label}</Chip>
            {variant && <Chip tone="neutral">{variant}</Chip>}
            <Button size="sm" variant="danger-ghost" icon="trash" onClick={() => setConfirmDelete(true)}>
              삭제
            </Button>
          </>
        }
      />

      <StateNotice data={data} />

      <div className="grid grid--note">
        <div className="stack">
          <Card title="졸았던 구간" icon="bell" aside={data.dozed.length > 0 ? <span className="muted">누르면 그 위치부터 재생</span> : undefined}>
            <DozedList ranges={data.dozed} selectedEid={selectedEid} onPick={pickRange} />
            {data.dozed.length > 0 && (
              <p className="field__hint">
                확정된 징후가 시작된 때부터 깨어난 것이 확인된 때까지입니다. 오탐으로 응답한 것과 녹음이 없던 시간은 빠져 있습니다. 이 표시는 이
                PC에서만 계산하고 밖으로 보내지 않습니다.
              </p>
            )}
          </Card>

          {data.note ? (
            <Card className="note-body">
              {/* A topic whose evidence could not be verified arrives empty and is not shown. */}
              {data.note.topic.text && data.note.topic.evidence.length > 0 && (
                <div className="note-topic">
                  <span className="eyebrow">주제</span>
                  <p className="note-topic__text">{data.note.topic.text}</p>
                  <EvidenceChips item={data.note.topic} index={index} selectedId={selectedId} onPick={pick} />
                </div>
              )}
              {SECTIONS.map(({ key, title }) => {
                const items = data.note![key];
                if (!items || items.length === 0) return null;
                return (
                  <section key={key} className="note-section" aria-label={title}>
                    <h2 className="note-section__title">{title}</h2>
                    <ul className="cited-list">
                      {items.map((item, i) => (
                        <CitedItem key={`${key}-${i}`} item={item} index={index} selectedId={selectedId} onPick={pick} />
                      ))}
                    </ul>
                  </section>
                );
              })}
              {data.hidden_count > 0 && (
                <InlineAlert tone="neutral" icon="shield">
                  근거를 확인할 수 없는 항목 {data.hidden_count}개는 숨겼습니다. 전사에 없는 내용은 노트에 넣지 않습니다.
                </InlineAlert>
              )}
              <p className="note-foot">
                모든 문장은 전사 구간을 근거로 가집니다. 근거 버튼을 누르면 해당 원문으로 이동하고 원음을 그 위치부터 재생합니다.
                {data.dozed.length > 0 ? ' "졸았던 구간" 표시는 그 문장의 근거가 졸았던 동안의 발화라는 뜻입니다.' : ''}
                {data.model ? ` 요약 모델: ${data.model}` : ''}
              </p>
            </Card>
          ) : (
            <Card title="요약 없음" icon="note">
              <p className="muted">
                이 노트에는 요약이 없습니다. 오른쪽의 원문을 눌러 해당 위치의 원음을 들으며 직접 확인할 수 있습니다. 요약이 없는 구간의 내용을 추측해
                채우지 않습니다.
              </p>
            </Card>
          )}
        </div>

        <div className="transcript-col">
          <Card title="원음 (세션 전체)" icon="wave" className="player-card">
            {data.clip ? (
              <AudioPlayer
                ref={playerRef}
                clip={data.clip}
                dozed={data.dozed}
                onPosition={(ms) => {
                  const current = segmentAt(data.segments, ms);
                  setPlayingId(current ? current.seg_id : null);
                }}
              />
            ) : (
              <p className="muted">보존된 음성이 없습니다.</p>
            )}
          </Card>

          <Card title="원문 (로컬 전사)" icon="note" aside={<span className="muted">구간을 누르면 그 위치부터 재생</span>}>
            {rows.filter((r) => r.kind === 'segment').length === 0 && (
              <p className="muted">
                {data.variant === 'no_speech' ? '인식된 발화가 없습니다.' : data.status === 'processing' ? '아직 전사가 끝나지 않았습니다.' : '전사된 원문이 없습니다.'}
              </p>
            )}
            <div className="transcript-scroll" ref={scrollRef} tabIndex={0} role="group" aria-label="원문 목록">
              <ol className="transcript">
                {rows.map((row) => {
                  if (row.kind === 'dozed_start') {
                    return (
                      <li key={row.key} className="transcript__marker transcript__marker--detected">
                        <Icon name="bell" size={14} />
                        여기서부터 졸았던 구간 · {formatTimecode(row.range.t0)} ~ {formatTimecode(row.range.t1)}
                      </li>
                    );
                  }
                  if (row.kind === 'dozed_end') {
                    return (
                      <li key={row.key} className="transcript__marker transcript__marker--awake">
                        <Icon name="check" size={14} />
                        {row.range.reaction === 'direct' || row.range.reaction === 'estimated' ? '깨어난 것 확인' : '구간 끝'} · {formatTimecode(row.range.t1)}
                      </li>
                    );
                  }
                  if (row.kind === 'gap') {
                    return (
                      <li key={row.key} className="transcript__marker transcript__marker--gap">
                        <Icon name="minus" size={14} />
                        녹음 없음 약 {formatDuration(row.duration_ms)} · {formatTimecode(row.at_ms)} — 일시정지, 마이크 단절 또는 입력 누락입니다. 내용을 추측해
                        채우지 않습니다.
                      </li>
                    );
                  }
                  const { segment } = row;
                  const classes = [
                    'segment',
                    segment.flag === 'uncertain' ? 'segment--uncertain' : '',
                    segment.dozed ? 'segment--dozed' : '',
                    selectedId === segment.seg_id ? 'is-selected' : '',
                    playingId === segment.seg_id ? 'is-playing' : '',
                  ]
                    .filter(Boolean)
                    .join(' ');
                  return (
                    <li
                      key={row.key}
                      ref={(el) => {
                        if (el) rowRefs.current.set(segment.seg_id, el);
                        else rowRefs.current.delete(segment.seg_id);
                      }}
                      className={classes}
                    >
                      <button type="button" className="segment__btn" onClick={() => pick(segment)} aria-current={selectedId === segment.seg_id ? 'true' : undefined}>
                        <span className="segment__time">{formatTimecode(segment.t0)}</span>
                        <span className="segment__text">{segment.text}</span>
                        {segment.dozed && <span className="segment__flag segment__flag--dozed">졸았던 구간</span>}
                        {segment.flag === 'uncertain' && <span className="segment__flag">인식 불확실</span>}
                      </button>
                    </li>
                  );
                })}
              </ol>
            </div>
            {data.segments.some((s) => s.flag === 'uncertain') && (
              <p className="muted">점선으로 표시한 구간은 인식이 불확실합니다. 원음을 들어 확인하세요.</p>
            )}
          </Card>
        </div>
      </div>

      <ConfirmDialog
        open={confirmDelete}
        title="이 세션의 노트를 삭제할까요?"
        confirmLabel="녹음·원문·노트 삭제"
        danger
        pending={del.pending}
        onConfirm={() => void doDelete()}
        onCancel={() => setConfirmDelete(false)}
      >
        <p>
          <strong>{formatDateTime(data.started_utc, true)}</strong>에 시작한 세션의 녹음(WAV)·전사·노트를 삭제하고, 대기 중인 처리 작업을 취소합니다. 세션
          기록(시간과 이벤트)은 학습 기록에 남고, 다른 세션은 그대로 둡니다.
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

/** S12 — the note of one recorded session: summary, transcript and audio, with the dozed ranges marked (DEC-048). */
export function NoteDetail({ sid, snapshot }: { sid: string; snapshot: Snapshot }) {
  const api = useApi();
  const job = snapshot.jobs.find((j) => j.sid === sid);
  const jobKey = job ? `${job.phase}:${job.attempt}:${job.revision}` : 'none';
  const note = useAsync(() => api.call('notes.get', { sid }), [sid, jobKey]);
  const data = note.data && note.data.sid === sid ? note.data : null;

  useEffect(() => {
    if (data && !data.seen) api.call('notes.mark_seen', { sid: data.sid }).catch(() => undefined);
  }, [api, data]);

  if (note.error && !data) {
    const gone = note.error.status === 410 || note.error.code === 'deletion_scheduled';
    return (
      <div className="page page--narrow">
        <PageHeader back={{ to: '/notes', label: '복구 노트' }} title={gone ? '삭제가 예약된 노트입니다' : '노트를 열 수 없습니다'} />
        <InlineAlert tone={gone ? 'warning' : 'error'} role="alert">
          {gone ? '삭제 예약된 자료는 다시 열 수 없습니다. 파일 정리가 끝나면 목록에서도 사라집니다.' : bridgeErrorCopy(note.error)}
        </InlineAlert>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="page page--narrow">
        <Loading />
      </div>
    );
  }
  return <NoteView key={data.sid} data={data} />;
}
