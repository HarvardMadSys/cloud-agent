import type { ModelConnection } from '@/lib/api/modelConnections';

/**
 * Decides which answers about one connection the page may apply. Overlapping operations can answer
 * out of order, so an answer is applied only when nothing else on that connection ran meanwhile;
 * otherwise the page re-reads the server once the last one settles.
 */
interface OperationTicket {
  id: string;
  epoch: number;
}

/**
 * Runs one operation on `connection`, `null` for a new one; `undefined` when another overlapped. It
 * is refused, unsent, when the connection is gone or no longer the version given.
 */
export type Operate = <T extends ModelConnection | void>(
  connection: ModelConnection | null,
  action: () => Promise<T>,
) => Promise<T | undefined>;

export type Settlement =
  /** Nothing else touched the connection meanwhile: apply the answer. */
  | 'apply'
  /** Others overlapped and some still run: apply nothing yet. */
  | 'wait'
  /** Others overlapped and this was the last: re-read the server's list. */
  | 'refresh';

interface State {
  epoch: number;
  running: number;
  overlapped: boolean;
}

export class ConnectionOps {
  private readonly states = new Map<string, State>();
  version = 0;

  begin(id: string): OperationTicket {
    this.version += 1;
    const state = this.states.get(id) ?? { epoch: 0, running: 0, overlapped: false };
    if (state.running > 0) state.overlapped = true;
    state.epoch += 1;
    state.running += 1;
    this.states.set(id, state);
    return { id, epoch: state.epoch };
  }

  settle(ticket: OperationTicket): Settlement {
    this.version += 1;
    const state = this.states.get(ticket.id);
    if (!state) return 'refresh';
    state.running -= 1;
    const alone = !state.overlapped && state.epoch === ticket.epoch;
    if (state.running > 0) return alone ? 'apply' : 'wait';
    this.states.delete(ticket.id);
    return alone ? 'apply' : 'refresh';
  }
}
