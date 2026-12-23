import { browserSetting } from '@/lib/storedSetting';

export type Density = 'compact' | 'comfortable';

/**
 * How tall the People table's rows are: compact rows hold one line, comfortable ones a second.
 */
export const useDensity = browserSetting<Density>(
  'agents.admin.users.density',
  (saved) => (saved === 'comfortable' ? 'comfortable' : 'compact'),
  (density) => density,
);
