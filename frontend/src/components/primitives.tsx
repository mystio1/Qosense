/** Small presentational building blocks shared by every page. */

import {
  type ButtonHTMLAttributes,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react';
import {
  AlertTriangle,
  Check,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Info,
  X,
} from 'lucide-react';

import type { DataMode, SafetyCheck } from '@/api/types';
import { NOT_MEASURED } from '@/lib/format';
import { modeBadgeClass } from '@/lib/colors';

export type Tone = 'muted' | 'success' | 'warning' | 'critical';

const ICON = { size: 16, strokeWidth: 1.75 } as const;

export function Badge({
  children,
  tone = 'muted',
  dot = false,
  title,
}: {
  children: ReactNode;
  tone?: Tone;
  dot?: boolean;
  title?: string;
}) {
  return (
    <span className={`badge badge--${tone}`} title={title}>
      {dot && <span className="badge__dot" aria-hidden="true" />}
      {children}
    </span>
  );
}

export const DATA_MODE_EXPLAINED: Record<DataMode, string> = {
  SIMULATION: 'Computed by the built-in simulator. No real network is involved.',
  REPLAY: 'A recorded laboratory run, played back exactly as it happened.',
  LIVE: 'Measured now on the connected Ubuntu Linux laboratory.',
};

/**
 * The data-mode chip. Wherever run data is shown, it says where it came from,
 * so simulated values are never mistaken for measurements from a real link.
 */
export function DataModeBadge({ mode, title }: { mode: DataMode; title?: string }) {
  return (
    <span className={modeBadgeClass(mode)} title={title ?? DATA_MODE_EXPLAINED[mode]}>
      <span className="badge__dot" aria-hidden="true" />
      {mode}
    </span>
  );
}

export function Panel({
  title,
  step,
  hint,
  actions,
  children,
  flush = false,
  style,
  className,
  tour,
}: {
  title: string;
  step?: number;
  hint?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  flush?: boolean;
  style?: CSSProperties;
  className?: string;
  /** Names this panel as a stop on the page's guided tour. */
  tour?: string;
}) {
  return (
    <section
      className={`panel${flush ? ' panel--flush' : ''}${className ? ` ${className}` : ''}`}
      style={style}
      data-tour={tour}
    >
      <header className="panel__head">
        <h2 className="panel__title">
          {step !== undefined && <span className="panel__step">{step}.</span>}
          {title}
        </h2>
        {(hint || actions) && (
          <div className="panel__aside">
            {hint && <span className="panel__hint">{hint}</span>}
            {actions}
          </div>
        )}
      </header>
      <div className="panel__body">{children}</div>
    </section>
  );
}

export function StatTile({
  label,
  value,
  unit,
  note,
  accent,
  icon,
  text = false,
  hint,
}: {
  label: string;
  value: string;
  unit?: string;
  note?: ReactNode;
  /** A status colour for the value; omit for plain ink. */
  accent?: string;
  icon?: ReactNode;
  /** A word rather than a number: set smaller and allowed to wrap. */
  text?: boolean;
  /** A one-sentence explanation shown on hover. */
  hint?: string;
}) {
  const unavailable = value === NOT_MEASURED;
  const classes = ['stat-tile__value'];
  if (text) classes.push('stat-tile__value--text');
  if (unavailable) classes.push('stat-tile__value--empty');
  return (
    <div className="stat-tile" title={hint}>
      <span className="stat-tile__label">
        {icon}
        {label}
      </span>
      <span
        className={classes.join(' ')}
        title={text ? value : undefined}
        style={!unavailable && accent ? { color: accent } : undefined}
      >
        {value}
        {unit && !unavailable && <span className="stat-tile__unit">{unit}</span>}
      </span>
      {note && <span className="stat-tile__note">{note}</span>}
    </div>
  );
}

export function KeyValue({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {rows.map(([key, value]) => (
        <div key={key} style={{ display: 'contents' }}>
          <dt>{key}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Bar({ value, max, color }: { value: number; max: number; color: string }) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  return (
    <div className="bar" role="presentation">
      <div className="bar__fill" style={{ width: `${pct}%`, background: color }} />
    </div>
  );
}

export function EmptyState({
  title,
  hint,
  action,
}: {
  title: string;
  hint?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <span className="empty-state__title">{title}</span>
      {hint && <span>{hint}</span>}
      {action}
    </div>
  );
}

const NOTICE_ICON = {
  info: Info,
  warning: AlertTriangle,
  critical: CircleAlert,
  success: CircleCheck,
};

export function Notice({
  children,
  tone = 'info',
}: {
  children: ReactNode;
  tone?: 'info' | 'warning' | 'critical' | 'success';
}) {
  const Icon = NOTICE_ICON[tone];
  const className = tone === 'info' ? 'notice' : `notice notice--${tone}`;
  return (
    <div className={className} role={tone === 'critical' ? 'alert' : undefined}>
      <Icon className="notice__icon" {...ICON} aria-hidden="true" />
      <div>{children}</div>
    </div>
  );
}

/** Status in words, with an icon, so it never depends on colour alone. */
export function StatusText({ tone, children }: { tone: Tone; children: ReactNode }) {
  const Icon =
    tone === 'success' ? CircleCheck : tone === 'critical' ? CircleAlert : tone === 'warning' ? AlertTriangle : Info;
  return (
    <span className={`status-text status-text--${tone}`}>
      <Icon size={14} strokeWidth={2} aria-hidden="true" />
      {children}
    </span>
  );
}

export function CheckList({ checks }: { checks: SafetyCheck[] }) {
  if (checks.length === 0) {
    return <EmptyState title="No checks have run yet." />;
  }
  return (
    <ul className="check-list">
      {checks.map((check) => (
        <li className="check" key={check.name}>
          <span
            className={`check__mark ${check.passed ? 'check__mark--passed' : 'check__mark--failed'}`}
            aria-hidden="true"
          >
            {check.passed ? <Check size={16} strokeWidth={2} /> : <X size={16} strokeWidth={2} />}
          </span>
          <span>
            <span className="check__name">{check.name.replace(/_/g, ' ')}</span>
            <br />
            <span className="check__detail">{check.detail}</span>
          </span>
          <span className="sr-only">{check.passed ? 'passed' : 'failed'}</span>
        </li>
      ))}
    </ul>
  );
}

export function PathChain({ steps }: { steps: string[] }) {
  if (steps.length === 0) return <span className="faint small">No path reported.</span>;
  return (
    <div className="path-chain">
      {steps.map((step, index) => (
        // A path can pass the same kind of stage twice, so the position is part of the key.
        <span key={`${index}-${step}`} style={{ display: 'contents' }}>
          {index > 0 && (
            <span className="path-chain__arrow" aria-hidden="true">
              <ChevronRight size={12} strokeWidth={2} />
            </span>
          )}
          <span className="path-chain__step">{step}</span>
        </span>
      ))}
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions}
    </div>
  );
}

// ------------------------------------------------------------------ buttons

type ButtonVariant = 'primary' | 'accent' | 'secondary' | 'ghost' | 'danger';

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: 'md' | 'sm';
  /** Shows a spinner and `pendingLabel` while the action is in flight. */
  pending?: boolean;
  pendingLabel?: string;
  /** Why the button cannot be used, shown under it rather than hidden in a tooltip. */
  disabledReason?: string | null;
  icon?: ReactNode;
}

export function Button({
  variant = 'secondary',
  size = 'md',
  pending = false,
  pendingLabel,
  disabledReason,
  icon,
  children,
  disabled,
  className,
  type = 'button',
  ...rest
}: ButtonProps) {
  const helpId = useId();
  const classes = ['btn'];
  if (variant !== 'secondary') classes.push(`btn--${variant}`);
  if (size === 'sm') classes.push('btn--sm');
  if (className) classes.push(className);
  const blocked = Boolean(disabledReason);

  const button = (
    <button
      type={type}
      className={classes.join(' ')}
      disabled={disabled || pending || blocked}
      aria-busy={pending || undefined}
      aria-describedby={blocked ? helpId : undefined}
      {...rest}
    >
      {pending ? <span className="btn__spinner" aria-hidden="true" /> : icon}
      {pending && pendingLabel ? pendingLabel : children}
    </button>
  );

  if (!blocked) return button;
  return (
    <span className="button-with-help">
      {button}
      <span className="button-help" id={helpId}>
        {disabledReason}
      </span>
    </span>
  );
}

/**
 * A button that asks once more before an action that cannot be undone. The
 * first press changes its label; a second press within a few seconds confirms.
 */
export function ConfirmButton({
  onConfirm,
  confirmLabel,
  children,
  ...rest
}: Omit<ButtonProps, 'onClick'> & { onConfirm: () => void; confirmLabel: string }) {
  const [armed, setArmed] = useState(false);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  return (
    <Button
      {...rest}
      variant={armed ? 'danger' : rest.variant}
      onClick={() => {
        if (armed) {
          window.clearTimeout(timer.current);
          setArmed(false);
          onConfirm();
          return;
        }
        setArmed(true);
        timer.current = window.setTimeout(() => setArmed(false), 4000);
      }}
      onBlur={() => setArmed(false)}
    >
      {armed ? confirmLabel : children}
    </Button>
  );
}

// --------------------------------------------------------------------- tabs

export interface TabItem {
  id: string;
  label: string;
}

/**
 * Accessible tabs: arrow keys move between tabs, Home and End jump to the
 * ends, and only the selected tab is in the tab order.
 */
export function Tabs({
  items,
  selected,
  onSelect,
  label,
  children,
}: {
  items: TabItem[];
  selected: string;
  onSelect: (id: string) => void;
  label: string;
  children: ReactNode;
}) {
  const baseId = useId();
  const listRef = useRef<HTMLDivElement>(null);

  const focusTab = (index: number) => {
    const next = items[(index + items.length) % items.length];
    onSelect(next.id);
    const button = listRef.current?.querySelector<HTMLButtonElement>(
      `[data-tab-id="${CSS.escape(next.id)}"]`,
    );
    button?.focus();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (event.key === 'ArrowRight') focusTab(index + 1);
    else if (event.key === 'ArrowLeft') focusTab(index - 1);
    else if (event.key === 'Home') focusTab(0);
    else if (event.key === 'End') focusTab(items.length - 1);
    else return;
    event.preventDefault();
  };

  return (
    <div className="tabs">
      <div className="tabs__list" role="tablist" aria-label={label} ref={listRef}>
        {items.map((item, index) => {
          const active = item.id === selected;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              id={`${baseId}-tab-${item.id}`}
              data-tab-id={item.id}
              aria-selected={active}
              aria-controls={`${baseId}-panel`}
              tabIndex={active ? 0 : -1}
              className="tabs__tab"
              onClick={() => onSelect(item.id)}
              onKeyDown={(event) => onKeyDown(event, index)}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      <div
        className="tabs__panel"
        role="tabpanel"
        id={`${baseId}-panel`}
        aria-labelledby={`${baseId}-tab-${selected}`}
      >
        {children}
      </div>
    </div>
  );
}

// --------------------------------------------------------------- data table

export interface Column<Row> {
  key: string;
  header: ReactNode;
  cell: (row: Row) => ReactNode;
  numeric?: boolean;
}

export function DataTable<Row>({
  columns,
  rows,
  rowKey,
  empty,
  caption,
}: {
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  empty?: ReactNode;
  caption?: string;
}) {
  if (rows.length === 0 && empty) return <>{empty}</>;
  return (
    <div className="table-wrap">
      <table className="data">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} scope="col" className={column.numeric ? 'num' : undefined}>
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)}>
              {columns.map((column) => (
                <td key={column.key} className={column.numeric ? 'num' : undefined}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
