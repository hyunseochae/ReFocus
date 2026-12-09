import { Icon, Logo, type IconName } from '../components/Icons';
import { Ring } from '../components/Ring';
import { Button } from '../components/ui';
import { navigate } from '../lib/router';

const FLOW: { icon: IconName; title: string; body: string }[] = [
  { icon: 'eye', title: '징후 감지', body: '웹캠으로 눈 감김과 고개 떨굼의 시간 변화를 관찰합니다.' },
  { icon: 'bell', title: '각성 지원', body: '손목·휴대폰 진동으로 먼저 알리고, 이어지면 PC 화면으로 알립니다.' },
  { icon: 'note', title: '구간 복구', body: '놓쳤을 수 있는 구간의 원문과 원음을 근거와 함께 보여 줍니다.' },
];

const PROMISES: { icon: IconName; text: string }[] = [
  { icon: 'shield', text: '카메라 영상은 이 PC에서만 처리하고 저장하지 않습니다.' },
  { icon: 'mic', text: '녹음은 강의마다 허가 여부를 따로 확인합니다. 허가가 없으면 감지 전용으로 동작합니다.' },
  { icon: 'lock', text: '외부 요약은 기본으로 꺼져 있으며, 켜더라도 원음은 PC 밖으로 나가지 않습니다.' },
];

/** S01 — first run. */
export function Onboarding() {
  return (
    <div className="onboarding">
      <div className="onboarding__panel">
        <div className="onboarding__brand">
          <Logo size={32} />
          <span>ReFocus</span>
        </div>
        <h1 className="onboarding__title">
          잠깐 졸아도,
          <br />
          배움은 놓치지 않도록.
        </h1>
        <p className="onboarding__lead">
          오프라인 강의에서 깜빡 놓친 설명을 전체 녹음에서 찾아 헤매지 않도록, 놓쳤을 가능성이 있는 구간의 시작점과 근거를 제시합니다.
        </p>

        <ol className="flow">
          {FLOW.map((step, i) => (
            <li key={step.title} className="flow__step">
              <span className="flow__icon">
                <Icon name={step.icon} size={20} />
              </span>
              <div>
                <p className="flow__title">
                  <span className="flow__index">{i + 1}</span>
                  {step.title}
                </p>
                <p className="flow__body">{step.body}</p>
              </div>
            </li>
          ))}
        </ol>

        <div className="onboarding__actions">
          <Button variant="primary" size="lg" iconRight="arrow-right" onClick={() => navigate('/setup')} autoFocus>
            처음 설정 시작
          </Button>
          <span className="muted">기기 연결 → 개인 보정 순서로 3분 정도 걸립니다.</span>
        </div>
      </div>

      <aside className="onboarding__side" aria-label="개인정보 원칙">
        <Ring size={220} stroke={16} tone="primary">
          <div className="onboarding__ring-text">
            <Icon name="shield" size={28} />
            <span>로컬 우선</span>
          </div>
        </Ring>
        <ul className="promises">
          {PROMISES.map((p) => (
            <li key={p.text}>
              <Icon name={p.icon} size={18} />
              <span>{p.text}</span>
            </li>
          ))}
        </ul>
        <p className="onboarding__fine">
          ReFocus가 표시하는 것은 관찰된 징후입니다. 수면 진단이나 학습 능력 평가가 아닙니다.
        </p>
      </aside>
    </div>
  );
}
