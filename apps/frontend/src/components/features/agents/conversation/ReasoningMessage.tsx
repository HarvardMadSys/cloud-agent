'use client';

import { memo, useCallback, useContext, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import { Markdown } from '@/components/ui/Markdown';
import type { AgentEvent } from '../types';
import { Chevron } from './activityIcons';
import { ProcessDisclosureState } from './transcriptDisclosure';

type ThinkingEvent = Extract<AgentEvent, { kind: 'thinking' }>;

/**
 * Recorded reasoning, folded until the reader opens it.
 *
 * A long turn holds hundreds of these, and opening a conversation parsed the
 * Markdown of every one while it showed none of them. Folded, the text stays
 * plain, which still lets finding a word in the page open the right one; its
 * Markdown is parsed once it is open.
 */
export function ReasoningMessage({ event, blockKey }: { event: ThinkingEvent; blockKey?: string }) {
  const t = useT();
  const states = useContext(ProcessDisclosureState);
  const details = useRef<HTMLDetailsElement | null>(null);
  const disclosureKey = `reasoning:${blockKey ?? event.sourceEventId ?? 'group'}`;
  const [open, setOpen] = useState(() => states?.get(disclosureKey)?.expanded === true);
  // The reader opened it with a press, so its text arrives. One drawn open as
  // they left it, or opened by finding a word in the page, is simply there.
  const [arrive, setArrive] = useState(false);
  const rememberDetails = useCallback(
    (element: HTMLDetailsElement | null) => {
      if (element === null && details.current) {
        states?.set(disclosureKey, { expanded: details.current.open });
      }
      details.current = element;
    },
    [states, disclosureKey],
  );
  const blocks = (event.reasoningBlocks ?? [{ text: event.text, channel: undefined }]).filter(
    (block) => block.text.trim(),
  );
  if (blocks.length) {
    return (
      <details
        ref={rememberDetails}
        open={open}
        onToggle={(toggle) => setOpen(toggle.currentTarget.open)}
        data-block-key={blockKey}
        aria-label={t('transcript.reasoningLabel')}
        className="group my-2 w-fit max-w-full rounded-lg border border-gray-200 bg-gray-50 transition-colors hover:border-gray-300 open:w-full dark:border-white/10 dark:bg-white/[0.025] dark:hover:border-white/20"
      >
        <summary
          // Said before the browser opens it, so the text is never drawn
          // once at rest and then again from the start of its entrance.
          onClick={() => setArrive(details.current?.open === false)}
          className="flex cursor-pointer list-none items-center gap-2 py-1.5 pl-2.5 pr-3 text-[13px] text-secondary hover:text-foreground"
        >
          <Chevron className="transition-transform duration-snappy ease-spring-snappy group-open:rotate-90" />
          {t('transcript.reasoning')}
        </summary>
        <div
          className={`space-y-3 border-t border-gray-200 px-3 py-3 text-gray-600 dark:border-white/10 dark:text-gray-400 ${
            arrive ? 'ui-arrive' : ''
          }`}
        >
          {blocks.map((block, index) => (
            <div key={`${block.channel ?? 'text'}:${index}`}>
              {blocks.length > 1 && block.channel ? (
                <p className="mb-1 text-xs font-medium">
                  {t(
                    block.channel === 'summary'
                      ? 'transcript.reasoningSummary'
                      : 'transcript.reasoningDetailed',
                  )}
                </p>
              ) : null}
              {open ? (
                <Markdown text={block.text} />
              ) : (
                <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">
                  {block.text}
                </p>
              )}
            </div>
          ))}
        </div>
      </details>
    );
  }
  return (
    <div
      data-block-key={blockKey}
      aria-label={t('transcript.reasoningLabel')}
      className="flex items-center gap-2.5 py-2 text-[13px] text-secondary"
    >
      <span className="ui-pulse h-1.5 w-1.5 rounded-full bg-gray-300 motion-reduce:animate-none dark:bg-gray-600" />
      {t('transcript.reasoningLive')}
    </div>
  );
}

function ReasoningGroupView({ events }: { events: ThinkingEvent[] }) {
  const reasoningBlocks = events.flatMap(
    (thought) => thought.reasoningBlocks ?? [{ text: thought.text }],
  );
  return (
    <ReasoningMessage
      event={{
        ...events[0],
        text: reasoningBlocks.map((block) => block.text).join('\n\n'),
        reasoningBlocks,
      }}
    />
  );
}

/**
 * A group's consecutive reasoning, read as one. Drawn again only when one of
 * its records changes, not each time the list around it is drawn.
 */
export const ReasoningGroup = memo(
  ReasoningGroupView,
  (previous, next) =>
    previous.events.length === next.events.length &&
    previous.events.every((event, index) => event === next.events[index]),
);
