'use client';

import { useId } from 'react';

/**
 * The parts every settings page is laid out with.
 *
 * A page is a stack of sections. A section is a small label, an optional line
 * of help and one group. A group is the only bordered surface: a list of rows
 * divided by hairlines. Nothing bordered goes inside a group; what a row has
 * more to say opens under it, in `details`.
 */

/** A labelled part of a settings page. Its children are usually one `SettingsGroup`. */
export function SettingsSection({
  id,
  title,
  description,
  action,
  children,
  className = '',
}: {
  /** The heading's id, for a link that lands on this section. */
  id?: string;
  title?: React.ReactNode;
  description?: React.ReactNode;
  /** One quiet control beside the label: an Add button, a range select. */
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  const ownId = useId();
  const headingId = id ?? ownId;
  return (
    <section aria-labelledby={title ? headingId : undefined} className={`mt-10 ${className}`}>
      {title || action ? (
        <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-3 gap-y-1">
          {title ? (
            <h2 id={headingId} className="text-[13px] font-medium leading-5 text-secondary">
              {title}
            </h2>
          ) : (
            <span />
          )}
          {action ? <div className="flex flex-wrap items-center gap-2">{action}</div> : null}
        </div>
      ) : null}
      {description ? (
        <p className="mt-0.5 max-w-xl text-pretty text-[13px] leading-5 text-secondary">
          {description}
        </p>
      ) : null}
      {children}
    </section>
  );
}

/** The one bordered surface of a section: rows divided by hairlines. */
export function SettingsGroup({
  as: Tag = 'div',
  children,
  className = '',
  ...rest
}: {
  as?: 'div' | 'ul' | 'ol' | 'dl';
  children: React.ReactNode;
  className?: string;
} & Omit<React.HTMLAttributes<HTMLElement>, 'className' | 'children'>) {
  return (
    <Tag
      {...rest}
      className={`mt-3 divide-y divide-border overflow-hidden rounded-xl border border-border bg-surface ${className}`}
    >
      {children}
    </Tag>
  );
}

/**
 * One row of a group: what it is on the left, its state and controls on the
 * right. `details` is drawn under the row, inside it, for what opens in place.
 */
export function SettingsRow({
  as: Tag = 'div',
  title,
  titleId,
  description,
  descriptionId,
  mono = false,
  plain = false,
  fill = false,
  badge,
  children,
  details,
  className = '',
}: {
  as?: 'div' | 'li';
  title?: React.ReactNode;
  titleId?: string;
  description?: React.ReactNode;
  descriptionId?: string;
  /** The title is an identifier: a model ID, a host name. */
  mono?: boolean;
  /** The title is content, such as a saved memory, and not a setting's name. */
  plain?: boolean;
  /**
   * The right side takes the whole line where it wraps under the title: a
   * field in it can `grow`, and a chevron can sit at the end (`ml-auto`).
   */
  fill?: boolean;
  /** A small neutral tag after the title: "Default", "You". */
  badge?: React.ReactNode;
  /** State and controls, laid out on the right. */
  children?: React.ReactNode;
  details?: React.ReactNode;
  className?: string;
}) {
  const titleClass = mono
    ? 'font-mono text-[13px] leading-5'
    : `text-sm leading-5 ${plain ? '' : 'font-medium'}`;
  return (
    <Tag className={`bg-surface ${className}`}>
      <div className="flex min-h-[3.25rem] flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2.5">
        {/* Beside a `fill` side, whose share is 1, the title still takes the free width. */}
        <div className="min-w-0 flex-[999_1_14rem]">
          {title ? (
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span id={titleId} className={`min-w-0 break-words text-foreground ${titleClass}`}>
                {title}
              </span>
              {badge ? <SettingsBadge>{badge}</SettingsBadge> : null}
            </div>
          ) : null}
          {description ? (
            <div
              id={descriptionId}
              className={`max-w-lg text-pretty break-words text-[13px] leading-5 text-secondary ${title ? 'mt-0.5' : ''}`}
            >
              {description}
            </div>
          ) : null}
        </div>
        {children ? (
          <div
            className={`flex min-w-0 items-center gap-x-2.5 gap-y-1.5 ${fill ? 'grow' : 'flex-wrap'}`}
          >
            {children}
          </div>
        ) : null}
      </div>
      {details ? <div className="px-4 pb-4">{details}</div> : null}
    </Tag>
  );
}

/** What a section shows until it is read: its group, with one line that says so. */
export function SettingsLoading({ children }: { children: React.ReactNode }) {
  return (
    <SettingsGroup>
      <SettingsRow description={<span role="status">{children}</span>} />
    </SettingsGroup>
  );
}

/** A small neutral tag: a role, "Default", "New". */
export function SettingsBadge({ children }: { children: React.ReactNode }) {
  return (
    <span className="inline-flex h-[1.125rem] items-center rounded-[5px] bg-surface-hover px-1.5 text-xs font-medium text-foreground/80">
      {children}
    </span>
  );
}

export type StatusTone = 'success' | 'warning' | 'error' | 'neutral';

const DOT: Record<StatusTone, string> = {
  success: 'bg-status-success',
  warning: 'bg-status-warning',
  error: 'bg-status-error',
  neutral: 'bg-border-strong',
};

const STATUS_TEXT: Record<StatusTone, string> = {
  success: 'text-foreground/80',
  warning: 'text-status-warning',
  error: 'text-status-error',
  neutral: 'text-foreground/80',
};

/** A state in words, with a dot that repeats it in colour. */
export function StatusText({
  tone = 'neutral',
  dot = true,
  children,
  className = '',
}: {
  tone?: StatusTone;
  dot?: boolean;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 text-[13px] leading-5 ${STATUS_TEXT[tone]} ${className}`}
    >
      {dot ? (
        <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT[tone]}`} />
      ) : null}
      {children}
    </span>
  );
}

/**
 * The on/off control of every settings page.
 *
 * A button with `role="switch"`: name it with `aria-label` or
 * `aria-labelledby` (a row's `titleId`). `busy` keeps it focusable while a
 * change is being saved, and ignores presses until then.
 *
 * The thumb gives a little under a press and slides across on the snappy
 * spring, which a second press turns round from where the thumb is. The
 * press is a scale of the thumb alone, so nothing around the switch moves.
 */
export function Switch({
  checked,
  onChange,
  disabled = false,
  busy = false,
  ...aria
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  busy?: boolean;
  'aria-label'?: string;
  'aria-labelledby'?: string;
  'aria-describedby'?: string;
}) {
  return (
    <button
      {...aria}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-disabled={busy || undefined}
      disabled={disabled}
      onClick={() => {
        if (!busy) onChange(!checked);
      }}
      className="ui-focus-ring group group/switch relative inline-flex h-8 w-9 shrink-0 items-center rounded-full disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 [@media(pointer:coarse)]:justify-center"
    >
      <span
        aria-hidden="true"
        className={`flex h-5 w-9 items-center rounded-full p-0.5 transition-colors motion-reduce:transition-none ${checked ? 'bg-foreground' : 'bg-border-strong'}`}
      >
        <span
          className={`h-4 w-4 rounded-full bg-surface shadow-xs transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none group-[:active:not(:disabled):not([aria-disabled=true])]/switch:scale-90 ${checked ? 'translate-x-4' : ''}`}
        />
      </span>
    </button>
  );
}

/** The chevron of a row whose details open under it. */
export function DisclosureChevron({ open }: { open: boolean }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 12 12"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`h-3 w-3 shrink-0 text-muted transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none ${open ? 'rotate-180' : ''}`}
    >
      <path d="m3 4.5 3 3 3-3" />
    </svg>
  );
}
