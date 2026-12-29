'use client';

import { Spinner } from '@/components/ui/Spinner';
import { useT } from '@/components/providers';
import { MENU_ROW, menuRowClass } from '@/components/ui/menuStyles';
import { Tooltip } from '@/components/ui/Tooltip';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { ForkKind } from './forkKinds';

export const FORK_WORDS = {
  fork: { label: 'taskActions.fork', creating: 'fork.creating' },
  join: { label: 'taskActions.join', creating: 'fork.creatingChat' },
} as const;

/**
 * The task menu's Fork, and its new chat on the same files. `aria-disabled`, not `disabled`, so the
 * arrow keys still reach it and focus shows why it cannot be made.
 */
export function ForkMenuItem({
  kind,
  blocked,
  making,
  busy,
  onSelect,
}: {
  kind: keyof typeof FORK_WORDS;
  blocked: TranslationKey | null;
  /** What is being made of the task now. */
  making: ForkKind | null;
  busy: boolean;
  onSelect: () => void;
}) {
  const t = useT();
  const inactive = Boolean(blocked) || busy;
  const pending = making === kind;
  const label = t(FORK_WORDS[kind][pending ? 'creating' : 'label']);
  const item = (
    <button
      type="button"
      role="menuitem"
      tabIndex={-1}
      aria-disabled={inactive || undefined}
      aria-busy={pending || undefined}
      className={inactive ? menuRowClass({ disabled: true }) : MENU_ROW}
      onClick={() => {
        if (!inactive) onSelect();
      }}
    >
      {pending ? <Spinner /> : null}
      {label}
    </button>
  );
  // While it is made, the label itself says why.
  return blocked && !pending ? <Tooltip content={t(blocked)}>{item}</Tooltip> : item;
}
