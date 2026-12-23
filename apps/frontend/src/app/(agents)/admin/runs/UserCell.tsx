'use client';

import { AccountName, useAccountNames } from '../accountNames';
import { IconButton } from '@/components/ui/IconButton';

/**
 * A row's user in Activity, named as every admin page names an account, and
 * after it a button that narrows the list to that user, as the user filter
 * does. The button goes once the list shows only that user.
 */
export function UserCell({
  userId,
  filtered,
  onUser,
}: {
  userId: string;
  /** The user the list is already narrowed to, if any. */
  filtered: string | undefined;
  onUser: (userId: string) => void;
}) {
  const nameOf = useAccountNames([userId]);
  const name = nameOf(userId) ?? userId;
  return (
    <span className="flex min-w-0 max-w-full items-center gap-1 text-xs text-secondary">
      <AccountName id={userId} className="min-w-0" />
      {filtered !== userId && (
        <IconButton
          onClick={() => onUser(userId)}
          label={`Show only ${name}`}
          title="Show only this user"
          size="row"
          // A finger's target stops where the name ends: that is a link.
          className="[@media(pointer:coarse)]:-ml-1"
        >
          <FunnelIcon />
        </IconButton>
      )}
    </span>
  );
}

function FunnelIcon() {
  return (
    <svg aria-hidden viewBox="0 0 16 16" fill="none" stroke="currentColor" className="h-3.5 w-3.5">
      <path strokeWidth={1.5} strokeLinejoin="round" d="M2.5 3.5h11L9.5 8.5v4l-3-1.5v-2.5z" />
    </svg>
  );
}
