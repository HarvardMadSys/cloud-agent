'use client';

import { useRef, useState, type ComponentProps, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { getAgentThreadMessage } from '@/lib/api/agents/threads';
import { failure, say } from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';
import { goalReply } from '../goal/goalReport';
import { AssistantMessage } from './MessageBubbles';
import { TurnPrompt } from './TurnPrompt';
import { ForkIcon } from './messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import type { AgentThreadMessage, AttachedFile, GoalTurn } from '../types';
import { SteerBadge } from '../trajectory/SteerBadge';

const NOT_PLACED = { duringStep: null };

/** A preview stays explicit, and each expansion fetches only one bounded chunk. */
export function ThreadTurn(props: ComponentProps<typeof ThreadTurnBody>) {
  const t = useT();
  const { message } = props;
  const [expanded, setExpanded] = useState<{
    id: number;
    content: string;
    next: number | null;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const current = useRef(message.id);
  current.current = message.id;
  const held = expanded?.id === message.id ? expanded : null;
  const content = held?.content ?? message.content;
  const next = held ? held.next : message.nextOffset;
  const incomplete = message.contentTruncated === true && next != null;
  const shown = message.goalTurn ? goalReply(content, message.goalTurn, incomplete).text : content;
  async function load() {
    if (loading || next == null) return;
    setLoading(true);
    setError(null);
    try {
      const chunk = await getAgentThreadMessage(message.jobId, message.id, next);
      if (current.current === message.id)
        setExpanded({
          id: message.id,
          content: content + chunk.content,
          next: chunk.next_offset ?? null,
        });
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
        message={{ ...message, content: shown }}
        onRewind={!incomplete && props.onRewind ? () => props.onRewind?.(content) : undefined}
      />
      {incomplete && (
        <div className="px-3 pb-3 text-xs text-secondary">
          <span>{t('transcript.preview')} </span>
          <button
            type="button"
            className="underline"
            disabled={loading}
            onClick={() => void load()}
          >
            {loading ? t('common.loading') : t('transcript.loadMore')}
          </button>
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
