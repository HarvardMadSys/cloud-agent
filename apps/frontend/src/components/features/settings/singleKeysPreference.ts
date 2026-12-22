import { accountFlag } from '@/components/features/agents/accountFlag';

// Whether keys pressed alone act on a task's page; can be turned off because speech input and
// slipped fingers press them by accident (WCAG 2.1.4).

export const { storageKey: singleKeysStorageKey, useFlag: useSingleKeysPreference } = accountFlag(
  'agents.single-keys.',
  true,
);
