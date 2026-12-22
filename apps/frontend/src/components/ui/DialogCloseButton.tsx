import type { ComponentPropsWithoutRef } from 'react';
import { CloseIcon } from '@/components/ui/icons';

/** The close control in the top right corner of a dialog; `label` is its name. */
export function DialogCloseButton({
  label,
  ...button
}: { label: string } & Omit<
  ComponentPropsWithoutRef<'button'>,
  'type' | 'aria-label' | 'className' | 'children'
>) {
  return (
    <button
      type="button"
      aria-label={label}
      className="ui-icon-button ui-button-ghost shrink-0"
      {...button}
    >
      <CloseIcon />
    </button>
  );
}
