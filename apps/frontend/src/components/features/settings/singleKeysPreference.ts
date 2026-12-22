import { accountFlag } from '@/components/features/agents/accountFlag';

// Whether keys pressed alone, such as `j` and `1`, act on a task's page. On
// until the account turns them off: speech input and a slipped finger press
// them by accident (WCAG 2.1.4). Kept like the keyboard shortcuts.

export const { storageKey: singleKeysStorageKey, useFlag: useSingleKeysPreference } = accountFlag(
  'agents.single-keys.',
  true,
);
