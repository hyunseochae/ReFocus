/**
 * Detection check window (감지 확인 창) — a separate, ordinary window next to the main one.
 *
 * It shows what the detector sees — the camera image with the landmark points over it, and
 * the numbers — so the user can tell whether their face is read correctly. The image reaches
 * this window only while it is open and is never stored (DEC-008).
 *
 * It gets the same restricted bridge as every other window, with role 'check'. Closing it
 * really closes it — unlike the main window it does not hide to the tray — and the main
 * process then stops the stream, which also releases the camera of a dry run.
 */
import { BrowserWindow, type NativeImage, type WebPreferences } from 'electron';

export interface CheckWindowDeps {
  webPreferences: () => WebPreferences;
  /** Same navigation / popup lock-down as the other windows. */
  harden: (win: BrowserWindow) => void;
  indexFile: () => string;
  icon: () => NativeImage;
  /** The page has loaded: send it the current snapshot and backend state. */
  onLoaded: (win: BrowserWindow) => void;
  /** The window is gone: stop the stream. */
  onClosed: () => void;
}

export interface CheckWindow {
  show(): void;
  /** The live window, or null. */
  get(): BrowserWindow | null;
  /** Keep the window above other apps (handy while a session runs behind an editor). */
  pin(on: boolean): void;
}

export function createCheckWindow(deps: CheckWindowDeps): CheckWindow {
  let win: BrowserWindow | null = null;

  const alive = (): BrowserWindow | null => (win && !win.isDestroyed() ? win : null);

  function create(): BrowserWindow {
    const created = new BrowserWindow({
      width: 480,
      height: 860,
      minWidth: 420,
      minHeight: 560,
      show: false,
      backgroundColor: '#F8F9FC',
      title: 'ReFocus 감지 확인',
      icon: deps.icon(),
      webPreferences: deps.webPreferences(),
    });
    win = created;
    deps.harden(created);
    void created.loadFile(deps.indexFile(), { hash: '/check' });
    created.once('ready-to-show', () => {
      if (!created.isDestroyed()) created.show();
    });
    created.webContents.on('did-finish-load', () => {
      if (!created.isDestroyed()) deps.onLoaded(created);
    });
    // A crashed page would leave a dry run's camera on with nothing to look at: close instead.
    created.webContents.on('render-process-gone', () => {
      if (!created.isDestroyed()) created.destroy();
    });
    created.on('closed', () => {
      if (win === created) win = null;
      deps.onClosed();
    });
    return created;
  }

  return {
    show() {
      const target = alive() ?? create();
      if (target.isMinimized()) target.restore();
      if (target.isVisible()) target.focus();
    },
    get: alive,
    pin(on: boolean) {
      alive()?.setAlwaysOnTop(on, 'floating');
    },
  };
}
