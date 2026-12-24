import { cloneElement, useId, type ReactElement, type ReactNode } from 'react';

import { About } from './About';
import { ErrorText } from './ErrorText';

export const FIELD_LABEL = 'text-sm font-medium text-foreground';
export const FIELD_HINT = 'break-words text-xs leading-5 text-secondary';

const RULE = 'border-t border-border/60 py-3.5 first:border-t-0';

/** Where a field's label sits. The rows also set out what is not a field, such as a fieldset. */
export const FIELD_LAYOUT = {
  /** Over the control. */
  stacked: 'min-w-0 space-y-1.5',
  /** Over the control, with a hairline between fields. */
  divided: `min-w-0 space-y-1.5 ${RULE} first:pt-1`,
  /** Beside a wide control, with a hairline between rows. */
  row: `grid items-start gap-x-8 gap-y-2 ${RULE} first:pt-1 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]`,
  /** A setting: its words take the free width, its control a column at the end. */
  setting: `grid items-start gap-x-8 gap-y-2 ${RULE} sm:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]`,
  /** In a toolbar: small and quiet, on the control's line. */
  inline: 'flex min-w-0 items-center gap-2',
} as const;

export type FieldLayout = keyof typeof FIELD_LAYOUT;

/** What ties a control to its label, hint and error. */
export interface FieldControl {
  id: string;
  'aria-describedby': string | undefined;
  'aria-invalid': boolean | undefined;
}

type ControlElement = ReactElement<Partial<Record<keyof FieldControl, unknown>>>;

function joined(...ids: unknown[]): string | undefined {
  return ids.filter(Boolean).join(' ') || undefined;
}

function FieldName({
  id,
  label,
  mark,
  about,
  action,
  className,
}: {
  id: string;
  label: ReactNode;
  mark?: ReactNode;
  about?: ReactNode;
  action?: ReactNode;
  className: string;
}) {
  const name = (
    <>
      <label htmlFor={id} className={className}>
        {label}
      </label>
      {mark}
      {about ? <About name={label}>{about}</About> : null}
    </>
  );
  if (!action) return name;
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
      <span>{name}</span>
      {action}
    </div>
  );
}

/**
 * A control with its label, and its hint and error where it has them. A `hint` is a rule to type
 * by, such as a length; what the field is for goes in `about`, behind an (i). The control is the
 * child, or what the child returns where it has company: a button beside it, a list over it. A
 * child's own `id`, `aria-describedby` and `aria-invalid` are kept.
 */
export function FormField({
  label,
  mark,
  about,
  action,
  hint,
  error,
  announceError = false,
  layout = 'stacked',
  className = '',
  children,
}: {
  label: ReactNode;
  /** A word after the label that is not in the field's name, such as "Changed" or "Optional". */
  mark?: ReactNode;
  /** What the (i) beside the label opens. */
  about?: ReactNode;
  /** A link or a button at the far end of the label's line. */
  action?: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  /** The error speaks as it appears. Leave it out where the form already announces one. */
  announceError?: boolean;
  layout?: FieldLayout;
  className?: string;
  children: ControlElement | ((control: FieldControl) => ReactNode);
}) {
  const generated = useId();
  const element = typeof children === 'function' ? null : children;
  const own = element ? element.props : {};
  const id = typeof own.id === 'string' ? own.id : generated;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const control: FieldControl = {
    id,
    'aria-describedby': joined(errorId, hintId, own['aria-describedby']),
    'aria-invalid': error ? true : (own['aria-invalid'] as boolean | undefined),
  };

  const field =
    typeof children === 'function' ? children(control) : cloneElement(children, control);
  const refusal = error ? (
    <ErrorText
      id={errorId}
      role={announceError ? 'alert' : undefined}
      className="break-words text-xs leading-5"
    >
      {error}
    </ErrorText>
  ) : null;
  const note = hint ? (
    <div id={hintId} className={FIELD_HINT}>
      {hint}
    </div>
  ) : null;
  const name = { id, label, mark, about, action };

  if (layout === 'row' || layout === 'setting')
    return (
      <div data-form-field="" className={`${FIELD_LAYOUT[layout]} ${className}`}>
        {/* The label starts on the line of the control's text. */}
        <div className="min-w-0 space-y-0.5 sm:pt-1.5 [@media(pointer:coarse)]:sm:pt-3">
          <div className="text-sm">
            <FieldName {...name} className={`inline-block ${FIELD_LABEL}`} />
          </div>
          {note}
        </div>
        <div className="min-w-0 space-y-1">
          {field}
          {refusal}
        </div>
      </div>
    );
  if (layout === 'inline')
    return (
      <div data-form-field="" className={`${FIELD_LAYOUT.inline} ${className}`}>
        <FieldName {...name} className="shrink-0 text-xs text-secondary" />
        {field}
        {refusal}
        {note}
      </div>
    );
  return (
    <div data-form-field="" className={`${FIELD_LAYOUT[layout]} ${className}`}>
      <div className="text-sm">
        <FieldName {...name} className={`inline-block ${FIELD_LABEL}`} />
      </div>
      {field}
      {refusal}
      {note}
    </div>
  );
}
