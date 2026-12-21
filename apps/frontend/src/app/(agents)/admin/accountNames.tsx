'use client';
// Admin pages that carry only an account id (Activity, Sandboxes, Usage, a
// review's reviewer) name the person as Admin → Users does. Ids asked for in
// one render are looked up together, once per page load, and an id with no
// account, or a lookup that fails, keeps showing the id.
import Link from 'next/link';
import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { adminUserHref } from './adminLinks';
import { accountLabel } from './users/naming';

/** The most ids one lookup asks for; the server accepts as many. */
const BATCH = 200;

/** `null`: asked for, and no account has the id. A failed lookup records nothing. */
const known = new Map<string, AccountEntry | null>();
const queued = new Set<string>();
const listeners = new Set<() => void>();
let version = 0;
let flushing = false;

function changed() {
  version += 1;
  for (const listener of listeners) listener();
}

/** The account an id or an `admin:` actor names, without the prefix. */
export function accountIdOf(value: string): string {
  return value.startsWith('admin:') ? value.slice('admin:'.length) : value;
}

async function flush() {
  flushing = false;
  const ids = [...queued];
  queued.clear();
  let learned = false;
  for (let start = 0; start < ids.length; start += BATCH) {
    const chunk = ids.slice(start, start + BATCH);
    try {
      const { accounts } = await lookupAccounts(chunk);
      const found = new Map(accounts.map((account) => [account.id, account]));
      for (const id of chunk) known.set(id, found.get(id) ?? null);
      learned = true;
    } catch {
      // Names are a convenience: the ids stay on the page as they were, and
      // the next page that shows them asks again, so one failed read during
      // a deploy does not leave them unnamed for the rest of the visit.
    }
  }
  // A failed read learned nothing, so pages keep what they show and do not redraw.
  if (learned) changed();
}

function request(ids: Iterable<string>) {
  let added = false;
  for (const id of ids) {
    if (!id || known.has(id) || queued.has(id)) continue;
    queued.add(id);
    added = true;
  }
  // Ids asked for by the components of one render are read together, right after it.
  if (added && !flushing) {
    flushing = true;
    queueMicrotask(() => void flush());
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Forget every name, for tests. */
export function resetAccountNames() {
  known.clear();
  queued.clear();
  flushing = false;
  changed();
}

/**
 * The account behind each id once it is known: `undefined` while it is being
 * looked up, `null` when there is none.
 */
export function useAccounts(values: (string | null | undefined)[]) {
  // The functions below change only when a name arrives, so a page may memoize on them.
  const seen = useSyncExternalStore(
    subscribe,
    () => version,
    () => version,
  );
  const ids = values.filter((value): value is string => !!value).map(accountIdOf);
  const key = ids.join('\n');
  useEffect(() => {
    if (key) request(key.split('\n'));
  }, [key]);
  return useCallback(
    (value: string): AccountEntry | null | undefined => known.get(accountIdOf(value)),
    // `seen` stands for the names known: a new one changes it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [seen],
  );
}

/** How Admin → Users names the account an id or actor names, or `null` without one. */
export function useAccountNames(values: (string | null | undefined)[]) {
  const t = useT();
  const accountOf = useAccounts(values);
  return useCallback(
    (value: string): string | null => {
      const account = accountOf(value);
      return account ? accountLabel(account, t) : null;
    },
    [accountOf, t],
  );
}

/**
 * One account in a table: its name, linking to it in Admin → Users, with the
 * id in the tooltip; the id itself until the name is known or if it has none.
 */
export function AccountName({ id, className = '' }: { id: string; className?: string }) {
  const nameOf = useAccountNames([id]);
  const name = nameOf(id);
  const accountId = accountIdOf(id);
  if (!name) {
    return (
      <span className={`block truncate font-mono ${className}`} title={id}>
        {id}
      </span>
    );
  }
  return (
    <Link
      href={adminUserHref(accountId)}
      className={`block truncate hover:underline ${className}`}
      title={`${name} · ${accountId}`}
    >
      {name}
    </Link>
  );
}
