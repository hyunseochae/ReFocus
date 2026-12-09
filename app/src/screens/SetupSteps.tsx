import { Icon } from '../components/Icons';

const STEPS = ['시작', '기기 연결', '개인 보정'] as const;

/** First-run wizard progress (S01 → S02 → S03). `current` is the zero-based step index. */
export function SetupSteps({ current }: { current: 0 | 1 | 2 }) {
  return (
    <ol className="steps" aria-label="처음 설정 단계">
      {STEPS.map((label, i) => {
        const state = i < current ? 'done' : i === current ? 'current' : 'todo';
        return (
          <li key={label} className={`steps__item steps__item--${state}`} aria-current={state === 'current' ? 'step' : undefined}>
            <span className="steps__mark" aria-hidden="true">
              {state === 'done' ? <Icon name="check" size={14} /> : i + 1}
            </span>
            <span>{label}</span>
            {state === 'done' && <span className="sr-only">(완료)</span>}
          </li>
        );
      })}
    </ol>
  );
}
