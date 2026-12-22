'use client';

import { useCallback, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { failure } from '@/lib/i18n/translate';
import { listSkills, type SkillSummaryApi } from '@/lib/api/skills';
import { appQueryClient } from '@/lib/query/appQueryClient';

const NONE: SkillSummaryApi[] = [];

/**
 * The account's skills. A view that mounts shows the last answer and reads again behind it, which
 * is also how a change made in another tab arrives. A change made in this one goes through
 * `setSkills`. A failed read shows its error and no skills, and the next one starts as the first
 * did.
 */
export function useSkillLibrary(account: string | undefined) {
  const queryKey = useMemo(() => ['skills', account ?? null], [account]);
  const { data, error, isPending, isFetching, refetch } = useQuery(
    // Kept for the visit: nothing shows the skills between two New task pages.
    { queryKey, queryFn: listSkills, gcTime: Infinity },
    appQueryClient,
  );
  const setSkills = useCallback(
    (update: (skills: SkillSummaryApi[]) => SkillSummaryApi[]) => {
      const reading = appQueryClient.getQueryState(queryKey)?.fetchStatus === 'fetching';
      appQueryClient.setQueryData<SkillSummaryApi[]>(queryKey, (skills) => update(skills ?? NONE));
      // A read sent before the change would put the old skills back.
      if (reading) void appQueryClient.invalidateQueries({ queryKey, refetchType: 'all' });
    },
    [queryKey],
  );
  const reload = useCallback(async () => {
    await refetch();
  }, [refetch]);
  const loading = isPending || (error !== null && isFetching);
  return {
    skills: error ? NONE : (data ?? NONE),
    setSkills,
    loading,
    error: error && !loading ? failure(error, 'skills.loadFailed') : null,
    reload,
  };
}
