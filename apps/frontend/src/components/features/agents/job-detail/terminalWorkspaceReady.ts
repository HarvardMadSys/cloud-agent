import { isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';

/**
 * Whether the chat's Terminal tab can open a terminal: during a turn only once its attempt has
 * prepared its workspace, since there is no container before then.
 */
export function terminalWorkspaceReady({ state, currentAttemptNo, events }: AgentJob): boolean {
  if (!isActiveJobState(state)) return true;
  return (
    state === 'running' &&
    events.some(
      (event) =>
        event.kind === 'lifecycle' &&
        event.text === 'workspace_preparing' &&
        Boolean(event.endedAt) &&
        event.attemptNo === currentAttemptNo,
    )
  );
}
