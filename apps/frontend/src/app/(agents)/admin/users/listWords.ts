import { useMemo } from 'react';
import type { ListWords } from '@/components/features/admin/list/listWords';
import { useT } from '@/components/providers/LocaleProvider';

/** What the lists of Users say by themselves, in the administrator's language. */
export function useUsersListWords(): ListWords {
  const t = useT();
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
      selectAll: t('adminAccounts.list.selectAll'),
      select: (row) => t('adminAccounts.list.select', { row }),
      loading: (what) => t('adminAccounts.list.loading', { what }),
      failed: (what) => t('adminAccounts.list.failed', { what }),
      noMatch: (what) => t('adminAccounts.list.noMatch', { what }),
      stale: (time) => t('adminAccounts.list.stale', { time }),
    }),
    [t],
  );
}
