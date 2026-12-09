/**
 * Synthetic clip audio for the browser preview: 8 kHz / 8-bit mono WAV with a soft tone
 * wherever the mock transcript has speech and silence elsewhere, so seeking is audible.
 */
const RATE = 8000;
const cache = new Map<string, string>();

export function mockAudioUrl(cid: string, durationMs: number, speech: readonly [number, number][]): string {
  const cached = cache.get(cid);
  if (cached) return cached;

  const samples = Math.max(1, Math.round((durationMs / 1000) * RATE));
  const buffer = new ArrayBuffer(44 + samples);
  const view = new DataView(buffer);
  const ascii = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
  };
  ascii(0, 'RIFF');
  view.setUint32(4, 36 + samples, true);
  ascii(8, 'WAVE');
  ascii(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, RATE, true);
  view.setUint32(28, RATE, true); // byte rate
  view.setUint16(32, 1, true); // block align
  view.setUint16(34, 8, true); // bits
  ascii(36, 'data');
  view.setUint32(40, samples, true);

  const data = new Uint8Array(buffer, 44);
  data.fill(128);
  speech.forEach(([startSec, endSec], n) => {
    const from = Math.max(0, Math.floor(startSec * RATE));
    const to = Math.min(samples, Math.floor(endSec * RATE));
    const freq = 180 + (n % 5) * 22;
    for (let i = from; i < to; i += 1) {
      const t = (i - from) / RATE;
      const fadeIn = Math.min(1, t / 0.05);
      const fadeOut = Math.min(1, (to - i) / RATE / 0.05);
      const wobble = 0.6 + 0.4 * Math.sin(2 * Math.PI * 3.1 * t);
      data[i] = 128 + Math.round(22 * fadeIn * fadeOut * wobble * Math.sin(2 * Math.PI * freq * t));
    }
  });

  const url = URL.createObjectURL(new Blob([buffer], { type: 'audio/wav' }));
  cache.set(cid, url);
  return url;
}
