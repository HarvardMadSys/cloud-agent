'use client';

import { createContext, useContext, type RefObject } from 'react';
import type { AnchoredPopoverOptions, RoomUnder } from '@/components/ui/anchoredPopover';

/**
 * The composer box its controls sit in; their popovers open beside it rather than over the draft.
 */
export const ComposerFrame = createContext<RefObject<HTMLElement | null> | undefined>(undefined);

/** What makes room under the box where the page can: on New task, and not at the foot of a chat. */
export const ComposerRoom = createContext<RoomUnder | undefined>(undefined);

/** The least room under the composer that a popover opens in: a search field and a few rows. */
export const USABLE_HEIGHT = 160;

/**
 * Where every popover of a composer control opens. On New task it is always under the box, which
 * rises with the popover where there is less than `USABLE_HEIGHT` of room, or than a shorter
 * popover's height (`useRoomUnderBox`). A task's box is at the foot of the window: there it opens
 * under the box with that much room, else above it, and in a window too short on both sides, or
 * outside a composer, against its control.
 */
export function useComposerPlacement(
  options: Omit<AnchoredPopoverOptions, 'keepClear' | 'room'>,
): AnchoredPopoverOptions {
  const keepClear = useContext(ComposerFrame);
  const room = useContext(ComposerRoom);
  return { gap: 8, preferredHeight: USABLE_HEIGHT, ...options, keepClear, room };
}
