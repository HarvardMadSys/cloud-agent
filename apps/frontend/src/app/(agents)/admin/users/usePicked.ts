import { useState } from 'react';
import type { AccountEntry } from '@/lib/api/accounts';

const NONE: ReadonlyMap<string, AccountEntry> = new Map();

/**
 * The accounts ticked in one view of the list, each as it was on screen when it was ticked. A read
 * of the same view leaves them as they are, also where it no longer lists one. Another view, search
 * or filter starts with none, so nothing stays chosen out of sight.
 */
export function usePicked(view: string, listed: AccountEntry[]) {
  const [picked, setPicked] = useState({ view, accounts: NONE });
  if (picked.view !== view) setPicked({ view, accounts: NONE });
  const accounts = picked.view === view ? picked.accounts : NONE;
  const pick = (keys: string[], ticked: boolean) =>
    setPicked((last) => {
      const next = new Map(last.accounts);
      for (const key of keys) {
        const account = listed.find(({ id }) => id === key);
        if (!ticked) next.delete(key);
        else if (account && !next.has(key)) next.set(key, account);
      }
      return { ...last, accounts: next };
    });
  return { accounts, pick, clear: () => setPicked({ view, accounts: NONE }) };
}
