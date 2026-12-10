import { useEffect, useRef, type RefObject } from 'react';
import type { CheckFrame } from '../shared/contract';
import { HISTORY_MS, type Sample, type SampleState } from './view';

const BAND: Record<SampleState, string | null> = {
  open: null,
  closed: 'rgba(245, 158, 11, 0.30)',
  hold: 'rgba(108, 93, 211, 0.14)',
  lost: 'rgba(138, 141, 160, 0.22)',
};

const R_MAX = 1.3;
const DOWN_MIN = -15;
const DOWN_MAX = 30;

function draw(canvas: HTMLCanvasElement, history: Sample[], marks: number[], limits: CheckFrame['limits'] | null): void {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (w === 0 || h === 0) return;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const now = performance.now();
  const gap = 8;
  const laneH = (h - gap) / 2;
  const x = (t: number) => w - ((now - t) / HISTORY_MS) * w;
  const yR = (r: number) => laneH - (Math.min(R_MAX, Math.max(0, r)) / R_MAX) * laneH;
  const yDown = (d: number) => {
    const clamped = Math.min(DOWN_MAX, Math.max(DOWN_MIN, d));
    return laneH + gap + laneH - ((clamped - DOWN_MIN) / (DOWN_MAX - DOWN_MIN)) * laneH;
  };

  // State bands: where the detector counted a closure, held judgement, or lost the face.
  for (let i = 0; i < history.length; i += 1) {
    const s = history[i]!;
    const colour = BAND[s.state];
    if (!colour) continue;
    const next = history[i + 1];
    const x0 = x(s.t);
    const x1 = next ? x(next.t) : Math.min(w, x0 + 4);
    ctx.fillStyle = colour;
    ctx.fillRect(x0, 0, Math.max(1, x1 - x0), h);
  }

  // Lane separators.
  ctx.fillStyle = '#F8F9FC';
  ctx.fillRect(0, laneH, w, gap);

  // Thresholds.
  ctx.setLineDash([4, 4]);
  ctx.lineWidth = 1;
  if (limits) {
    ctx.strokeStyle = '#F59E0B';
    ctx.beginPath();
    ctx.moveTo(0, yR(limits.close_r));
    ctx.lineTo(w, yR(limits.close_r));
    ctx.stroke();
    ctx.strokeStyle = '#22C55E';
    ctx.beginPath();
    ctx.moveTo(0, yR(limits.open_r));
    ctx.lineTo(w, yR(limits.open_r));
    ctx.stroke();
    ctx.strokeStyle = '#6C5DD3';
    ctx.beginPath();
    ctx.moveTo(0, yDown(limits.head_low_deg));
    ctx.lineTo(w, yDown(limits.head_low_deg));
    ctx.stroke();
  }
  ctx.strokeStyle = '#D5D8E5';
  ctx.beginPath();
  ctx.moveTo(0, yDown(0));
  ctx.lineTo(w, yDown(0));
  ctx.stroke();
  ctx.setLineDash([]);

  // Series. A gap in the data (no value, or more than 400 ms apart) breaks the line.
  const line = (pick: (s: Sample) => number | null, y: (v: number) => number, colour: string) => {
    ctx.strokeStyle = colour;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    let pen = false;
    let last = 0;
    for (const s of history) {
      const v = pick(s);
      if (v === null || (pen && s.t - last > 400)) {
        pen = false;
        if (v === null) continue;
      }
      if (pen) ctx.lineTo(x(s.t), y(v));
      else ctx.moveTo(x(s.t), y(v));
      pen = true;
      last = s.t;
    }
    ctx.stroke();
  };
  line((s) => s.r, yR, '#584AC5');
  line((s) => s.down, yDown, '#4A4D62');

  // Confirmations.
  ctx.strokeStyle = '#EF4444';
  ctx.lineWidth = 2;
  for (const t of marks) {
    if (now - t > HISTORY_MS) continue;
    ctx.beginPath();
    ctx.moveTo(x(t), 0);
    ctx.lineTo(x(t), h);
    ctx.stroke();
  }
}

/**
 * The last 60 seconds: eye-openness ratio on top, head lowering below. Bands show where a
 * closure was counted, where judgement was held and where the face was lost; red lines are
 * confirmations. Drawn straight to the canvas from refs — no React state per frame.
 */
export function CheckChart({
  history,
  marks,
  limits,
  active,
}: {
  history: RefObject<Sample[]>;
  marks: RefObject<number[]>;
  limits: CheckFrame['limits'] | null;
  active: boolean;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const limitsRef = useRef(limits);
  limitsRef.current = limits;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const paint = () => draw(canvas, history.current ?? [], marks.current ?? [], limitsRef.current);
    paint();
    if (!active) return;
    const id = window.setInterval(paint, 100);
    window.addEventListener('resize', paint);
    return () => {
      window.clearInterval(id);
      window.removeEventListener('resize', paint);
    };
  }, [active, history, marks]);

  return (
    <canvas
      ref={canvasRef}
      className="check-chart__canvas"
      role="img"
      aria-label="최근 60초의 눈 뜸 비율과 고개 숙임 추이. 색 띠는 눈 감김을 센 구간, 판정을 보류한 구간, 얼굴을 놓친 구간입니다."
    />
  );
}
