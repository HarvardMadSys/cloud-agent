import { forwardRef, type ComponentPropsWithoutRef, type ForwardedRef } from 'react';

const LOOKS = {
  /** The one action that sends, saves or confirms. */
  primary: 'ui-button ui-button-primary',
  secondary: 'ui-button ui-button-secondary',
  /** Cancel, and what stands in a row or a toolbar. */
  ghost: 'ui-button ui-button-ghost',
  /** In the row a turn ends with. */
  quiet: 'ui-button ui-button-ghost ui-button-quiet',
  /** Confirms what cannot be undone. */
  danger: 'ui-button ui-button-danger',
  /** Words in a text, which look like a link. */
  link: 'ui-link',
};

/** `compact` is for a list row or a panel's toolbar. */
const SIZES = { md: '', sm: ' text-[13px]', compact: ' ui-button-compact' };

export type ButtonLook = keyof typeof LOOKS;
export type ButtonSize = keyof typeof SIZES;

/** The classes of a button, for a link that looks like one. */
export const buttonClass = (look: ButtonLook, size: ButtonSize = 'md') => LOOKS[look] + SIZES[size];

export interface ButtonProps extends Omit<
  ComponentPropsWithoutRef<'button'>,
  'aria-disabled' | 'aria-busy'
> {
  look?: ButtonLook;
  size?: ButtonSize;
  /** What it sent is on its way. `primary` and `danger` keep their colour, the others grey. */
  busy?: boolean;
  /** Something else has to end first. It greys. */
  held?: boolean;
  /** `busy` and `held` say these. */
  'aria-disabled'?: never;
  'aria-busy'?: never;
  /** Where it stands. */
  className?: string;
}

/**
 * A button of words. While it is `busy` or `held` it keeps the focus and a press does nothing; as
 * its form's submit button it stops Enter in a field too. `disabled` is for a button that may not
 * be pressed, such as Save on an empty form.
 */
export const Button = forwardRef(ButtonImpl);

function ButtonImpl(
  {
    look = 'secondary',
    size,
    busy,
    held,
    type = 'button',
    className,
    onClick,
    ...button
  }: ButtonProps,
  ref: ForwardedRef<HTMLButtonElement>,
) {
  const waits = busy !== undefined || held !== undefined;
  const waiting = Boolean(busy || held);
  return (
    <button
      {...button}
      ref={ref}
      type={type}
      aria-disabled={waits ? waiting : undefined}
      aria-busy={busy}
      onClick={waiting ? (event) => event.preventDefault() : onClick}
      className={[buttonClass(look, size), waits && 'ui-button-held', className]
        .filter(Boolean)
        .join(' ')}
    />
  );
}
