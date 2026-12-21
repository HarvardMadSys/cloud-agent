'use client';

import { useId, useState } from 'react';
import { useT } from '@/components/providers';
import type { WorkInsights, WorkSuggestion } from '@/lib/api/insights';
import type { Translator } from '@/lib/i18n/translate';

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

function InsertIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      className="h-3.5 w-3.5 shrink-0 text-muted"
    >
      <path strokeLinecap="round" d="M10 5v10M5 10h10" />
    </svg>
  );
}

export function UserHomeInsights({
  view,
  loading,
  error,
  onRetry,
  onUse,
  disabled = false,
}: {
  view: WorkInsights | null;
  loading: boolean;
  error: boolean;
  onRetry: () => void;
  /** Puts a suggestion's opening words in the task box. */
  onUse: (starter: string) => void;
  /** The task box takes nothing now, as while GitHub is unavailable. */
  disabled?: boolean;
}) {
  const t = useT();
  const headingId = useId();
  const tipId = useId();
  // The chip last pointed at, focused or pressed, whose reason and advice show
  // under the chips: on a touch screen too, which has no hover.
  const [noted, setNoted] = useState<string | null>(null);
  const suggestions = (view?.suggestions ?? []).map((suggestion) => {
    const { title, reason, action, starter } = worded(suggestion, t);
    return { id: suggestion.id, title, starter, tip: t('home.suggestion.tip', { reason, action }) };
  });
  const note = suggestions.find((suggestion) => suggestion.id === noted)?.tip;

  return (
    <section aria-labelledby={headingId} className="mt-10">
      <div className="flex items-start gap-3">
        <span
          aria-hidden="true"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent-subtle text-accent ring-1 ring-inset ring-accent/10"
        >
          <svg className="h-4 w-4" viewBox="0 0 20 20" fill="currentColor">
            <path d="m8 1 1.8 5.2L15 8l-5.2 1.8L8 15l-1.8-5.2L1 8l5.2-1.8L8 1Z" />
            <circle cx="16.5" cy="16.5" r="1.5" opacity=".55" />
          </svg>
        </span>
        <div className="min-w-0">
          <h2 id={headingId} className="text-sm font-semibold text-foreground">
            {t('home.suggestions.title')}
          </h2>
          <p className="mt-0.5 text-xs leading-relaxed text-muted">
            {t('home.suggestions.description')}
          </p>
        </div>
      </div>
      {loading ? (
        <p role="status" className="mt-4 text-sm text-muted">
          {t('home.suggestions.loading')}
        </p>
      ) : error ? (
        <div role="status" className="mt-4 text-sm text-muted">
          <p>{t('home.suggestions.error')}</p>
          <button
            type="button"
            onClick={onRetry}
            className="ui-button ui-button-secondary mt-2 min-h-11"
          >
            {t('home.suggestions.retry')}
          </button>
        </div>
      ) : suggestions.length ? (
        // One line of chips. Each says what to improve, the note under them
        // why and how, and a press starts that part of the request in the box.
        <>
          <ul className="mt-4 flex flex-wrap gap-2">
            {suggestions.map(({ id, title, starter, tip }, index) => (
              <li key={id} className="min-w-0 max-w-full">
                <button
                  type="button"
                  disabled={disabled}
                  aria-describedby={`${tipId}-${index}`}
                  onPointerEnter={() => setNoted(id)}
                  onFocus={() => setNoted(id)}
                  onClick={() => {
                    setNoted(id);
                    onUse(starter);
                  }}
                  className="ui-focus-ring inline-flex min-h-8 max-w-full items-center gap-1.5 rounded-full border border-border bg-surface-raised px-3 py-1 text-[13px] text-foreground transition-colors hover:border-border-control hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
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
          {note ? <p className="mt-2 text-xs leading-5 text-muted">{note}</p> : null}
        </>
      ) : (
        <p className="mt-4 rounded-xl border border-dashed border-border-control bg-surface-muted/50 px-4 py-5 text-center text-sm leading-relaxed text-muted">
          {t('home.suggestions.empty')}
        </p>
      )}
    </section>
  );
}
