'use client';

import { ownerRunNote } from '../conversationJob';
import type { AgentJob } from '../types';
import { HistoryTurn } from './ChatMessages';
import type { ConversationTurnDescription } from './conversationTurnNavigation';
import { LiveAgentStatus } from './LiveAgentStatus';
import { ThreadHistoryButton } from './ThreadHistoryButton';
import { showsLiveStatus } from './transcriptStatus';
import type { ThreadHistoryControl } from './useThreadHistory';

/** The side chat's own turns, the note about who ran them, and what its agent is doing now. */
export function SideChatTranscript({
  history,
  active,
  turns,
  liveTurn,
  current,
}: {
  history?: ThreadHistoryControl;
  active: boolean;
  turns: readonly ConversationTurnDescription[];
  liveTurn: ConversationTurnDescription | undefined;
  current: AgentJob | null;
}) {
  return (
    <div className="flex-1 px-5 pt-3">
      <ThreadHistoryButton history={history} />
      {active &&
        turns.map((turn) => (
          <HistoryTurn key={turn.key} turn={turn} busy={false} live={turn === liveTurn} />
        ))}
      {turns.length && current && ownerRunNote(current) ? (
        <p className="py-2 text-xs text-gray-500 dark:text-gray-400">{ownerRunNote(current!)}</p>
      ) : null}
      {/* What the agent is doing now, where its next output will appear. */}
      {active && current ? (
        <LiveAgentStatus
          job={current}
          inline
          hidden={liveTurn !== undefined && !showsLiveStatus(true, liveTurn.events)}
        />
      ) : null}
    </div>
  );
}
