import { useState } from 'react';
import type { AccountEntry } from '@/lib/api/accounts';

interface Listed {
  accounts: AccountEntry[];
  /** Whether the list goes on after these. */
  more: boolean;
}

const NONE: ReadonlyMap<string, AccountEntry> = new Map();

const idsOf = (accounts: AccountEntry[]) => new Set(accounts.map(({ id }) => id));

/**
 * Whether an account that `now` does not have has left the list, and has not just moved to a later
 * page of it: one that stood after it is still there, or there are no later pages.
 */
function hasLeft(id: string, before: Listed, now: Listed, listed: ReadonlySet<string>): boolean {
  if (listed.has(id)) return false;
  if (!now.more) return true;
  const at = before.accounts.findIndex((account) => account.id === id);
  return at >= 0 && before.accounts.slice(at + 1).some((account) => listed.has(account.id));
}

/**
 * The accounts ticked in one view of the list, each as it was on screen when it was ticked, also
 * once a read of the same view brings another version of it. One that has left the list by then is
 * no longer ticked, and `gone` counts it until the next change. Another view, search or filter
 * starts with none, so nothing stays chosen out of sight.
 *
 * `listed` is null while the view is first read. Pass the same array for the same answer.
 */
export function usePicked(view: string, listed: AccountEntry[] | null, more: boolean) {
  const [picked, setPicked] = useState({ view, accounts: NONE, gone: 0 });
  const [read, setRead] = useState<Listed | null>(listed && { accounts: listed, more });
  if (picked.view !== view) setPicked({ view, accounts: NONE, gone: 0 });
  if (listed !== null && listed !== read?.accounts) {
    const now = { accounts: listed, more };
    setRead(now);
    if (read && picked.view === view) {
      const ids = idsOf(listed);
      const kept = [...picked.accounts].filter(([id]) => !hasLeft(id, read, now, ids));
      const left = picked.accounts.size - kept.length;
      if (left > 0) setPicked({ view, accounts: new Map(kept), gone: picked.gone + left });
    }
  }
  const { accounts, gone } = picked.view === view ? picked : { accounts: NONE, gone: 0 };
  const pick = (keys: string[], ticked: boolean) =>
    setPicked((last) => {
      const next = new Map(last.accounts);
      for (const key of keys) {
        const account = listed?.find(({ id }) => id === key);
        if (!ticked) next.delete(key);
        else if (account && !next.has(key)) next.set(key, account);
      }
      return { view: last.view, accounts: next, gone: 0 };
    });
  return { accounts, gone, pick, clear: () => setPicked({ view, accounts: NONE, gone: 0 }) };
}
