'use client';

import { useEffect, useRef, useState } from 'react';

import { SuggestionInput } from '@/components/ui/SuggestionInput';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';

import { TOOLBAR_SELECT } from '../shared';
import { accountName, signInLabel } from '../users/naming';

/** How many accounts a search offers. */
const OFFERED = 8;
/** The pause in typing a search waits for. */
export const SEARCH_DELAY_MS = 250;

/** An account as the search offers it: its name, then how it signs in. */
export function accountChoice(account: AccountEntry): string {
  const label = signInLabel(account);
  const name = accountName(account);
  return name && name !== label ? `${name} · ${label}` : label;
}

/** The accounts a search found, and the text it searched for. */
interface Found {
  text: string;
  accounts: AccountEntry[];
}

/**
 * Accounts that match the typed text by name, email, login name, phone or ID
 * prefix, once typing pauses. A failed search offers nothing: the typed text
 * can still be applied as an account ID.
 */
function useAccountSearch(text: string): AccountEntry[] {
  const [found, setFound] = useState<Found>({ text: '', accounts: [] });
  const query = text.trim();
  useEffect(() => {
    if (query.length < 2) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      listAccounts('', 0, controller.signal, { q: query })
        .then((page) => setFound({ text: query, accounts: page.accounts.slice(0, OFFERED) }))
        .catch(() => undefined);
    }, SEARCH_DELAY_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query]);
  return found.text === query ? found.accounts : [];
}

/** The account a typed or chosen text stands for, if the search found one. */
function accountFor(text: string, accounts: AccountEntry[]): AccountEntry | undefined {
  const exact = accounts.find(
    (account) =>
      account.id === text || accountChoice(account) === text || signInLabel(account) === text,
  );
  return exact ?? (accounts.length === 1 ? accounts[0] : undefined);
}

/** The applied account's name, read once per account; its ID until then or if none is found. */
function useAccountLabel(userId: string | undefined, known: { id: string; label: string } | null) {
  const [read, setRead] = useState<{ id: string; label: string } | null>(null);
  const knownLabel = known && known.id === userId ? known.label : null;
  useEffect(() => {
    if (!userId || knownLabel) return;
    const controller = new AbortController();
    listAccounts('', 0, controller.signal, { q: userId })
      .then((page) => {
        const account = page.accounts.find((item) => item.id === userId);
        if (account) setRead({ id: userId, label: accountChoice(account) });
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [userId, knownLabel]);
  if (!userId) return '';
  return knownLabel ?? (read?.id === userId ? read.label : userId);
}

/**
 * Activity's user filter: a search by name, email or ID while no user is
 * chosen, then the chosen user with a button that removes the filter. Focus
 * moves between the two, so the keyboard stays where the admin was.
 */
export function UserFilter({
  userId,
  onChange,
}: {
  userId: string | undefined;
  onChange: (userId: string | undefined) => void;
}) {
  const [text, setText] = useState('');
  const [known, setKnown] = useState<{ id: string; label: string } | null>(null);
  const accounts = useAccountSearch(text);
  const label = useAccountLabel(userId, known);
  const field = useRef<HTMLInputElement>(null);
  const remove = useRef<HTMLButtonElement>(null);
  const moveFocus = useRef(false);
  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    (userId ? remove.current : field.current)?.focus();
  }, [userId]);

  function apply(value: string) {
    const typed = value.trim();
    if (!typed) return;
    const account = accountFor(typed, accounts);
    setKnown(account ? { id: account.id, label: accountChoice(account) } : null);
    setText('');
    moveFocus.current = true;
    onChange(account?.id ?? typed);
  }

  if (userId) {
    const title = label === userId ? userId : `${label} · ${userId}`;
    return (
      <span className="inline-flex min-h-11 min-w-0 max-w-56 items-center gap-1.5 rounded-lg bg-surface-muted pl-3 pr-1 text-xs text-foreground">
        <span className="text-gray-500 dark:text-gray-400">User</span>
        <span className={`min-w-0 truncate ${label === userId ? 'font-mono' : ''}`} title={title}>
          {label}
        </span>
        <button
          ref={remove}
          type="button"
          onClick={() => {
            moveFocus.current = true;
            onChange(undefined);
          }}
          aria-label="Remove the user filter"
          title="Remove the user filter"
          className="ui-icon-button ui-button-ghost h-9 w-9 shrink-0"
        >
          <svg
            aria-hidden
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            className="h-3 w-3"
          >
            <path strokeWidth={1.6} strokeLinecap="round" d="M4.5 4.5l7 7m0-7l-7 7" />
          </svg>
        </button>
      </span>
    );
  }
  return (
    <form
      className="min-w-0"
      onSubmit={(event) => {
        event.preventDefault();
        apply(text);
      }}
    >
      <SuggestionInput
        ref={field}
        aria-label="User"
        title="Show one user’s activity: type a name, email or user ID, then choose or press Enter."
        placeholder="User name, email or ID"
        autoComplete="off"
        spellCheck={false}
        className={`${TOOLBAR_SELECT} w-52 max-w-full placeholder:text-muted`}
        value={text}
        onChange={(event) => setText(event.target.value)}
        suggestions={accounts.map(accountChoice)}
        onChoose={apply}
      />
    </form>
  );
}
