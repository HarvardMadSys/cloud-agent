import { browserSetting } from '@/lib/storedSetting';

export type Density = 'compact' | 'comfortable';

/** Whether a row of People has a second line, with how the account signs in. */
export const useDensity = browserSetting<Density>(
  'agents.admin.users.density',
  (saved) => (saved === 'compact' ? 'compact' : 'comfortable'),
  (density) => density,
);
