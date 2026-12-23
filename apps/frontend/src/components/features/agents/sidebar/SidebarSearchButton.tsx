'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { Tooltip } from '@/components/ui/Tooltip';
import { SearchIcon } from '@/components/ui/icons';
import { shortcutAriaLabel, shortcutKeys, type ShortcutBinding } from '@/lib/keyboardShortcuts';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';

/**
 * The task list's one button for search and for the list's view. Drawn in the foreground ink while
 * the view is not the default one.
 */
export function SidebarSearchButton({
  buttonRef,
  open,
  viewChanged,
  shortcut,
  onClick,
}: {
  buttonRef: RefObject<HTMLButtonElement>;
  open: boolean;
  viewChanged: boolean;
  shortcut: ShortcutBinding | null;
  onClick: () => void;
}) {
  const t = useT();
  const apple = useApplePlatform();
  return (
    <Tooltip
      content={t('sidebar.searchAndFilter')}
      shortcut={shortcut ? shortcutKeys(shortcut, apple) : undefined}
    >
      <button
        ref={buttonRef}
        type="button"
        aria-label={t('sidebar.searchAndFilter')}
        aria-keyshortcuts={shortcutAriaLabel(shortcut, apple)}
        aria-expanded={open}
        className={`${SIDEBAR_ICON_BUTTON} ${viewChanged ? 'text-foreground' : ''}`}
        onClick={onClick}
      >
        <SearchIcon />
      </button>
    </Tooltip>
  );
}
