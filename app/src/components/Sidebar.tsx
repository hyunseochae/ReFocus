import type { Snapshot } from '../shared/contract';
import { navigate, type Route, type RouteName } from '../lib/router';
import { deriveStatus } from '../lib/status';
import { isActiveJob } from '../lib/jobs';
import { Icon, Logo, type IconName } from './Icons';
import { StatusPill } from './ui';

interface NavItem {
  to: string;
  label: string;
  icon: IconName;
  match: RouteName[];
}

const NAV: NavItem[] = [
  { to: '/', label: '대시보드', icon: 'dashboard', match: ['dashboard', 'setup', 'calibration', 'recovery'] },
  { to: '/notes', label: '복구 노트', icon: 'note', match: ['notes', 'note'] },
  { to: '/history', label: '학습 기록', icon: 'history', match: ['history'] },
  { to: '/pet', label: '펫', icon: 'pet', match: ['pet'] },
  { to: '/settings', label: '환경 설정', icon: 'settings', match: ['settings'] },
];

export function Sidebar({ snapshot, route, backendAlive }: { snapshot: Snapshot; route: Route; backendAlive: boolean }) {
  const status = deriveStatus(snapshot, backendAlive);
  const errorCount = snapshot.errors.length + (backendAlive ? 0 : snapshot.errors.some((e) => e.code === 'backend_down') ? 0 : 1);
  const activeJobs = snapshot.jobs.filter(isActiveJob).length;

  return (
    <aside className="sidebar">
      <a
        className="sidebar__brand"
        href="#/"
        onClick={(e) => {
          e.preventDefault();
          navigate('/');
        }}
      >
        <Logo />
        <span className="sidebar__name">ReFocus</span>
      </a>

      <nav className="sidebar__nav" aria-label="주 메뉴">
        {NAV.map((item) => {
          const active = item.match.includes(route.name);
          const badge = item.to === '/notes' && snapshot.unseen_notes > 0 ? snapshot.unseen_notes : null;
          return (
            <a
              key={item.to}
              className={active ? 'nav-item is-active' : 'nav-item'}
              href={`#${item.to}`}
              aria-current={active ? 'page' : undefined}
              onClick={(e) => {
                e.preventDefault();
                navigate(item.to);
              }}
            >
              <Icon name={item.icon} />
              <span className="nav-item__label">{item.label}</span>
              {badge !== null && (
                <span className="nav-badge" aria-label={`새 노트 ${badge}개`}>
                  {badge > 99 ? '99+' : badge}
                </span>
              )}
            </a>
          );
        })}
      </nav>

      <div className="sidebar__foot">
        {activeJobs > 0 && (
          <a
            className="sidebar__jobs"
            href="#/recovery"
            onClick={(e) => {
              e.preventDefault();
              navigate('/recovery');
            }}
          >
            <Icon name="sparkle" size={16} />
            복구 작업 {activeJobs}건 진행 중
          </a>
        )}
        <a
          className={route.name === 'errors' ? 'nav-item nav-item--sub is-active' : 'nav-item nav-item--sub'}
          href="#/errors"
          aria-current={route.name === 'errors' ? 'page' : undefined}
          onClick={(e) => {
            e.preventDefault();
            navigate('/errors');
          }}
        >
          <Icon name="alert" size={18} />
          <span className="nav-item__label">오류·연결</span>
          {errorCount > 0 ? (
            <span className="nav-badge nav-badge--error" aria-label={`해결할 문제 ${errorCount}건`}>
              {errorCount}
            </span>
          ) : (
            <span className="nav-item__quiet">문제 없음</span>
          )}
        </a>
        <div className="sidebar__status">
          <StatusPill tone={status.tone}>{status.label}</StatusPill>
          <p>{status.detail}</p>
        </div>
        {snapshot.build === 'dev' && <p className="sidebar__build">개발 빌드 · 시험 입력 사용 가능</p>}
      </div>
    </aside>
  );
}
