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
import { accountLabel, accountName, signInLabel } from '../users/naming';
import { bestFirst } from './bestFirst';

/** The pause in typing that the server is asked after. */
export const USERS_DELAY_MS = 200;
/** One letter finds too many people to say anything. */
export const USERS_FROM = 2;

const ignoreDenied = () => {};

function itemOf(account: AccountEntry, t: Translator): PaletteItem {
  const signsIn = signInLabel(account);
  const label = accountName(account) ?? accountLabel(account, t);
  const facts = [
    signsIn === label || signsIn === account.id ? null : signsIn,
    account.status === 'suspended' ? t('adminAccounts.state.suspended') : null,
    account.status === 'deleted' ? t('adminAccounts.state.deleted') : null,
  ];
  return {
    label,
    href: adminUserHref(account.id),
    kind: facts.filter(Boolean).join(' · ') || undefined,
  };
}

/**
 * The accounts that `asked` finds, once typing pauses. Until their answer is here, those of the one
 * before stay, as far as they have the words that are typed now.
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
  const reading = settled !== asked || loading;
  const failed = settled === asked && error ? `Could not search the users: ${error}` : null;
  if (settled === asked && data) {
    return { items: data.accounts.map((one) => itemOf(one, t)), reading, failed };
  }
  const earlier = (last?.accounts ?? []).map((account) => {
    const item = itemOf(account, t);
    return { item, names: [item.label, item.kind ?? ''], words: [] };
  });
  const still = bestFirst(earlier, asked);
  return { items: still.length ? still : null, reading, failed };
}
