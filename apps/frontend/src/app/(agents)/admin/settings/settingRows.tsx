import type { ReactNode } from 'react';

// What the Settings page's sections are drawn with: groups of flat rows on the
// page itself, each row a label with its help on one side and its control on
// the other, a hairline between rows and no frame around a group.

/** The section list beside the content, and the content's own column. */
export const SETTINGS_COLUMNS =
  'flex flex-col gap-y-5 border-t border-border pt-5 lg:flex-row lg:items-start lg:gap-x-12';
export const SETTINGS_CONTENT = 'min-w-0 flex-1 lg:max-w-[720px]';

/** One group of settings under its own heading, set apart from the group before it. */
export const SETTING_GROUP = 'mt-9 first:mt-0';

/** A group's heading row: its title, and its Edit button at the far end. */
export const GROUP_HEAD =
  'flex min-h-11 items-center justify-between gap-4 border-b border-border pb-1';

/** A heading inside a group, over the rows it names. */
export const SUBGROUP_HEADING = 'pt-4 text-xs font-semibold text-secondary';

/** One setting: its label and help, then its control at the far end. */
export const SETTING_ROW =
  'grid items-start gap-x-8 gap-y-2 border-t border-border/60 py-3.5 first:border-t-0 sm:grid-cols-[minmax(0,1fr)_minmax(0,20rem)]';

export const SETTING_LABEL = 'text-sm font-medium text-foreground';
export const SETTING_HELP = 'mt-0.5 break-words text-xs leading-5 text-secondary';

/** A saved value shown, not edited. */
export const SAVED_VALUE =
  'ui-focus-ring whitespace-pre-wrap break-words rounded text-sm leading-6 text-foreground [overflow-wrap:anywhere] sm:pt-px';

/**
 * On a fieldset that is disabled until Edit: its fields show the saved values
 * as text on the page, in line with the saved values of other groups.
 */
export const SETTINGS_VIEW =
  'ui-settings-view [&_.ui-input:disabled]:bg-transparent [&_.ui-input:disabled]:px-0';

/** A line the page says about a read or a save, on the page itself. */
export const NOTICE = 'my-4 break-words text-sm leading-6';
export const NOTICE_ERROR = `${NOTICE} text-status-error`;
export const NOTICE_MUTED = `${NOTICE} text-muted`;

/** Beside a label whose value is not the saved one. */
export function ChangedMark({ changed }: { changed: boolean }) {
  return changed ? <span className="ml-2 text-xs text-status-warning">Changed</span> : null;
}

/** Under a changed setting's help: the value still saved. */
export function WasValue({ was }: { was: ReactNode }) {
  return was ? (
    <span className="block break-words text-xs leading-5 text-secondary [overflow-wrap:anywhere]">
      Was {was}.
    </span>
  ) : null;
}

/**
 * A labelled field as a row: the label and its hint on one side, the field on
 * the other. The row is the field's `<label>`, so its text focuses the field;
 * the field names itself with `aria-label`. `was` is the saved value while the
 * field holds another.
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
