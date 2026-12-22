'use client';

import { useT } from '@/components/providers';
import { ExitGhost } from '@/lib/exitGhost';

/** How far above the composer the button floats, in px. */
const INSET = 12;

/**
 * How many steps arrived below the view since the reader left the list's end,
 * as a button that goes there. It floats over the list and takes no height of
 * its own, so it moves no row when it comes or goes.
 */
export function NewSteps({
  count,
  dockHeight,
  onGo,
}: {
  count: number;
  /** The height the composer covers at the foot of the view. */
  dockHeight: number;
  onGo: () => void;
}) {
  const t = useT();
  return (
    <div
      className="pointer-events-none sticky z-10 !mt-0 h-0"
      style={{ bottom: dockHeight + INSET }}
    >
      {count > 0 ? (
        <div className="ui-pop absolute inset-x-0 bottom-0 flex origin-bottom justify-center">
          <button
            type="button"
            onClick={onGo}
            className="ui-focus-ring pointer-events-auto inline-flex h-8 items-center gap-1.5 rounded-full border border-gray-200 bg-white px-3 text-[12px] font-medium tabular-nums text-gray-700 shadow-card ui-press hover:bg-gray-50 dark:border-white/10 dark:bg-gray-800 dark:text-gray-200 dark:hover:bg-gray-700"
          >
            <span aria-hidden="true">↓</span>
            {t(count === 1 ? 'trajectory.newSteps.one' : 'trajectory.newSteps.other', { count })}
          </button>
          <ExitGhost />
        </div>
      ) : null}
    </div>
  );
}
