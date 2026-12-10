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

/** Colours that stay readable on a light placeholder and on top of the camera image. */
function palette(valid: boolean, overImage: boolean): { dot: string; eye: string; outline: string | null } {
  if (overImage) {
    return valid
      ? { dot: 'rgba(255, 255, 255, 0.9)', eye: '#B9AEFF', outline: 'rgba(27, 28, 43, 0.55)' }
      : { dot: 'rgba(225, 227, 236, 0.75)', eye: '#D5D8E5', outline: 'rgba(27, 28, 43, 0.55)' };
  }
  return valid ? { dot: 'rgba(108, 93, 211, 0.55)', eye: '#584AC5', outline: null } : { dot: 'rgba(138, 141, 160, 0.55)', eye: '#6E7186', outline: null };
}

function draw(canvas: HTMLCanvasElement, frame: PreviewFrame | null, overImage: boolean): void {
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
  const colours = palette(frame.valid, overImage);

  const dot = (x: number, y: number, r: number, fill: string) => {
    if (colours.outline) {
      ctx.fillStyle = colours.outline;
      ctx.beginPath();
      ctx.arc(x, y, r + 1, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  };

  for (let i = 0; i < count; i += 1) {
    if (eyeSet.has(i)) continue;
    dot(frame.points[2 * i]! * w, frame.points[2 * i + 1]! * h, 1.6, colours.dot);
  }

  for (const group of eyeGroups) {
    if (group.length === 0) continue;
    const trace = () => {
      ctx.beginPath();
      group.forEach((idx, n) => {
        const x = frame.points[2 * idx]! * w;
        const y = frame.points[2 * idx + 1]! * h;
        if (n === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.closePath();
    };
    if (colours.outline) {
      ctx.strokeStyle = colours.outline;
      ctx.lineWidth = 3.5;
      trace();
      ctx.stroke();
    }
    ctx.strokeStyle = colours.eye;
    ctx.lineWidth = overImage ? 2 : 1.5;
    trace();
    ctx.stroke();
    for (const idx of group) dot(frame.points[2 * idx]! * w, frame.points[2 * idx + 1]! * h, 2.1, colours.eye);
  }
}

/**
 * Live camera preview with the landmark points drawn over it (S03, detection check window).
 *
 * The image is a small mirrored copy of the frame, sent only while one of those screens is
 * open (DEC-008). It is shown and replaced by the next frame: this component keeps no copy,
 * and when frames stop it is removed rather than left on screen. Without an image (e.g. the
 * dev build's simulated camera can be told not to send one) only the points are drawn.
 *
 * Frames are painted straight to the DOM; React state is touched only when the validity
 * summary changes, via `onStatus`.
 */
export function LandmarkCanvas({ onStatus }: { onStatus?: (frame: PreviewFrame | null) => void }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const imageRef = useRef<HTMLImageElement>(null);
  const lastKey = useRef<string>('');
  const onStatusRef = useRef(onStatus);
  onStatusRef.current = onStatus;

  useEffect(() => {
    const canvas = canvasRef.current;
    const image = imageRef.current;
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

    const show = (frame: PreviewFrame | null) => {
      const url = frame?.image ?? null;
      if (image) {
        if (url) {
          image.src = url;
          image.hidden = false;
        } else {
          image.hidden = true;
          image.removeAttribute('src');
        }
      }
      draw(canvas, frame, url !== null);
    };

    const off = getBridge().on('preview', (frame) => {
      latest = frame;
      show(frame);
      report(frame);
      window.clearTimeout(staleTimer);
      // No frame for 1.5 s → the preview is stale; clear it rather than show an old face.
      staleTimer = window.setTimeout(() => {
        latest = null;
        show(null);
        report(null);
      }, 1500);
    });

    const onResize = () => draw(canvas, latest, !!latest?.image);
    window.addEventListener('resize', onResize);
    return () => {
      off();
      window.clearTimeout(staleTimer);
      window.removeEventListener('resize', onResize);
      show(null);
    };
  }, []);

  return (
    <>
      <img ref={imageRef} className="landmark-image" alt="" hidden draggable={false} />
      <canvas ref={canvasRef} className="landmark-canvas" aria-label="카메라 미리보기와 얼굴 특징점" role="img" />
    </>
  );
}
