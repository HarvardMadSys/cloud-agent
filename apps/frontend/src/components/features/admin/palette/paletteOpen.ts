'use client';

// Whether the search of the console is open, and what opened it. Its button is in the sidebar,
// which the app's shell draws, and the search comes with the admin pages, so neither is inside
// the other.

import { useSyncExternalStore } from 'react';

type Opener = 'button' | 'keys';
let open: Opener | null = null;
const listeners = new Set<() => void>();

function set(next: Opener | null) {
  if (open === next) return;
  open = next;
  listeners.forEach((tell) => tell());
}

export const openPalette = (by: Opener) => set(open ?? by);
export const closePalette = () => set(null);

function subscribe(tell: () => void) {
  listeners.add(tell);
  return () => {
    listeners.delete(tell);
  };
}

export const usePaletteOpen = () =>
  useSyncExternalStore(
    subscribe,
    () => open,
    () => null,
  );
