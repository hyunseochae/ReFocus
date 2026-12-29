import type { ReactNode, SVGProps } from 'react';

export type IconName =
  | 'dashboard'
  | 'note'
  | 'history'
  | 'settings'
  | 'alert'
  | 'camera'
  | 'mic'
  | 'phone'
  | 'watch'
  | 'play'
  | 'pause'
  | 'stop'
  | 'check'
  | 'x'
  | 'chevron-right'
  | 'arrow-left'
  | 'arrow-right'
  | 'trash'
  | 'shield'
  | 'eye'
  | 'moon'
  | 'refresh'
  | 'info'
  | 'key'
  | 'bell'
  | 'clock'
  | 'wave'
  | 'sparkle'
  | 'flask'
  | 'lock'
  | 'disk'
  | 'minus'
  | 'link'
  | 'pet';

const PATHS: Record<IconName, ReactNode> = {
  // The expression LCD: a small screen with two eyes.
  pet: (
    <>
      <rect x="3.75" y="6.75" width="16.5" height="10.5" rx="3.5" />
      <path d="M9.25 10.5v3M14.75 10.5v3" />
    </>
  ),
  dashboard: (
    <>
      <circle cx="12" cy="12" r="8.25" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  note: (
    <>
      <path d="M7 3.75h7.5L19 8.25v11a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4.75a1 1 0 0 1 1-1Z" />
      <path d="M14.25 3.75v4.5H19M9 12.5h6M9 16h4.5" />
    </>
  ),
  history: (
    <>
      <path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 8.9" />
      <path d="M4.5 4.75V9h4.25M12 8v4.25l2.75 1.75" />
    </>
  ),
  settings: (
    <>
      <path d="M4.5 7.5h8M16.5 7.5h3M4.5 16.5h3M11.5 16.5h8" />
      <circle cx="14.5" cy="7.5" r="2" />
      <circle cx="9.5" cy="16.5" r="2" />
    </>
  ),
  alert: (
    <>
      <path d="M12 4.5 20.25 19H3.75L12 4.5Z" />
      <path d="M12 10v4.25M12 16.6v.15" />
    </>
  ),
  camera: (
    <>
      <rect x="3.75" y="6.75" width="12" height="10.5" rx="2" />
      <path d="m15.75 10.5 4.5-2.5v8l-4.5-2.5" />
    </>
  ),
  mic: (
    <>
      <rect x="9" y="3.75" width="6" height="10.5" rx="3" />
      <path d="M5.75 11.5a6.25 6.25 0 0 0 12.5 0M12 17.75v2.5M9 20.25h6" />
    </>
  ),
  phone: (
    <>
      <rect x="7" y="3.25" width="10" height="17.5" rx="2.25" />
      <path d="M10.75 17.75h2.5" />
    </>
  ),
  watch: (
    <>
      <rect x="7.25" y="7.25" width="9.5" height="9.5" rx="2.5" />
      <path d="M9.25 7.25 9.9 3.75h4.2l.65 3.5M9.25 16.75l.65 3.5h4.2l.65-3.5M12 10.25V12l1.25.9" />
    </>
  ),
  play: <path d="M8.25 5.75v12.5L18.5 12 8.25 5.75Z" />,
  pause: <path d="M8.75 5.75v12.5M15.25 5.75v12.5" />,
  stop: <rect x="6.75" y="6.75" width="10.5" height="10.5" rx="1.75" />,
  check: <path d="m5.25 12.5 4.25 4.25 9.25-9.5" />,
  x: <path d="m6.5 6.5 11 11M17.5 6.5l-11 11" />,
  'chevron-right': <path d="m9.5 6 6 6-6 6" />,
  'arrow-left': <path d="M19 12H5.5M11 6.25 5.25 12 11 17.75" />,
  'arrow-right': <path d="M5 12h13.5M13 6.25 18.75 12 13 17.75" />,
  trash: (
    <>
      <path d="M4.75 7.25h14.5M9.5 7.25V4.75h5v2.5M6.75 7.25l.75 12h9l.75-12" />
      <path d="M10.25 10.75v5M13.75 10.75v5" />
    </>
  ),
  shield: (
    <>
      <path d="M12 3.75 5 6.5v5.25c0 4 2.9 7.2 7 8.5 4.1-1.3 7-4.5 7-8.5V6.5l-7-2.75Z" />
      <path d="m9 12 2.25 2.25L15.25 10" />
    </>
  ),
  eye: (
    <>
      <path d="M2.75 12S6 5.75 12 5.75 21.25 12 21.25 12 18 18.25 12 18.25 2.75 12 2.75 12Z" />
      <circle cx="12" cy="12" r="2.75" />
    </>
  ),
  moon: <path d="M19.5 14.25A7.75 7.75 0 0 1 9.75 4.5a7.75 7.75 0 1 0 9.75 9.75Z" />,
  refresh: (
    <>
      <path d="M19.25 12a7.25 7.25 0 0 1-12.6 4.9M4.75 12a7.25 7.25 0 0 1 12.6-4.9" />
      <path d="M17.5 3.5v3.75h-3.75M6.5 20.5v-3.75h3.75" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="8.25" />
      <path d="M12 11v5M12 7.75v.15" />
    </>
  ),
  key: (
    <>
      <circle cx="8" cy="15.5" r="3.75" />
      <path d="m10.75 12.75 8-8M15.5 8l2.5 2.5M18 5.5l1.75 1.75" />
    </>
  ),
  bell: (
    <>
      <path d="M6.25 16.5V11a5.75 5.75 0 0 1 11.5 0v5.5l1.5 1.75H4.75l1.5-1.75Z" />
      <path d="M10 20.25a2.1 2.1 0 0 0 4 0" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.25" />
      <path d="M12 7.5v4.75l3 1.75" />
    </>
  ),
  wave: <path d="M3.75 12h2M8 8.25v7.5M11 5.25v13.5M14 8.75v6.5M17 10.25v3.5M19.75 12h.5" />,
  sparkle: (
    <>
      <path d="M11 4.5 12.6 9.4 17.5 11l-4.9 1.6L11 17.5l-1.6-4.9L4.5 11l4.9-1.6L11 4.5Z" />
      <path d="M18 15.5v4M16 17.5h4" />
    </>
  ),
  flask: (
    <>
      <path d="M9.5 3.75h5M10.25 3.75v5.5L5.1 18.2a1.4 1.4 0 0 0 1.2 2.05h11.4a1.4 1.4 0 0 0 1.2-2.05l-5.15-8.95v-5.5" />
      <path d="M7.75 14.5h8.5" />
    </>
  ),
  lock: (
    <>
      <rect x="5.75" y="10.75" width="12.5" height="9" rx="2" />
      <path d="M8.5 10.75V8a3.5 3.5 0 0 1 7 0v2.75" />
    </>
  ),
  disk: (
    <>
      <ellipse cx="12" cy="7" rx="7.25" ry="3" />
      <path d="M4.75 7v10c0 1.65 3.25 3 7.25 3s7.25-1.35 7.25-3V7M4.75 12c0 1.65 3.25 3 7.25 3s7.25-1.35 7.25-3" />
    </>
  ),
  minus: <path d="M6 12h12" />,
  link: (
    <>
      <path d="M10.5 13.5a3.75 3.75 0 0 0 5.3 0l2.75-2.75a3.75 3.75 0 0 0-5.3-5.3l-1 1" />
      <path d="M13.5 10.5a3.75 3.75 0 0 0-5.3 0l-2.75 2.75a3.75 3.75 0 0 0 5.3 5.3l1-1" />
    </>
  ),
};

interface IconProps extends Omit<SVGProps<SVGSVGElement>, 'name'> {
  name: IconName;
  size?: number;
}

/** Thin-line icon, 1.5 px stroke. Decorative by default — pair it with text. */
export function Icon({ name, size = 20, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {PATHS[name]}
    </svg>
  );
}

/** The ReFocus mark: a purple ring with a small inner dot. */
export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true" focusable="false">
      <circle cx="16" cy="16" r="11.5" stroke="#E6E3F8" strokeWidth="4" />
      <path d="M16 4.5a11.5 11.5 0 1 1-9.96 5.75" stroke="#6C5DD3" strokeWidth="4" strokeLinecap="round" />
      <circle cx="16" cy="16" r="3.25" fill="#8B7DFF" />
    </svg>
  );
}
