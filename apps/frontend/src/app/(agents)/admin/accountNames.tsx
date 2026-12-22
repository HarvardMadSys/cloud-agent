'use client';
// Admin pages name an account one way wherever they name one: `AccountName`,
// its name, then its email (or login name or phone), linking to the account's
// page in Admin → Users, with a card on hover, on keyboard focus and from a tap
// on its initial that shows the full id and the other accounts with the same
// name. Most admin pages
// carry only an account id (Activity, Sandboxes, Usage, the Audit log, a
// review's reviewer). Ids asked for in one render are looked up together, once
// per page load; an id with no account, or a lookup that fails, shows the end
// of the id, and the card shows all of it.
import { useCallback, useEffect, useSyncExternalStore, type ReactNode } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { translate, type Translator } from '@/lib/i18n/translate';
import { shortId } from '@/lib/shortId';
import { AccountAnchor } from './AccountAnchor';
import type { SameName, Shown } from './AccountCard';
import { adminUserHref } from './adminLinks';
import { accountLabel, accountName, signInLabel } from './users/naming';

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
  const { t } = useLocale();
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
 * Accounts a page has read in full, such as People's list, so that names on
 * the page compare against them too and are not looked up again.
 */
export function rememberAccounts(accounts: AccountEntry[]) {
  if (accounts.length === 0) return;
  for (const account of accounts) known.set(account.id, account);
  changed();
}

/** A name as the server compares two names: without case, trimmed, runs of spaces as one. */
export function sameNameKey(name: string): string {
  return name.trim().replace(/\s+/g, ' ').toLowerCase();
}

let index: { version: number; byName: Map<string, AccountEntry[]> } | null = null;

/** The accounts this page knows, by their name; rebuilt when one arrives. */
function byName(): Map<string, AccountEntry[]> {
  if (index?.version === version) return index.byName;
  const names = new Map<string, AccountEntry[]>();
  for (const account of known.values()) {
    const name = account && accountName(account);
    if (!name) continue;
    const key = sameNameKey(name);
    names.set(key, [...(names.get(key) ?? []), account]);
  }
  index = { version, byName: names };
  return names;
}

/** How many other accounts the card names. */
const SAME_NAME_SHOWN = 3;

/**
 * The other accounts with `account`'s name. An application waiting for review
 * carries the server's answer, which counts every account; for any other
 * account it is those this page has loaded, so no read scans every account.
 */
export function sameNameAs(account: AccountEntry): SameName | null {
  const server = account.same_name;
  if (server && server.total > 0) {
    return {
      total: server.total,
      accounts: server.accounts.map(({ id, label }) => ({ id, label })),
    };
  }
  const name = accountName(account);
  if (!name) return null;
  const others = (byName().get(sameNameKey(name)) ?? []).filter(({ id }) => id !== account.id);
  if (others.length === 0) return null;
  return {
    total: others.length,
    accounts: others.slice(0, SAME_NAME_SHOWN).map((other) => ({
      id: other.id,
      label: signInLabel(other),
    })),
  };
}

/** {@link sameNameAs}, for a component that shows it as accounts arrive. */
export function useSameName(account: AccountEntry): SameName | null {
  useSyncExternalStore(
    subscribe,
    () => version,
    () => version,
  );
  return sameNameAs(account);
}

/**
 * The words around a name, and the language they are in: the administrator's
 * on a page that follows it (People), else English, as the rest of such a page.
 */
function useWords(localized: boolean): { t: Translator; lang: string } {
  const { locale, t } = useLocale();
  if (localized) return { t, lang: LOCALE_HTML_LANG[locale] };
  return { t: (key, vars) => translate('en', key, vars), lang: 'en' };
}

/** How the element names an account, from what is known of it. */
function describe(
  account: AccountEntry | null | undefined,
  id: string,
  recorded: string | null,
  t: Translator,
): Shown {
  if (!account) {
    return recorded
      ? { primary: recorded, secondary: shortId(id), idOnly: true }
      : { primary: shortId(id), secondary: null, idOnly: true };
  }
  const name = accountName(account);
  const label = signInLabel(account);
  const contact = label !== account.id ? label : null;
  if (name) return { primary: name, secondary: contact, idOnly: false };
  if (contact) return { primary: contact, secondary: null, idOnly: false };
  return { primary: t('adminAccounts.unnamed'), secondary: shortId(id), idOnly: true };
}

/**
 * The account's state in words when it cannot act; an active one says nothing.
 * An erased account keeps the closed state, so erased is read first.
 */
function stateOf(
  account: AccountEntry | null | undefined,
  gone: { deleted: boolean; erased: boolean },
  t: Translator,
): string | null {
  if (gone.erased || account?.erased_at) return t('adminAccounts.identity.erased');
  if (gone.deleted || account?.status === 'deleted') return t('adminAccounts.state.deleted');
  if (account?.status === 'suspended') return t('adminAccounts.state.suspended');
  return null;
}

/**
 * What the name's link or button says: the name and how it signs in, or the
 * end of the id. Where they do not fit, the second gives way first.
 */
function Words({ shown, label }: { shown: Shown; label?: string }) {
  const secondary = label ? null : shown.secondary;
  // With nothing else to name it by, the end of its id stands alone.
  const idAlone = !label && shown.idOnly && !shown.secondary;
  return (
    <>
      <span className={`max-w-full shrink-0 truncate ${idAlone ? 'font-mono' : ''}`}>
        {label ?? shown.primary}
      </span>
      {secondary && ' '}
      {secondary && (
        <span
          className={`min-w-0 truncate text-[0.92em] text-secondary ${shown.idOnly ? 'font-mono' : ''}`}
        >
          {secondary}
        </span>
      )}
    </>
  );
}

/**
 * One account, as every admin page names it: a letter for it, its name, then
 * how it signs in, linking to its page; a mark when another account the page
 * knows has the same name; and, on hover, on keyboard focus and from a tap on
 * its initial, a card with the full id to copy. Until the account is known,
 * and when no account has the id any more, it shows `recorded` (the name a
 * record kept) or the end of the id; the card then opens from a button.
 */
export function AccountName({
  id,
  recorded = null,
  deleted = false,
  erased = false,
  label,
  localized = false,
  withState = true,
  className = '',
}: {
  /** The account's id, or an `admin:` actor. */
  id: string;
  /** The name a record kept for the account, for when it cannot be read. */
  recorded?: string | null;
  /** The record says the account was closed since (true for an erased one too). */
  deleted?: boolean;
  /** The record says the account was erased since. */
  erased?: boolean;
  /** What to call the account in place of its name, such as "You". */
  label?: string;
  /** The page follows the administrator's language (People). */
  localized?: boolean;
  /** Off where the page shows the account's status itself, as Usage's pills do. */
  withState?: boolean;
  className?: string;
}) {
  const accountOf = useAccounts([id]);
  const account = accountOf(id);
  const accountId = accountIdOf(id);
  const { t, lang } = useWords(localized);
  const shown = describe(account, accountId, recorded, t);
  const state = stateOf(account, { deleted, erased }, t);
  const stateShown = withState && state;
  return (
    <AccountAnchor
      id={accountId}
      shown={shown}
      href={account ? adminUserHref(accountId) : null}
      missing={account === null}
      state={state}
      same={account ? sameNameAs(account) : null}
      t={t}
      lang={lang}
      name={<Words shown={shown} label={label} />}
      nameClassName={account ? 'hover:[&>:first-child]:underline' : ''}
      className={className}
    >
      {stateShown && ' '}
      {stateShown && <span className="shrink-0 text-[0.92em] text-muted">{state}</span>}
    </AccountAnchor>
  );
}

/**
 * An account a page has read in full and names in its own columns, as
 * People's rows do: the initial, the same-name mark and the card with the
 * full id are AccountName's, and the words follow the administrator's language.
 */
export function ListedAccountName({
  account,
  href,
  name,
  nameLabel,
  nameClassName,
  badge,
  children,
}: {
  account: AccountEntry;
  /** The account's page, with whatever the list adds to it. */
  href: string;
  name: ReactNode;
  nameLabel?: string;
  nameClassName?: string;
  badge?: ReactNode;
  children?: ReactNode;
}) {
  const { t, lang } = useWords(true);
  const same = useSameName(account);
  return (
    <AccountAnchor
      id={account.id}
      shown={describe(account, account.id, null, t)}
      href={href}
      missing={false}
      state={stateOf(account, { deleted: false, erased: false }, t)}
      same={same}
      t={t}
      lang={lang}
      name={name}
      nameLabel={nameLabel}
      nameClassName={nameClassName}
      badge={badge}
    >
      {children}
    </AccountAnchor>
  );
}
