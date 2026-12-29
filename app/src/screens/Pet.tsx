import { useState } from 'react';
import type { Settings as SettingsData } from '../shared/contract';
import { EYE_DESIGNS, EyeDesignPicker, EyePreview } from '../components/EyeDesignPicker';
import { Card, InlineAlert, Loading, PageHeader, Toggle } from '../components/ui';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi, useAsync } from '../lib/hooks';

/**
 * The pet screen — not one of the spec's S01–S15 (DEC-051). The pet is the expression LCD on
 * the desk (optional hardware, DEC-046); its eyes and which way up it draws are chosen here.
 * Both are ordinary settings (`lcd_design`, `lcd_flip`); this screen neither knows nor shows
 * whether a display is connected.
 */
export function Pet() {
  const api = useApi();
  const loaded = useAsync(() => api.call('settings.get'), []);
  const save = useAction();
  const [override, setOverride] = useState<SettingsData | null>(null);
  const value = override ?? loaded.data;

  async function update(patch: Partial<SettingsData>) {
    const next = await save.run(() => api.call('settings.update', patch));
    if (next) setOverride(next);
  }

  const subtitle = '책상 위의 표정 LCD입니다. 평소에는 혼자 눈을 깜빡이고, 세션 중에는 내 눈을 따라 하며, 졸음이 확정되면 빨간 눈으로 바뀝니다.';

  if (loaded.loading && !value) {
    return (
      <div className="page">
        <PageHeader title="펫" subtitle={subtitle} />
        <Loading />
      </div>
    );
  }

  const design = EYE_DESIGNS.find((d) => d.value === value?.lcd_design);

  return (
    <div className="page">
      <PageHeader title="펫" subtitle={subtitle} />

      {loaded.error && !value && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(loaded.error)}
        </InlineAlert>
      )}
      {save.error && (
        <InlineAlert tone="error" role="alert" title="설정을 저장하지 못했습니다">
          {bridgeErrorCopy(save.error)}
        </InlineAlert>
      )}

      {value && (
        <div className="stack">
          <Card title="지금 모습" icon="pet">
            <div className="pet-stage">
              <EyePreview design={value.lcd_design} connector={value.lcd_flip ? 'right' : 'left'} className="pet-stage__board" />
              <p className="pet-stage__caption">
                <strong>{design?.label ?? value.lcd_design}</strong> · 전원(USB) 단자가 {value.lcd_flip ? '오른쪽' : '왼쪽'}
              </p>
            </div>
            <p className="field__hint">
              설정을 본뜬 그림입니다. 보드가 연결돼 있는지는 이 화면이 알지 못합니다. USB로 꽂는 선택 장치이고, 없으면 이 화면의 설정은 아무 일도 하지 않습니다.
            </p>
          </Card>

          <Card title="눈" icon="eye">
            <EyeDesignPicker value={value.lcd_design} onChange={(lcd_design) => void update({ lcd_design })} disabled={save.pending} />
            <p className="field__hint">
              고르면 연결된 보드의 눈이 곧바로 바뀌고, 보드가 디자인을 기억합니다. 졸음이 확정된 동안의 빨간 눈과 내 눈을 따라 하는 동작은 어느 디자인에서나 같습니다.
              보드의 펌웨어가 예전 것이면 눈 디자인은 바뀌지 않습니다.
            </p>
          </Card>

          <Card title="화면 방향" icon="refresh">
            <Toggle
              checked={value.lcd_flip}
              onChange={(lcd_flip) => void update({ lcd_flip })}
              disabled={save.pending}
              label="화면 위아래 뒤집기"
              description="기본은 꺼짐이며, 보드의 전원(USB) 단자가 왼쪽에 올 때 눈이 바로 보입니다. 단자가 오른쪽에 오도록 달았다면 켜세요. 보드가 방향을 기억하고, 지금 연결돼 있지 않으면 다음에 연결될 때 적용됩니다."
            />
          </Card>
        </div>
      )}
    </div>
  );
}
