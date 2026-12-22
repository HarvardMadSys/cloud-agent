import { accountFlag } from '../accountFlag';

// Whether the task list folds away when a run's sandbox starts. The list keeps
// the layout its reader left it in unless they turn this on in My Settings:
// a list that closed by itself hid the other running tasks and moved the page
// under the reader. Saved per account in this browser, like the keyboard
// shortcuts, and shared with every tab.

export const { storageKey: sidebarFoldStorageKey, useFlag: useSidebarFoldPreference } = accountFlag(
  'agents.sidebar.fold-on-start.',
  false,
);
