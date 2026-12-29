/**
 * ReFocus — Electron main process (Shell / Process Manager, SPEC 9.2).
 *
 * - Single instance. Owns the Python backend child process and its lifetime.
 * - Closing or minimising the window only hides it: capture keeps running in the backend,
 *   and the tray shows the ACTUAL camera / microphone state (FR-05, FR-06).
 * - Only this process knows the backend port and the per-launch secret. The renderer gets
 *   a closed command set through the preload bridge and nothing else.
 * - Sleep pauses the session; waking up never resumes it (FR-07).
 */
import { app, BrowserWindow, ipcMain, Menu, nativeImage, net, powerMonitor, powerSaveBlocker, protocol, screen, session, Tray } from 'electron';
import { spawn, spawnSync, type ChildProcess } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import WebSocket from 'ws';
import type { Settings, Snapshot } from '../src/shared/contract';
import { createCheckWindow } from './check/window';
import { BridgeFailure, isCommand, LOCAL_COMMANDS, toApiCall, trayModel, type TrayState } from './routes';

const AUTH_HEADER = 'x-refocus-token';
const MEDIA_SCHEME = 'refocus-media';
const HEARTBEAT_MS = 2000;
const MISSED_BEATS = 3;

// A packaged app is always a release build: simulation cannot be switched on in the field (T-36).
const BUILD: 'dev' | 'release' = !app.isPackaged && process.env.REFOCUS_BUILD === 'dev' ? 'dev' : 'release';
const APP_ROOT = path.resolve(__dirname, '..');
// Installed app: the backend, its own Python and the models sit next to app.asar (DEC-045).
const BACKEND_DIR = app.isPackaged ? path.join(process.resourcesPath, 'backend') : path.resolve(APP_ROOT, '..', 'backend');

// Simulated runs live in their own profile and database, apart from real records (FR-36).
if (process.env.REFOCUS_USER_DATA) app.setPath('userData', path.resolve(process.env.REFOCUS_USER_DATA));
else if (BUILD === 'dev') app.setPath('userData', path.join(app.getPath('appData'), 'ReFocus-dev'));
else app.setPath('userData', path.join(app.getPath('appData'), 'ReFocus'));

protocol.registerSchemesAsPrivileged([{ scheme: MEDIA_SCHEME, privileges: { stream: true, supportFetchAPI: true } }]);

let mainWindow: BrowserWindow | null = null;
let overlayWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let backend: ChildProcess | null = null;
let port = 0;
let token = '';
let socket: WebSocket | null = null;
let snapshot: Snapshot | null = null;
let backendAlive = false;
let lastBeat = 0;
let missed = 0;
let quitting = false;
let restarts = 0;
let sleepBlocker: number | null = null;
let preventSleep = false;
let lastTrayKey = '';

// ---------------------------------------------------------------------------- icons
const COLORS: Record<TrayState, [number, number, number]> = {
  idle: [0x9c, 0xa3, 0xaf],
  monitoring: [0x6c, 0x5d, 0xd3],
  alerting: [0xf5, 0x9e, 0x0b],
  paused: [0xf5, 0x9e, 0x0b],
  error: [0xef, 0x44, 0x44],
};

/** The purple-ring mark, drawn at run time so no binary asset is needed. */
function ringIcon(size: number, [r, g, b]: [number, number, number], filled = false) {
  const buf = Buffer.alloc(size * size * 4);
  const c = (size - 1) / 2;
  const outer = size * 0.46;
  const inner = size * 0.27;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const d = Math.hypot(x - c, y - c);
      let a = Math.min(1, Math.max(0, outer - d + 0.5)) * Math.min(1, Math.max(0, d - inner + 0.5));
      if (filled) a = Math.max(a, Math.min(1, Math.max(0, size * 0.13 - d + 0.5)));
      const i = (y * size + x) * 4;
      buf[i] = Math.round(b * a); // BGRA, premultiplied
      buf[i + 1] = Math.round(g * a);
      buf[i + 2] = Math.round(r * a);
      buf[i + 3] = Math.round(255 * a);
    }
  }
  return nativeImage.createFromBitmap(buf, { width: size, height: size });
}

// ---------------------------------------------------------------------------- backend process
function pythonPath(): string {
  // The installed app runs only the interpreter it was shipped with, never one found on the PC.
  if (app.isPackaged) return path.join(process.resourcesPath, 'python', 'python.exe');
  const venv = path.join(BACKEND_DIR, '.venv', 'Scripts', 'python.exe');
  return fs.existsSync(venv) ? venv : 'python';
}

function startBackend(): Promise<void> {
  return new Promise((resolve, reject) => {
    token = randomBytes(32).toString('hex'); // new secret on every launch
    const dataDir = path.join(app.getPath('userData'), 'data');
    const env: NodeJS.ProcessEnv = {
      ...process.env,
      REFOCUS_TOKEN: token,
      REFOCUS_DATA_DIR: dataDir,
      REFOCUS_BUILD: BUILD,
      // The backend exits by itself if this process disappears (no orphan holding a device).
      REFOCUS_PARENT_PID: String(process.pid),
      PYTHONIOENCODING: 'utf-8',
      PYTHONUNBUFFERED: '1',
    };
    if (BUILD !== 'dev') {
      delete env.REFOCUS_DEV_STT;
      delete env.REFOCUS_SECRET_STORE;
    }
    // stdin is not a pipe on purpose: an inherited stdin pipe stalls the worker process on Windows.
    // -u: the shipped interpreter ignores PYTHON* variables, so unbuffered output is asked for here too.
    const child = spawn(pythonPath(), ['-u', '-m', 'refocus.server'], { cwd: BACKEND_DIR, env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    backend = child;
    let settled = false;
    let buffered = '';
    child.stdout!.on('data', (chunk: Buffer) => {
      buffered += chunk.toString('utf8');
      let nl = buffered.indexOf('\n');
      while (nl >= 0) {
        const line = buffered.slice(0, nl).trim();
        buffered = buffered.slice(nl + 1);
        nl = buffered.indexOf('\n');
        if (settled || !line.startsWith('{')) continue;
        try {
          const msg = JSON.parse(line) as { ready?: boolean; port?: number; error?: string };
          settled = true;
          if (msg.ready && msg.port) {
            port = msg.port;
            // A new process counts its snapshots from the beginning. What the previous one
            // last said is dropped, so the first state read from this one is taken whatever
            // its number — after a crash it can already be past 1 by the time we connect,
            // because recovery (sealing a cut-short recording, queueing its job) publishes.
            snapshot = null;
            resolve();
          } else reject(new Error(msg.error ?? 'backend failed to start'));
        } catch {
          /* not our line */
        }
      }
    });
    child.stderr!.on('data', () => undefined); // drained; details are in the backend log file
    child.on('error', (err) => {
      if (!settled) {
        settled = true;
        reject(err);
      }
    });
    child.on('exit', () => {
      if (backend === child) backend = null;
      setAlive(false);
      if (!settled) {
        settled = true;
        reject(new Error('backend exited during start'));
        return;
      }
      // Unexpected exit: restart it. Recovery marks the session interrupted; capture is never auto-resumed (FR-35).
      if (!quitting && restarts < 3) {
        restarts += 1;
        setTimeout(() => {
          void startBackend()
            .then(connect)
            .catch(() => undefined);
        }, 1000);
      }
    });
    setTimeout(() => {
      if (!settled) {
        settled = true;
        reject(new Error('backend start timeout'));
      }
    }, 60_000);
  });
}

async function api<T>(method: string, apiPath: string, body?: unknown): Promise<T> {
  if (!port) throw new BridgeFailure(503, 'backend_down');
  let res: Response;
  try {
    res = await fetch(`http://127.0.0.1:${port}${apiPath}`, {
      method,
      headers: { [AUTH_HEADER]: token, ...(body !== undefined ? { 'content-type': 'application/json' } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new BridgeFailure(503, 'backend_down');
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = null;
  }
  if (!res.ok) {
    const err = (data ?? {}) as { code?: string; message?: string };
    throw new BridgeFailure(res.status, err.code ?? (res.status === 422 ? 'bad_request' : 'error'), err.message);
  }
  return data as T;
}

function broadcast(channel: string, payload: unknown, preview = false): void {
  // Previews carry the camera image (DEC-008). They go only to a window that is showing one:
  // the main window while it calibrates, and the detection check window. Never to the overlay.
  const targets = preview
    ? [snapshot?.phase === 'CALIBRATING' ? mainWindow : null, checkWindow.get()]
    : [mainWindow, overlayWindow, checkWindow.get()];
  for (const win of targets) {
    if (win && !win.isDestroyed()) win.webContents.send(`refocus:${channel}`, payload);
  }
}

function setAlive(alive: boolean): void {
  if (backendAlive === alive) return;
  backendAlive = alive;
  broadcast('backend', { alive });
  refreshTray();
  if (!alive) syncOverlay();
}

function onSnapshot(next: Snapshot): void {
  if (snapshot && next.seq <= snapshot.seq && next.seq !== 0) {
    // A lower seq means the backend restarted: accept it as the new truth.
    if (next.seq > 1) return;
  }
  snapshot = next;
  lastBeat = Date.now();
  missed = 0;
  setAlive(true);
  broadcast('snapshot', next);
  refreshTray();
  syncOverlay();
  syncSleepBlocker();
}

function connect(): void {
  if (quitting || !port) return;
  socket?.removeAllListeners();
  socket?.terminate();
  const ws = new WebSocket(`ws://127.0.0.1:${port}/events`, { headers: { [AUTH_HEADER]: token } });
  socket = ws;
  ws.on('message', (raw) => {
    if (socket !== ws) return;
    lastBeat = Date.now();
    missed = 0;
    try {
      const msg = JSON.parse(raw.toString()) as { type: string; snapshot?: Snapshot; frame?: unknown };
      if (msg.type === 'snapshot' && msg.snapshot) {
        const gap = snapshot !== null && msg.snapshot.seq > snapshot.seq + 1 && !ws.listenerCount('refocus-first');
        onSnapshot(msg.snapshot);
        if (gap) void resync(); // seq gap: re-read the full state, then keep listening
      } else if (msg.type === 'preview') broadcast('preview', msg.frame, true);
    } catch {
      /* ignore malformed frames */
    }
  });
  const retry = () => {
    if (socket !== ws || quitting) return;
    socket = null;
    setTimeout(connect, 1000);
  };
  ws.on('close', retry);
  ws.on('error', () => undefined);
  ws.on('open', () => {
    void resync();
    void api<Settings>('GET', '/settings')
      .then((s) => {
        preventSleep = s.prevent_sleep;
        syncSleepBlocker();
      })
      .catch(() => undefined);
  });
}

async function resync(): Promise<void> {
  try {
    const fresh = await api<Snapshot>('GET', '/state');
    if (!snapshot || fresh.seq >= snapshot.seq || fresh.seq <= 1) {
      snapshot = null;
      onSnapshot(fresh);
    }
  } catch {
    /* the heartbeat will report it */
  }
}

function startHeartbeatWatch(): void {
  setInterval(() => {
    if (quitting) return;
    if (Date.now() - lastBeat > HEARTBEAT_MS) {
      missed += 1;
      // Three missed 2-second beats: stop claiming that capture is running (FR-06).
      if (missed >= MISSED_BEATS) setAlive(false);
    }
  }, HEARTBEAT_MS);
}

// ---------------------------------------------------------------------------- windows
const webPreferences = (role: 'main' | 'overlay' | 'check') => ({
  preload: path.join(__dirname, 'preload.cjs'),
  contextIsolation: true,
  nodeIntegration: false,
  sandbox: true,
  webSecurity: true,
  spellcheck: false,
  additionalArguments: [`--refocus-role=${role}`],
});

function harden(win: BrowserWindow): void {
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith('file://')) event.preventDefault();
  });
  win.removeMenu();
}

function indexFile(): string {
  return path.join(APP_ROOT, 'dist', 'index.html');
}

function createMainWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 1100,
    minHeight: 720,
    show: false,
    backgroundColor: '#F8F9FC',
    title: 'ReFocus',
    icon: ringIcon(256, COLORS.monitoring),
    webPreferences: webPreferences('main'),
  });
  harden(mainWindow);
  void mainWindow.loadFile(indexFile());
  mainWindow.once('ready-to-show', () => {
    if (process.env.REFOCUS_START_HIDDEN !== '1') mainWindow?.show();
  });
  // Closing the window hides it; capture continues in the background (FR-05).
  mainWindow.on('close', (event) => {
    if (!quitting) {
      event.preventDefault();
      mainWindow?.hide();
    }
  });
  mainWindow.webContents.on('did-finish-load', () => {
    if (snapshot) mainWindow?.webContents.send('refocus:snapshot', snapshot);
    mainWindow?.webContents.send('refocus:backend', { alive: backendAlive });
  });
  // The renderer can be recreated at any time; it simply reads the current state again.
  mainWindow.webContents.on('render-process-gone', () => {
    if (!quitting && mainWindow && !mainWindow.isDestroyed()) mainWindow.reload();
  });
}

function showMain(route?: string): void {
  if (!mainWindow || mainWindow.isDestroyed()) createMainWindow();
  if (mainWindow!.isMinimized()) mainWindow!.restore();
  mainWindow!.show();
  mainWindow!.focus();
  if (route) mainWindow!.webContents.send('refocus:navigate', { route });
}

/** Detection check: a separate window. Its code lives in ./check (DEC-043). */
const checkWindow = createCheckWindow({
  webPreferences: () => webPreferences('check'),
  harden,
  indexFile,
  icon: () => ringIcon(256, COLORS.monitoring),
  onLoaded: (win) => {
    if (snapshot) win.webContents.send('refocus:snapshot', snapshot);
    win.webContents.send('refocus:backend', { alive: backendAlive });
  },
  onClosed: () => {
    if (quitting) return;
    // Ends a dry run and releases its camera; a running session is not touched.
    void api<Snapshot>('POST', '/check/stop')
      .then(onSnapshot)
      .catch(() => undefined);
  },
});

/** S09: a static, top-most alert on the monitor the user is working on (FR-19). */
function syncOverlay(): void {
  const wanted = backendAlive && snapshot?.event?.pc_alert === true;
  if (wanted && (!overlayWindow || overlayWindow.isDestroyed())) {
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const win = new BrowserWindow({
      ...display.bounds,
      frame: false,
      fullscreen: true, // the whole monitor, task bar included
      movable: false,
      minimizable: false,
      maximizable: false,
      skipTaskbar: true,
      show: false,
      backgroundColor: '#1B1730',
      title: 'ReFocus',
      webPreferences: webPreferences('overlay'),
    });
    overlayWindow = win;
    harden(win);
    win.setAlwaysOnTop(true, 'screen-saver');
    void win.loadFile(indexFile(), { hash: '/overlay' });
    win.webContents.on('did-finish-load', () => {
      if (snapshot) win.webContents.send('refocus:snapshot', snapshot);
    });
    win.once('ready-to-show', () => {
      if (win.isDestroyed()) return;
      win.show();
      win.setBounds(display.bounds);
      win.setFullScreen(true);
      win.focus(); // keyboard choices must work without the mouse
    });
    win.on('closed', () => {
      if (overlayWindow === win) overlayWindow = null;
    });
  } else if (!wanted && overlayWindow && !overlayWindow.isDestroyed()) {
    // Destroying the top-most window gives focus back to the app the user was working in.
    overlayWindow.destroy();
    overlayWindow = null;
  }
}

// ---------------------------------------------------------------------------- tray
async function sessionAction(action: 'pause' | 'resume' | 'stop'): Promise<void> {
  try {
    onSnapshot(await api<Snapshot>('POST', '/sessions/current/actions', { action }));
  } catch {
    void resync();
  }
}

function refreshTray(): void {
  if (!tray) return;
  const model = trayModel(snapshot, backendAlive);
  const key = JSON.stringify(model);
  if (key === lastTrayKey) return;
  lastTrayKey = key;
  tray.setImage(ringIcon(32, COLORS[model.state], model.state === 'monitoring' || model.state === 'alerting'));
  tray.setToolTip(`ReFocus — ${model.status}${model.unseen ? ` · 새 복구 노트 ${model.unseen}개` : ''}`);
  const menu = Menu.buildFromTemplate([
    { label: `상태: ${model.status}`, enabled: false },
    { label: model.camera, enabled: false },
    { label: model.mic, enabled: false },
    { type: 'separator' },
    { id: 'open', label: 'ReFocus 열기', click: () => showMain() },
    { id: 'check', label: '감지 확인 창 열기', click: () => checkWindow.show() },
    ...(model.unseen ? [{ id: 'notes', label: `새 복구 노트 ${model.unseen}개 보기`, click: () => showMain('notes') }] : []),
    { type: 'separator' as const },
    { id: 'pause', label: '일시정지', enabled: model.canPause, click: () => void sessionAction('pause') },
    { id: 'resume', label: '재개', enabled: model.canResume, click: () => void sessionAction('resume') },
    { id: 'stop', label: '세션 종료', enabled: model.canStop, click: () => void sessionAction('stop') },
    { type: 'separator' as const },
    { id: 'quit', label: '앱 종료', click: () => void quitApp() },
  ]);
  tray.setContextMenu(menu);
  if (BUILD === 'dev') {
    // E2E hook (dev build only): native tray menus cannot be clicked by a test driver.
    (globalThis as Record<string, unknown>).__refocusTray = {
      model,
      click: (id: string) => menu.getMenuItemById(id)?.click(),
    };
  }
}

function createTray(): void {
  tray = new Tray(ringIcon(32, COLORS.idle));
  tray.on('click', () => showMain());
  refreshTray();
}

// ---------------------------------------------------------------------------- power
function syncSleepBlocker(): void {
  // Off by default; only while a session is actively capturing (FR-07).
  const want = preventSleep && backendAlive && (snapshot?.phase === 'MONITORING' || snapshot?.phase === 'ALERTING');
  if (want && sleepBlocker === null) sleepBlocker = powerSaveBlocker.start('prevent-app-suspension');
  else if (!want && sleepBlocker !== null) {
    powerSaveBlocker.stop(sleepBlocker);
    sleepBlocker = null;
  }
}

function watchPower(): void {
  const suspend = () => {
    void api<Snapshot>('POST', '/power/suspend')
      .then(onSnapshot)
      .catch(() => undefined);
  };
  powerMonitor.on('suspend', suspend);
  powerMonitor.on('lock-screen', () => undefined); // alerts on the secure desktop are not guaranteed
  // 'resume' is deliberately not handled: waking up is not a resume request.
}

// ---------------------------------------------------------------------------- IPC
function registerIpc(): void {
  ipcMain.handle('refocus:invoke', async (event, name: unknown, payload: unknown) => {
    try {
      const sender = BrowserWindow.fromWebContents(event.sender);
      if (!sender || (sender !== mainWindow && sender !== overlayWindow && sender !== checkWindow.get()) || !event.senderFrame?.url.startsWith('file://')) {
        throw new BridgeFailure(401, 'unauthorized');
      }
      if (!isCommand(name)) throw new BridgeFailure(422, 'bad_request', 'unknown command');
      if (name.startsWith('dev.') && BUILD !== 'dev') throw new BridgeFailure(404, 'not_available');
      if (LOCAL_COMMANDS.has(name)) {
        if (name === 'app.quit') setTimeout(() => void quitApp(), 0);
        else if (name === 'window.show_check') checkWindow.show();
        else if (name === 'window.check_pin') checkWindow.pin((payload as { on?: unknown } | undefined)?.on === true);
        else showMain(typeof (payload as { route?: unknown } | undefined)?.route === 'string' ? (payload as { route: string }).route : undefined);
        return { ok: true, data: { ok: true } };
      }
      const call = toApiCall(name, payload);
      const data = await api<unknown>(call.method, call.path, call.body);
      if (name === 'settings.update' || name === 'settings.get') {
        preventSleep = (data as Settings).prevent_sleep;
        syncSleepBlocker();
      }
      if (data && typeof data === 'object' && 'seq' in (data as object) && 'phase' in (data as object)) onSnapshot(data as Snapshot);
      return { ok: true, data };
    } catch (err) {
      const failure = err instanceof BridgeFailure ? err : new BridgeFailure(0, 'bridge_error');
      return { ok: false, error: { status: failure.status, code: failure.code, message: failure.message } };
    }
  });
}

function registerMedia(): void {
  // <audio src="refocus-media://clip/<id>"> → authenticated local stream, with Range for seeking (FR-29).
  protocol.handle(MEDIA_SCHEME, async (request) => {
    const url = new URL(request.url);
    const id = url.pathname.replace(/^\//, '');
    if (url.hostname !== 'clip' || !/^[A-Za-z0-9_-]{1,80}$/.test(id) || !port) return new Response(null, { status: 404 });
    const headers: Record<string, string> = { [AUTH_HEADER]: token };
    const range = request.headers.get('range');
    if (range) headers.range = range;
    try {
      return await net.fetch(`http://127.0.0.1:${port}/clips/${id}/audio`, { headers, bypassCustomProtocolHandlers: true });
    } catch {
      return new Response(null, { status: 503 });
    }
  });
}

// ---------------------------------------------------------------------------- quit
async function quitApp(): Promise<void> {
  if (quitting) return;
  quitting = true;
  socket?.removeAllListeners();
  socket?.terminate();
  const child = backend;
  if (child) {
    const exited = new Promise<void>((resolve) => child.once('exit', () => resolve()));
    // The backend releases devices, checkpoints jobs and stops its worker (FR-07).
    try {
      await api('POST', '/shutdown');
    } catch {
      /* not answering: it is removed below */
    }
    const done = await Promise.race([exited.then(() => true), new Promise<boolean>((r) => setTimeout(() => r(false), 5000))]);
    if (!done && child.pid) {
      // Anything still alive after 5 s is removed, including the worker child.
      spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true });
    }
  }
  if (sleepBlocker !== null) powerSaveBlocker.stop(sleepBlocker);
  tray?.destroy();
  tray = null;
  for (const win of BrowserWindow.getAllWindows()) win.destroy();
  app.quit();
}

// ---------------------------------------------------------------------------- boot
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => showMain());
  app.on('window-all-closed', () => undefined); // stay in the tray
  app.on('before-quit', (event) => {
    if (!quitting) {
      event.preventDefault();
      void quitApp();
    }
  });
  void app.whenReady().then(async () => {
    app.setAppUserModelId('app.refocus.desktop');
    // The renderer needs no device or network permission at all.
    session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
    session.defaultSession.setPermissionCheckHandler(() => false);
    registerMedia();
    registerIpc();
    createTray();
    createMainWindow();
    watchPower();
    startHeartbeatWatch();
    if (BUILD === 'dev') {
      // E2E hooks exist in a dev build only.
      (globalThis as Record<string, unknown>).__refocusQuit = () => void quitApp();
      (globalThis as Record<string, unknown>).__refocusBackendPid = () => backend?.pid ?? null;
    }
    try {
      await startBackend();
      connect();
    } catch {
      setAlive(false);
      refreshTray();
    }
  });
}
