'use client';

import { createContext, useContext, type RefObject } from 'react';
import type { AnchoredPopoverOptions } from '@/components/ui/anchoredPopover';

/**
 * The composer box its controls sit in; their popovers open beside it rather than over the draft.
 */
export const ComposerFrame = createContext<RefObject<HTMLElement | null> | undefined>(undefined);

/** The least room under the composer that a popover opens in: a search field and a few rows. */
export const USABLE_HEIGHT = 160;

/**
 * Where every popover of a composer control opens: under the box when it has `USABLE_HEIGHT` of
 * room there, or all of a shorter popover's height, else above it. In a window too short on both
 * sides, or outside a composer, it opens against its control.
 */
export function useComposerPlacement(
  options: Omit<AnchoredPopoverOptions, 'keepClear'>,
): AnchoredPopoverOptions {
  const keepClear = useContext(ComposerFrame);
  return { gap: 8, preferredHeight: USABLE_HEIGHT, ...options, keepClear };
}
