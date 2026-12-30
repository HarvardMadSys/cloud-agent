'use client';

import { useRef, useState, type ComponentProps, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { getAgentThreadMessage } from '@/lib/api/agents/threads';
import { failure, say } from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';
import { ShowMore } from '@/components/ui/ShowMore';
import { goalReply } from '../goal/goalReport';
import { GoalReportNote } from '../goal/GoalRoundNote';
import { useLoadedReport } from '../goal/loadedReport';
import { AssistantMessage } from './MessageBubbles';
import { TurnPrompt } from './TurnPrompt';
import { ForkIcon } from '@/components/features/agents/messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import type { AgentThreadMessage, AttachedFile, GoalTurn } from '../types';
import { SteerBadge } from '../trajectory/SteerBadge';

const NOT_PLACED = { duringStep: null };

/**
 * The message as it is drawn, with what was `read` of it so far. A reply that may end with a goal
 * report is drawn without it; `reportOnly` says so while there is nothing else.
 */
function drawnMessage(
  message: AgentThreadMessage,
  read: { content: string; incomplete: boolean } | null,
  reportOnly: string,
): AgentThreadMessage {
  const { unreadReport } = message;
  if (!unreadReport) return read ? { ...message, content: read.content } : message;
  const { text, report } = read
    ? goalReply(read.content, unreadReport, read.incomplete)
    : { text: message.content };
  return {
    ...message,
    content: text.trim() ? text : message.content || reportOnly,
    ...(report && message.underGoal ? { report } : {}),
  };
}

/** A preview stays explicit, and each expansion fetches only one bounded chunk. */
export function ThreadTurn(props: ComponentProps<typeof ThreadTurnBody>) {
  const t = useT();
  const { message } = props;
  const [expanded, setExpanded] = useState<{
    id: number;
    content: string;
    next: number | null;
  } | null>(null);
  const { give } = useLoadedReport();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const current = useRef(message.id);
  current.current = message.id;
  const held = expanded?.id === message.id ? expanded : null;
  const { unreadReport } = message;
  const content = held?.content ?? unreadReport?.content ?? message.content;
  const next = held ? held.next : message.nextOffset;
  const incomplete = message.contentTruncated === true && next != null;
  const shown = drawnMessage(message, held && { content, incomplete }, t('goal.reportOnly'));
  async function load() {
    if (loading || next == null) return;
    setLoading(true);
    setError(null);
    try {
      const chunk = await getAgentThreadMessage(message.jobId, message.id, next);
      if (current.current !== message.id) return;
      const read = content + chunk.content;
      const further = chunk.next_offset ?? null;
      setExpanded({ id: message.id, content: read, next: further });
      const { report } = unreadReport ? goalReply(read, unreadReport, further !== null) : {};
      if (report) give(report);
    } catch (cause) {
      if (current.current === message.id)
        setError(say(t, failure(cause, 'transcript.loadMoreFailed')));
    } finally {
      if (current.current === message.id) setLoading(false);
    }
  }
  return (
    <>
      <ThreadTurnBody
        {...props}
        message={shown}
        onRewind={!incomplete && props.onRewind ? () => props.onRewind?.(content) : undefined}
      />
      {incomplete && (
        <div className="px-3 pb-3 text-xs text-secondary">
          <span>{t('transcript.preview')} </span>
          {/* Underlined, since it ends a line in its own ink and size. */}
          <ShowMore
            busy={loading}
            onClick={() => void load()}
            className="underline underline-offset-2"
          >
            {loading ? t('common.loading') : t('transcript.loadMore')}
          </ShowMore>
          {error && <ErrorText role="alert">{error}</ErrorText>}
        </div>
      )}
    </>
  );
}

function ThreadTurnBody({
  message,
  busy,
  onFork,
  endsTurn,
  onRewind,
  footer,
  blockKey,
  goalTurn,
  attachments,
}: {
  message: AgentThreadMessage;
  footer?: ReactNode;
  /** The reply an ended turn finished with (`AssistantMessage`). */
  endsTurn?: boolean;
  busy?: boolean;
  onFork?: () => void;
  onRewind?: (content?: string) => void;
  blockKey?: string;
  goalTurn?: GoalTurn;
  attachments?: AttachedFile[];
}) {
  const t = useT();
  if (message.role === 'assistant') {
    return (
      <AssistantMessage
        text={message.content}
        report={message.report && <GoalReportNote report={message.report} />}
        footer={footer}
        endsTurn={endsTurn}
        blockKey={blockKey}
        extraActions={
          onFork ? (
            <ForkActionButton
              label={t('transcript.forkHere')}
              icon={<ForkIcon />}
              busy={busy}
              onClick={onFork}
            />
          ) : undefined
        }
      />
    );
  }
  return (
    <TurnPrompt
      text={message.content}
      // A message sent into a round is its owner's, unlike the round's own prompt.
      goalTurn={message.midTurn ? undefined : goalTurn}
      {...{ blockKey, busy, onRewind, attachments }}
      // The stored copy of a message sent into the turn does not say which step it arrived during;
      // its record in the turn's events does.
      badge={message.midTurn ? <SteerBadge steer={NOT_PLACED} /> : undefined}
    />
  );
}
