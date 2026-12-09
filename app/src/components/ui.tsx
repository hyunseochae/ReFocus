import { useEffect, useId, useRef } from 'react';
import type { ButtonHTMLAttributes, KeyboardEvent as ReactKeyboardEvent, ReactNode, Ref } from 'react';
import type { Tone } from '../lib/copy';
import { navigate } from '../lib/router';
import { Icon, type IconName } from './Icons';

function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(' ');
}

/* ───────────── Button ───────────── */

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'danger-ghost';
  size?: 'sm' | 'md' | 'lg';
  icon?: IconName;
  iconRight?: IconName;
  /** Disables the button and marks it busy. */
  pending?: boolean;
  block?: boolean;
  /** React 19: refs are plain props. */
  ref?: Ref<HTMLButtonElement>;
}

export function Button({
  variant = 'secondary',
  size = 'md',
  icon,
  iconRight,
  pending = false,
  block = false,
  disabled,
  className,
  children,
  type = 'button',
  ...rest
}: ButtonProps) {
  const iconSize = size === 'sm' ? 16 : size === 'lg' ? 20 : 18;
  return (
    <button
      type={type}
      className={cx('btn', `btn--${variant}`, `btn--${size}`, block && 'btn--block', className)}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
      {...rest}
    >
      {icon && <Icon name={icon} size={iconSize} />}
      <span>{children}</span>
      {iconRight && <Icon name={iconRight} size={iconSize} />}
    </button>
  );
}

/** A link styled as text that navigates inside the app. */
export function RouteLink({ to, children, className }: { to: string; children: ReactNode; className?: string }) {
  return (
    <a
      className={cx('link', className)}
      href={`#${to}`}
      onClick={(e) => {
        e.preventDefault();
        navigate(to);
      }}
    >
      {children}
    </a>
  );
}

/* ───────────── Layout ───────────── */

export function PageHeader({
  title,
  subtitle,
  actions,
  back,
  eyebrow,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  back?: { to: string; label: string };
  eyebrow?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div className="page-header__text">
        {back && (
          <RouteLink to={back.to} className="page-header__back">
            <Icon name="arrow-left" size={16} />
            {back.label}
          </RouteLink>
        )}
        {eyebrow && <div className="eyebrow">{eyebrow}</div>}
        <h1>{title}</h1>
        {subtitle && <p className="page-header__subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="page-header__actions">{actions}</div>}
    </header>
  );
}

export function Card({
  title,
  icon,
  aside,
  children,
  className,
  flush = false,
  as: Tag = 'section',
}: {
  title?: ReactNode;
  icon?: IconName;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
  flush?: boolean;
  as?: 'section' | 'div' | 'article';
}) {
  return (
    <Tag className={cx('card', flush && 'card--flush', className)}>
      {(title || aside) && (
        <div className="card__head">
          <h2 className="card__title">
            {icon && <Icon name={icon} size={18} />}
            {title}
          </h2>
          {aside && <div className="card__aside">{aside}</div>}
        </div>
      )}
      {children}
    </Tag>
  );
}

/* ───────────── Status ───────────── */

/** Colour + text, always together. */
export function Chip({ tone = 'neutral', icon, children }: { tone?: Tone; icon?: IconName; children: ReactNode }) {
  return (
    <span className={cx('chip', `chip--${tone}`)}>
      {icon && <Icon name={icon} size={14} />}
      {children}
    </span>
  );
}

export function StatusPill({ tone, children, large = false }: { tone: Tone; children: ReactNode; large?: boolean }) {
  return (
    <span className={cx('pill', `pill--${tone}`, large && 'pill--lg')}>
      <span className="pill__dot" aria-hidden="true" />
      {children}
    </span>
  );
}

export function InlineAlert({
  tone = 'neutral',
  title,
  children,
  action,
  icon,
  role,
}: {
  tone?: Tone;
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  icon?: IconName;
  role?: 'alert' | 'status';
}) {
  const fallbackIcon: IconName = tone === 'error' || tone === 'warning' ? 'alert' : tone === 'success' ? 'check' : 'info';
  return (
    <div className={cx('alert', `alert--${tone}`)} role={role}>
      <Icon name={icon ?? fallbackIcon} size={18} className="alert__icon" />
      <div className="alert__body">
        {title && <p className="alert__title">{title}</p>}
        {children && <div className="alert__text">{children}</div>}
      </div>
      {action && <div className="alert__action">{action}</div>}
    </div>
  );
}

export function EmptyState({ icon, title, children, action }: { icon: IconName; title: ReactNode; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty__icon">
        <Icon name={icon} size={26} />
      </div>
      <h2 className="empty__title">{title}</h2>
      {children && <div className="empty__body">{children}</div>}
      {action && <div className="empty__action">{action}</div>}
    </div>
  );
}

export function Loading({ label = '불러오는 중…' }: { label?: string }) {
  return (
    <p className="loading" role="status">
      {label}
    </p>
  );
}

export function KeyHint({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}

/** Definition row: label left, value right. */
export function Row({ label, children, hint }: { label: ReactNode; children: ReactNode; hint?: ReactNode }) {
  return (
    <div className="row">
      <div className="row__label">
        {label}
        {hint && <span className="row__hint">{hint}</span>}
      </div>
      <div className="row__value">{children}</div>
    </div>
  );
}

/* ───────────── Form controls ───────────── */

export function Toggle({
  checked,
  onChange,
  label,
  description,
  disabled = false,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <div className={cx('toggle', disabled && 'toggle--disabled')}>
      <div className="toggle__text">
        <span id={`${id}-l`} className="toggle__label">
          {label}
        </span>
        {description && (
          <span id={`${id}-d`} className="toggle__desc">
            {description}
          </span>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={`${id}-l`}
        aria-describedby={description ? `${id}-d` : undefined}
        disabled={disabled}
        className={cx('switch', checked && 'switch--on')}
        onClick={() => onChange(!checked)}
      >
        <span className="switch__thumb" aria-hidden="true" />
        <span className="switch__state">{checked ? '켜짐' : '꺼짐'}</span>
      </button>
    </div>
  );
}

export interface Option<T extends string | number> {
  value: T;
  label: ReactNode;
  hint?: ReactNode;
}

/** Radio group rendered as a segmented control (arrow keys work — these are real radios). */
export function Segmented<T extends string | number>({
  legend,
  options,
  value,
  onChange,
  disabled = false,
  hideLegend = false,
  cards = false,
}: {
  legend: string;
  options: readonly Option<T>[];
  value: T | null;
  onChange: (value: T) => void;
  disabled?: boolean;
  hideLegend?: boolean;
  /** Larger stacked cards with a hint line (S04 recording permission). */
  cards?: boolean;
}) {
  const name = useId();
  return (
    <fieldset className={cx('segmented', cards && 'segmented--cards')} disabled={disabled}>
      <legend className={hideLegend ? 'sr-only' : 'segmented__legend'}>{legend}</legend>
      <div className="segmented__options">
        {options.map((o) => (
          <label key={String(o.value)} className={cx('segmented__option', value === o.value && 'is-selected')}>
            <input type="radio" name={name} checked={value === o.value} onChange={() => onChange(o.value)} />
            <span className="segmented__label">{o.label}</span>
            {o.hint && <span className="segmented__hint">{o.hint}</span>}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function Field({ label, hint, error, children, htmlFor }: { label: ReactNode; hint?: ReactNode; error?: ReactNode; children: ReactNode; htmlFor?: string }) {
  return (
    <div className="field">
      <label className="field__label" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
      {hint && !error && <p className="field__hint">{hint}</p>}
      {error && (
        <p className="field__error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/** A real quantity (storage used vs. quota) — not a fake progress bar. */
export function Meter({ value, max, label, tone = 'primary' }: { value: number; max: number; label: string; tone?: Tone }) {
  const ratio = max > 0 ? Math.min(1, Math.max(0, value / max)) : 0;
  return (
    <div className="meter" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={max} aria-valuenow={Math.min(value, max)}>
      <div className={cx('meter__fill', `meter__fill--${tone}`)} style={{ width: `${ratio * 100}%` }} />
    </div>
  );
}

/* ───────────── Dialog ───────────── */

export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  cancelLabel = '취소',
  danger = false,
  pending = false,
  confirmDisabled = false,
  wide = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  danger?: boolean;
  pending?: boolean;
  /** Keeps the confirm button disabled until a precondition (e.g. typed scope) is met. */
  confirmDisabled?: boolean;
  wide?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const restoreRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    restoreRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // The safe choice gets the initial focus.
    cancelRef.current?.focus();
    return () => restoreRef.current?.focus();
  }, [open]);

  if (!open) return null;

  function onKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    if (e.key === 'Escape') {
      e.stopPropagation();
      if (!pending) onCancel();
      return;
    }
    if (e.key !== 'Tab') return;
    const focusable = panelRef.current?.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input:not([disabled])');
    if (!focusable || focusable.length === 0) return;
    const first = focusable[0]!;
    const last = focusable[focusable.length - 1]!;
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  return (
    <div className="dialog-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !pending && onCancel()}>
      <div ref={panelRef} className={wide ? 'dialog dialog--wide' : 'dialog'} role="alertdialog" aria-modal="true" aria-labelledby={titleId} onKeyDown={onKeyDown}>
        <h2 id={titleId} className="dialog__title">
          {title}
        </h2>
        <div className="dialog__body">{children}</div>
        <div className="dialog__actions">
          <Button ref={cancelRef} onClick={onCancel} disabled={pending}>
            {cancelLabel}
          </Button>
          <Button variant={danger ? 'danger' : 'primary'} onClick={onConfirm} pending={pending} disabled={confirmDisabled}>
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
