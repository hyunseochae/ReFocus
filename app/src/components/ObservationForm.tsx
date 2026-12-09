import { useState } from 'react';
import type { MobileObservation } from '../shared/contract';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi } from '../lib/hooks';
import { Button, Field, InlineAlert, Segmented } from './ui';

type Target = { test_id: string } | { eid: string };

type YesNo = 'yes' | 'no';
type Worn = 'worn' | 'not_worn' | 'na';

/**
 * FR-17: what a person actually saw and felt on the real device. Stored apart from the API
 * result. Nothing is pre-selected — an untouched form must not become a "pass" record.
 */
export function ObservationForm({ target, onSaved }: { target: Target; onSaved?: () => void }) {
  const api = useApi();
  const action = useAction();
  const [displayedOn, setDisplayedOn] = useState<MobileObservation['displayed_on'] | null>(null);
  const [vibration, setVibration] = useState<YesNo | null>(null);
  const [model, setModel] = useState('');
  const [locked, setLocked] = useState<YesNo | null>(null);
  const [worn, setWorn] = useState<Worn | null>(null);
  const [focus, setFocus] = useState<YesNo | null>(null);
  const [memo, setMemo] = useState('');
  const [saved, setSaved] = useState(false);

  const notReceived = displayedOn === 'none';
  const effectiveVibration: YesNo | null = notReceived ? 'no' : vibration;
  const complete =
    displayedOn !== null && effectiveVibration !== null && model.trim() !== '' && locked !== null && worn !== null && focus !== null;
  const isRealPath = 'eid' in target;

  async function submit() {
    if (!complete) return;
    const observation: MobileObservation = {
      ...target,
      displayed_on: displayedOn,
      vibration: effectiveVibration === 'yes',
      device_model: model.trim(),
      iphone_locked: locked === 'yes',
      watch_worn: worn === 'na' ? null : worn === 'worn',
      focus_mode: focus === 'yes',
      ...(memo.trim() ? { memo: memo.trim() } : {}),
    };
    const result = await action.run(() => api.call('mobile.observe', observation));
    if (result) {
      setSaved(true);
      onSaved?.();
    }
  }

  if (saved) {
    const passed = !notReceived && effectiveVibration === 'yes';
    return (
      <InlineAlert tone={passed ? 'success' : 'warning'} title="관찰 기록을 저장했습니다" role="status">
        {passed
          ? '표시와 진동을 모두 관찰한 기록입니다.'
          : notReceived
            ? '기기에 표시되지 않았다고 기록했습니다. 미수신은 실패로 남습니다.'
            : '진동 없는 수신은 실패로 기록됩니다.'}
      </InlineAlert>
    );
  }

  return (
    <form
      className="obs-form"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <p className="obs-form__lead">
        {isRealPath
          ? '실제 졸음 판정으로 보낸 알림을 직접 관찰한 결과를 기록합니다.'
          : '시험 버튼으로 보낸 알림을 직접 관찰한 결과를 기록합니다. 실제 판정 경로의 시험은 따로 기록합니다.'}{' '}
        화면 캡처나 API 응답은 진동의 증거가 아닙니다.
      </p>
      <div className="obs-form__grid">
        <Segmented
          legend="어디에 표시됐나요?"
          value={displayedOn}
          onChange={setDisplayedOn}
          options={[
            { value: 'watch', label: 'Watch' },
            { value: 'iphone', label: 'iPhone' },
            { value: 'both', label: '둘 다' },
            { value: 'none', label: '수신 안 됨' },
          ]}
        />
        <Segmented
          legend="진동을 느꼈나요?"
          value={effectiveVibration}
          onChange={setVibration}
          disabled={notReceived}
          options={[
            { value: 'yes', label: '느꼈음' },
            { value: 'no', label: '없었음' },
          ]}
        />
        <Segmented
          legend="iPhone 잠금 상태"
          value={locked}
          onChange={setLocked}
          options={[
            { value: 'yes', label: '잠김' },
            { value: 'no', label: '잠금 해제' },
          ]}
        />
        <Segmented
          legend="Watch 착용"
          value={worn}
          onChange={setWorn}
          options={[
            { value: 'worn', label: '착용·잠금 해제' },
            { value: 'not_worn', label: '미착용' },
            { value: 'na', label: 'Watch 없음' },
          ]}
        />
        <Segmented
          legend="집중 모드"
          value={focus}
          onChange={setFocus}
          options={[
            { value: 'yes', label: '켜짐' },
            { value: 'no', label: '꺼짐' },
          ]}
        />
        <Field label="기종" htmlFor="obs-model" hint="예: iPhone 14 Pro, Apple Watch SE2">
          <input id="obs-model" className="input" value={model} onChange={(e) => setModel(e.currentTarget.value)} maxLength={80} autoComplete="off" />
        </Field>
      </div>
      <Field label="메모 (선택)" htmlFor="obs-memo">
        <input id="obs-memo" className="input" value={memo} onChange={(e) => setMemo(e.currentTarget.value)} maxLength={200} autoComplete="off" />
      </Field>
      {action.error && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(action.error)}
        </InlineAlert>
      )}
      <div className="obs-form__actions">
        <Button type="submit" variant="primary" disabled={!complete} pending={action.pending}>
          관찰 기록 저장
        </Button>
        {!complete && <span className="muted">모든 항목을 직접 선택해야 저장할 수 있습니다.</span>}
      </div>
    </form>
  );
}
