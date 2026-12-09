import { useEffect, useRef } from 'react';
import type { Snapshot } from '../shared/contract';
import { Ring } from '../components/Ring';
import { KeyHint } from '../components/ui';
import { newCommandId } from '../lib/bridge';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi, useStoreState } from '../lib/hooks';

type AckReason = 'awake' | 'false_alarm' | 'stop';

/**
 * The alert takes keyboard focus while the user may be typing in another app. A key that was
 * already on its way (Enter, Space, F, Esc) must not answer the alert, so keyboard choices
 * are ignored for a moment after it appears. Mouse clicks are never delayed.
 */
export const KEY_GUARD = { ms: 800 };

/**
 * S09 — full-screen PC alert, shown in its own always-on-top window by the main process.
 * Deliberately static: no blinking, no animation, no sound, no lecture name (FR-19).
 */
export function Overlay({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const ack = useAction();
  const primaryRef = useRef<HTMLButtonElement>(null);
  const event = snapshot.event;
  const recordingPermitted = snapshot.session?.recording === 'permitted';
  const eid = event?.eid ?? null;

  const send = (reason: AckReason) => {
    if (!eid) return;
    // Fresh id per user action; re-entrant presses are dropped while one is in flight.
    const command_id = newCommandId();
    void ack.run(() => api.call('event.ack', { eid, reason, command_id }));
  };
  const sendRef = useRef(send);
  sendRef.current = send;

  const shownAt = useRef(0);
  useEffect(() => {
    shownAt.current = performance.now();
    primaryRef.current?.focus();
  }, [eid]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.ctrlKey || e.altKey || e.metaKey) return;
      const choice = e.key === 'Enter' || e.key === ' ' || e.code === 'Space' || e.code === 'KeyF' || e.key === 'f' || e.key === 'F' || e.key === 'Escape';
      if (choice && (e.repeat || performance.now() - shownAt.current < KEY_GUARD.ms)) {
        // Held keys and keys pressed before the alert could be read: swallowed, including
        // the default activation of the focused button.
        e.preventDefault();
        return;
      }
      if (e.repeat) return;
      const onButton = e.target instanceof HTMLButtonElement;
      if (e.key === 'Enter' || e.key === ' ' || e.code === 'Space') {
        // A focused button handles Enter/Space itself — do not also fire the global shortcut.
        if (onButton) return;
        e.preventDefault();
        sendRef.current('awake');
      } else if (e.code === 'KeyF' || e.key === 'f' || e.key === 'F') {
        e.preventDefault();
        sendRef.current('false_alarm');
      } else if (e.key === 'Escape') {
        e.preventDefault();
        sendRef.current('stop');
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  if (!event) return null;

  return (
    <div className="overlay" role="alertdialog" aria-modal="true" aria-labelledby="overlay-title" aria-describedby="overlay-desc">
      <div className="overlay__panel">
        <Ring size={112} stroke={10} tone="warning" />
        <h1 id="overlay-title" className="overlay__title">
          수업으로 돌아올 시간이에요
        </h1>
        <p id="overlay-desc" className="overlay__desc">
          졸음 징후가 이어져 화면으로 알려 드립니다.
          <br />
          {recordingPermitted ? '확인하면 허가된 구간의 복구를 시작합니다.' : '감지 전용 세션이라 복구 노트는 만들지 않습니다.'}
        </p>

        <div className="overlay__actions">
          <button ref={primaryRef} type="button" className="overlay__btn overlay__btn--primary" onClick={() => send('awake')} disabled={ack.pending}>
            <span className="overlay__btn-label">깨어 있어요</span>
            <span className="overlay__btn-hint">경고를 닫고 수업으로 돌아갑니다</span>
            <span className="overlay__keys">
              <KeyHint>Enter</KeyHint>
              <KeyHint>Space</KeyHint>
            </span>
          </button>
          <button type="button" className="overlay__btn" onClick={() => send('false_alarm')} disabled={ack.pending}>
            <span className="overlay__btn-label">오탐이에요</span>
            <span className="overlay__btn-hint">졸지 않았어요 — 이 이벤트 자료를 폐기합니다</span>
            <span className="overlay__keys">
              <KeyHint>F</KeyHint>
            </span>
          </button>
          <button type="button" className="overlay__btn" onClick={() => send('stop')} disabled={ack.pending}>
            <span className="overlay__btn-label">중단하기</span>
            <span className="overlay__btn-hint">경고를 닫고 세션을 일시정지합니다</span>
            <span className="overlay__keys">
              <KeyHint>Esc</KeyHint>
            </span>
          </button>
        </div>

        {ack.error && (
          <p className="overlay__error" role="alert">
            {bridgeErrorCopy(ack.error)} 다시 눌러 주세요.
          </p>
        )}
        <p className="overlay__foot">감지 후 60초까지 반응이 없으면 경고를 닫고 세션을 일시정지합니다. 휴대폰 알림을 닫는 것만으로는 확인되지 않습니다.</p>
      </div>
    </div>
  );
}

/** Root of the overlay window: renders the alert only while `event.pc_alert` is true. */
export function OverlayApp() {
  const { snapshot } = useStoreState();
  const visible = snapshot?.event?.pc_alert === true;

  useEffect(() => {
    document.documentElement.classList.add('overlay-root');
    return () => document.documentElement.classList.remove('overlay-root');
  }, []);

  if (!snapshot || !visible) return null;
  return <Overlay snapshot={snapshot} />;
}
