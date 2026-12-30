'use client';

import { useCallback, useEffect, useState, type RefObject } from 'react';

import {
  PaletteFrame,
  type PaletteFrameProps,
} from '@/components/features/admin/palette/PaletteFrame';
import { closePalette, usePaletteOpen } from '@/components/features/admin/palette/paletteOpen';
import { usePaletteKey } from '@/components/features/admin/palette/usePaletteKey';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';
import { whenIdle } from '@/lib/whenIdle';

const ConsoleSearch = onDemand<PaletteFrameProps>(
  async () => (await import('./ConsoleSearch')).ConsoleSearch,
  (frame, waiting) => (
    <PaletteFrame {...frame} standIn>
      <div className="px-4 pb-4">
        <PartWaiting {...waiting} />
      </div>
    </PaletteFrame>
  ),
);

/** Where focus goes from a search that the button opened: a phone's drawer has taken it away. */
const FROM_BUTTON: RefObject<HTMLElement> = {
  get current() {
    const button = document.querySelector<HTMLElement>('#agents-sidebar [data-leaves-drawer]');
    return button ?? document.getElementById('agents-sidebar-toggle');
  },
};

/** The console's search, over any of its pages. Its code comes once the page is idle. */
export function AdminSearch() {
  const open = usePaletteOpen();
  const [query, setQuery] = useState('');
  usePaletteKey();
  useEffect(() => whenIdle(() => void ConsoleSearch.load().catch(() => undefined)), []);
  // Not over what comes after the console.
  useEffect(() => closePalette, []);
  const close = useCallback(() => {
    setQuery('');
    closePalette();
  }, []);
  if (!open) return null;
  return (
    <ConsoleSearch
      query={query}
      onQuery={setQuery}
      onClose={close}
      returnFocus={open === 'button' ? FROM_BUTTON : undefined}
    />
  );
}
