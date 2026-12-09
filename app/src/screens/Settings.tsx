import { useState } from 'react';
import type { BufferMinutes, RecordingPermission, RetentionDays, Sensitivity, Settings as SettingsData, Snapshot } from '../shared/contract';
import { ExternalSummaryDisclosure } from '../components/ConsentDisclosure';
import { DeleteCaveat } from '../components/DeleteCaveat';
import { SecretsEditor } from '../components/SecretsEditor';
import { Button, Card, Chip, ConfirmDialog, Field, InlineAlert, Loading, Meter, PageHeader, RouteLink, Row, Segmented, Toggle } from '../components/ui';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi, useAsync } from '../lib/hooks';
import { navigate } from '../lib/router';
import { formatBytes, formatDateTime } from '../lib/time';

const DELETE_ALL_PHRASE = '전체 삭제';

function SessionConsent({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const consent = useAction();
  const [confirmRevoke, setConfirmRevoke] = useState<RecordingPermission | null>(null);
  const [confirmSummary, setConfirmSummary] = useState(false);
  const session = snapshot.session;

  if (!session) {
    return (
      <Card title="현재 세션 동의" icon="shield">
        <p className="muted">
          열린 세션이 없습니다. 녹음 허가와 외부 요약 동의는 강의(세션)를 시작할 때마다 따로 확인하며, 다음 세션으로 이어지지 않습니다.
        </p>
      </Card>
    );
  }

  const canSummarize = session.recording === 'permitted' && snapshot.setup.openai_configured;

  function changeRecording(next: RecordingPermission) {
    if (next === session!.recording) return;
    if (session!.recording === 'permitted') {
      // Revoking is destructive for the open recording → name the consequence first.
      setConfirmRevoke(next);
      return;
    }
    void consent.run(() => api.call('consent.update', { recording: next }));
  }

  async function revoke() {
    if (!confirmRevoke) return;
    const done = await consent.run(() => api.call('consent.update', { recording: confirmRevoke }));
    if (done) setConfirmRevoke(null);
  }

  function changeSummary(next: boolean) {
    if (next) {
      setConfirmSummary(true);
      return;
    }
    void consent.run(() => api.call('consent.update', { external_summary: false }));
  }

  async function enableSummary() {
    const done = await consent.run(() => api.call('consent.update', { external_summary: true }));
    if (done) setConfirmSummary(false);
  }

  return (
    <Card title="현재 세션 동의" icon="shield" aside={<Chip tone="primary">세션 진행 중</Chip>}>
      <Segmented
        legend="이 강의의 녹음 허가"
        value={session.recording}
        onChange={changeRecording}
        disabled={consent.pending}
        options={[
          { value: 'permitted', label: '허가됨' },
          { value: 'denied', label: '불허' },
          { value: 'unknown', label: '미확인' },
        ]}
      />
      <p className="field__hint">녹음 철회는 즉시 적용됩니다. 마이크를 닫고, 기록 중이던 열린 녹음은 폐기합니다. 허가됨이 아니면 감지 전용입니다.</p>
      <Toggle
        checked={session.external_summary}
        onChange={changeSummary}
        disabled={consent.pending || (!canSummarize && !session.external_summary)}
        label="외부 요약"
        description={
          session.recording !== 'permitted'
            ? '녹음이 허가된 세션에서만 사용할 수 있습니다.'
            : !snapshot.setup.openai_configured
              ? 'OpenAI 키를 먼저 설정하세요.'
              : '전송 직전에 다시 확인합니다. 끄면 그 뒤로는 보내지 않으며, 이미 보낸 데이터는 회수할 수 없습니다.'
        }
      />
      {consent.error && !confirmRevoke && !confirmSummary && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(consent.error)}
        </InlineAlert>
      )}

      <ConfirmDialog
        open={confirmRevoke !== null}
        title="녹음 허가를 철회할까요?"
        confirmLabel="지금 철회"
        danger
        pending={consent.pending}
        onConfirm={() => void revoke()}
        onCancel={() => setConfirmRevoke(null)}
      >
        <p>즉시 마이크를 닫고 RAM의 음성을 비웁니다. 지금 기록 중인 열린 녹음 파일이 있으면 폐기합니다.</p>
        <p>이미 봉인된 이벤트 녹음은 남아 있습니다. 지우려면 노트나 학습 기록에서 삭제하세요. 졸음 징후 감지는 계속됩니다.</p>
        {consent.error && (
          <p className="field__error" role="alert">
            {bridgeErrorCopy(consent.error)}
          </p>
        )}
      </ConfirmDialog>

      <ConfirmDialog
        open={confirmSummary}
        title="이 세션의 외부 요약을 켤까요?"
        confirmLabel="동의하고 켜기"
        wide
        pending={consent.pending}
        onConfirm={() => void enableSummary()}
        onCancel={() => setConfirmSummary(false)}
      >
        <ExternalSummaryDisclosure />
        {consent.error && (
          <p className="field__error" role="alert">
            {bridgeErrorCopy(consent.error)}
          </p>
        )}
      </ConfirmDialog>
    </Card>
  );
}

function SummarySettings({ value, onSave, pending }: { value: SettingsData; onSave: (patch: Partial<SettingsData>) => void; pending: boolean }) {
  const [model, setModel] = useState(value.summary_model);
  const [budget, setBudget] = useState(String(value.monthly_budget_usd));
  const budgetNumber = Number(budget);
  const budgetValid = budget.trim() !== '' && Number.isFinite(budgetNumber) && budgetNumber >= 0 && budgetNumber <= 1000;
  const dirty = model.trim() !== value.summary_model || (budgetValid && budgetNumber !== value.monthly_budget_usd);

  return (
    <form
      className="form-grid"
      onSubmit={(e) => {
        e.preventDefault();
        if (!budgetValid || model.trim() === '') return;
        onSave({ summary_model: model.trim(), monthly_budget_usd: budgetNumber });
      }}
    >
      <Field label="요약 모델" htmlFor="summary-model" hint="OpenAI Responses API 모델 이름">
        <input id="summary-model" className="input" value={model} onChange={(e) => setModel(e.currentTarget.value)} maxLength={80} autoComplete="off" spellCheck={false} />
      </Field>
      <Field
        label="월 예산 한도 (USD)"
        htmlFor="summary-budget"
        hint="한도를 넘는 요청은 보내기 전에 차단합니다"
        error={budgetValid ? undefined : '0 이상 1000 이하의 숫자를 입력하세요.'}
      >
        <input id="summary-budget" className="input" inputMode="decimal" value={budget} onChange={(e) => setBudget(e.currentTarget.value)} autoComplete="off" />
      </Field>
      <div className="form-grid__actions">
        <Button type="submit" size="sm" variant="primary" disabled={!dirty || !budgetValid || model.trim() === ''} pending={pending}>
          저장
        </Button>
      </div>
    </form>
  );
}

/** S14 — settings. */
export function Settings({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const loaded = useAsync(() => api.call('settings.get'), []);
  const save = useAction();
  const del = useAction();
  const [override, setOverride] = useState<SettingsData | null>(null);
  const [confirmAll, setConfirmAll] = useState(false);
  const [typed, setTyped] = useState('');
  const [deleted, setDeleted] = useState<{ pending_files: number } | null>(null);
  const value = override ?? loaded.data;
  const { storage, calibration } = snapshot;
  const sessionOpen = snapshot.session !== null;

  async function update(patch: Partial<SettingsData>) {
    const next = await save.run(() => api.call('settings.update', patch));
    if (next) setOverride(next);
  }

  async function deleteAll() {
    const result = await del.run(() => api.call('data.delete', { scope: 'all' }));
    if (result) {
      setDeleted({ pending_files: result.pending_files });
      setConfirmAll(false);
      setTyped('');
    }
  }

  if (loaded.loading && !value) {
    return (
      <div className="page">
        <PageHeader title="환경 설정" />
        <Loading />
      </div>
    );
  }

  return (
    <div className="page">
      <PageHeader title="환경 설정" subtitle="시간·민감도·보관 기본값은 초기 설계값입니다. 사용해 보며 조정하세요." />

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

      <div className="grid grid--2">
        <div className="stack">
          <SessionConsent snapshot={snapshot} />

          {value && (
            <Card title="졸음 감지" icon="eye">
              <Segmented<Sensitivity>
                legend="민감도"
                value={value.sensitivity}
                onChange={(sensitivity) => void update({ sensitivity })}
                disabled={save.pending}
                options={[
                  { value: 'low', label: '낮음', hint: '닫힘 경계 r < 0.30 · 고개 숙임 60초' },
                  { value: 'standard', label: '표준', hint: '닫힘 경계 r < 0.35 · 고개 숙임 30초' },
                  { value: 'high', label: '높음', hint: '닫힘 경계 r < 0.42 · 고개 숙임 15초' },
                ]}
              />
              <p className="field__hint">r은 지금 눈의 개방 정도를 내 개안 기준으로 나눈 값입니다. 높음일수록 덜 감긴 눈도 닫힘으로 봅니다.</p>
              <Row label="개인 보정" hint={calibration.device_name ?? undefined}>
                {calibration.has_baseline ? formatDateTime(calibration.calibrated_utc) : <span className="empty-value">저장된 기준 없음</span>}
              </Row>
              <div className="card__actions">
                <Button icon="refresh" onClick={() => navigate('/calibration')} disabled={sessionOpen}>
                  다시 보정
                </Button>
                {sessionOpen && <span className="muted">세션을 종료한 뒤 보정할 수 있습니다.</span>}
              </div>
            </Card>
          )}

          {value && (
            <Card title="음성 버퍼" icon="wave">
              <Segmented<BufferMinutes>
                legend="졸음 징후 확정 전 보존할 길이"
                value={value.buffer_min}
                onChange={(buffer_min) => void update({ buffer_min })}
                disabled={save.pending}
                options={[
                  { value: 5, label: '5분' },
                  { value: 10, label: '10분', hint: '기본' },
                  { value: 15, label: '15분' },
                ]}
              />
              <p className="field__hint">
                전체 강의를 저장하지 않고 이 길이만 RAM에서 순환시킵니다. <strong>변경은 다음 연속 수집을 시작할 때부터 적용됩니다.</strong>
              </p>
            </Card>
          )}

          {value && (
            <Card title="전원" icon="moon">
              <Toggle
                checked={value.prevent_sleep}
                onChange={(prevent_sleep) => void update({ prevent_sleep })}
                disabled={save.pending}
                label="세션 중 절전 방지"
                description="기본은 꺼짐입니다. 꺼 두면 PC가 절전에 들어갈 때 세션을 일시정지하고, 복귀한 뒤에도 직접 재개하기 전에는 수집하지 않습니다."
              />
            </Card>
          )}

          <Card title="기기" icon="camera">
            <p className="muted">웹캠·마이크 선택과 실물 알림 테스트는 기기 연결 화면에서 합니다.</p>
            <div className="card__actions">
              <Button onClick={() => navigate('/setup')}>기기 연결 열기</Button>
            </div>
          </Card>
        </div>

        <div className="stack">
          <Card title="키 관리" icon="key">
            <SecretsEditor names={['pushover_user_key', 'pushover_app_token', 'openai_api_key']} />
          </Card>

          {value && (
            <Card title="외부 요약" icon="sparkle">
              <p className="muted">
                요약은 세션마다 켠 경우에만 요청합니다. 여기서는 모델과 예산만 정합니다. 현재 키: {snapshot.setup.openai_configured ? '설정됨' : '설정되지 않음'}
              </p>
              <SummarySettings key={`${value.summary_model}:${value.monthly_budget_usd}`} value={value} onSave={(patch) => void update(patch)} pending={save.pending} />
            </Card>
          )}

          {value && (
            <Card title="보관과 저장 공간" icon="disk">
              <Segmented<RetentionDays>
                legend="보관 기간"
                value={value.retention_days}
                onChange={(retention_days) => void update({ retention_days })}
                disabled={save.pending}
                options={[
                  { value: 1, label: '1일' },
                  { value: 7, label: '7일', hint: '기본' },
                  { value: 30, label: '30일' },
                ]}
              />
              <p className="field__hint">기간이 지난 자료만 정리합니다. 만료되지 않은 노트를 임의로 지우지 않습니다.</p>
              <div className="storage">
                <div className="storage__line">
                  <span>사용자 자료</span>
                  <strong>
                    {formatBytes(storage.used_bytes)} / {formatBytes(storage.quota_bytes)}
                  </strong>
                </div>
                <Meter value={storage.used_bytes} max={storage.quota_bytes} label="사용자 자료 사용량" tone={storage.blocked ? 'warning' : 'primary'} />
                <div className="storage__line">
                  <span>디스크 여유</span>
                  <strong>{formatBytes(storage.free_bytes)}</strong>
                </div>
              </div>
              {storage.blocked && (
                <InlineAlert tone="warning" title="새 음성 보존을 멈췄습니다">
                  {storage.reason === 'low_disk' ? '디스크 여유가 500MB 미만입니다.' : '사용자 자료가 한도(2GB)에 도달했습니다.'} 감지는 계속됩니다. 보관 기간을
                  줄이거나 필요 없는 세션을 삭제하세요.
                </InlineAlert>
              )}
            </Card>
          )}

          <Card title="데이터 삭제" icon="trash">
            <ul className="plain-list">
              <li>
                <strong>노트 한 건</strong> — <RouteLink to="/notes">복구 노트</RouteLink>의 상세 화면에서 삭제합니다.
              </li>
              <li>
                <strong>세션 하나</strong> — <RouteLink to="/history">학습 기록</RouteLink>의 세션 상세에서 삭제합니다.
              </li>
              <li>
                <strong>전체</strong> — 모든 세션 기록·녹음·전사·노트를 삭제합니다. 설정·키·개인 보정은 남습니다.
              </li>
            </ul>
            {deleted && (
              <InlineAlert tone="success" role="status" title="삭제를 접수했습니다">
                대기 중인 작업을 취소하고 파일을 지웁니다.
                {deleted.pending_files > 0 ? ` 잠겨 있는 파일 ${deleted.pending_files}개는 삭제 대기로 두고 다음 실행 때 다시 시도합니다.` : ''}
              </InlineAlert>
            )}
            <div className="card__actions">
              <Button variant="danger-ghost" icon="trash" onClick={() => setConfirmAll(true)} disabled={sessionOpen}>
                전체 삭제…
              </Button>
              {sessionOpen && <span className="muted">세션을 종료한 뒤 삭제할 수 있습니다.</span>}
            </div>
          </Card>
        </div>
      </div>

      <ConfirmDialog
        open={confirmAll}
        title="모든 학습 자료를 삭제할까요?"
        confirmLabel="전체 삭제"
        danger
        pending={del.pending}
        confirmDisabled={typed.trim() !== DELETE_ALL_PHRASE}
        onConfirm={() => void deleteAll()}
        onCancel={() => {
          setConfirmAll(false);
          setTyped('');
        }}
      >
        <p>
          범위: <strong>이 PC의 모든 세션 기록, 이벤트 녹음(WAV), 전사, 복구 노트, 임시 파일</strong>. 대기 중인 복구 작업은 취소하며, 늦게 끝난 작업의 결과도
          저장하지 않습니다. 되돌릴 수 없습니다.
        </p>
        <DeleteCaveat />
        <Field label={`확인을 위해 "${DELETE_ALL_PHRASE}"를 입력하세요`} htmlFor="delete-all-confirm">
          <input id="delete-all-confirm" className="input" value={typed} onChange={(e) => setTyped(e.currentTarget.value)} autoComplete="off" />
        </Field>
        {del.error && (
          <p className="field__error" role="alert">
            {bridgeErrorCopy(del.error)}
          </p>
        )}
      </ConfirmDialog>
    </div>
  );
}
