'use client';

import { useEffect } from 'react';
import { getInsights } from '@/lib/api/insights';
import { onProfileSaved } from '@/lib/api/profileEvents';
import { createAccountResource } from '@/components/features/profile/accountResource';

const insights = createAccountResource(getInsights);

export function useUserHomeProfile(userId?: string) {
  const { data: view, loading, error, retry } = insights.useResource(userId);
  // The avatar in them is of the companion the owner had.
  useEffect(() => onProfileSaved(retry), [retry]);
  return { view, loading, error, retry };
}
