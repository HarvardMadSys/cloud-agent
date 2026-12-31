import { useState } from 'react';

import type { PaletteGroup, PaletteItem } from '@/components/features/admin/palette/Palette';
import { useT } from '@/components/providers';
import type { AccountEntry } from '@/lib/api/accounts';
import type { Translator } from '@/lib/i18n/translate';
import { useSettledValue } from '@/lib/useSettledValue';

import { adminUserHref } from '../adminLinks';
import { useAdminView } from '../adminKept';
import { accountsOffered } from '../reads/users';
import { useAdminRead } from '../useAdminRead';
import { peopleHref } from '../users/filters';
import { accountLabel, accountName, signInLabel } from '../users/naming';
import { bestFirst, FOUND, isNamed, type Findable } from './bestFirst';

/** The pause in typing that the server is asked after. */
export const USERS_DELAY_MS = 200;
/** One letter finds too many people to say anything. */
export const USERS_FROM = 2;

const ignoreDenied = () => {};

/**
 * What a person is called by. Everyone at one place has the same domain, so it is a part of that
 * only where `asked` has an `@` too, as a whole email has.
 */
function namesOf({ label, kind = '' }: PaletteItem, asked: string): string[] {
  return asked.includes('@') ? [label, kind] : [label, kind].map((name) => name.split('@')[0]);
}

function personOf(account: AccountEntry, asked: string, t: Translator): Findable<PaletteItem> {
  const signsIn = signInLabel(account, t);
  const label = accountName(account) ?? accountLabel(account, t);
  const kind = signsIn === label || signsIn === account.id ? undefined : signsIn;
  const state =
    account.status === 'suspended' || account.status === 'deleted'
      ? t(`adminAccounts.state.${account.status}`)
      : undefined;
  const item = { label, href: adminUserHref(account.id), kind, state };
  return { item, names: namesOf(item, asked), words: [label, kind ?? ''] };
}

/**
 * The accounts that `asked` finds, once typing pauses, those first whose name or email begins with
 * it. Until their answer is here, those of the one before stay, as far as they have the words that
 * are typed now.
 */
export function useUsersFound(asked: string): Omit<PaletteGroup, 'key' | 'name'> {
  const t = useT();
  const settled = useSettledValue(asked, USERS_DELAY_MS);
  const view = useAdminView(accountsOffered, settled);
  const { data, error, loading } = useAdminRead(
    view,
    0,
    ignoreDenied,
    settled.length >= USERS_FROM,
  );
  const [last, setLast] = useState(data);
  if (data && data !== last) setLast(data);
  const answer = settled === asked ? data : null;
  const people = ((answer ?? last)?.accounts ?? []).map((account) => personOf(account, asked, t));
  const best = bestFirst(people, asked);
  // Also those that the server found by what is not shown, such as a phone number.
  const rest = answer ? people.map(({ item }) => item).filter((item) => !best.includes(item)) : [];
  const items = [...best, ...rest].slice(0, FOUND);
  return {
    items: answer || items.length ? items : null,
    more:
      answer && people.length > FOUND
        ? { label: 'More in Users', href: peopleHref(new URLSearchParams({ q: asked }).toString()) }
        : undefined,
    people: true,
    named: items.length > 0 && isNamed(namesOf(items[0], asked), asked),
    reading: settled !== asked || loading,
    failed: settled === asked && error ? `Could not search the users: ${error}` : null,
  };
}
