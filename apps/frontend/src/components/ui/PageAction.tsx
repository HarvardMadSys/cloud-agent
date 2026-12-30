'use client';

import { forwardRef, type ComponentPropsWithoutRef, type ForwardedRef } from 'react';
import { usePhone } from '@/lib/phoneScreen';
import { Button } from './Button';
import { IconButton } from './IconButton';
import { PlusIcon } from './icons';

/** Adds what a settings page lists: words beside its title, or a plus of that name on a phone. */
export const PageAction = forwardRef(PageActionImpl);

function PageActionImpl(
  {
    children,
    ...button
  }: { children: string } & Pick<
    ComponentPropsWithoutRef<'button'>,
    'aria-controls' | 'aria-expanded' | 'disabled' | 'onClick'
  >,
  ref: ForwardedRef<HTMLButtonElement>,
) {
  if (!usePhone()) {
    return (
      <Button {...button} ref={ref}>
        {children}
      </Button>
    );
  }
  return (
    <IconButton {...button} ref={ref} label={children} className="!text-foreground">
      <PlusIcon size={20} />
    </IconButton>
  );
}
