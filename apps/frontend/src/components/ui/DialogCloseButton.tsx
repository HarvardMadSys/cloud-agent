import type { ComponentPropsWithoutRef } from 'react';

/** The drawn cross: closes a dialog, or removes the row it sits in. */
export function CloseIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      className="h-4 w-4"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
    >
      <path strokeLinecap="round" d="m6 6 8 8M14 6l-8 8" />
    </svg>
  );
}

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
