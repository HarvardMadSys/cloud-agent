'use client';

import { useEffect, useId, useRef, useState, type CSSProperties } from 'react';
import { useT } from '@/components/providers';
import { SwapFade } from '@/components/ui/SwapFade';
import type { WorkInsights, WorkSuggestion } from '@/lib/api/insights';
import type { Translator } from '@/lib/i18n/translate';
import { motionAllowed } from '@/lib/motion';
import { SUGGESTIONS_ROOM } from './NewTaskHeading';

/** The suggestions the server makes, by id, and their keys in `homeSuggestions.ts`. */
const SUGGESTIONS = new Map<
  string,
  'acceptanceChecks' | 'verification' | 'reproduction' | 'reviewScope'
>([
  ['acceptance-checks', 'acceptanceChecks'],
  ['verification', 'verification'],
  ['reproduction', 'reproduction'],
  ['review-scope', 'reviewScope'],
]);

/**
 * A suggestion in the reader's language, and the words its chip puts in the
 * task box. The server words it in English; one this page does not know yet
 * keeps those words and starts a line with its title.
 */
function worded(suggestion: WorkSuggestion, t: Translator) {
  const name = SUGGESTIONS.get(suggestion.id);
  if (!name)
    return { ...suggestion, starter: t('home.suggestion.starter', { title: suggestion.title }) };
  const number = suggestion.count === 1 ? 'one' : 'other';
  return {
    title: t(`home.suggestion.${name}.title`),
    reason: t(`home.suggestion.${name}.reason.${number}`, { count: suggestion.count }),
    action: t(`home.suggestion.${name}.action`),
    starter: t(`home.suggestion.${name}.starter`),
  };
}

/** How long the pointer rests on a chip before the note says its advice. */
const NOTE_DELAY_MS = 60;

/**
 * `note`, once it has stood for `NOTE_DELAY_MS`: a pointer crossing the chips
 * starts no fade for each one it passes, and the newest replaces what was
 * waiting. With reduced motion there is no fade to pace, so it is said at once.
 */
function useSettledNote(note: string): string {
  const [said, setSaid] = useState(note);
  const paced = typeof document !== 'undefined' && motionAllowed(document.documentElement);
  useEffect(() => {
    if (!paced || said === note) return undefined;
    const timer = setTimeout(() => setSaid(note), NOTE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [paced, said, note]);
  return paced ? said : note;
}

function InsertIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 12 12"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.3}
      className="h-3 w-3 shrink-0 text-accent"
    >
      <path strokeLinecap="round" d="M6 2.5v7M2.5 6h7" />
    </svg>
  );
}

/**
 * Under the task box: ways to word the next request, from the owner's recent
 * ones. One centred line of chips, and one line under them that says where
 * they come from, or the advice of the chip pointed at or focused. A press
 * starts that part of the request in the box.
 *
 * Nothing is drawn while they load or when there are none. `reserve` keeps
 * their room all the same, so the column above, which the pane centres, does
 * not move when they arrive.
 */
export function UserHomeInsights({
  view,
  loading,
  error,
  onRetry,
  onUse,
  disabled = false,
  reserve = false,
}: {
  view: WorkInsights | null;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
  /** Puts a suggestion's opening words in the task box. */
  onUse: (starter: string) => void;
  /** The task box takes nothing now, as while GitHub is unavailable. */
  disabled?: boolean;
  /** Keep the chips' room while there is nothing to draw in it. */
  reserve?: boolean;
}) {
  const t = useT();
  const headingId = useId();
  const tipId = useId();
  // The chip under the pointer, or last pressed on a touch screen, which has
  // no hover; and the chip with focus. The pointer's comes first.
  const [pointed, setPointed] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const suggestions = (view?.suggestions ?? []).map((suggestion) => {
    const { title, reason, action, starter } = worded(suggestion, t);
    return { id: suggestion.id, title, starter, tip: t('home.suggestion.tip', { reason, action }) };
  });
  const tipOf = (id: string | null) => suggestions.find((suggestion) => suggestion.id === id)?.tip;
  const note = useSettledNote(tipOf(pointed) ?? tipOf(focused) ?? t('home.suggestions.source'));
  const noteText = useRef<HTMLParagraphElement>(null);
  const empty = !loading && !error && suggestions.length === 0;
  if (empty && !reserve) return null;
  // Room only, and nothing to name: a region with a heading and no content
  // would be announced as an empty landmark.
  if (empty) return <div aria-hidden="true" className={SUGGESTIONS_ROOM} />;

  return (
    <section
      aria-labelledby={headingId}
      // Not delayed for chips that arrive late: the delay is for the page's
      // entrance, and they are then already past it.
      style={{ '--ui-welcome-order': 2 } as CSSProperties}
      className={`ui-welcome-enter ${SUGGESTIONS_ROOM}`}
    >
      <h2 id={headingId} className="sr-only">
        {t('home.suggestions.title')}
      </h2>
      {loading ? (
        <p role="status" className="sr-only">
          {t('home.suggestions.loading')}
        </p>
      ) : error ? (
        <p role="status" className="text-center text-[12.5px] leading-[18px] text-secondary">
          {t('home.suggestions.error')}{' '}
          <button
            type="button"
            onClick={onRetry}
            className="ui-focus-ring rounded underline underline-offset-2 hover:text-foreground [@media(pointer:coarse)]:inline-flex [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center"
          >
            {t('home.suggestions.retry')}
          </button>
        </p>
      ) : suggestions.length ? (
        <div
          className="flex flex-col items-center gap-2.5"
          // A mouse that leaves takes its chip's advice with it. A finger's
          // press stays: nothing else on a touch screen would show it again.
          onPointerLeave={(event) => {
            if (event.pointerType === 'mouse') setPointed(null);
          }}
        >
          <ul className="flex flex-wrap justify-center gap-2">
            {suggestions.map(({ id, title, starter, tip }, index) => (
              <li key={id} className="min-w-0 max-w-full">
                <button
                  type="button"
                  disabled={disabled}
                  aria-describedby={`${tipId}-${index}`}
                  onPointerEnter={() => setPointed(id)}
                  // Focus that moves on takes a pressed chip's advice with
                  // it: a key press has no pointer to leave and clear it.
                  onFocus={() => {
                    setPointed(null);
                    setFocused(id);
                  }}
                  onBlur={() => setFocused(null)}
                  onClick={() => {
                    setPointed(id);
                    onUse(starter);
                  }}
                  className="ui-focus-ring inline-flex h-8 max-w-full items-center gap-1.5 rounded-full border border-border bg-surface pl-2.5 pr-3 text-[13px] text-foreground/80 ui-press-wide hover:border-border-control hover:bg-surface-muted disabled:cursor-not-allowed disabled:opacity-50 [@media(pointer:coarse)]:h-11"
                >
                  <InsertIcon />
                  <span className="truncate">{title}</span>
                </button>
                <span id={`${tipId}-${index}`} hidden>
                  {tip}
                </span>
              </li>
            ))}
          </ul>
          {/* Each chip is described by its own advice, so this line is for the
              eye. It keeps two lines' room, so advice that wraps moves nothing. */}
          <div
            data-suggestion-note=""
            className="relative min-h-[36px] w-full max-w-[35rem] text-balance text-center text-[12.5px] leading-[18px] text-secondary"
          >
            <p ref={noteText}>{note}</p>
            <SwapFade on={note} target={noteText} />
          </div>
        </div>
      ) : null}
    </section>
  );
}
