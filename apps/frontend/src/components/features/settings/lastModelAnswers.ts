// The last answers about the owner's model connections, which a view shows at once on the next
// visit while it reads again. They are kept in the app's query cache, under the account they were
// read for: a session change empties it, and a connection that changes in this tab or another drops
// both answers, so none from before a change is shown after it.

import { listKeptModels, type ModelConnectionList } from '@/lib/api/modelConnections';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { keptRead } from '@/lib/query/keptRead';
import { onModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';

export const keptModels = keptRead('kept-models', (signal) => listKeptModels(signal));

/** The list has rules of its own for a change (`useConnectionList.ts`). */
const CONNECTIONS = 'model-connections';

/** How often a connection has changed: an answer to a read sent before a change is out of date. */
let changes = 0;
export const modelConnectionChanges = () => changes;

export function lastConnections(account: string | undefined): ModelConnectionList | null {
  if (!account) return null;
  return appQueryClient.getQueryData<ModelConnectionList>([CONNECTIONS, account]) ?? null;
}

export function keepConnections(account: string | undefined, answer: ModelConnectionList) {
  if (account) appQueryClient.setQueryData<ModelConnectionList>([CONNECTIONS, account], answer);
}

// For as long as the app is open: no view that reads these may be mounted when one changes. Added
// before any view's own listener, so a view reads again after the answers are dropped.
if (typeof window !== 'undefined') {
  onModelConnectionsChanged(() => {
    changes += 1;
    appQueryClient.removeQueries({ queryKey: [CONNECTIONS] });
    keptModels.forgetAll();
  });
}
