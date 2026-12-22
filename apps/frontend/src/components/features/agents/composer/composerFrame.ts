'use client';

import { createContext, useContext, type RefObject } from 'react';
import type { AnchoredPopoverOptions } from '@/components/ui/anchoredPopover';

/**
 * The composer box its controls sit in. A control's popover opens beside the
 * box, lined up with the control, rather than over the draft.
 */
export const ComposerFrame = createContext<RefObject<HTMLElement | null> | undefined>(undefined);

/**
 * The least room under the composer that a popover opens in: a search field
 * and a few rows. A shorter popover needs only its own height.
 */
export const USABLE_HEIGHT = 160;

/**
 * Where every popover of a composer control opens: under the box when it has
 * `USABLE_HEIGHT` of room there, or all of a shorter popover's height, and
 * scrolling inside when it is taller than that room. New task's box sits
 * mid-page and has the room. A task's box rests at the bottom of the window
 * and has none, so its popovers open above it. In a window too short on both
 * sides of the box, a popover opens against its control, over the box.
 * A popover that needs more room to be of use names it (`preferredHeight`).
 * Outside a composer (`ComposerFrame`), it opens against its control.
 */
export function useComposerPlacement(
  options: Omit<AnchoredPopoverOptions, 'keepClear'>,
): AnchoredPopoverOptions {
  const keepClear = useContext(ComposerFrame);
  return { gap: 8, preferredHeight: USABLE_HEIGHT, ...options, keepClear };
}
