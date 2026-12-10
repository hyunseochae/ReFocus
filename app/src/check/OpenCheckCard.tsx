import { Button, Card, InlineAlert } from '../components/ui';
import { bridgeErrorCopy } from '../lib/copy';
import { useAction, useApi } from '../lib/hooks';

/**
 * Entry point to the detection check window from the main window (dashboard, before and
 * during a session). The window itself is separate; see `CheckApp`.
 */
export function OpenCheckCard({ sessionRunning }: { sessionRunning: boolean }) {
  const api = useApi();
  const open = useAction();
  return (
    <Card title="감지 확인" icon="eye">
      <p className="muted">
        {sessionRunning
          ? '지금 세션의 판정(눈 뜸 비율, 고개 각도, 보류 사유)을 별도 창에서 실시간으로 봅니다.'
          : '감지기가 내 얼굴을 제대로 읽는지 별도 창에서 확인합니다. 카메라만 켜고 판정만 보여 주며, 알림과 기록은 없습니다.'}
      </p>
      {open.error && (
        <InlineAlert tone="error" role="alert">
          {bridgeErrorCopy(open.error)}
        </InlineAlert>
      )}
      <div className="card__actions">
        <Button icon="eye" onClick={() => void open.run(() => api.call('window.show_check'))} pending={open.pending}>
          감지 확인 창 열기
        </Button>
      </div>
    </Card>
  );
}
