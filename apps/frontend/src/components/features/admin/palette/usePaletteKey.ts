'use client';

import { useEffect } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { dialogIsOpen } from '@/lib/dialogIsOpen';
import { useKeyboardShortcuts } from '@/lib/keyboardShortcutPreferences';
import { matchesShortcut } from '@/lib/keyboardShortcuts';

import { openPalette } from './paletteOpen';

/** The account's keys for Search open the console's here, as they open the tasks' elsewhere. */
export function usePaletteKey(): void {
  const [{ search }] = useKeyboardShortcuts(useSignedInAccount());
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (!matchesShortcut(event, search)) return;
      // The browser has a use of its own for them.
      event.preventDefault();
      if (!event.repeat && !dialogIsOpen()) openPalette('keys');
    };
    document.addEventListener('keydown', press);
    return () => document.removeEventListener('keydown', press);
  }, [search]);
}
