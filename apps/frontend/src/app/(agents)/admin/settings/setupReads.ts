// What administrator setup reads with its recovery token. It is kept nowhere: it goes with the
// page.
import { getConfiguration } from '@/lib/api/adminConfiguration';

export const setupConfiguration = (token: string) => getConfiguration(undefined, token);
