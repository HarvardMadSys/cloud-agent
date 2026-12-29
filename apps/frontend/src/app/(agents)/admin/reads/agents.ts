import { getRuntimeUpgrades } from '@/lib/api/adminRuntimeUpgrades';

import { adminKept } from '../adminKept';

export const runtimeUpgrades = adminKept('runtime-upgrades', (signal) =>
  getRuntimeUpgrades(signal),
);
