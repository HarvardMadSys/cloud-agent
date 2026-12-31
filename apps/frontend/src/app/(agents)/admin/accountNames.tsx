'use client';
// Names accounts by id on admin pages. Ids asked for in one render are looked up together, once per
// page load; an id with no account, or a failed lookup, shows the end of the id.
import { useCallback, useLayoutEffect, useSyncExternalStore, type ReactNode } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { Bone } from '@/components/ui/Bone';
import { EmailText } from '@/components/ui/UrlText';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { translate, type Translator } from '@/lib/i18n/translate';
import { shortId } from '@/lib/shortId';
import { AccountAnchor } from './AccountAnchor';
import type { SameName, Shown } from './AccountCard';
import { adminUserHref } from './adminLinks';
import { accountLabel, accountName, markedLabel, signInLabel } from './users/naming';

/** The most ids the server accepts in one lookup. */
const BATCH = 200;

/** `null`: no account has the id. A failed lookup records nothing. */
const known = new Map<string, AccountEntry | null>();
const queued = new Set<string>();
/** Asked for, and not answered yet. */
const asking = new Set<string>();
/** Those of `asking` that a view asked for meanwhile, to be asked for once more if that fails. */
const owed = new Set<string>();
/** Those whose last lookup failed, with when it did. Asked for again, one is not among them. */
const failed = new Map<string, number>();
/** Those that a page has waited for as long as it may. */
const late = new Set<string>();
const listeners = new Set<() => void>();
let version = 0;
let flushing = false;

function changed() {
  version += 1;
  for (const listener of listeners) listener();
}

/** The account an id or an `admin:` actor names. */
export function accountIdOf(value: string): string {
  return value.startsWith('admin:') ? value.slice('admin:'.length) : value;
}

async function flush() {
  flushing = false;
  const ids = [...queued];
  queued.clear();
  for (const id of ids) asking.add(id);
  for (let start = 0; start < ids.length; start += BATCH) {
    const chunk = ids.slice(start, start + BATCH);
    try {
      const { accounts } = await lookupAccounts(chunk);
      const found = new Map(accounts.map((account) => [account.id, account]));
      for (const id of chunk) known.set(id, found.get(id) ?? null);
    } catch {
      // The next page that shows them asks again.
      for (const id of chunk) failed.set(id, performance.now());
    }
    const again = chunk.filter((id) => failed.has(id) && owed.has(id));
    for (const id of chunk) {
      asking.delete(id);
      owed.delete(id);
    }
    request(again);
  }
  if (ids.length) changed();
}

function request(ids: Iterable<string>) {
  let added = false;
  let cleared = false;
  for (const id of ids) {
    if (!id || known.has(id) || queued.has(id)) continue;
    if (asking.has(id)) {
      owed.add(id);
      continue;
    }
    queued.add(id);
    added = true;
    if (failed.delete(id)) cleared = true;
  }
  if (cleared) changed();
  if (added && !flushing) {
    flushing = true;
    queueMicrotask(() => void flush());
  }
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** How long a page waits for the names in its facts. */
const NAMES_WAIT_MS = 1_000;
/** How long after a failure the reads behind a page, such as a poll, ask for no name again. */
const NAMES_AGAIN_MS = 30_000;

/**
 * Asks for these names, and ends once each is read or has failed, or a second is over. The read
 * behind a page whose facts name a person waits for it, so that the page appears with a long email
 * and the account's state in place, and nothing moves for them. A page that shows a kept answer
 * does so at once, and where the name did not come in time or at all, no later read waits for it.
 */
export async function namesRead(values: (string | null | undefined)[]): Promise<void> {
  const ids = values.filter((value): value is string => !!value).map(accountIdOf);
  const asked = ids.filter((id) => !failed.has(id) && !late.has(id));
  const paused = (id: string) => performance.now() - (failed.get(id) ?? -Infinity) < NAMES_AGAIN_MS;
  request(ids.filter((id) => !paused(id)));
  const waiting = () => asked.some((id) => queued.has(id) || asking.has(id));
  if (!waiting()) return;
  await new Promise<void>((resolve) => {
    const end = () => {
      stop();
      clearTimeout(timer);
      resolve();
    };
    const stop = subscribe(() => {
      if (!waiting()) end();
    });
    const timer = setTimeout(() => {
      for (const id of asked) late.add(id);
      end();
    }, NAMES_WAIT_MS);
  });
}

/** For the test setup. */
export function resetAccountNames() {
  known.clear();
  queued.clear();
  asking.clear();
  owed.clear();
  failed.clear();
  late.clear();
  flushing = false;
  changed();
}

/** Re-renders the caller when a name arrives. */
function useVersion(): number {
  return useSyncExternalStore(
    subscribe,
    () => version,
    () => version,
  );
}

export function useAccounts(values: (string | null | undefined)[]) {
  // The callback changes only when a name arrives, so a page may memoize on it.
  const seen = useVersion();
  const ids = values.filter((value): value is string => !!value).map(accountIdOf);
  const key = ids.join('\n');
  // Before the paint: where the last lookup failed, that is not said while a new one is out.
  useLayoutEffect(() => {
    if (key) request(key.split('\n'));
  }, [key]);
  return useCallback(
    (value: string): AccountEntry | null | undefined => known.get(accountIdOf(value)),
    // `seen` stands for the names known.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [seen],
  );
}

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
 * Accounts a page has read in full, so its names compare against them and are not looked up again.
 */
export function rememberAccounts(accounts: AccountEntry[]) {
  if (accounts.length === 0) return;
  for (const account of accounts) known.set(account.id, account);
  changed();
}

/** A name as the server compares two names. */
export function sameNameKey(name: string): string {
  return name.trim().replace(/\s+/g, ' ').toLowerCase();
}

let index: { version: number; byName: Map<string, AccountEntry[]> } | null = null;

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

const SAME_NAME_SHOWN = 3;

/**
 * An application waiting for review carries the server's answer, which counts every account; for
 * any other account it is those this page has loaded, so no read scans every account.
 */
export function sameNameAs(account: AccountEntry, t: Translator): SameName | null {
  const server = account.same_name;
  if (server && server.total > 0) {
    return {
      total: server.total,
      accounts: server.accounts.map((other) => ({ id: other.id, label: markedLabel(other, t) })),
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
      label: signInLabel(other, t),
    })),
  };
}

const inEnglish: Translator = (key, vars) => translate('en', key, vars);

/** The administrator's language on a page that follows it (People), else English. */
export function useWords(localized: boolean): { t: Translator; lang: string } {
  const { locale, t } = useLocale();
  if (localized) return { t, lang: LOCALE_HTML_LANG[locale] };
  return { t: inEnglish, lang: 'en' };
}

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
  const label = signInLabel(account, t);
  const contact = label !== account.id ? label : null;
  if (name) return { primary: name, secondary: contact, idOnly: false };
  if (contact) return { primary: contact, secondary: null, idOnly: false };
  return { primary: t('adminAccounts.unnamed'), secondary: shortId(id), idOnly: true };
}

/** What `AccountName` shows for each account, its name first; empty until it is known. */
export function useShownNames(values: (string | null | undefined)[]) {
  const accountOf = useAccounts(values);
  return useCallback(
    (value: string): string[] => {
      const account = accountOf(value);
      if (!account) return [];
      const { primary, secondary } = describe(account, accountIdOf(value), null, inEnglish);
      return secondary ? [primary, secondary] : [primary];
    },
    [accountOf],
  );
}

/** The same for one account, and whether it is still on its way. */
export function useShownName(value: string | null): { names: string[]; coming: boolean } {
  const nameOf = useShownNames([value]);
  if (!value) return { names: [], coming: false };
  const id = accountIdOf(value);
  return { names: nameOf(id), coming: !known.has(id) && !failed.has(id) };
}

/** The line under a name that has no email or ID to put there. */
function withoutEmail(
  account: AccountEntry | null | undefined,
  id: string,
  t: Translator,
): ReactNode {
  if (account) return t('adminAccounts.unnamed');
  if (account === null) return t('adminAccounts.missingTitle');
  if (failed.has(id)) return t('adminAccounts.mail.unread');
  return <Bone className="inline-block h-2 w-28 align-middle" />;
}

/** An erased account keeps the closed state, so erased is read first. */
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
 * Two are as high as a row's name and the line under it, so that no row grows as they arrive. The
 * card has the whole of a longer one.
 */
const TWO_LINES = 'line-clamp-2 leading-[1.1875rem] [overflow-wrap:anywhere]';

/**
 * Where the two do not fit on one line, the second gives way first, and goes once only a few
 * letters fit. Stacked, it has the lines under the name, so that two people with one name differ.
 */
function Words({
  shown,
  label,
  alone,
  stacked,
  fit,
}: {
  shown: Shown;
  label?: string;
  alone: boolean;
  stacked: boolean;
  /** The class of a name that is too long for its line. */
  fit: string;
}) {
  const secondary = label || alone ? null : shown.secondary;
  const idAlone = !label && shown.idOnly && !shown.secondary;
  const mono = shown.idOnly ? 'font-mono' : '';
  if (stacked) {
    return (
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {/* Another font makes a line taller, unless its own line is lower. */}
        <span className={idAlone ? 'font-mono leading-4' : ''}>
          <EmailText>{label ?? shown.primary}</EmailText>
        </span>
        {secondary && ' '}
        {secondary && (
          <span className={`block text-xs text-secondary ${mono}`}>
            <EmailText>{secondary}</EmailText>
          </span>
        )}
      </span>
    );
  }
  return (
    <>
      <span className={`max-w-full shrink-0 ${fit} ${idAlone ? 'font-mono' : ''}`}>
        {label ?? shown.primary}
      </span>
      {secondary && ' '}
      {secondary && (
        // One line tall. A longer email cut to under 80px names nobody, so it
        // wraps below the empty first item, out of sight; the account's card
        // and page still show it.
        <span className="flex h-4 min-w-0 flex-wrap overflow-hidden text-xs text-secondary before:content-['\200b']">
          <span className={`min-w-0 max-w-max shrink grow basis-20 truncate ${mono}`}>
            {secondary}
          </span>
        </span>
      )}
    </>
  );
}

/**
 * One account, as every admin page names it. Until it is known, and when no account has the id any
 * more, it shows `recorded` or the end of the id, and the card opens from a button.
 */
export function AccountName({
  id,
  recorded = null,
  deleted = false,
  erased = false,
  label,
  localized = false,
  withState = true,
  withContact = true,
  stacked = false,
  wraps = false,
  reach,
  className = '',
}: {
  id: string;
  /** The name a record kept, for when the account cannot be read. */
  recorded?: string | null;
  /** Whether the record says the account was closed since (true for an erased one too). */
  deleted?: boolean;
  erased?: boolean;
  /** What to call the account in place of its name, such as "You". */
  label?: string;
  localized?: boolean;
  /** Off where the page shows the account's status itself. */
  withState?: boolean;
  /** Off in a line that goes on after the name: an email without room there leaves a gap. */
  withContact?: boolean;
  /** The email or ID whole, on lines of its own: for a fact that is this account alone. */
  stacked?: boolean;
  /** In a column of a list: a name too long for one line takes two, and is cut after them. */
  wraps?: boolean;
  /** Classes that make the name and its initial larger to press, where the place has the room. */
  reach?: string;
  className?: string;
}) {
  const accountOf = useAccounts([id]);
  const account = accountOf(id);
  const accountId = accountIdOf(id);
  const { t, lang } = useWords(localized);
  const shown = describe(account, accountId, recorded, t);
  const state = stateOf(account, { deleted, erased }, t);
  const stateShown = withState && state;
  const underlined = stacked
    ? 'hover:[&>*>:first-child]:underline'
    : 'hover:[&>:first-child]:underline';
  return (
    <AccountAnchor
      id={accountId}
      shown={shown}
      href={account ? adminUserHref(accountId) : null}
      missing={account === null}
      state={state}
      same={account ? sameNameAs(account, t) : null}
      t={t}
      lang={lang}
      name={
        <Words
          shown={shown}
          label={label}
          alone={!withContact}
          stacked={stacked}
          fit={wraps ? TWO_LINES : 'truncate'}
        />
      }
      nameClassName={account ? underlined : ''}
      stacked={stacked}
      reach={reach}
      className={className}
    >
      {/* Most often the account is read by now (`namesRead`). Else its line is kept for it. */}
      {stacked && !label && !shown.secondary && !(account === null && state) && (
        <span className="block text-xs text-muted">{withoutEmail(account, accountId, t)}</span>
      )}
      {stateShown && ' '}
      {stateShown && <span className="shrink-0 text-xs text-muted">{state}</span>}
    </AccountAnchor>
  );
}

/** An account a page has read in full, as the name of its row in a `ListTable`. */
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
  href: string;
  name: ReactNode;
  nameLabel?: string;
  nameClassName?: string;
  badge?: ReactNode;
  children?: ReactNode;
}) {
  const { t, lang } = useWords(true);
  useVersion();
  return (
    <AccountAnchor
      id={account.id}
      shown={describe(account, account.id, null, t)}
      href={href}
      missing={false}
      state={stateOf(account, { deleted: false, erased: false }, t)}
      same={sameNameAs(account, t)}
      t={t}
      lang={lang}
      name={name}
      nameLabel={nameLabel}
      nameClassName={nameClassName}
      badge={badge}
      opensRow
    >
      {children}
    </AccountAnchor>
  );
}
