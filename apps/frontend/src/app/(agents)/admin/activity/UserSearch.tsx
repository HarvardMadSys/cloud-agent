'use client';

import { useEffect, useRef, useState } from 'react';

import { useSearchKey } from '@/components/features/admin/list/listKeyboard';
import { LIST_SEARCH } from '@/components/features/admin/list/ListToolbar';
import { SearchField } from '@/components/ui/SearchField';
import { SuggestionInput } from '@/components/ui/SuggestionInput';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';
import { isComposingText } from '@/lib/keyboardShortcuts';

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

function searchAccounts(text: string, signal: AbortSignal): Promise<AccountEntry[]> {
  return listAccounts('', 0, signal, { q: text }).then((page) => page.accounts.slice(0, OFFERED));
}

/**
 * Accounts that match the typed text by name, email, login name, phone or ID
 * prefix, once typing pauses. A failed search offers nothing: the typed text
 * can still be applied as an account ID.
 *
 * `settle` gives an Enter that came before its search the accounts its text
 * finds: the last search's, if it was for that text, or those of a search it
 * runs at once. Typing (`cancel`) or another Enter drops the search an Enter
 * waits for.
 */
function useAccountSearch(text: string) {
  const [found, setFound] = useState<Found>({ text: '', accounts: [] });
  // The last search's accounts as soon as they arrive, before they render.
  const last = useRef(found);
  const settling = useRef<AbortController | null>(null);
  const query = text.trim();
  useEffect(() => {
    if (query.length < 2) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      searchAccounts(query, controller.signal)
        .catch((): AccountEntry[] => [])
        .then((accounts) => {
          if (controller.signal.aborted) return;
          last.current = { text: query, accounts };
          setFound(last.current);
        });
    }, SEARCH_DELAY_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query]);
  useEffect(() => () => settling.current?.abort(), []);

  function cancel() {
    settling.current?.abort();
    settling.current = null;
  }

  function settle(typed: string, then: (accounts: AccountEntry[]) => void) {
    cancel();
    if (last.current.text === typed) {
      then(last.current.accounts);
      return;
    }
    const controller = new AbortController();
    settling.current = controller;
    searchAccounts(typed, controller.signal)
      .catch((): AccountEntry[] => [])
      .then((accounts) => {
        if (!controller.signal.aborted) then(accounts);
      });
  }

  return { accounts: found.text === query ? found.accounts : [], settle, cancel };
}

/** The account a typed or chosen text stands for, if the search found one. */
function accountFor(text: string, accounts: AccountEntry[]): AccountEntry | undefined {
  const exact = accounts.find(
    (account) =>
      account.id === text || accountChoice(account) === text || signInLabel(account) === text,
  );
  return exact ?? (accounts.length === 1 ? accounts[0] : undefined);
}

/**
 * Activity's search: it offers the accounts that match a name, email or ID, and holds the list to
 * the one chosen. Text that names none is taken as an ID.
 */
export function UserSearch({ onChoose }: { onChoose: (userId: string) => void }) {
  const [text, setText] = useState('');
  const { accounts, settle, cancel } = useAccountSearch(text);
  const field = useRef<HTMLInputElement>(null);
  useSearchKey(field);

  function chosen(userId: string) {
    setText('');
    onChoose(userId);
  }

  function apply(value: string) {
    const typed = value.trim();
    if (!typed) return;
    // A chosen suggestion, or the one account the shown search found.
    const offered = accountFor(typed, accounts);
    if (offered) {
      chosen(offered.id);
      return;
    }
    // Otherwise what the search for exactly this text finds decides.
    settle(typed, (found) => chosen(accountFor(typed, found)?.id ?? typed));
  }

  return (
    <SearchField
      as={SuggestionInput}
      ref={field}
      label="User"
      placeholder="Find a user"
      autoComplete="off"
      spellCheck={false}
      value={text}
      onChange={(value) => {
        cancel();
        setText(value);
      }}
      suggestions={accounts.map(accountChoice)}
      onChoose={apply}
      onKeyDown={(event) => {
        if (isComposingText(event.nativeEvent)) return;
        if (event.key === 'Enter') apply(text);
        if (event.key !== 'Escape') return;
        event.preventDefault();
        cancel();
        if (text) setText('');
        else event.currentTarget.blur();
      }}
      className={LIST_SEARCH}
    />
  );
}
