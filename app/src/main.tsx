import { createRoot } from 'react-dom/client';
import { App } from './App';
import { CheckApp } from './check/CheckApp';
import { getBridge, hasBridge } from './lib/bridge';
import { StoreProvider } from './lib/hooks';
import { createSnapshotStore } from './lib/store';
import { OverlayApp } from './screens/Overlay';
import './styles/tokens.css';
import './styles/base.css';
import './styles/components.css';
import './styles/screens.css';

async function boot(): Promise<void> {
  // Browser preview only (vite dev server without Electron). The dynamic import sits behind
  // `import.meta.env.DEV`, so the production bundle contains no mock code.
  if (import.meta.env.DEV && !hasBridge()) {
    const { installMockBridge } = await import('./mock/install');
    installMockBridge();
  }

  const container = document.getElementById('root');
  if (!container) return;
  const root = createRoot(container);

  if (!hasBridge()) {
    root.render(
      <div className="splash">
        <p role="alert">ReFocus 브리지를 찾을 수 없습니다. 앱을 다시 시작하세요.</p>
      </div>,
    );
    return;
  }

  const bridge = getBridge();
  const store = createSnapshotStore(bridge);
  // StrictMode is intentionally not used: its double-invoked effects would open and close
  // the camera twice on the calibration screen.
  root.render(<StoreProvider store={store}>{bridge.role === 'overlay' ? <OverlayApp /> : bridge.role === 'check' ? <CheckApp /> : <App />}</StoreProvider>);
}

void boot();
