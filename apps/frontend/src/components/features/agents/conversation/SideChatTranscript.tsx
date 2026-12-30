'use client';

import { ownerRunNote } from '../conversationJob';
import type { AgentJob } from '../types';
import { HistoryTurn } from './ChatMessages';
import type { ConversationTurnDescription } from './conversationTurnNavigation';
import { LiveAgentStatus } from './LiveAgentStatus';
import { ThreadHistoryButton } from './ThreadHistoryButton';
import type { TranscriptPresentation } from './transcriptPresentation';
import type { ThreadHistoryControl } from './useThreadHistory';

export function SideChatTranscript({
  history,
  active,
  turns,
  liveTurn,
  current,
  presentation,
}: {
  history?: ThreadHistoryControl;
  active: boolean;
  turns: readonly ConversationTurnDescription[];
  liveTurn: ConversationTurnDescription | undefined;
  current: AgentJob | null;
  presentation?: TranscriptPresentation;
}) {
  return (
    <div className="flex-1 px-5 pt-3 phone:px-4">
      <ThreadHistoryButton history={history} />
      {active &&
        turns.map((turn) => (
          <HistoryTurn
            key={turn.key}
            turn={turn}
            busy={false}
            presentation={presentation}
            live={turn === liveTurn}
            running={turn === liveTurn && current ? { job: current } : undefined}
            startedAt={turn.jobId === current?.id ? current.startedAt : turn.startedAt}
          />
        ))}
      {turns.length && current && ownerRunNote(current) ? (
        <p className="py-2 text-xs whitespace-pre-wrap text-secondary [overflow-wrap:anywhere]">
          {ownerRunNote(current!)}
        </p>
      ) : null}
      {/* A running turn on the page says it itself. */}
      {active && current && !liveTurn ? <LiveAgentStatus job={current} inline /> : null}
    </div>
  );
}
