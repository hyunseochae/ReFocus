import type { ReactNode } from 'react';
import type { Tone } from '../lib/copy';

const TONE_COLOR: Record<Tone, string> = {
  primary: '#6C5DD3',
  success: '#22C55E',
  warning: '#F59E0B',
  error: '#EF4444',
  neutral: '#B9BCCB',
};

/**
 * The purple ring motif. With `progress === null` it is a full static ring whose colour
 * mirrors a state (always paired with text by the caller). A numeric progress is only used
 * for quantities that are really known, such as the 20-second calibration clock.
 */
export function Ring({
  size = 240,
  stroke = 14,
  tone = 'primary',
  progress = null,
  children,
  label,
}: {
  size?: number;
  stroke?: number;
  tone?: Tone;
  progress?: number | null;
  children?: ReactNode;
  label?: string;
}) {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const ratio = progress === null ? 1 : Math.min(1, Math.max(0, progress));
  const color = TONE_COLOR[tone];
  return (
    <div className="ring" style={{ width: size, height: size }} role={label ? 'img' : undefined} aria-label={label}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true" focusable="false">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="#ECEAFA" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={`${c * ratio} ${c}`}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
        <circle cx={size / 2} cy={size / 2} r={r - stroke * 1.35} fill="none" stroke={color} strokeOpacity={0.16} strokeWidth={1.5} />
      </svg>
      {children && <div className="ring__center">{children}</div>}
    </div>
  );
}
