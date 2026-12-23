'use client';

import { forwardRef, type ComponentPropsWithoutRef, type ForwardedRef } from 'react';

import { Tooltip } from './Tooltip';

export interface IconButtonProps extends Omit<
  ComponentPropsWithoutRef<'button'>,
  'type' | 'aria-label'
> {
  /** The button's name, since it draws no words. */
  label: string;
  /** Shown on hover and on keyboard focus: the name again, or more than it says. */
  tip?: string;
  /**
   * `md` is 32px, `sm` 28px for a pane's head. `row` is `sm` in a row of text or a chip, which it
   * never makes taller. All are 44px under a finger.
   */
  size?: keyof typeof SIZES;
  /** Turns red under the pointer: it removes something. */
  danger?: boolean;
}

const SIZES = {
  md: '',
  sm: 'ui-icon-button-compact',
  row: 'ui-icon-button-compact ui-icon-button-row',
};

/** A button that is only an icon. It has no fill until the pointer is on it. */
export const IconButton = forwardRef(IconButtonImpl);

function IconButtonImpl(
  { label, tip, size = 'md', danger = false, className = '', ...button }: IconButtonProps,
  ref: ForwardedRef<HTMLButtonElement>,
) {
  const control = (
    <button
      ref={ref}
      type="button"
      aria-label={label}
      className={`ui-icon-button ui-button-ghost ui-button-held shrink-0 ${SIZES[size]} ${danger ? 'enabled:hover:!text-status-error' : ''} ${className}`}
      {...button}
    />
  );
  return tip ? <Tooltip content={tip}>{control}</Tooltip> : control;
}
