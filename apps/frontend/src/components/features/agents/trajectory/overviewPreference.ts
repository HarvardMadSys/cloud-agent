'use client';

import { accountFlag } from '../accountFlag';

// Whether the Trajectory's execution overview is open as the full card or folded to its strip, kept
// in this browser for every account. Folded by default, so the step list has the height.

const { storageKey, useFlag } = accountFlag('agents.trajectory.overview.', false);

export const OVERVIEW_EXPANDED_STORAGE_KEY = storageKey('expanded');

export const useOverviewExpanded = () => useFlag('expanded');
