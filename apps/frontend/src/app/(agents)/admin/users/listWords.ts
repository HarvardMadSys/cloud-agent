import { useMemo } from 'react';
import type { ListTimeWords } from '@/components/features/admin/list/listTime';
import type { ListWords } from '@/components/features/admin/list/listWords';
import { useLocale, useT } from '@/components/providers/LocaleProvider';

/** How Users says a short time, in a list or outside one. */
export function useListTimeWords(): ListTimeWords {
  const { locale, t } = useLocale();
  return useMemo(() => ({ locale, unavailable: t('adminAccounts.list.unavailable') }), [locale, t]);
}

/** What the lists of Users say by themselves, in the administrator's language. */
export function useUsersListWords(): ListWords {
  const t = useT();
  const time = useListTimeWords();
  return useMemo(
    () => ({
      filter: t('adminAccounts.list.filter'),
      sortAndFilter: t('adminAccounts.list.sortAndFilter'),
      views: t('adminAccounts.list.views'),
      removeFilter: (filter) => t('adminAccounts.list.removeFilter', { filter }),
      clearFilters: t('adminAccounts.list.clearFilters'),
      refresh: t('adminAccounts.refresh'),
      retry: t('adminAccounts.list.retry'),
      selected: (count) => t('adminAccounts.list.selected', { count }),
      clearSelection: t('adminAccounts.list.clearSelection'),
      moreActions: t('adminAccounts.list.moreActions'),
      selectAll: t('adminAccounts.list.selectAll'),
      select: (row) => t('adminAccounts.list.select', { row }),
      loading: (what) => t('adminAccounts.list.loading', { what }),
      failed: (what) => t('adminAccounts.list.failed', { what }),
      noMatch: (what) => t('adminAccounts.list.noMatch', { what }),
      stale: (at) => t('adminAccounts.list.stale', { time: at }),
      time,
    }),
    [t, time],
  );
}

/** The words of the button that reads more rows (`LoadMore`). */
export function useMoreWords(what: string) {
  const t = useT();
  return {
    more: t('adminAccounts.list.more', { what }),
    loading: t('adminAccounts.list.loading', { what }),
    retry: t('adminAccounts.list.retry'),
  };
}
