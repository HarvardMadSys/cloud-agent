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
        className="group/reasoning my-1 max-w-full"
      >
        {/* A line of its own ink, not a box: reasoning is beside the work, not part of it. */}
        <summary
          // Said before the browser opens it, so the text is never drawn
          // once at rest and then again from the start of its entrance.
          onClick={() => setArrive(details.current?.open === false)}
          className="ui-focus-ring -ml-1 inline-flex w-fit cursor-pointer list-none items-center gap-1.5 rounded-md py-1 pl-1 pr-1.5 text-[13px] text-reasoning transition-colors hover:text-reasoning-strong [&::-webkit-details-marker]:hidden"
        >
          <ThoughtIcon />
          {t('transcript.reasoning')}
          <Chevron className="h-3.5 w-3.5 opacity-0 transition duration-snappy ease-spring-snappy group-open/reasoning:rotate-90 group-open/reasoning:opacity-100 group-hover/reasoning:opacity-100 group-focus-within/reasoning:opacity-100 [@media(hover:none)]:opacity-100" />
        </summary>
        <div
          className={`ui-reasoning-body mb-2 ml-[6px] mt-1 space-y-3 border-l border-reasoning-rule pl-[13px] text-reasoning ${
            arrive ? 'ui-arrive' : ''
          }`}
        >
          {blocks.map((block, index) => (
            <div key={`${block.channel ?? 'text'}:${index}`}>
              {blocks.length > 1 && block.channel ? (
                <p className="mb-1 text-xs font-semibold text-reasoning-strong">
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
      className="flex items-center gap-1.5 py-2 text-[13px] text-reasoning"
    >
      <ThoughtIcon />
      {/* The words are swept by a band of light while the agent reasons. */}
      <span className="ui-reasoning-live">{t('transcript.reasoningLive')}</span>
    </div>
  );
}

/** A four-pointed spark: the mark of reasoning, in the line's own ink. */
function ThoughtIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0"
      viewBox="0 0 16 16"
      fill="currentColor"
    >
      <path d="M8 1.5c.3 3.4 1.6 5.2 5 6.5-3.4 1.3-4.7 3.1-5 6.5-.3-3.4-1.6-5.200-5-6.5 3.4-1.3 4.7-3.1 5-6.5Z" />
    </svg>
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
