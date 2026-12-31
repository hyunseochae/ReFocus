import { useEffect, useRef, useState } from 'react';
import { READ_AWAY_ERRORS, type AppError, type AppErrorCode, type Snapshot } from '../shared/contract';
import { Icon } from '../components/Icons';
import { Button, Card, Chip, EmptyState, PageHeader } from '../components/ui';
import { appErrorCopy } from '../lib/copy';
import { useApi, useStoreState } from '../lib/hooks';
import { navigate } from '../lib/router';
import { formatDateTime } from '../lib/time';

/** Whether the window is on screen. A window hidden to the tray shows nothing to anybody. */
function useWindowVisible(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState === 'visible');
  useEffect(() => {
    const update = () => setVisible(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', update);
    return () => document.removeEventListener('visibilitychange', update);
  }, []);
  return visible;
}

function ErrorCard({ error, read = false }: { error: AppError; read?: boolean }) {
  const copy = appErrorCopy(error.code);
  return (
    <Card
      as="article"
      title={copy.title}
      icon="alert"
      className={`error-card error-card--${copy.tone}`}
      aside={read ? <Chip icon="check">확인함</Chip> : <Chip tone={copy.tone}>{copy.tone === 'error' ? '조치 필요' : '확인 필요'}</Chip>}
    >
      <p className="card__lead">{copy.what}</p>
      <p className="error-card__since">
        {formatDateTime(error.since_utc, true)}부터{error.detail ? ` · ${error.detail}` : ''}
      </p>
      {read && <p className="muted">이미 끝난 일을 알리는 항목입니다. 확인하셨으므로 이 화면을 나가면 목록에서 사라집니다.</p>}
      <div className="impact">
        <div className="impact__col impact__col--affected">
          <h3>영향받는 기능</h3>
          <ul>
            {copy.affected.map((item) => (
              <li key={item}>
                <Icon name="x" size={14} />
                {item}
              </li>
            ))}
          </ul>
        </div>
        <div className="impact__col impact__col--retained">
          <h3>계속 동작하는 기능</h3>
          <ul>
            {copy.retained.map((item) => (
              <li key={item}>
                <Icon name="check" size={14} />
                {item}
              </li>
            ))}
          </ul>
        </div>
      </div>
      <h3 className="subhead">복구 방법</h3>
      <ol className="guide">
        {copy.steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      {copy.action && (
        <div className="card__actions">
          <Button variant="primary" iconRight="arrow-right" onClick={() => navigate(copy.action!.route)}>
            {copy.action.label}
          </Button>
        </div>
      )}
    </Card>
  );
}

/** S15 — errors and connection failures: what is affected, what keeps working, how to recover. */
export function Errors({ snapshot }: { snapshot: Snapshot }) {
  const api = useApi();
  const { backendAlive } = useStoreState();
  const visible = useWindowVisible();
  // Reports read on this visit (DEC-057). The backend lets go of them at once, so the count in
  // the sidebar clears; they stay on this page until the user leaves it, so that an entry does
  // not vanish while it is being read.
  const [read, setRead] = useState<AppError[]>([]);
  const told = useRef(new Set<AppErrorCode>());

  const reports = snapshot.errors.filter((e) => READ_AWAY_ERRORS.includes(e.code));
  const reportKey = reports.map((e) => `${e.code}@${e.since_utc}`).join(' ');
  useEffect(() => {
    if (!visible) return;
    const fresh = reports.filter((e) => !told.current.has(e.code));
    if (fresh.length === 0) return;
    setRead((old) => [...old.filter((o) => !fresh.some((f) => f.code === o.code)), ...fresh]);
    for (const e of fresh) {
      told.current.add(e.code);
      // Not answered (backend gone): the entry stays listed and is acknowledged on a later visit.
      api.call('errors.dismiss', { code: e.code }).catch(() => undefined);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, reportKey]);

  // "확인함" is said only of an entry the backend has really let go of.
  const gone = read.filter((r) => !snapshot.errors.some((e) => e.code === r.code));
  const goneCodes = new Set(gone.map((e) => e.code));
  const errors: AppError[] = [...snapshot.errors, ...gone];
  if (!backendAlive && !errors.some((e) => e.code === 'backend_down')) {
    errors.unshift({ code: 'backend_down', since_utc: new Date().toISOString(), detail: null });
  }

  return (
    <div className="page page--narrow">
      <PageHeader title="오류 및 연결" subtitle="문제가 생기면 무엇이 멈췄고 무엇이 계속 동작하는지, 어떻게 되돌리는지 알려 드립니다." />

      {errors.length === 0 ? (
        <Card>
          <EmptyState icon="shield" title="현재 감지된 문제가 없습니다">
            장치 연결, 알림 요청, 복구 작업, 저장 공간에서 확인된 오류가 없습니다.
          </EmptyState>
        </Card>
      ) : (
        <div className="stack">
          {errors.map((error) => (
            <ErrorCard key={error.code} error={error} read={goneCodes.has(error.code)} />
          ))}
        </div>
      )}

      <Card title="'요청 실패'와 '기기 미수신'은 다릅니다" icon="phone">
        <div className="compare">
          <div>
            <h3>푸시 요청 실패</h3>
            <p>알림 요청이 Pushover 서버에 접수되지 않은 경우입니다. 앱이 알 수 있으며 이 화면에 표시합니다. 원인은 주로 인터넷 연결이나 키입니다.</p>
          </div>
          <div>
            <h3>기기 미수신 · 무진동</h3>
            <p>
              요청은 접수됐지만 iPhone·Watch에 표시되지 않았거나 진동하지 않은 경우입니다. 집중 모드·햅틱 설정·착용 상태의 영향을 받으며,{' '}
              <strong>앱은 이를 알아낼 수 없습니다.</strong> 직접 관찰해 기기 연결 화면에 기록하세요.
            </p>
          </div>
        </div>
        <p className="muted">모바일 알림이 어느 쪽으로 실패하든, 졸음 징후가 이어지면 +20초에 PC 경고가 독립적으로 표시됩니다.</p>
      </Card>
    </div>
  );
}
