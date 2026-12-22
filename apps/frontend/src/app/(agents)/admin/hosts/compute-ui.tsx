'use client';

import { useEffect, useId, useRef, type ReactNode, type Ref, type SyntheticEvent } from 'react';

import type {
  BlockedReason,
  ComputeAllocation,
  ComputeField,
  ComputeOperation,
} from '@/lib/api/compute';
import { Select } from '@/components/ui/Select';

import { BackArrow, FINE_PRINT, SECTION_HEADING, Status, type StatusTone } from '../console';
import { SETTING_LABEL, SETTING_ROW } from '../settings/settingRows';
import { Time } from '../shared';

/** A line a form or a panel says about itself, in the warning ink: the console's. */
export { WARNING_TEXT } from '../console';

export const inputClass =
  'ui-input w-full disabled:cursor-not-allowed disabled:opacity-50 aria-[invalid=true]:border-status-error';
export const buttonClass = 'ui-button ui-button-secondary';
export const primaryClass = 'ui-button ui-button-primary';
/** Opens the confirmation of something that can't be undone. */
export const dangerClass = 'ui-button ui-button-secondary text-status-error';
/** Confirms it. */
export const confirmDangerClass = 'ui-button ui-button-danger';

/**
 * A form's `onInvalid`: open each collapsed section around a control the
 * browser refuses. A control inside a closed `<details>` cannot be focused, so
 * the browser would show no message and the submit would silently do nothing.
 */
export function revealInvalidControl(event: SyntheticEvent<HTMLFormElement>) {
  let section = event.target instanceof Element ? event.target.closest('details') : null;
  while (section) {
    section.open = true;
    section = section.parentElement?.closest('details') ?? null;
  }
}

/** One row of a form that is not a labelled field: a tick box, a note or a choice. */
export const FORM_ROW = 'border-t border-border/60 py-3.5 first:border-t-0';

/** A tick box with its words, as a form row. */
export const CHECK_ROW = `${FORM_ROW} flex items-start gap-3 text-sm leading-6 text-foreground`;

/** A link inside a sentence. */
export const TEXT_LINK =
  'ui-focus-ring rounded text-accent underline underline-offset-2 hover:text-accent-hover';

/**
 * A switch between a panel's views: underlined, as the admin pages' view tabs
 * are, and marked by `aria-pressed` because each is a button.
 */
export const PRESSED_TABS = 'flex flex-wrap gap-x-5 border-b border-border';
export const PRESSED_TAB =
  '-mb-px inline-flex min-h-11 items-center border-b-2 border-transparent text-sm text-secondary transition-colors hover:text-foreground aria-pressed:border-accent aria-pressed:font-medium aria-pressed:text-foreground';

/**
 * One section of a panel or a form: a heading with its actions at the far
 * end, a hairline, then its content. Drawn as the admin detail pages' sections
 * are, with the heading one level down because a panel's title is the `h2`.
 */
export function PanelSection({
  title,
  label = title,
  note,
  actions,
  className = '',
  children,
}: {
  title: string;
  /** The section's accessible name, when it is not its heading. */
  label?: string;
  note?: ReactNode;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section aria-label={label} className={`min-w-0 ${className}`}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border pb-2">
        <div className="min-w-0 flex-1">
          <h3 className={SECTION_HEADING}>{title}</h3>
          {note ? <p className={FINE_PRINT}>{note}</p> : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      <div className="pt-1">{children}</div>
    </section>
  );
}

export function Panel({
  title,
  status,
  onClose,
  onBack,
  titleRef,
  actions,
  children,
}: {
  title: string;
  /** The state of what the panel is about, beside its name. */
  status?: ReactNode;
  onClose: () => void;
  onBack?: () => void;
  titleRef?: Ref<HTMLHeadingElement>;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (typeof element.showModal === 'function') element.showModal();
    else element.setAttribute('open', '');
    return () => {
      element.close?.();
      // React has already taken the dialog off the page when this runs, so the
      // browser restores no focus and a keyboard user is left on <body>. Put
      // it back on what opened the panel, unless something else took it.
      const lost = document.activeElement === null || document.activeElement === document.body;
      if (lost && opener?.isConnected) opener.focus();
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-label={title}
      onCancel={onClose}
      // The entrance starts when `showModal` first displays the dialog. Its
      // backdrop is the scrim.
      className="ui-dialog-panel backdrop:ui-scrim m-auto max-h-[calc(100dvh-1rem)] w-[min(46rem,calc(100vw-1rem))] max-w-none overflow-y-auto rounded-xl border border-border bg-surface p-0 text-foreground shadow-xl sm:max-h-[calc(100dvh-2rem)] sm:w-[min(46rem,calc(100vw-2rem))]"
    >
      <div className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-border bg-surface px-4 py-3 sm:px-6">
        <div className="min-w-0 py-0.5 [@media(pointer:coarse)]:py-2">
          {onBack && (
            <button type="button" className="ui-button ui-button-ghost mb-2 -ml-3" onClick={onBack}>
              <BackArrow />
              Back
            </button>
          )}
          <h2
            ref={titleRef}
            tabIndex={titleRef ? -1 : undefined}
            className="ui-focus-ring break-words rounded text-[1.375rem] font-semibold leading-7 tracking-[-0.02em] text-foreground"
          >
            {title}
          </h2>
          {status ? <div className="mt-1 text-sm leading-5 text-foreground">{status}</div> : null}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {actions}
          <button
            className="ui-icon-button ui-button-ghost"
            type="button"
            onClick={onClose}
            aria-label="Close panel"
          >
            <svg
              aria-hidden="true"
              viewBox="0 0 20 20"
              className="h-5 w-5"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.5"
            >
              <path d="m5 5 10 10M5 15 15 5" />
            </svg>
          </button>
        </div>
      </div>
      <div className="p-4 sm:p-6">{children}</div>
    </dialog>
  );
}

export function Reasons({ reasons }: { reasons: BlockedReason[] }) {
  if (!reasons.length) return null;
  return (
    <ul className="mt-3 space-y-1 text-sm leading-6 text-status-warning">
      {reasons.map((reason, index) => (
        <li key={`${reason.code}-${index}`}>{reason.message}</li>
      ))}
    </ul>
  );
}

export function ErrorNotice({ error }: { error: string | null }) {
  return error ? (
    <p role="alert" className="my-3 break-words text-sm leading-6 text-status-error">
      {error}
    </p>
  ) : null;
}

/**
 * A labelled field as a form row: the label on one side, the field on the
 * other, a hairline between rows. The label wraps the field, so its text names
 * it; `help` and `error` sit under the field, outside the label, and the
 * field points at them with `aria-describedby`.
 */
export function Field({
  label,
  help,
  children,
}: {
  label: string;
  /** What sits under the field: its help, and its error. */
  help?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className={`${SETTING_ROW} text-sm text-foreground`}>
      <label className="contents">
        <span className={`${SETTING_LABEL} sm:pt-1.5 [@media(pointer:coarse)]:sm:pt-3`}>
          {label}
        </span>
        <span className="min-w-0">{children}</span>
      </label>
      {help ? <div className="min-w-0 sm:col-start-2">{help}</div> : null}
    </div>
  );
}

export function initialFields(fields: ComputeField[]): Record<string, string> {
  return Object.fromEntries(
    fields.map((field) => [
      field.key,
      field.default === undefined
        ? ''
        : field.type === 'json'
          ? JSON.stringify(field.default, null, 2)
          : field.type === 'string_list' && Array.isArray(field.default)
            ? field.default.join('\n')
            : String(field.default),
    ]),
  );
}

export function parseStringList(value: string): string[] {
  return [
    ...new Set(
      value
        .split(/[,\r\n]+/)
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  ];
}

export class ProviderFieldError extends Error {
  constructor(
    public field: string,
    message: string,
  ) {
    super(message);
  }
}

export function parseFields(
  fields: ComputeField[],
  values: Record<string, string>,
): Record<string, unknown> {
  return Object.fromEntries(
    fields
      .filter((field) =>
        field.type === 'string_list' ? values[field.key] !== undefined : values[field.key]?.trim(),
      )
      .map((field) => {
        const raw = values[field.key];
        if (field.max_length !== undefined && raw.length > field.max_length) {
          throw new ProviderFieldError(
            field.key,
            `${field.label} must be ${field.max_length} characters or fewer.`,
          );
        }
        if (field.type === 'json') {
          try {
            return [field.key, JSON.parse(raw)];
          } catch {
            throw new ProviderFieldError(field.key, `${field.label} must contain valid JSON.`);
          }
        }
        if (field.type === 'string_list') return [field.key, parseStringList(raw)];
        return [field.key, field.type === 'number' ? Number(raw) : raw];
      }),
  );
}

export function ProviderFields({
  fields,
  values,
  onChange,
  errors = {},
}: {
  fields: ComputeField[];
  values: Record<string, string>;
  onChange: (values: Record<string, string>) => void;
  errors?: Record<string, string>;
}) {
  const id = useId();
  return (
    <>
      {fields.map((field) => {
        const isTextArea = ['json', 'textarea', 'string_list'].includes(field.type);
        const common = {
          className: inputClass,
          'aria-invalid': Boolean(errors[field.key]) || undefined,
          'aria-describedby':
            [
              field.description && `${id}-${field.key}-help`,
              errors[field.key] && `${id}-${field.key}-error`,
            ]
              .filter(Boolean)
              .join(' ') || undefined,
          required: field.required,
          value: values[field.key] ?? '',
          onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
            onChange({ ...values, [field.key]: event.target.value }),
        };
        return (
          <Field
            key={field.key}
            label={field.label}
            help={
              (field.description || errors[field.key]) && (
                <>
                  {field.description && (
                    <span
                      id={`${id}-${field.key}-help`}
                      className="block text-xs leading-5 text-secondary"
                    >
                      {field.description}
                    </span>
                  )}
                  {errors[field.key] && (
                    <span
                      id={`${id}-${field.key}-error`}
                      role="alert"
                      className="block text-xs leading-5 text-status-error"
                    >
                      {errors[field.key]}
                    </span>
                  )}
                </>
              )
            }
          >
            <>
              {field.type === 'select' ? (
                <Select
                  className={common.className}
                  aria-invalid={common['aria-invalid']}
                  aria-describedby={common['aria-describedby']}
                  required={common.required}
                  value={common.value}
                  onValueChange={(next) => onChange({ ...values, [field.key]: next })}
                  options={[
                    { value: '', label: 'Select…' },
                    ...(field.options ?? []).map(({ value, label }) => ({ value, label })),
                  ]}
                />
              ) : isTextArea ? (
                <textarea {...common} rows={4} spellCheck={false} />
              ) : (
                <input
                  {...common}
                  type={field.type === 'number' ? 'number' : 'text'}
                  min={field.min}
                  max={field.max}
                  maxLength={field.max_length}
                  autoComplete="off"
                />
              )}
            </>
          </Field>
        );
      })}
    </>
  );
}

/** An absent provider resource that never existed: no identity or node was ever recorded. */
export function neverCreated(allocation: ComputeAllocation): boolean {
  return (
    allocation.state === 'absent' &&
    allocation.provider_id !== 'existing_ssh' &&
    !allocation.external_id &&
    allocation.nodes.length === 0
  );
}

/** How long ago something started, in whole minutes: "less than a minute", "6 min", "1h 5m". */
export function elapsedSince(value: string, now: number = Date.now()): string {
  const minutes = Math.floor((now - new Date(value).getTime()) / 60_000);
  if (minutes < 1) return 'less than a minute';
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

const IN_PROGRESS = new Set(['pending', 'running', 'waiting']);

export function remainingTime(value: string): string {
  const minutes = Math.ceil((new Date(value).getTime() - Date.now()) / 60_000);
  if (minutes <= 0) return 'Deadline passed';
  if (minutes < 60) return `${minutes}m remaining`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m remaining`;
}

const OPERATION_TONES: Record<string, StatusTone> = {
  pending: 'active',
  running: 'active',
  waiting: 'active',
  succeeded: 'good',
  blocked: 'warning',
  unknown: 'warning',
  failed: 'bad',
  cancelled: 'off',
};

/** The dot an operation's state takes wherever the console names one. */
export function operationTone(state: string): StatusTone {
  return OPERATION_TONES[state] ?? 'off';
}

export function OperationDetails({ operation }: { operation: ComputeOperation }) {
  return (
    <div className="space-y-3 break-words text-sm leading-6" aria-live="polite">
      <p className="font-semibold text-foreground">
        <Status tone={operationTone(operation.state)}>
          <span>
            {operation.kind}: {operation.state}
          </span>
        </Status>
      </p>
      <p>Current step: {operation.step}</p>
      {IN_PROGRESS.has(operation.state) && (
        <p>
          Started {elapsedSince(operation.created_at)} ago (<Time value={operation.created_at} />)
        </p>
      )}
      {operation.message && <p>{operation.message}</p>}
      {typeof operation.result?.target_expires_at === 'string' && (
        <p>
          Requested expiry: <Time value={operation.result.target_expires_at} />
        </p>
      )}
      {typeof operation.result?.actual_expires_at === 'string' && (
        <p>
          Observed expiry: <Time value={operation.result.actual_expires_at} />
        </p>
      )}
      {Boolean(operation.result?.checks) && typeof operation.result?.checks === 'object' && (
        <ul className="list-inside list-disc">
          {Object.entries(operation.result.checks ?? {}).map(([key, value]) => (
            <li key={key}>
              {typeof value === 'string'
                ? value
                : `${key.replaceAll('_', ' ')}: ${value ? 'passed' : 'not ready'}`}
            </li>
          ))}
        </ul>
      )}
      <Reasons reasons={operation.blocked_reasons} />
      <p className="text-xs text-muted">
        Last update: <Time value={operation.updated_at} fallback="Not observed" />
      </p>
      <p className="border-t border-border pt-3 text-xs text-secondary">
        You can close this panel. The operation will continue.
      </p>
    </div>
  );
}
