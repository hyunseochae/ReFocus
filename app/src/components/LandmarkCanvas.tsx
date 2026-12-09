import { useEffect, useRef } from 'react';
import type { PreviewFrame } from '../shared/contract';
import { getBridge } from '../lib/bridge';

/**
 * Converts the contract's eye ranges into point indices.
 * Assumption: each `[start, end]` pair is a half-open range of POINT indices
 * (point i = points[2i], points[2i + 1]).
 */
export function eyePointIndices(eyes: PreviewFrame['eyes'], pointCount: number): number[][] {
  return eyes.map(([start, end]) => {
    const out: number[] = [];
    for (let i = Math.max(0, start); i < Math.min(pointCount, end); i += 1) out.push(i);
    return out;
  });
}

function draw(canvas: HTMLCanvasElement, frame: PreviewFrame | null): void {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth;
  const h = canvas.clientHeight;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  if (!frame || frame.points.length < 2) return;

  const count = Math.floor(frame.points.length / 2);
  const eyeGroups = eyePointIndices(frame.eyes, count);
  const eyeSet = new Set(eyeGroups.flat());
  const base = frame.valid ? 'rgba(108, 93, 211, 0.55)' : 'rgba(138, 141, 160, 0.55)';
  const accent = frame.valid ? '#584AC5' : '#6E7186';

  ctx.fillStyle = base;
  for (let i = 0; i < count; i += 1) {
    if (eyeSet.has(i)) continue;
    const x = frame.points[2 * i]! * w;
    const y = frame.points[2 * i + 1]! * h;
    ctx.beginPath();
    ctx.arc(x, y, 1.6, 0, Math.PI * 2);
    ctx.fill();
  }

  ctx.strokeStyle = accent;
  ctx.fillStyle = accent;
  ctx.lineWidth = 1.5;
  for (const group of eyeGroups) {
    if (group.length === 0) continue;
    ctx.beginPath();
    group.forEach((idx, n) => {
      const x = frame.points[2 * idx]! * w;
      const y = frame.points[2 * idx + 1]! * h;
      if (n === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.closePath();
    ctx.stroke();
    for (const idx of group) {
      ctx.beginPath();
      ctx.arc(frame.points[2 * idx]! * w, frame.points[2 * idx + 1]! * h, 2.1, 0, Math.PI * 2);
      ctx.fill();
    }
  }
}

/**
 * Live landmark preview (S03). Only feature points arrive from the backend — there is no image.
 * Frames are painted straight to the canvas; React state is touched only when the validity
 * summary changes, via `onStatus`.
 */
export function LandmarkCanvas({ onStatus }: { onStatus?: (frame: PreviewFrame | null) => void }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const lastKey = useRef<string>('');
  const onStatusRef = useRef(onStatus);
  onStatusRef.current = onStatus;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let latest: PreviewFrame | null = null;
    let staleTimer = 0;

    const report = (frame: PreviewFrame | null) => {
      const key = frame ? `${frame.valid}:${frame.reason ?? ''}` : 'none';
      if (key !== lastKey.current) {
        lastKey.current = key;
        onStatusRef.current?.(frame);
      }
    };

    const off = getBridge().on('preview', (frame) => {
      latest = frame;
      draw(canvas, frame);
      report(frame);
      window.clearTimeout(staleTimer);
      // No frame for 1.5 s → the preview is stale; clear it rather than show an old face.
      staleTimer = window.setTimeout(() => {
        latest = null;
        draw(canvas, null);
        report(null);
      }, 1500);
    });

    const onResize = () => draw(canvas, latest);
    window.addEventListener('resize', onResize);
    return () => {
      off();
      window.clearTimeout(staleTimer);
      window.removeEventListener('resize', onResize);
    };
  }, []);

  return <canvas ref={canvasRef} className="landmark-canvas" aria-label="얼굴 특징점 미리보기 (이미지가 아닌 점만 표시)" role="img" />;
}
