'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { Tooltip } from '@/components/ui/Tooltip';
import { shortcutAriaLabel, shortcutLabel, type ShortcutBinding } from '@/lib/keyboardShortcuts';

/** The task list's Search button. Its tooltip adds the shortcut, when there is one. */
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
      content={`${t('sidebar.search')}${shortcut ? ` (${shortcutLabel(shortcut, apple)})` : ''}`}
    >
      <button
        ref={buttonRef}
        type="button"
        aria-label={t('sidebar.search')}
        aria-keyshortcuts={shortcutAriaLabel(shortcut, apple)}
        aria-expanded={open}
        className="ui-focus-ring flex h-8 w-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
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
