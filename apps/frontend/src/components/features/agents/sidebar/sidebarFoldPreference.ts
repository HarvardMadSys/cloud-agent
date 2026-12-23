import { accountFlag } from '@/lib/storedSetting';

// Whether the task list folds away when a run's sandbox starts. Off by default: a list that closed
// by itself hid the other running tasks and moved the page under the reader.

export const { storageKey: sidebarFoldStorageKey, useFlag: useSidebarFoldPreference } = accountFlag(
  'agents.sidebar.fold-on-start.',
  false,
);
