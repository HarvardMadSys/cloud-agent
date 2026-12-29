import {
  getDatabaseBackupStatus,
  getDatabaseTables,
  getDatabaseTools,
} from '@/lib/api/adminDatabase';

import { adminKept } from '../adminKept';

export const databaseTables = adminKept('database-tables', async (signal) => ({
  ...(await getDatabaseTables(signal)),
  /** When they were read, in milliseconds. */
  read_at: Date.now(),
}));
export const databaseTools = adminKept('database-tools', (signal) => getDatabaseTools(signal));
export const databaseBackup = adminKept('database-backup', (signal) =>
  getDatabaseBackupStatus(signal),
);
