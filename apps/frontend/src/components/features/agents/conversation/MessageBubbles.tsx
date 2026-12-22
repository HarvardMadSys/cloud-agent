'use client';

import type { ReactNode } from 'react';
import toast from 'react-hot-toast';

import { Markdown } from '@/components/ui/Markdown';
import { CopyMark, useCopy } from '@/components/ui/CopyFeedback';
import { useT } from '@/components/providers';
import { announce } from '@/lib/announce';
import type { AttachedFile } from '../types';
import { RewindIcon } from './messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import { SentAttachments } from './SentAttachments';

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

function MessageActionButton({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="ui-focus-ring ui-press inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs text-secondary hover:bg-gray-100 dark:hover:bg-white/10 hover:text-foreground"
    >
      {children}
    </button>
  );
}

/**
 * Where a pointer can hover, the actions lift off the message's last line, so
 * the row they stood in leaves no gap under it. Touch has no hover: there they
 * keep their row.
 */
const FLOATING =
  '[@media(hover:hover)]:md:absolute [@media(hover:hover)]:md:bottom-1 [@media(hover:hover)]:md:right-0 [@media(hover:hover)]:md:mt-0 [@media(hover:hover)]:md:rounded-lg [@media(hover:hover)]:md:border [@media(hover:hover)]:md:border-border [@media(hover:hover)]:md:bg-surface [@media(hover:hover)]:md:shadow-sm';

/** Actions stay visible on touch; hover and keyboard focus reveal them on desktop. */
function MessageActions({
  align = 'start',
  className = '',
  floating = false,
  children,
}: {
  align?: 'start' | 'end';
  className?: string;
  /** Drawn over the message's corner instead of in a row under it. */
  floating?: boolean;
  children: ReactNode;
}) {
  return (
    <div
      data-floating={floating || undefined}
      className={`mt-1 flex flex-wrap gap-1 opacity-100 transition-opacity md:opacity-0 focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:!opacity-100 [@media(pointer:coarse)]:!opacity-100 ${
        align === 'end' ? 'justify-end' : ''
      } ${floating ? FLOATING : ''} ${className}`}
    >
      {children}
    </div>
  );
}

/** A prompt's text with Copy beside it, so its bubble reserves no action row. */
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

export function AssistantMessage({
  text,
  extraActions,
  footer,
  blockKey,
}: {
  text: string;
  extraActions?: ReactNode;
  footer?: ReactNode;
  /** Stable row identity, so a layout change never moves a reader off it. */
  blockKey?: string;
}) {
  const t = useT();
  const { copied, press } = useCopyMessage(text);
  // The turn's last message has its actions in the row under it, with the
  // footer. A message the agent wrote between its calls has only Copy, and a
  // row for it left a blank line's height under every sentence: there Copy
  // lifts off the message's corner under the pointer. Beside the text, as a
  // prompt's bubble has it, Copy took 2rem from the column, so a reply's code
  // and tables stopped short of the column's edge in Compact.
  const interim = !footer && !extraActions;
  const actions = (
    <MessageActions floating={interim}>
      <MessageActionButton label={t('transcript.copyMessage')} onClick={() => void press()}>
        <CopyMark copied={copied} />
        {t('transcript.copy')}
      </MessageActionButton>
      {extraActions}
    </MessageActions>
  );
  return (
    <div
      data-block-key={blockKey}
      className={`group relative text-gray-800 dark:text-gray-200 ${interim ? 'py-2' : 'py-3'}`}
    >
      <Markdown text={text} />
      {footer ? (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
          {footer}
          {actions}
        </div>
      ) : (
        actions
      )}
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
}: {
  text: string;
  blockKey?: string;
  busy?: boolean;
  onRewind?: () => void;
  /** A mark over the bubble, such as when a message sent into a running turn arrived. */
  badge?: ReactNode;
  /** The files the message carried, named over it. */
  attachments?: AttachedFile[];
}) {
  const t = useT();
  // Something over the bubble may be wider than a short message.
  const above = Boolean(badge) || Boolean(attachments?.length);
  return (
    <div data-block-key={blockKey} className="group my-3 ml-auto w-fit max-w-[88%]">
      {badge ? <div className="mb-1 flex justify-end">{badge}</div> : null}
      {attachments ? <SentAttachments files={attachments} /> : null}
      {/* Copy rides inside the bubble as an icon, so the bubble is only as tall
          and as wide as what was sent; a badge or a row of files wider than a
          short message does not widen it. */}
      <div
        className={`${above ? 'ml-auto w-fit max-w-full' : ''} min-w-0 rounded-2xl rounded-tr-md bg-gray-100 py-2 pl-3.5 pr-2 text-sm leading-6 text-gray-900 ring-1 ring-inset ring-gray-900/[0.04] dark:bg-white/[0.07] dark:text-gray-100 dark:ring-white/[0.06]`}
      >
        <MessageContent text={text} />
      </div>
      {onRewind ? (
        <MessageActions align="end" className="mt-0">
          <ForkActionButton
            label={t('transcript.rewind')}
            icon={<RewindIcon />}
            busy={busy}
            onClick={onRewind}
          />
        </MessageActions>
      ) : null}
    </div>
  );
}
