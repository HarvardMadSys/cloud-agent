'use client';

import type { ReactNode } from 'react';
import toast from 'react-hot-toast';

import { Markdown } from '@/components/ui/Markdown';
import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import type { AttachedFile } from '../types';
import { CopyIcon, RewindIcon } from './messageIcons';
import { SentAttachments } from './SentAttachments';
import type { TranscriptPresentation } from './transcriptPresentation';

async function copyMessage(content: string, t: Translator) {
  try {
    await navigator.clipboard.writeText(content);
    toast.success(t('transcript.copied'));
  } catch {
    toast.error(t('transcript.copyFailed'));
  }
}

export function MessageActionButton({
  label,
  onClick,
  disabled,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className="ui-focus-ring inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs text-gray-500 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-white/10 hover:text-gray-700 dark:hover:text-gray-200 disabled:opacity-40"
    >
      {children}
    </button>
  );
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

/** Compact messages keep Copy beside the content without reserving an action row. */
function MessageContent({
  text,
  presentation,
}: {
  text: string;
  presentation?: TranscriptPresentation;
}) {
  const t = useT();
  if (presentation !== 'compact') return <Markdown text={text} />;
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1">
        <Markdown text={text} />
      </div>
      <button
        type="button"
        aria-label={t('transcript.copyMessage')}
        title={t('transcript.copyMessage')}
        onClick={() => void copyMessage(text, t)}
        className="ui-focus-ring inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-gray-500 transition-opacity hover:bg-gray-100 hover:text-gray-700 md:opacity-0 group-hover:opacity-100 focus-visible:opacity-100 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-200 [@media(hover:none)]:!opacity-100 [@media(pointer:coarse)]:!opacity-100 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
      >
        <CopyIcon />
      </button>
    </div>
  );
}

export function AssistantMessage({
  text,
  extraActions,
  footer,
  blockKey,
  presentation,
}: {
  text: string;
  extraActions?: ReactNode;
  footer?: ReactNode;
  /** Stable row identity, so a layout change never moves a reader off it. */
  blockKey?: string;
  presentation?: TranscriptPresentation;
}) {
  const t = useT();
  const actions =
    presentation !== 'compact' || extraActions ? (
      <MessageActions>
        {presentation !== 'compact' ? (
          <MessageActionButton
            label={t('transcript.copyMessage')}
            onClick={() => void copyMessage(text, t)}
          >
            <CopyIcon />
            {t('transcript.copy')}
          </MessageActionButton>
        ) : null}
        {extraActions}
      </MessageActions>
    ) : null;
  return (
    <div data-block-key={blockKey} className="group py-3 text-gray-800 dark:text-gray-200">
      <MessageContent text={text} presentation={presentation} />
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
        <MessageContent text={text} presentation="compact" />
      </div>
      {onRewind ? (
        <MessageActions align="end" className="mt-0">
          <MessageActionButton label={t('transcript.rewind')} onClick={onRewind} disabled={busy}>
            <RewindIcon />
            {t('transcript.rewind')}
          </MessageActionButton>
        </MessageActions>
      ) : null}
    </div>
  );
}
