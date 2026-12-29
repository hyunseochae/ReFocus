import { useId } from 'react';
import type { ReactNode } from 'react';
import type { LcdDesign } from '../shared/contract';

/**
 * The eye designs of the expression LCD (DEC-050), each with a small drawing of what the
 * board shows. The drawings are made here by hand to match `firmware/src/main.cpp`; they are
 * not read from the board, and the board is the one that decides what is really drawn.
 */
export const EYE_DESIGNS: readonly { value: LcdDesign; label: string; hint: string }[] = [
  { value: 'round', label: '둥근 눈', hint: '하늘색 · 기본' },
  { value: 'pupil', label: '눈동자', hint: '흰 눈에 눈동자' },
  { value: 'pixel', label: '픽셀', hint: '초록색 블록' },
  { value: 'cat', label: '고양이', hint: '노란 눈에 세로 동공' },
  { value: 'ring', label: '링', hint: '보라색 고리' },
];

/** One eye, drawn around (0, 0). `side` is -1 for the left eye on the screen, 1 for the right. */
function eye(design: LcdDesign, side: -1 | 1): ReactNode {
  switch (design) {
    case 'pupil':
      return (
        <>
          <ellipse rx={46} ry={52} fill="#ffffff" />
          <circle r={21} fill="#0065ce" />
          <circle r={11} fill="#000000" />
          <circle cx={-7} cy={-8} r={5} fill="#ffffff" />
        </>
      );
    case 'pixel':
      return (
        <>
          <path d="M-30 -48H30V-36H42V36H30V48H-30V36H-42V-36H-30Z" fill="#52ff42" />
          <rect x={-30} y={-36} width={24} height={24} fill="#ffffff" />
        </>
      );
    case 'cat':
      return (
        <>
          <ellipse rx={48} ry={40} fill="#ffb200" />
          <path d={`M${side * 62} -9L${side * 32} -25L${side * 32} 25Z`} fill="#ffb200" />
          <path d={`M${-side * 58} 4L${-side * 32} -25L${-side * 32} 25Z`} fill="#ffb200" />
          <ellipse rx={8} ry={35} fill="#000000" />
        </>
      );
    case 'ring':
      return (
        <>
          <ellipse rx={44} ry={52} fill="#a551ff" />
          <ellipse rx={31} ry={39} fill="#000000" />
          <circle r={8} fill="#a551ff" />
        </>
      );
    default:
      return <rect x={-42} y={-52} width={84} height={104} rx={26} fill="#00ffff" />;
  }
}

/**
 * The board's screen with the calm face of one design. With `connector`, the board's USB
 * connector is drawn on that side too: the eyes always read upright, and the orientation
 * setting only says on which side the connector is.
 */
export function EyePreview({ design, connector, className }: { design: LcdDesign; connector?: 'left' | 'right'; className?: string }) {
  // The board's own canvas: 320 x 172, the two eye centres 130 apart.
  return (
    <svg className={className} viewBox={connector ? '-30 -8 380 188' : '0 0 320 172'} aria-hidden="true" focusable="false">
      {connector && (
        <>
          <rect x={-8} y={-8} width={336} height={188} rx={52} fill="#2a2c3a" />
          <rect x={connector === 'left' ? -30 : 328} y={62} width={22} height={48} rx={6} fill="#9a9db0" />
        </>
      )}
      <rect width={320} height={172} rx={46} fill="#000000" />
      <g transform="translate(95 86)">{eye(design, -1)}</g>
      <g transform="translate(225 86)">{eye(design, 1)}</g>
    </svg>
  );
}

export function EyeDesignPicker({ value, onChange, disabled = false }: { value: LcdDesign; onChange: (value: LcdDesign) => void; disabled?: boolean }) {
  const name = useId();
  return (
    <fieldset className="eye-picker" disabled={disabled}>
      <legend className="segmented__legend">눈 디자인</legend>
      <div className="eye-picker__options">
        {EYE_DESIGNS.map((d) => (
          <label key={d.value} className={`eye-picker__option${value === d.value ? ' is-selected' : ''}`}>
            <input type="radio" name={name} checked={value === d.value} onChange={() => onChange(d.value)} />
            <EyePreview design={d.value} className="eye-picker__preview" />
            <span className="eye-picker__label">{d.label}</span>
            <span className="eye-picker__hint">{d.hint}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
