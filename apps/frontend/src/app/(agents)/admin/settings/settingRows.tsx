import { cloneElement, useId, type ComponentProps, type ReactElement, type ReactNode } from 'react';

import { FIELD_HINT, FIELD_LABEL, FIELD_LAYOUT, FormField } from '@/components/ui/FormField';

export const SETTINGS_COLUMNS =
  'flex flex-col gap-y-5 border-t border-border pt-5 lg:flex-row lg:items-start lg:gap-x-12';
export const SETTINGS_CONTENT = 'min-w-0 flex-1 lg:max-w-[720px]';

export const SETTING_GROUP = 'mt-9 first:mt-0';

export const GROUP_HEAD =
  'flex min-h-11 items-center justify-between gap-4 border-b border-border pb-1';

export const SUBGROUP_HEADING = 'pt-4 text-xs font-semibold text-secondary';

// A `setting` FormField's parts, for a row that is not one: a tick box, or a value shown as text.
export const SETTING_ROW = FIELD_LAYOUT.setting;
export const SETTING_LABEL = FIELD_LABEL;
export const SETTING_HELP = `mt-0.5 ${FIELD_HINT}`;

export const SAVED_VALUE =
  'ui-focus-ring whitespace-pre-wrap break-words rounded text-sm leading-6 text-foreground [overflow-wrap:anywhere] sm:pt-px';

/**
 * On a fieldset that is disabled until Edit: its fields show the saved values as text on the page.
 */
export const SETTINGS_VIEW =
  'ui-settings-view [&_.ui-input:disabled]:bg-transparent [&_.ui-input:disabled]:px-0';

export const NOTICE = 'my-4 break-words text-sm leading-6';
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
 * A setting that says it is changed and what it was, until it is saved. All its words are labels,
 * so a press on any of them focuses the field; the field names itself with `aria-label`, which
 * keeps the hint and the old value out of its name.
 */
export function FieldRow({
  label,
  hint,
  was,
  children,
  ...field
}: {
  label: string;
  was?: ReactNode;
  children: ReactElement<{ id?: string; 'aria-label'?: string }>;
} & Pick<ComponentProps<typeof FormField>, 'hint' | 'error' | 'announceError'>) {
  const generated = useId();
  const { id = generated, 'aria-label': name = label } = children.props;
  return (
    <FormField
      {...field}
      layout="setting"
      label={label}
      mark={
        was ? (
          <label htmlFor={id}>
            <ChangedMark changed />
          </label>
        ) : undefined
      }
      hint={
        hint || was ? (
          <label htmlFor={id} className="block">
            {hint} <WasValue was={was} />
          </label>
        ) : undefined
      }
    >
      {cloneElement(children, { id, 'aria-label': name })}
    </FormField>
  );
}
