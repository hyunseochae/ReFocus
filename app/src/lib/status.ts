import type { Snapshot } from '../shared/contract';
import type { Tone } from './copy';

export interface StatusView {
  tone: Tone;
  /** Short label — always shown next to the colour. */
  label: string;
  detail: string;
  /** True only when the backend is alive AND the camera handle is actually open. */
  collecting: boolean;
}

/**
 * The one place that decides what the app claims about itself (sidebar, S05 ring).
 * Rules: a silent backend is never "수집 중" (FR-06); an unobservable face is "판정 보류",
 * not drowsiness (FR-13); labels describe observed signs, not sleep.
 */
export function deriveStatus(snapshot: Snapshot | null, backendAlive: boolean): StatusView {
  if (!backendAlive) {
    return { tone: 'error', label: '백엔드 응답 없음', detail: '수집 상태를 확인할 수 없습니다', collecting: false };
  }
  if (!snapshot) {
    return { tone: 'neutral', label: '연결 중', detail: '상태를 불러오는 중입니다', collecting: false };
  }
  const cameraOn = snapshot.devices.camera.state === 'on';
  switch (snapshot.phase) {
    case 'DEVICE_ERROR':
      return { tone: 'error', label: '장치 오류', detail: '수집을 중지했습니다', collecting: false };
    case 'PAUSED':
      return { tone: 'neutral', label: '일시정지', detail: '카메라와 마이크를 닫았습니다', collecting: false };
    case 'CALIBRATING':
      return { tone: 'primary', label: '보정 중', detail: '개인 기준을 측정하고 있습니다', collecting: false };
    case 'CHECKING':
      // A dry run for the check window: the camera is on but nothing is recorded or sent.
      return { tone: 'primary', label: '감지 확인 중', detail: '알림과 기록 없이 판정만 표시합니다', collecting: false };
    case 'ALERTING':
      return { tone: 'warning', label: '졸음 징후 · 알림 진행', detail: '반응을 확인하면 알림을 멈춥니다', collecting: cameraOn };
    case 'MONITORING': {
      if (!cameraOn) {
        return { tone: 'warning', label: '카메라 확인 필요', detail: '카메라가 켜져 있지 않습니다', collecting: false };
      }
      if (snapshot.detection.face === 'away') {
        return { tone: 'neutral', label: '자리 비움 가능', detail: '15초 이상 얼굴이 보이지 않아 판정을 보류합니다', collecting: true };
      }
      if (snapshot.detection.face === 'unrecognized') {
        return { tone: 'warning', label: '얼굴 미인식', detail: '관찰할 수 없어 판정을 보류합니다', collecting: true };
      }
      // Judgement held: the eyes cannot be observed, which is not the same as drowsiness.
      const hold = snapshot.detection.hold ?? null;
      if (hold === 'turned') {
        return { tone: 'neutral', label: '옆을 보는 중', detail: '눈을 관찰할 수 없어 판정을 보류합니다', collecting: true };
      }
      if (hold === 'looking_down') {
        return { tone: 'neutral', label: '아래를 보는 중', detail: '눈이 가려져 판정을 보류합니다 · 오래 이어지면 알립니다', collecting: true };
      }
      if (hold === 'typing') {
        return { tone: 'success', label: '작업 중', detail: '키보드·마우스를 쓰는 동안은 졸음으로 보지 않습니다', collecting: true };
      }
      if (snapshot.detection.level === 'suspect') {
        return { tone: 'warning', label: '졸음 의심', detail: '눈 감김이 0.8초 이상 이어졌습니다', collecting: true };
      }
      return { tone: 'success', label: '정상 감지 중', detail: '특이 징후가 없습니다', collecting: true };
    }
    default:
      return { tone: 'neutral', label: '대기 중', detail: '열린 세션이 없습니다', collecting: false };
  }
}
