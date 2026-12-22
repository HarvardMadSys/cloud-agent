import type { ReactNode } from 'react';

export const SETTINGS_COLUMNS =
  'flex flex-col gap-y-5 border-t border-border pt-5 lg:flex-row lg:items-start lg:gap-x-12';
export const SETTINGS_CONTENT = 'min-w-0 flex-1 lg:max-w-[720px]';

export const SETTING_GROUP = 'mt-9 first:mt-0';

export const GROUP_HEAD =
  'flex min-h-11 items-center justify-between gap-4 border-b border-border pb-1';

export const SUBGROUP_HEADING = 'pt-4 text-xs font-semibold text-secondary';

export const SETTING_ROW =
  'grid items-start gap-x-8 gap-y-2 border-t border-border/60 py-3.5 first:border-t-0 sm:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]';

export const SETTING_LABEL = 'text-sm font-medium text-foreground';
export const SETTING_HELP = 'mt-0.5 break-words text-xs leading-5 text-secondary';

export const SAVED_VALUE =
  'ui-focus-ring whitespace-pre-wrap break-words rounded text-sm leading-6 text-foreground [overflow-wrap:anywhere] sm:pt-px';

/**
 * On a fieldset that is disabled until Edit: its fields show the saved values as text on the page.
 */
export const SETTINGS_VIEW =
  'ui-settings-view [&_.ui-input:disabled]:bg-transparent [&_.ui-input:disabled]:px-0';

export const NOTICE = 'my-4 break-words text-sm leading-6';
export const NOTICE_ERROR = `${NOTICE} text-status-error`;
export const NOTICE_MUTED = `${NOTICE} text-muted`;

export function ChangedMark({ changed }: { changed: boolean }) {
  return changed ? <span className="ml-2 text-xs text-status-warning">Changed</span> : null;
}

export function WasValue({ was }: { was: ReactNode }) {
  return was ? (
    <span className="block break-words text-xs leading-5 text-secondary [overflow-wrap:anywhere]">
      Was {was}.
    </span>
  ) : null;
}

/**
 * The row is the field's `<label>`, so its text focuses the field; the field names itself with
 * `aria-label`.
 */
export function FieldRow({
  label,
  hint,
  was,
  children,
}: {
  label: string;
  hint?: ReactNode;
  was?: ReactNode;
  children: ReactNode;
}) {
  return (
    <label className={SETTING_ROW}>
      <span className="min-w-0">
        <span className={SETTING_LABEL}>{label}</span>
        <ChangedMark changed={!!was} />
        {hint ? <span className={`block ${SETTING_HELP}`}>{hint}</span> : null}
        <WasValue was={was} />
      </span>
      <span className="min-w-0">{children}</span>
    </label>
  );
}
