'use client';

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ComponentProps,
  type RefObject,
} from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, useLoadWhen } from '@/lib/onDemand';

type ShelfProps = ComponentProps<typeof import('./CompanionShelf').CompanionShelf>;

const Shelf = onDemand<ShelfProps>(
  () => import('./CompanionShelf').then((module) => module.CompanionShelf),
  (_, waiting) => (waiting.retry ? <PartWaiting {...waiting} /> : null),
);

/**
 * What a button that opens the companions needs: its props, and the shelf to draw beside it.
 * `likely` downloads the shelf and its pictures ahead of time; pointing at the button or focusing
 * it does too.
 */
export function useCompanionShelf(
  userId: string | undefined,
  { likely = false, under }: { likely?: boolean; under?: RefObject<HTMLElement | null> } = {},
) {
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [near, setNear] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const wanted = likely || near;
  useLoadWhen(wanted, Shelf);
  useEffect(() => {
    if (!wanted || !userId) return;
    // The shelf reads them itself, and says so when it cannot.
    import('./companionChoice')
      .then(({ companionPictures }) => companionPictures.preload(userId))
      .catch(() => undefined);
  }, [wanted, userId]);
  return {
    open,
    button: {
      ref: trigger,
      type: 'button',
      'aria-haspopup': 'dialog',
      'aria-expanded': open,
      onPointerEnter: () => setNear(true),
      onFocus: () => setNear(true),
      onClick: () => setOpen((shown) => !shown),
    } as const,
    shelf:
      open && userId ? (
        <Shelf userId={userId} trigger={trigger} under={under} onClose={close} />
      ) : null,
  };
}
