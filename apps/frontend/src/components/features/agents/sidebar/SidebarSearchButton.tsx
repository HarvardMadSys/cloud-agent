'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { Tooltip } from '@/components/ui/Tooltip';
import { shortcutAriaLabel, shortcutKeys, type ShortcutBinding } from '@/lib/keyboardShortcuts';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';

/** The task list's Search button. Its tooltip adds the shortcut in a keycap, when there is one. */
export function SidebarSearchButton({
  buttonRef,
  open,
  shortcut,
  onClick,
}: {
  buttonRef: RefObject<HTMLButtonElement>;
  open: boolean;
  shortcut: ShortcutBinding | null;
  onClick: () => void;
}) {
  const t = useT();
  const apple = useApplePlatform();
  return (
    <Tooltip
      content={t('sidebar.search')}
      shortcut={shortcut ? shortcutKeys(shortcut, apple) : undefined}
    >
      <button
        ref={buttonRef}
        type="button"
        aria-label={t('sidebar.search')}
        aria-keyshortcuts={shortcutAriaLabel(shortcut, apple)}
        aria-expanded={open}
        className={SIDEBAR_ICON_BUTTON}
        onClick={onClick}
      >
        <svg
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          aria-hidden="true"
        >
          <circle cx="10" cy="10" r="6.5" />
          <path d="m15 15 5 5" />
        </svg>
      </button>
    </Tooltip>
  );
}
