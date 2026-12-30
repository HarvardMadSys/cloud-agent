'use client';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { SearchIcon } from '@/components/ui/icons';
import { useApplePlatform, useKeyboardShortcuts } from '@/lib/keyboardShortcutPreferences';
import { shortcutAriaLabel, shortcutKeys } from '@/lib/keyboardShortcuts';

import { openPalette } from './paletteOpen';

/** Opens the console's search, and shows the keys that do. */
export function PaletteButton() {
  const [{ search }] = useKeyboardShortcuts(useSignedInAccount());
  const apple = useApplePlatform();
  return (
    <button
      type="button"
      lang="en"
      aria-haspopup="dialog"
      aria-keyshortcuts={shortcutAriaLabel(search, apple)}
      // The search comes up over the page, and a phone's drawer would stay before it.
      data-leaves-drawer=""
      onClick={() => openPalette('button')}
      className="ui-focus-ring mt-1 flex min-h-8 w-full items-center gap-2 rounded-lg border border-border-control bg-surface-raised px-2 text-left text-[13px] leading-5 text-secondary shadow-xs transition-colors hover:border-border-strong/75 low:mt-0 low:w-auto low:shrink-0 [@media(pointer:coarse)]:min-h-11"
    >
      <SearchIcon size={14} />
      Search
      {search ? (
        <kbd
          aria-hidden="true"
          className="ml-auto rounded-[5px] border border-border bg-surface px-[5px] font-sans text-xs font-medium leading-4 text-muted low:hidden [@media(pointer:coarse)]:hidden"
        >
          {shortcutKeys(search, apple).replaceAll('+', ' ')}
        </kbd>
      ) : null}
    </button>
  );
}
