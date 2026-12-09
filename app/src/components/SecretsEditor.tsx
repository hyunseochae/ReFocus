import { useState } from 'react';
import type { SecretName, SecretsView } from '../shared/contract';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi, useAsync } from '../lib/hooks';
import { Button, InlineAlert, Loading } from './ui';

const SECRET_META: Record<SecretName, { label: string; hint: string }> = {
  pushover_user_key: { label: 'Pushover 사용자 키', hint: 'Pushover 계정의 User Key' },
  pushover_app_token: { label: 'Pushover 앱 토큰', hint: '직접 등록한 애플리케이션의 API Token' },
  openai_api_key: { label: 'OpenAI API 키', hint: '외부 요약을 허가한 세션에서만 사용합니다' },
};

function SecretRow({
  name,
  masked,
  onChanged,
}: {
  name: SecretName;
  masked: string | null;
  onChanged: (view: SecretsView) => void;
}) {
  const api = useApi();
  const action = useAction();
  const [value, setValue] = useState('');
  const meta = SECRET_META[name];
  const inputId = `secret-${name}`;

  async function save() {
    const trimmed = value.trim();
    if (!trimmed) return;
    const view = await action.run(() => api.call('secrets.set', { name, value: trimmed }));
    if (view) {
      // The raw value leaves component state as soon as it is stored.
      setValue('');
      onChanged(view);
    }
  }

  async function clear() {
    const view = await action.run(() => api.call('secrets.clear', { name }));
    if (view) {
      setValue('');
      onChanged(view);
    }
  }

  return (
    <div className="secret">
      <div className="secret__head">
        <label className="secret__label" htmlFor={inputId}>
          {meta.label}
        </label>
        <span className={masked ? 'secret__mask' : 'secret__mask secret__mask--empty'}>{masked ?? '설정되지 않음'}</span>
      </div>
      <form
        className="secret__form"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <input
          id={inputId}
          className="input"
          type="password"
          value={value}
          onChange={(e) => setValue(e.currentTarget.value)}
          placeholder={masked ? '새 값으로 바꾸려면 입력' : '값 입력'}
          autoComplete="off"
          spellCheck={false}
          aria-describedby={`${inputId}-hint`}
        />
        <Button type="submit" variant="primary" size="sm" disabled={value.trim() === ''} pending={action.pending}>
          저장
        </Button>
        <Button size="sm" variant="ghost" onClick={() => void clear()} disabled={!masked || action.pending}>
          지우기
        </Button>
      </form>
      <p id={`${inputId}-hint`} className="field__hint">
        {meta.hint}
      </p>
      {action.error && (
        <p className="field__error" role="alert">
          {bridgeErrorCopy(action.error)}
        </p>
      )}
    </div>
  );
}

/**
 * Keys are kept in the Windows credential store by the backend. The renderer only ever
 * receives masked strings (FR-32).
 */
export function SecretsEditor({ names }: { names: readonly SecretName[] }) {
  const api = useApi();
  const { data, error, loading } = useAsync(() => api.call('secrets.get'), []);
  const [override, setOverride] = useState<SecretsView | null>(null);
  const view = override ?? data;

  if (loading && !view) return <Loading />;
  if (error && !view) {
    return (
      <InlineAlert tone="error" role="alert">
        {bridgeErrorCopy(error)}
      </InlineAlert>
    );
  }
  if (!view) return null;

  return (
    <div className="secrets">
      {names.map((name) => (
        <SecretRow key={name} name={name} masked={view.masked[name] ?? null} onChanged={setOverride} />
      ))}
      <p className="secrets__note">키는 Windows 자격 증명 저장소에 보관하며, 화면과 로그에는 마스킹된 값만 나타납니다.</p>
    </div>
  );
}
