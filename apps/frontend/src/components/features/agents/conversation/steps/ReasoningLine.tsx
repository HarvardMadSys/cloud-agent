'use client';

import { memo, useMemo } from 'react';

import { useT } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Markdown } from '@/components/ui/Markdown';
import { useRowDisclosure } from './rowDisclosure';
import type { ReasoningChatRow } from './types';

/** More than any width shows, and little enough to hear as the toggle's name. */
const PREVIEW_CHARS = 300;

/** A fence, a rule or a comment: Markdown that draws no words of its own. */
const WORDLESS = /^(?:`{3,}.*|~{3,}.*|(?:[-*_]\s*){3,}|<!--.*-->)$/;

/** A line of Markdown as the words it draws. Read by eye, so an odd case may keep a mark. */
function plainLine(markdown: string): string {
  // What a code span or an escaped mark holds is said as it is, so it is set aside from the rest.
  const literal: string[] = [];
  return (
    markdown
      .replace(
        /\\([\\`*_{}[\]()#+.!~>|-])|(`+)(.+?)\2/g,
        (_span, escaped: string | undefined, _ticks, code: string) => {
          literal.push(escaped ?? code.trim());
          return `\uE000${literal.length - 1}\uE001`;
        },
      )
      .replace(/^(?:>\s*)+/, '')
      .replace(/^#{1,6}\s+(.*?)(?:\s+#+)?$/, '$1')
      .replace(/^[-*+]\s+(?:\[[ xX]\]\s+)?/, '')
      .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/\*\*(?=\S)(.+?)(?<=\S)\*\*/g, '$1')
      .replace(/(?<![\w*])\*(?=\S)([^*]+?)(?<=\S)\*(?![\w*])/g, '$1')
      .replace(/(?<!\w)(__?)(?=\S)(.+?)(?<=\S)\1(?!\w)/g, '$2')
      .replace(/~~(?=\S)(.+?)(?<=\S)~~/g, '$1')
      // Bold that ends on a later line.
      .replace(/^\*\*(?=\S)/, '')
      .replace(/\uE000(\d+)\uE001/g, (_mark, index: string) => literal[Number(index)])
      .trim()
  );
}

/** The first line with words in it, without its Markdown marks. */
function previewOf(text: string): string {
  for (const line of text.split('\n')) {
    const trimmed = line.trim().slice(0, PREVIEW_CHARS * 2);
    if (!trimmed || WORDLESS.test(trimmed)) continue;
    const plain = plainLine(trimmed);
    if (plain) return plain.length > PREVIEW_CHARS ? `${plain.slice(0, PREVIEW_CHARS)}…` : plain;
  }
  return '';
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

/** No text yet: the line that says the agent is reasoning, swept by a band of light. */
function ReasoningWithoutText() {
  const t = useT();
  return (
    <div
      aria-label={t('transcript.reasoningLabel')}
      className="flex min-h-7 items-center gap-2.5 text-[13px] leading-5 text-reasoning"
    >
      <span className="flex h-4 w-4 shrink-0 items-center justify-center">
        <ThoughtIcon />
      </span>
      <span className="ui-reasoning-live">{t('transcript.reasoningLive')}</span>
    </div>
  );
}

function ReasoningLineView({ row }: { row: ReasoningChatRow }) {
  const t = useT();
  const { open, setOpen, arrive } = useRowDisclosure(row.key, false);
  const blocks = useMemo(
    () =>
      row.events
        .flatMap((event) => event.reasoningBlocks ?? [{ text: event.text, channel: undefined }])
        .filter((block) => block.text.trim()),
    [row.events],
  );
  const preview = useMemo(
    () => blocks.map((block) => previewOf(block.text)).find(Boolean) ?? '',
    [blocks],
  );
  const closedWords = preview || t('transcript.reasoning');
  return (
    <div data-block-key={row.anchors[0]} className="relative min-w-0">
      {row.anchors.slice(1).map((anchor) => (
        <span
          key={anchor}
          data-block-key={anchor}
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
        />
      ))}
      {blocks.length ? (
        <details
          open={open}
          // The browser opens it by itself for a word found in the page.
          onToggle={({ currentTarget }) => {
            if (currentTarget.open !== open) setOpen(currentTarget.open);
          }}
          aria-label={t('transcript.reasoningLabel')}
        >
          <summary
            onClick={(event) => {
              event.preventDefault();
              setOpen(!open);
            }}
            aria-label={
              open || !preview
                ? t('transcript.reasoningLabel')
                : t('reasoning.open', { line: preview })
            }
            className="ui-focus-ring ui-press-wide flex min-h-7 w-fit max-w-full cursor-pointer list-none items-center gap-2.5 rounded-md text-[13px] leading-5 text-reasoning hover:text-reasoning-strong [&::-webkit-details-marker]:hidden [@media(pointer:coarse)]:min-h-11"
          >
            <span className="flex h-4 w-4 shrink-0 items-center justify-center">
              <DisclosureChevron />
            </span>
            {/* Open, the text below starts with this line, so it is not said twice. */}
            <span className={`min-w-0 truncate ${open ? '' : 'pr-0.5 italic'}`}>
              {open ? t('transcript.reasoning') : closedWords}
            </span>
          </summary>
          <div
            className={`ui-reasoning-body mb-2 ml-2 mt-1 space-y-3 border-l border-reasoning-rule pl-[17px] text-reasoning ${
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
      ) : (
        <ReasoningWithoutText />
      )}
    </div>
  );
}

/**
 * Recorded reasoning as its first line, which opens in full in place. A long turn holds hundreds,
 * so the Markdown is parsed only once open; folded, plain text still lets find in page open the
 * right one.
 */
export const ReasoningLine = memo(
  ReasoningLineView,
  ({ row: previous }, { row: next }) =>
    previous.key === next.key &&
    previous.events.length === next.events.length &&
    previous.events.every((event, index) => event === next.events[index]) &&
    previous.anchors.length === next.anchors.length &&
    previous.anchors.every((anchor, index) => anchor === next.anchors[index]),
);
