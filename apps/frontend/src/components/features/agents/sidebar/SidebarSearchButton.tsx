'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { Tooltip } from '@/components/ui/Tooltip';
import { shortcutAriaLabel, shortcutKeys, type ShortcutBinding } from '@/lib/keyboardShortcuts';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';

/**
 * The task list's one button for search and for the list's view. It opens the
 * search field, with the view options beside it. Its tooltip adds the shortcut
 * in a keycap, when there is one. While the view is not the default one the
 * button is drawn in the foreground ink, so a choice in effect shows while the
 * panel is closed.
 */
export function SidebarSearchButton({
  buttonRef,
  open,
  viewChanged = false,
  shortcut,
  onClick,
}: {
  buttonRef: RefObject<HTMLButtonElement>;
  open: boolean;
  /** The list's grouping or order is not the default. */
  viewChanged?: boolean;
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
        <svg
          width="15"
          height="15"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <circle cx="7" cy="7" r="4.25" />
          <path d="m10.2 10.2 3 3" />
        </svg>
      </button>
    </Tooltip>
  );
}
