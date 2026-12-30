// What administrator setup reads with its recovery token. It is kept nowhere: it goes with the
// page.
import { getConfiguration } from '@/lib/api/adminConfiguration';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';

export const setupConfiguration = (token: string) => getConfiguration(undefined, token);

/** What is left to set up. */
export const setupStatus = async (token: string) =>
  (await getAgentAdminSettings(undefined, token)).setup;
