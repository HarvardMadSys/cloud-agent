import { accountFlag } from '@/lib/storedSetting';

/** Whether the account reads its servers as a table; as dials until it says so. */
export const { useFlag: useServersAsTable } = accountFlag('agents.admin.serversAsTable.', false);
