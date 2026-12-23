import { browserFlag } from '@/lib/storedSetting';

export const OVERVIEW_EXPANDED_STORAGE_KEY = 'agents.trajectory.overview.expanded';

/**
 * Whether the Trajectory's execution overview is open as the full card or folded to its strip.
 * Folded by default, so the step list has the height.
 */
export const useOverviewExpanded = browserFlag(OVERVIEW_EXPANDED_STORAGE_KEY);
