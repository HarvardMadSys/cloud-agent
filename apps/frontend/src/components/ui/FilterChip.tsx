'use client';

import {
  forwardRef,
  type ComponentPropsWithoutRef,
  type ForwardedRef,
  type ReactNode,
} from 'react';

import { Bone } from './Bone';
import { CloseIcon } from './icons';
import { IconButton } from './IconButton';

const SIZES = {
  sm: 'min-h-7 gap-1 rounded-md px-2 text-xs',
  bar: 'min-h-8 gap-1.5 rounded-md px-2.5 text-[13px]',
  md: 'min-h-9 gap-1.5 rounded-lg px-2.5 text-sm',
};

/**
 * One filter of a list, pressed while it applies. It has no fill until then, under the pointer
 * either, or one that was just turned off would still look on. Its words keep one weight, so it
 * keeps its width. `ui-segment` marks the pressed one in forced colours, which draw no fill.
 */
export function FilterChip({
  pressed,
  count,
  size = 'sm',
  className = '',
  children,
  ...button
}: Omit<ComponentPropsWithoutRef<'button'>, 'type' | 'aria-pressed'> & {
  pressed: boolean;
  /** How many rows it leaves, beside its name. */
  count?: ReactNode;
  /**
   * `sm` over a list in a pane, `bar` in the bar of one of the console's lists, `md` beside a
   * page's fields. All are 44px under a finger.
   */
  size?: keyof typeof SIZES;
}) {
  return (
    <button
      {...button}
      type="button"
      aria-pressed={pressed}
      className={`ui-segment ui-focus-ring ui-press-wide inline-flex items-center whitespace-nowrap font-medium ready:hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50 [@media(pointer:coarse)]:min-h-11 ${SIZES[size]} ${
        pressed
          ? 'bg-surface-hover text-foreground ring-1 ring-inset ring-border'
          : 'text-secondary'
      } ${className}`.trimEnd()}
    >
      {children}
      {count === undefined ? null : (
        <>
          {' '}
          <span className="font-normal tabular-nums text-muted">{count}</span>
        </>
      )}
    </button>
  );
}

/** A filter that applies until it is removed: what it keeps, and the button that removes it. */
export const AppliedFilter = forwardRef(AppliedFilterImpl);

function AppliedFilterImpl(
  {
    label,
    title,
    pending = false,
    removeLabel,
    onRemove,
    children,
  }: {
    /** What is filtered, before the value it is held to. */
    label?: ReactNode;
    /** The value in full, or more about it, on hover. */
    title?: string;
    /** The value is still read. The button comes with it, so that it never moves. */
    pending?: boolean;
    /** The name of the button. */
    removeLabel: string;
    onRemove: () => void;
    children: ReactNode;
  },
  /** The button. */
  ref: ForwardedRef<HTMLButtonElement>,
) {
  return (
    <span className="inline-flex min-h-8 min-w-0 max-w-[min(100%,20rem)] items-center gap-1.5 rounded-lg bg-surface-muted pl-3 pr-1 text-xs text-foreground">
      {label ? <span className="shrink-0 text-secondary">{label}</span> : null}
      {pending ? (
        <Bone className="h-2.5 w-24" />
      ) : (
        <span className="min-w-0 truncate" title={title}>
          {children}
        </span>
      )}
      <IconButton
        ref={ref}
        onClick={onRemove}
        label={removeLabel}
        title={removeLabel}
        className={pending ? 'invisible' : ''}
      >
        <CloseIcon size={12} />
      </IconButton>
    </span>
  );
}
