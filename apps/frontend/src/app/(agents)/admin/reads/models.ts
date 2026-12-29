import { getOperatorModelUsage, listOperatorModelConnections } from '@/lib/api/adminOperatorModels';

import { adminKept } from '../adminKept';

export const providedConnections = adminKept('provided-connections', (signal) =>
  listOperatorModelConnections(signal),
);
/** Of one connection, from the first of two UTC days to the last. */
export const connectionUsage = adminKept(
  'connection-usage',
  (signal, id: string, from: string, to: string) => getOperatorModelUsage(id, { from, to }, signal),
);
