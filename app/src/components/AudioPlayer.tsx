import { useEffect, useImperativeHandle, useRef, useState } from 'react';
import type { Ref } from 'react';
import type { ClipView, DozedRange } from '../shared/contract';
import { formatTimecode } from '../lib/time';
import { Icon } from './Icons';

export interface AudioPlayerHandle {
  /** Jump to a position in the recording (seconds) and start playing. */
  seekAndPlay(seconds: number): void;
  pause(): void;
}

/**
 * Original-audio player for a session's recording (S12). The source is an opaque media URL
 * handed out by the main process; positions are from the first sample of the recording. The
 * timeline shows the ranges the user dozed through and where real-time holes are — holes
 * have no audio and are never filled.
 */
export function AudioPlayer({
  clip,
  dozed = [],
  onPosition,
  ref,
}: {
  clip: ClipView;
  dozed?: readonly DozedRange[];
  onPosition?: (ms: number) => void;
  ref?: Ref<AudioPlayerHandle>;
}) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState(false);
  const [positionMs, setPositionMs] = useState(0);
  const [failed, setFailed] = useState<null | 'load' | 'play'>(null);
  const onPositionRef = useRef(onPosition);
  onPositionRef.current = onPosition;
  const durationMs = Math.max(1, clip.duration_ms);

  function seekTo(seconds: number, thenPlay: boolean): void {
    const audio = audioRef.current;
    if (!audio) return;
    const target = Math.min(Math.max(0, seconds), durationMs / 1000);
    const apply = () => {
      try {
        audio.currentTime = target;
      } catch {
        // Seeking is refused until metadata is there; the loadedmetadata path below retries.
      }
      setPositionMs(target * 1000);
      onPositionRef.current?.(target * 1000);
      if (thenPlay) {
        const p = audio.play();
        if (p && typeof p.catch === 'function') p.catch(() => setFailed('play'));
      }
    };
    if (audio.readyState >= 1) apply();
    else audio.addEventListener('loadedmetadata', apply, { once: true });
  }

  useImperativeHandle(ref, () => ({
    seekAndPlay: (seconds: number) => seekTo(seconds, true),
    pause: () => audioRef.current?.pause(),
  }));

  useEffect(() => {
    setPlaying(false);
    setPositionMs(0);
    setFailed(null);
  }, [clip.audio_url]);

  function toggle(): void {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      setFailed(null);
      const p = audio.play();
      if (p && typeof p.catch === 'function') p.catch(() => setFailed('play'));
    } else {
      audio.pause();
    }
  }

  const pct = (ms: number) => Math.min(100, Math.max(0, (ms / durationMs) * 100));

  return (
    <div className="player">
      <audio
        ref={audioRef}
        src={clip.audio_url}
        preload="metadata"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
        onError={() => setFailed('load')}
        onTimeUpdate={(e) => {
          const ms = e.currentTarget.currentTime * 1000;
          setPositionMs(ms);
          onPositionRef.current?.(ms);
        }}
      />
      <div className="player__controls">
        <button type="button" className="player__play" onClick={toggle} aria-label={playing ? '일시정지' : '원음 재생'} disabled={failed === 'load'}>
          <Icon name={playing ? 'pause' : 'play'} size={20} />
        </button>
        <button type="button" className="player__skip" onClick={() => seekTo(positionMs / 1000 - 10, playing)} aria-label="10초 뒤로">
          −10초
        </button>
        <button type="button" className="player__skip" onClick={() => seekTo(positionMs / 1000 + 10, playing)} aria-label="10초 앞으로">
          +10초
        </button>
        <span className="player__time" aria-live="off">
          <strong>{formatTimecode(positionMs)}</strong> / {formatTimecode(clip.duration_ms)}
        </span>
      </div>
      <div className="player__track">
        <div className="player__markers" aria-hidden="true">
          {clip.gaps.map((g, i) => (
            <span
              key={`${g.at_ms}-${i}`}
              className="player__gap"
              style={{ left: `${Math.min(100, (g.at_ms / durationMs) * 100)}%` }}
              title={`음성 누락 ${Math.round(g.duration_ms / 1000)}초`}
            />
          ))}
          {dozed.map((r) => (
            <span
              key={r.eid}
              className="player__dozed"
              style={{ left: `${pct(r.t0)}%`, width: `${Math.max(0.6, pct(r.t1) - pct(r.t0))}%` }}
              title={`졸았던 구간 ${formatTimecode(r.t0)} ~ ${formatTimecode(r.t1)}`}
            />
          ))}
        </div>
        <input
          className="player__range"
          type="range"
          min={0}
          max={durationMs}
          step={100}
          value={Math.min(positionMs, durationMs)}
          onChange={(e) => seekTo(Number(e.currentTarget.value) / 1000, playing)}
          aria-label="재생 위치"
          aria-valuetext={`${formatTimecode(positionMs)} / ${formatTimecode(clip.duration_ms)}`}
          style={{ ['--fill' as string]: `${Math.min(100, (positionMs / durationMs) * 100)}%` }}
        />
      </div>
      <div className="player__legend">
        {dozed.length > 0 && <span className="legend legend--detected">졸았던 구간 {dozed.length}곳</span>}
        {clip.gaps.length > 0 && <span className="legend legend--gap">음성 누락 {clip.gaps.length}곳</span>}
      </div>
      {failed === 'load' && (
        <p className="player__error" role="alert">
          원음을 불러올 수 없습니다. 파일이 삭제 예약되었거나 없을 수 있습니다.
        </p>
      )}
      {failed === 'play' && (
        <p className="player__error" role="alert">
          재생을 시작하지 못했습니다. 재생 버튼을 다시 눌러 보세요.
        </p>
      )}
    </div>
  );
}
