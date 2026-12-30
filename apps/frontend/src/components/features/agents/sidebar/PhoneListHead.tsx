'use client';

import { useT } from '@/components/providers';
import { AccountMenu } from './AccountMenu';

/** The first row of a phone's task list, as tall as the bar of the page beside it. */
export function PhoneListHead() {
  const t = useT();
  return (
    <div className="flex h-[52px] shrink-0 items-center gap-1 pl-4 pr-2">
      {/* It takes the focus as the list opens. */}
      <h2
        data-list-start=""
        tabIndex={-1}
        className="min-w-0 flex-1 truncate text-[20px] font-semibold tracking-tight text-foreground outline-none"
      >
        {t('sidebar.tasks')}
      </h2>
      <AccountMenu variant="header" />
    </div>
  );
}
