'use client';

import { useT } from '@/components/providers';
import { MENU_ROW, menuRowClass } from '@/components/ui/menuStyles';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ForkSpinner } from './ForkActionButton';

/**
 * The task menu's Fork. When it cannot fork, it stays in the menu marked
 * unavailable, and its tooltip says why. It is `aria-disabled`, not
 * `disabled`, so the arrow keys still reach it and focus shows the reason.
 */
export function ForkMenuItem({
  blocked,
  forking,
  busy,
  onSelect,
}: {
  /** Why it cannot fork, or null when it can. */
  blocked: TranslationKey | null;
  /** The page is creating a fork. */
  forking: boolean;
  /** Another action in the menu is running. */
  busy: boolean;
  onSelect: () => void;
}) {
  const t = useT();
  const inactive = Boolean(blocked) || busy;
  const label = t(forking ? 'fork.creating' : 'taskActions.fork');
  const item = (
    <button
      type="button"
      role="menuitem"
      tabIndex={-1}
      aria-disabled={inactive || undefined}
      aria-busy={forking || undefined}
      className={inactive ? menuRowClass({ disabled: true }) : MENU_ROW}
      onClick={() => {
        if (!inactive) onSelect();
      }}
    >
      {forking ? <ForkSpinner /> : null}
      {label}
    </button>
  );
  // A reason the page is creating the fork itself is already in the label.
  return blocked && !forking ? <Tooltip content={t(blocked)}>{item}</Tooltip> : item;
}
