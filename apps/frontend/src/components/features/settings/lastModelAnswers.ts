// The last answers about the owner's model connections, which a view shows at once on the next
// visit while it reads again. They are kept in the app's query cache, under the account they were
// read for: a session change empties it, and a connection that changes in this tab or another drops
// both answers, so none from before a change is shown after it.

import type { KeptModelOffer, ModelConnectionList } from '@/lib/api/modelConnections';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { MODEL_CONNECTIONS_CHANGED } from '../agents/composer/modelConnectionEvents';

interface Answers {
  'model-connections': ModelConnectionList;
  'kept-models': KeptModelOffer[];
}

/** How often a connection has changed: an answer to a read sent before a change is out of date. */
let changes = 0;
export const modelConnectionChanges = () => changes;

export function lastModelAnswer<K extends keyof Answers>(
  read: K,
  account: string | undefined,
): Answers[K] | null {
  return account ? (appQueryClient.getQueryData<Answers[K]>([read, account]) ?? null) : null;
}

export function keepModelAnswer<K extends keyof Answers>(
  read: K,
  account: string | undefined,
  answer: Answers[K],
) {
  if (account) appQueryClient.setQueryData<Answers[K]>([read, account], answer);
}

/** Calls `changed` whenever a connection changes, in this tab or another. */
export function onModelConnectionsChanged(changed: () => void): () => void {
  const storage = (event: StorageEvent) => {
    if (event.key === MODEL_CONNECTIONS_CHANGED) changed();
  };
  window.addEventListener(MODEL_CONNECTIONS_CHANGED, changed);
  window.addEventListener('storage', storage);
  return () => {
    window.removeEventListener(MODEL_CONNECTIONS_CHANGED, changed);
    window.removeEventListener('storage', storage);
  };
}

// For as long as the app is open: no view that reads these may be mounted when one changes. Added
// before any view's own listener, so a view reads again after the answers are dropped.
if (typeof window !== 'undefined') {
  onModelConnectionsChanged(() => {
    changes += 1;
    appQueryClient.removeQueries({ queryKey: ['model-connections'] });
    appQueryClient.removeQueries({ queryKey: ['kept-models'] });
  });
}
