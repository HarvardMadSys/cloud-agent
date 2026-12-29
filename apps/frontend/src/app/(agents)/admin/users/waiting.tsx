'use client';
// Going through the people who wait for a decision, from one's page to the next one's.
import { useRouter } from 'next/navigation';
import { useEffect, useRef } from 'react';
import { focusLost } from '@/components/features/admin/list/listFocus';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { useAdminView } from '../adminKept';
import { people } from '../reads/users';
import { StepLink } from '../StepLink';
import { useAdminRead } from '../useAdminRead';
import { accountPage } from './accountStates';
import { toDecide } from './decisions';
import { filtersFromQuery, queryFromFilters } from './filters';

/** The person whose page one of the ways here has just opened: its title takes the focus. */
let opened: string | null = null;

/**
 * The page's title. It takes the focus when the page was opened from the one before it, and when
 * the buttons that had it have gone with what they did, which `acted` tells it to watch for.
 */
export function useFocusedTitle(accountId: string, account: AccountEntry | null) {
  const title = useRef<HTMLHeadingElement>(null);
  const watching = useRef(false);
  const shown = account !== null;
  useEffect(() => {
    if (!shown || opened !== accountId) return;
    opened = null;
    title.current?.focus();
  }, [accountId, shown]);
  useEffect(() => {
    if (!watching.current) return;
    watching.current = false;
    if (focusLost()) title.current?.focus();
  }, [account]);
  return {
    title,
    /** Something was done or has changed: the account that is read next may have other buttons. */
    acted: () => {
      watching.current = true;
    },
    /** To the title, where the button that had the focus has gone already. */
    keepFocus: () => {
      if (focusLost()) title.current?.focus();
    },
  };
}

interface Waiting {
  /** The account as the list has it, until its own answer has come. */
  listed: AccountEntry | null;
  /** Null where the list never had it, or had it alone. */
  place: Place | null;
  /**
   * Once it is decided: takes it out of the list and opens the next one, if there is one and the
   * page is not to `stay`.
   */
  decided: (stay: boolean) => boolean;
}

/** Which of how many who wait, or null for one who no longer does. */
interface Place {
  at: number | null;
  total: number;
  previous: string | null;
  next: string | null;
}

/**
 * The people waiting, in the order of the People view this page was opened from where that shows
 * people waiting, and else of all. After the last comes the first. Of more than one page of them,
 * the first page is gone through.
 */
export function useWaiting(
  accountId: string,
  from: string,
  enabled: boolean,
  onDenied: () => void,
): Waiting {
  const router = useRouter();
  const filters = filtersFromQuery(from);
  const view = filters.status === 'pending' ? queryFromFilters(filters) : 'status=pending';
  const { data, replace } = useAdminRead(useAdminView(people, view, 0), 0, onDenied, enabled);
  const all = data?.accounts ?? [];
  const waiting = all.filter(toDecide);
  const at = waiting.findIndex(({ id }) => id === accountId);
  // The server's count has those too whose account is suspended.
  const total = (data?.total ?? 0) - (all.length - waiting.length);
  const wraps = data?.next_cursor === null;
  const beside = (step: 1 | -1) => {
    const index = at + step;
    const person = waiting[wraps ? (index + waiting.length) % waiting.length : index];
    return person?.id ?? null;
  };
  const known = at >= 0 && waiting.length > 1;
  const place = known ? { at: at + 1, total, previous: beside(-1), next: beside(1) } : null;
  // The way to the others stays on the page of one just decided, from where it was among them.
  const last = useRef<{ id: string; place: Place } | null>(null);
  if (place) last.current = { id: accountId, place: { ...place, at: null, total: total - 1 } };
  const left = last.current?.id === accountId ? last.current.place : null;
  return {
    listed: waiting[at] ?? null,
    place: place ?? left,
    decided: (stay) => {
      const next = place?.next ?? place?.previous;
      if (data)
        replace({
          ...data,
          accounts: all.filter(({ id }) => id !== accountId),
          total: data.total - (at >= 0 ? 1 : 0),
        });
      if (!next || stay) return false;
      opened = next;
      router.push(accountPage({ id: next }, from));
      return true;
    },
  };
}

/** `1 of 3 waiting`, with the way to the person before and after. */
export function WaitingSteps({ place, from }: { place: Waiting['place']; from: string }) {
  const t = useT();
  if (!place) return null;
  const to = (id: string | null) => ({
    href: id && accountPage({ id }, from),
    onClick: () => {
      opened = id;
    },
  });
  return (
    <nav
      aria-label={t('adminAccounts.waiting.label')}
      className="mr-2 flex items-center gap-1 max-[480px]:mr-0 max-[480px]:w-full"
    >
      <span className="px-1 text-[13px] tabular-nums text-muted max-[480px]:mr-auto max-[480px]:pl-0">
        {place.at === null
          ? t('adminAccounts.waiting.more', { count: place.total })
          : t('adminAccounts.waiting.place', { at: place.at, total: place.total })}
      </span>
      <StepLink back label={t('adminAccounts.waiting.previous')} {...to(place.previous)} />
      <StepLink label={t('adminAccounts.waiting.next')} {...to(place.next)} />
    </nav>
  );
}
