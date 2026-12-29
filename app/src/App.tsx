import { useEffect, useRef } from 'react';
import type { Snapshot } from './shared/contract';
import { Logo } from './components/Icons';
import { Sidebar } from './components/Sidebar';
import { Button, InlineAlert, RouteLink } from './components/ui';
import { getBridge } from './lib/bridge';
import { bridgeErrorCopy } from './lib/copy';
import { useApi, useStoreState } from './lib/hooks';
import { navigate, useRoute, type Route } from './lib/router';
import { Calibration } from './screens/Calibration';
import { Dashboard } from './screens/Dashboard';
import { DeviceSetup } from './screens/DeviceSetup';
import { Errors } from './screens/Errors';
import { History } from './screens/History';
import { NoteDetail } from './screens/NoteDetail';
import { NotesList } from './screens/NotesList';
import { Onboarding } from './screens/Onboarding';
import { Pet } from './screens/Pet';
import { Recovery } from './screens/Recovery';
import { Settings } from './screens/Settings';

const WIZARD_ROUTES = new Set<Route['name']>(['welcome', 'setup', 'calibration']);

function Screen({ route, snapshot, wizard }: { route: Route; snapshot: Snapshot; wizard: boolean }) {
  switch (route.name) {
    case 'welcome':
      return <Onboarding />;
    case 'setup':
      return <DeviceSetup snapshot={snapshot} wizard={wizard} />;
    case 'calibration':
      return <Calibration snapshot={snapshot} wizard={wizard} />;
    case 'recovery':
      return <Recovery snapshot={snapshot} />;
    case 'notes':
      return <NotesList snapshot={snapshot} />;
    case 'note':
      return <NoteDetail sid={route.param ?? ''} snapshot={snapshot} />;
    case 'history':
      return <History sid={route.param} snapshot={snapshot} />;
    case 'pet':
      return <Pet />;
    case 'settings':
      return <Settings snapshot={snapshot} />;
    case 'errors':
      return <Errors snapshot={snapshot} />;
    case 'dashboard':
    case 'overlay':
    case 'not_found':
    default:
      return <Dashboard snapshot={snapshot} />;
  }
}

/** Main window: first-run wizard (S01–S03) or the app shell with the fixed sidebar. */
export function App() {
  const { snapshot, backendAlive, loadError } = useStoreState();
  const api = useApi();
  const route = useRoute();
  const mainRef = useRef<HTMLElement>(null);
  const onboarded = snapshot?.setup.onboarded ?? null;

  // Tray "열기", note badge clicks etc. arrive as navigate events from the main process.
  useEffect(() => getBridge().on('navigate', ({ route: target }) => navigate(target)), []);

  // First run starts at S01; a finished setup never shows the welcome screen again.
  useEffect(() => {
    if (onboarded === false && !WIZARD_ROUTES.has(route.name)) navigate('/welcome', { replace: true });
    if (onboarded === true && route.name === 'welcome') navigate('/', { replace: true });
    if (route.name === 'not_found') navigate('/', { replace: true });
  }, [onboarded, route.name]);

  useEffect(() => {
    const el = mainRef.current;
    if (!el) return;
    el.scrollTop = 0;
    el.focus({ preventScroll: true });
  }, [route.path]);

  if (!snapshot) {
    return (
      <div className="splash">
        <Logo size={44} />
        {loadError ? (
          <>
            <p role="alert">{backendAlive ? bridgeErrorCopy(loadError) : '백엔드가 응답하지 않습니다. 수집 상태를 확인할 수 없습니다.'}</p>
            <Button icon="refresh" onClick={() => void api.refresh()}>
              다시 시도
            </Button>
          </>
        ) : (
          <p role="status">ReFocus를 준비하는 중…</p>
        )}
      </div>
    );
  }

  const wizard = !snapshot.setup.onboarded;
  const backendBanner = !backendAlive && (
    <div className="banner">
      <InlineAlert
        tone="error"
        role="alert"
        title="백엔드가 응답하지 않습니다"
        action={route.name === 'errors' ? undefined : <RouteLink to="/errors">복구 방법 보기</RouteLink>}
      >
        수집 상태를 확인할 수 없습니다. 감지와 녹음이 진행 중이라고 가정하지 마세요.
      </InlineAlert>
    </div>
  );

  if (wizard) {
    return (
      <main className="wizard" ref={mainRef} tabIndex={-1}>
        {backendBanner}
        <Screen route={route} snapshot={snapshot} wizard />
      </main>
    );
  }

  return (
    <div className="shell">
      <a className="skip-link" href="#main" onClick={(e) => (e.preventDefault(), mainRef.current?.focus())}>
        본문으로 건너뛰기
      </a>
      <Sidebar snapshot={snapshot} route={route} backendAlive={backendAlive} />
      <main id="main" className="main" ref={mainRef} tabIndex={-1}>
        {backendBanner}
        <Screen route={route} snapshot={snapshot} wizard={false} />
      </main>
    </div>
  );
}
