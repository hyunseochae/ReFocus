import { createMockBridge } from './backend';

/**
 * Installs the mock bridge for the browser preview.
 *   ?scene=<name>[,<name>]  jump to a state (see scenes.ts)
 *   ?speed=<n>              run mock timers n× faster
 *   #/overlay               act as the S09 overlay window (role 'overlay')
 */
export function installMockBridge(): void {
  const params = new URLSearchParams(window.location.search);
  const role = window.location.hash.startsWith('#/overlay') ? 'overlay' : 'main';
  const scene = params.get('scene') ?? (role === 'overlay' ? 'overlay' : 'idle');
  const speed = Number(params.get('speed') ?? '1');
  window.refocus = createMockBridge({ scene, speed: Number.isFinite(speed) && speed > 0 ? speed : 1, role });
  console.info(`[ReFocus] mock bridge installed — scene "${scene}", role "${role}"`);
}
