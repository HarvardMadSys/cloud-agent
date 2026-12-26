'use client';

import { accountFlag } from '@/lib/storedSetting';

/** Whether Nimbo says lines by itself, which it does until the account turns that off. */
export const { storageKey: talksStorageKey, useFlag: useNimboTalks } = accountFlag(
  'agents.nimbo.talks.',
  true,
);
