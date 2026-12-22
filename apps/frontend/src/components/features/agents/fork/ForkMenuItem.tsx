'use client';

import { useT } from '@/components/providers';
import { MENU_ROW, menuRowClass } from '@/components/ui/menuStyles';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ForkSpinner } from './ForkActionButton';

/**
 * The task menu's Fork. `aria-disabled`, not `disabled`, so the arrow keys still reach it and
 * focus shows why it cannot fork.
 */
export function ForkMenuItem({
  blocked,
  forking,
  busy,
  onSelect,
}: {
  blocked: TranslationKey | null;
  forking: boolean;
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
  // While forking, the label itself says why.
  return blocked && !forking ? <Tooltip content={t(blocked)}>{item}</Tooltip> : item;
}
