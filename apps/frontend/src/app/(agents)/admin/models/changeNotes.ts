import { setOperatorModelNotes, type OperatorModelConnection } from '@/lib/api/adminOperatorModels';

import { providedConnections } from '../reads/models';
import { sentNotes, type ModelNotes } from './connectionForm';

/** The last change of each connection's notes that was asked for. */
const queue = new Map<string, Promise<unknown>>();

/**
 * Changes some of a connection's notes. A save replaces them all, so each one waits for the one
 * before it, and `change` gets the notes as the server has them then: the switches, the dialog and
 * another tab do not undo each other.
 */
export function changeNotes(
  account: Parameters<typeof providedConnections.reread>[0],
  id: string,
  change: (notes: ModelNotes) => ModelNotes,
): Promise<OperatorModelConnection> {
  const before = queue.get(id) ?? Promise.resolve();
  const saved = before.then(async () => {
    const { connections } = await providedConnections.reread(account);
    // Of a connection that is gone, the server says so.
    const notes = connections.find((connection) => connection.id === id)?.model_notes;
    return setOperatorModelNotes(id, sentNotes(change({ ...notes })));
  });
  queue.set(
    id,
    saved.catch(() => undefined),
  );
  return saved;
}
