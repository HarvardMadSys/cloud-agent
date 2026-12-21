'use client';

import { useAccountNames } from '../accountNames';

/**
 * A row's user in Activity, named as Admin → Users names them: a button that
 * narrows the list to that user, as the user filter does, or plain text once
 * the list shows only that user. The account ID stays on hover; it is the ID
 * until the name is known or if the account has none.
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
  const title = name === userId ? userId : `${name} · ${userId}`;
  const text = `block max-w-full truncate text-xs text-gray-500 dark:text-gray-400${
    name === userId ? ' font-mono' : ''
  }`;
  if (filtered === userId) {
    return (
      <span className={text} title={title}>
        {name}
      </span>
    );
  }
  return (
    <button
      type="button"
      onClick={() => onUser(userId)}
      aria-label={`Show only ${name}`}
      title={`Show only ${title}`}
      className={`${text} ui-focus-ring rounded-sm text-left hover:text-foreground hover:underline`}
    >
      {name}
    </button>
  );
}
