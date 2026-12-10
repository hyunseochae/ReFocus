// Builds the Windows installer (DECISION DEC-045).
//
//   npm run dist        release/ReFocus-Setup-<version>.exe
//   npm run dist:dir    release/win-unpacked only (no installer) - enough for `npm run e2e:packaged`
//
// Steps: UI + main process build -> staged Python runtime and backend, self-checked ->
// icon -> electron-builder. Nothing here opens a camera or a microphone.
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { makeIcon } from './make-icon.mjs';

const app = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const backend = path.resolve(app, '..', 'backend');
const stage = path.join(app, 'stage');
const release = path.join(app, 'release');
const dirOnly = process.argv.includes('--dir');
const reuseStage = process.argv.includes('--reuse-stage');

function run(title, command, args, options = {}) {
  console.log(`\n== ${title}`);
  const result = spawnSync(command, args, { cwd: app, stdio: 'inherit', ...options });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    console.error(`\n${title} failed (exit ${result.status}).`);
    process.exit(result.status ?? 1);
  }
}

const python = path.join(backend, '.venv', 'Scripts', 'python.exe');
if (!fs.existsSync(python)) {
  console.error('backend/.venv is missing. See docs/ENVIRONMENT.md "처음 설치".');
  process.exit(1);
}

run('UI (Vite)', process.execPath, [path.join(app, 'node_modules', 'vite', 'bin', 'vite.js'), 'build']);
run('main process and preload (esbuild)', process.execPath, [path.join(app, 'scripts', 'build-electron.mjs')]);

if (reuseStage && fs.existsSync(path.join(stage, 'python', 'python.exe'))) {
  run('backend runtime (reused) - self-check', python, ['scripts/build_runtime.py', '--out', stage, '--check-only'], { cwd: backend });
} else {
  run('backend runtime - stage and self-check', python, ['scripts/build_runtime.py', '--out', stage, '--check'], { cwd: backend });
}

makeIcon(path.join(stage, 'icon.ico'));

// A stale installer must not survive a failed build and be mistaken for the new one.
fs.rmSync(release, { recursive: true, force: true });
run('electron-builder', process.execPath, [
  path.join(app, 'node_modules', 'electron-builder', 'cli.js'),
  '--win',
  ...(dirOnly ? ['--dir'] : ['nsis']),
  '--x64',
  '--publish',
  'never',
  '--config',
  'electron-builder.yml',
]);

for (const name of ['THIRD_PARTY_NOTICES.txt', 'sbom.cdx.json']) fs.copyFileSync(path.join(stage, 'licenses', name), path.join(release, name));

console.log('\n== result');
if (dirOnly) {
  console.log(path.join(release, 'win-unpacked', 'ReFocus.exe'));
} else {
  for (const file of fs.readdirSync(release).filter((f) => f.endsWith('.exe'))) {
    const full = path.join(release, file);
    const hash = createHash('sha256');
    const fd = fs.openSync(full, 'r');
    const block = Buffer.alloc(1 << 20);
    for (let n = fs.readSync(fd, block); n > 0; n = fs.readSync(fd, block)) hash.update(block.subarray(0, n));
    fs.closeSync(fd);
    console.log(`${full}\n  ${(fs.statSync(full).size / 1e6).toFixed(0)} MB  sha256=${hash.digest('hex')}`);
  }
}
