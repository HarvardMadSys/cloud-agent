'use client';

import type { ReactNode } from 'react';
import toast from 'react-hot-toast';

import { Markdown } from '@/components/ui/Markdown';
import { CopyMark, useCopy } from '@/components/ui/CopyFeedback';
import { Tooltip } from '@/components/ui/Tooltip';
import { useT } from '@/components/providers';
import { announce } from '@/lib/announce';
import type { AttachedFile } from '../types';
import { RewindIcon } from './messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import { ReplyActions } from './replyActions';
import { SentAttachments } from './SentAttachments';
import { TURN_ACTION } from './TurnActionRow';
import { useTextReveal } from './useTextReveal';

/**
 * Copies a message. The icon pressed says it worked, and so does the page's
 * live region; only a copy the browser refused takes a toast.
 */
function useCopyMessage(text: string) {
  const t = useT();
  const { state, copy } = useCopy();
  const press = async () => {
    if (await copy(text)) announce(t('transcript.copied'));
    else toast.error(t('transcript.copyFailed'));
  };
  return { copied: state === 'copied', press };
}

/** Actions stay visible on touch; hover and keyboard focus reveal them on desktop. */
function MessageActions({
  align = 'start',
  className = '',
  children,
}: {
  align?: 'start' | 'end';
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={`mt-1 flex flex-wrap gap-1 opacity-100 transition-opacity md:opacity-0 focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:!opacity-100 [@media(pointer:coarse)]:!opacity-100 ${
        align === 'end' ? 'justify-end' : ''
      } ${className}`}
    >
      {children}
    </div>
  );
}

function MessageContent({ text }: { text: string }) {
  const t = useT();
  const { copied, press } = useCopyMessage(text);
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1">
        <Markdown text={text} />
      </div>
      <button
        type="button"
        aria-label={t('transcript.copyMessage')}
        title={t('transcript.copyMessage')}
        onClick={() => void press()}
        className="ui-focus-ring ui-press inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-gray-500 hover:bg-gray-100 hover:text-gray-700 md:opacity-0 group-hover:opacity-100 focus-visible:opacity-100 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-200 [@media(hover:none)]:!opacity-100 [@media(pointer:coarse)]:!opacity-100 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
      >
        <CopyMark copied={copied} />
      </button>
    </div>
  );
}

/** The reply's text. One still being written is drawn at a steady pace, not piece by piece. */
function ReplyText({ text, streaming }: { text: string; streaming: boolean }) {
  return <Markdown text={text} shown={useTextReveal(text, streaming)} />;
}

export function AssistantMessage({
  text,
  report,
  streaming = false,
  extraActions,
  footer,
  endsTurn = false,
  blockKey,
}: {
  text: string;
  /** What the agent said about the goal at the end (`GoalReportNote`); the text leaves it out. */
  report?: ReactNode;
  /** The text is still being written, and what it has so far is a preview. */
  streaming?: boolean;
  extraActions?: ReactNode;
  footer?: ReactNode;
  /** The last message of a turn that has ended: Copy stands in the turn's last row. */
  endsTurn?: boolean;
  /** Stable row identity, so a layout change never moves a reader off it. */
  blockKey?: string;
}) {
  const t = useT();
  const { copied, press } = useCopyMessage(text);
  // A message written between calls has no actions: a row for Copy would leave a blank line under
  // every sentence, and Copy floating over the text covered it.
  const interim = !footer && !extraActions && !endsTurn;
  const actions = interim ? null : (
    <ReplyActions
      under={(controls) => (
        <MessageActions className="ui-quiet-row">
          <span className="ui-quiet-group">{controls}</span>
        </MessageActions>
      )}
    >
      <Tooltip content={t('transcript.copyMessage')}>
        <button
          type="button"
          aria-label={t('transcript.copyMessage')}
          onClick={() => void press()}
          className={`${TURN_ACTION} ui-button-quiet-icon`}
        >
          <CopyMark copied={copied} />
        </button>
      </Tooltip>
      {extraActions}
    </ReplyActions>
  );
  return (
    <div
      data-block-key={blockKey}
      className={`group relative text-gray-800 dark:text-gray-200 ${
        // Nearer to the steps it leads to than to those before it.
        interim ? 'mb-1.5 mt-4' : 'mt-4 pb-3'
      }`}
    >
      <ReplyText text={text} streaming={streaming} />
      {report}
      {footer ? <div className="mt-2">{footer}</div> : null}
      {actions}
    </div>
  );
}

export function UserMessage({
  text,
  blockKey,
  busy,
  onRewind,
  badge,
  attachments,
  sending = false,
}: {
  text: string;
  /** The server does not have it yet. */
  sending?: boolean;
  blockKey?: string;
  busy?: boolean;
  onRewind?: () => void;
  badge?: ReactNode;
  attachments?: AttachedFile[];
}) {
  const t = useT();
  const above = Boolean(badge) || Boolean(attachments?.length);
  return (
    <div
      data-block-key={blockKey}
      className={`group my-3 ml-auto w-fit max-w-[88%] transition-opacity ${sending ? 'opacity-60' : ''}`}
    >
      {badge ? <div className="mb-1 flex justify-end">{badge}</div> : null}
      {attachments ? <SentAttachments files={attachments} /> : null}
      {/* Copy rides inside the bubble as an icon, so the bubble is only as tall and as wide as
          what was sent. */}
      <div
        className={`${above ? 'ml-auto w-fit max-w-full' : ''} min-w-0 rounded-2xl rounded-tr-md bg-gray-100 py-2 pl-3.5 pr-2 text-sm leading-6 text-gray-900 ring-1 ring-inset ring-gray-900/[0.04] dark:bg-white/[0.07] dark:text-gray-100 dark:ring-white/[0.06]`}
      >
        <MessageContent text={text} />
      </div>
      {onRewind ? (
        <MessageActions align="end" className="mt-0">
          <ForkActionButton
            label={t('transcript.rewind')}
            showLabel
            icon={<RewindIcon />}
            busy={busy}
            onClick={onRewind}
          />
        </MessageActions>
      ) : null}
    </div>
  );
}
